# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""MarketDataService, scheduler/jobs, notifications and news with a real SQLite DB."""
import json
from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.config import IST
from app.database.models import JobRun, MarketCandle, NotificationLog
from app.database.session import session_scope
from app.market_data.base import Freshness, ProviderUnavailable
from app.market_data.calendar import TradingCalendar
from app.market_data.fixture import FixtureProvider
from app.market_data.instruments import InstrumentRegistry
from app.market_data.service import MarketDataService, classify_freshness
from app.notifications.telegram import Notifier
from app.research.news import match_symbols, parse_rss
from app.scheduler.jobs import DAILY_JOBS, JobRunner
from app.services.context import build_context
from app.services.trading_service import TradingService
from app.config import RuntimeSettings


def md_with(providers, clock, tmp_path):
    reg = InstrumentRegistry(tmp_path / "none.json", "http://invalid")
    return MarketDataService(providers, reg, TradingCalendar(), now_fn=clock, sleep=lambda s: None)


def test_failover_to_next_provider(db, clock, tmp_path):
    bad, good = FixtureProvider(now_fn=clock), FixtureProvider(now_fn=clock)
    bad.name = "bad"
    bad.fail_with = ProviderUnavailable("down")
    md = md_with([bad, good], clock, tmp_path)
    res = md.get_quotes(["RELIANCE"])
    assert "RELIANCE" in res.quotes and any("bad" in e for e in res.errors)
    assert md.health["bad"].consecutive_failures == 1 and md.health["fixture"].consecutive_failures == 0


def test_daily_candles_cached_and_exclude_today(db, clock, tmp_path):
    fx = FixtureProvider(now_fn=clock)
    md = md_with([fx], clock, tmp_path)
    cs = md.get_daily_candles("TCS", lookback_days=200)
    assert cs.df.index[-1].date() == date(2026, 11, 3)  # 11:00 on 4 Nov -> today's bar not complete
    n_calls = fx.calls["candles"]
    cs2 = md.get_daily_candles("TCS", lookback_days=200)
    assert fx.calls["candles"] == n_calls and len(cs2.df) == len(cs.df)  # served from SQLite
    with session_scope() as s:
        assert s.query(MarketCandle).filter_by(symbol="TCS").count() >= 200


def test_freshness_classification(clock):
    from app.market_data.base import DataKind, Quote

    q = Quote("A", 1, clock() - timedelta(seconds=30), "x", DataKind.LIVE)
    assert classify_freshness(q, clock(), True, 180) == Freshness.FRESH
    q.quote_ts = clock() - timedelta(seconds=600)
    assert classify_freshness(q, clock(), True, 180) == Freshness.STALE
    assert classify_freshness(q, clock(), False, 180) == Freshness.MARKET_CLOSED
    assert classify_freshness(None, clock(), True, 180) == Freshness.UNAVAILABLE


@pytest.fixture
def stack(db, settings, clock):
    fx = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    svc = TradingService(ctx)
    runner = JobRunner(ctx, svc)
    return ctx, svc, runner, fx


def test_job_idempotent_and_retry_limit(stack):
    ctx, svc, runner, _ = stack
    calls = {"n": 0}

    def ok():
        calls["n"] += 1
        return {}

    assert runner.run("x", ok, "x:1", date(2026, 11, 4)) == "SUCCESS"
    assert runner.run("x", ok, "x:1", date(2026, 11, 4)) == "ALREADY_DONE"
    assert calls["n"] == 1

    def bad():
        raise RuntimeError("boom")

    for _ in range(3):
        assert runner.run("y", bad, "y:1", date(2026, 11, 4)) == "FAILED"
    assert runner.run("y", bad, "y:1", date(2026, 11, 4)) == "ALREADY_DONE"  # max attempts reached
    with session_scope() as s:
        assert s.execute(select(JobRun).where(JobRun.run_key == "y:1")).scalar_one().attempts == 3


def test_catch_up_at_noon_runs_morning_only(stack, clock):
    ctx, svc, runner, _ = stack
    clock.set(12, 0)
    done = dict(runner.catch_up())
    assert done == {"morning_research": "SUCCESS"}
    with session_scope() as s:
        jr = s.execute(select(JobRun).where(JobRun.job_name == "morning_research")).scalar_one()
        assert jr.trigger == "catchup"
        from app.database.models import ResearchReport
        rep = s.execute(select(ResearchReport).where(ResearchReport.kind == "morning")).scalar_one()
        assert "Catch-up run" in rep.body_md and "NOT captured" in rep.body_md
    assert dict(runner.catch_up()) == {"morning_research": "ALREADY_DONE"}


def test_catch_up_late_evening_runs_eod_jobs(stack, clock):
    ctx, svc, runner, _ = stack
    clock.set(18, 0)
    done = dict(runner.catch_up())
    assert "morning_research" not in done  # window closed
    assert done["final_review"] == "SUCCESS"  # open until 23:59 so missed square-offs are still closed
    assert done["journal"] == "SUCCESS" and done["daily_report"] == "SUCCESS" and done["evening_research"] == "SUCCESS"


def test_no_jobs_on_holiday(stack, clock):
    ctx, svc, runner, _ = stack
    clock.set(12, 0, day=date(2026, 11, 10))
    assert runner.catch_up() == [] or all(not k.startswith("morning") for k, _ in runner.catch_up())
    assert runner.run_daily(DAILY_JOBS[0]) == "NOT_TRADING_DAY"
    assert runner.monitor_tick() == "MARKET_CLOSED"


def test_scheduler_start_registers_jobs(stack):
    ctx, svc, runner, _ = stack
    runner.start(catch_up=False)
    try:
        ids = {j["id"] for j in runner.status()["jobs"]}
        assert {"market_monitor", "morning_research", "daily_report", "evening_research", "backup"} <= ids
    finally:
        runner.shutdown()


def test_notifier_disabled_and_enabled(db, settings):
    n = Notifier(settings, RuntimeSettings)
    assert n.send("paper_entry", "hi") == "SKIPPED"
    sent = []

    def h(req):
        sent.append(json.loads(req.content))
        assert "SECRETTOKEN" in str(req.url)
        return httpx.Response(200, json={"ok": True})

    s2 = settings.model_copy(update=dict(telegram_enabled=True, telegram_bot_token="123:SECRETTOKEN", telegram_chat_id="42"))
    n2 = Notifier(s2, RuntimeSettings, httpx.Client(transport=httpx.MockTransport(h)))
    assert n2.send("daily_report", "report") == "SENT" and sent[0]["chat_id"] == "42"
    off = RuntimeSettings(telegram_alerts={**RuntimeSettings().telegram_alerts, "paper_entry": False})
    assert Notifier(s2, lambda: off, httpx.Client(transport=httpx.MockTransport(h))).send("paper_entry", "x") == "SKIPPED"

    def fail(req):
        raise httpx.ConnectError(f"failed {req.url}")

    n3 = Notifier(s2, RuntimeSettings, httpx.Client(transport=httpx.MockTransport(fail)))
    assert n3.send("app_failure", "x") == "FAILED"
    with session_scope() as s:
        details = " ".join(x.detail for x in s.execute(select(NotificationLog)).scalars())
    assert "SECRETTOKEN" not in details


RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Reliance Industries Q2 results beat estimates</title><link>https://ex.com/a</link><pubDate>Tue, 03 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Nifty ends flat as IT stocks drag</title><link>https://ex.com/b</link></item>
<item><title>Infosys wins large deal</title><link>javascript:alert(1)</link></item>
</channel></rss>"""


def test_news_parse_and_match():
    info = {"RELIANCE": {"name": "Reliance Industries"}, "INFY": {"name": "Infosys"}}
    from datetime import datetime, timezone
    items = parse_rss(RSS, "test", ["RELIANCE", "INFY"], info, now=datetime(2026, 11, 4, tzinfo=timezone.utc))
    assert len(items) == 2  # unsafe link dropped
    assert items[0].symbols == ["RELIANCE"] and items[0].category == "announcement"
    assert items[0].published_at.tzinfo is not None and items[1].symbols == []
    assert match_symbols("ITC shares rise", ["ITC"], {}) == ["ITC"]
    assert match_symbols("Bitcoin rallies", ["ITC"], {}) == []


def test_news_unescapes_and_drops_stale_items():
    from datetime import datetime, timezone
    rss = """<rss><channel>
<item><title>Market fails to hold day&amp;#39;s gains</title><link>https://ex.com/c</link><pubDate>Tue, 03 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Old story</title><link>https://ex.com/d</link><pubDate>Tue, 23 Apr 2024 10:00:00 GMT</pubDate></item>
</channel></rss>"""
    items = parse_rss(rss, "t", [], {}, now=datetime(2026, 11, 4, tzinfo=timezone.utc))
    assert [i.title for i in items] == ["Market fails to hold day's gains"]


def test_news_rejects_xml_bombs():
    bomb = '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]><rss><channel><item><title>&lol2;</title></item></channel></rss>'
    with pytest.raises(Exception):
        parse_rss(bomb, "x", [], {})


def test_stream_ltp_merged_into_rest_quote_keeps_vwap_and_prev_close(db, clock, tmp_path):
    from app.market_data.base import DataKind, Quote

    fx = FixtureProvider(now_fn=clock)
    md = md_with([fx], clock, tmp_path)

    class FakeStream:
        def snapshot(self):
            return {"TCS": Quote("TCS", 9999.0, clock() + timedelta(seconds=1), "angelone_ws", DataKind.LIVE),
                    "OLD": Quote("OLD", 1.0, clock() - timedelta(minutes=5), "angelone_ws", DataKind.LIVE)}

        def stop(self):
            pass

    md.stream = FakeStream()
    q = md.get_quotes(["TCS"]).quotes["TCS"]
    assert q.ltp == 9999.0 and q.source == "angelone_ws"
    assert q.prev_close is not None and q.vwap is not None and q.high == 9999.0
    assert "OLD" not in md.latest  # stale stream ticks ignored
