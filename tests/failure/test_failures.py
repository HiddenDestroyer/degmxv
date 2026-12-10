# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Failure scenarios: the app must fail safe (no trades on bad/missing data)."""
import sqlite3
from datetime import date, timedelta

import pytest
from sqlalchemy import select, text

from app.database.models import AppError, JobRun, PaperPosition, Signal, SystemEvent, Trade
from app.database.session import check_db, session_scope
from app.market_data.base import AuthError, InvalidData, ProviderUnavailable, RateLimited
from app.market_data.fixture import FixtureProvider
from app.scheduler.jobs import JobRunner
from app.services.context import build_context
from app.services.settings_service import save_runtime
from app.services.trading_service import TradingService
from app.signals.labels import SignalLabel
from tests.conftest import make_trend_pullback_df


@pytest.fixture
def stack(db, settings, clock):
    fx = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    svc = TradingService(ctx)
    runner = JobRunner(ctx, svc)
    clock.set(11, 30)
    return ctx, svc, runner, fx


def _arm_buy(ctx, fx):
    from app.indicators.technical import compute_all
    from app.signals.strategies import TrendPullback

    df = make_trend_pullback_df(date(2026, 11, 3))
    fx.set_daily("GOODCO", df)
    trig = TrendPullback(ctx.runtime()).setup(compute_all(df)).trigger
    fx.price_override["GOODCO"] = trig + 0.4
    save_runtime({"watchlist": ["GOODCO"]})


def test_internet_down_pauses_and_backs_off(stack):
    ctx, svc, runner, fx = stack
    _arm_buy(ctx, fx)
    svc.md.get_daily_candles("GOODCO")  # cached before the outage
    fx.fail_with = ProviderUnavailable("network down")
    assert runner.monitor_tick(trigger="schedule") == "SUCCESS"
    last = svc.last_scan
    assert last["entries"] == [] and set(last["labels"]) == {SignalLabel.DATA_UNAVAILABLE.value}
    assert runner._next_data_attempt is not None  # exponential backoff engaged
    assert runner.monitor_tick() == "BACKOFF"
    with session_scope() as s:
        kinds = {e.kind for e in s.execute(select(SystemEvent)).scalars()}
        assert {"data_disconnected", "data_backoff"} <= kinds
        assert not s.execute(select(PaperPosition)).scalars().all()
    # recovery
    fx.fail_with = None
    runner._next_data_attempt = None
    ctx.now_fn.advance(minutes=5)
    runner.monitor_tick()
    assert runner._fail_streak == 0


def test_stale_quotes_never_trade(stack):
    ctx, svc, runner, fx = stack
    _arm_buy(ctx, fx)
    fx.quote_age_seconds = 900
    r = svc.scan()
    assert r["entries"] == [] and r["labels"] == {SignalLabel.DATA_UNAVAILABLE.value: 1}


def test_rate_limited_then_failover(db, settings, clock):
    limited = FixtureProvider(now_fn=clock)
    limited.name = "limited"
    limited.fail_with = RateLimited("slow down", retry_after=0.01)
    good = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[limited, good], now_fn=clock)
    ctx.md._sleep = lambda s: None
    res = ctx.md.get_quotes(["TCS"])
    assert "TCS" in res.quotes and limited.calls["quotes"] == 2  # retried once, then failed over


def test_expired_auth_reported(stack):
    ctx, svc, runner, fx = stack
    fx.fail_with = AuthError("AG8002 token expired")
    res = ctx.md.get_quotes(["TCS"])
    assert not res.quotes and ctx.md.health["fixture"].auth_ok is False


def test_missing_credentials_providers_skipped(db, settings, clock):
    ctx = build_context(settings, now_fn=clock)  # real providers, no creds configured
    assert [p.name for p in ctx.md.providers] == ["angelone", "openalgo"]
    assert ctx.md.active_providers == []
    res = ctx.md.get_quotes(["TCS"])
    assert res.quotes == {}
    svc = TradingService(ctx)
    out = svc.scan()
    assert out["entries"] == [] and all(k == "DATA UNAVAILABLE" for k in out["labels"])


def test_invalid_candles_give_data_unavailable(stack):
    ctx, svc, runner, fx = stack
    df = make_trend_pullback_df(date(2026, 11, 3))
    df.loc[df.index[:-30], "high"] = 0.0  # corrupt most history
    fx.set_daily("BADCO", df)
    save_runtime({"watchlist": ["BADCO"]})
    r = svc.scan()
    assert r["labels"] == {"DATA UNAVAILABLE": 1}


def test_provider_invalid_data_failover(stack):
    ctx, svc, runner, fx = stack
    fx.fail_with = InvalidData("garbage")
    assert ctx.md.get_quotes(["TCS"]).errors


def test_database_failure_detected_and_transactions_roll_back(stack, settings):
    ctx, svc, runner, fx = stack
    with pytest.raises(RuntimeError):
        with session_scope() as s:
            s.add(Signal(session_date=date(2026, 11, 4), symbol="X", label="WATCH", data_freshness="FRESH"))
            raise RuntimeError("crash mid-transaction")
    with session_scope() as s:
        assert not s.execute(select(Signal).where(Signal.symbol == "X")).scalars().all()
    # corrupt database file is reported unhealthy
    bad = settings.data_dir / "corrupt.db"
    bad.write_bytes(b"this is not a sqlite database" * 100)
    from app.database.session import init_engine
    init_engine(bad)
    ok, detail = check_db()
    assert not ok and detail
    init_engine(settings.db_path)


def test_job_exception_recorded_and_alerted(stack):
    ctx, svc, runner, fx = stack

    def boom():
        raise ValueError("unexpected")

    assert runner.run("morning_research", boom, "morning_research:2026-11-04", date(2026, 11, 4)) == "FAILED"
    with session_scope() as s:
        assert s.execute(select(AppError)).scalars().first().error_type == "ValueError"
        assert s.execute(select(JobRun)).scalar_one().status == "FAILED"


def test_scheduler_interruption_marked_and_retried(stack, clock):
    ctx, svc, runner, fx = stack
    with session_scope() as s:
        s.add(JobRun(job_name="morning_research", run_key="morning_research:2026-11-04", session_date=date(2026, 11, 4),
                     status="RUNNING", started_at=clock()))
    assert runner.mark_interrupted() == 1
    clock.set(12, 0)
    done = dict(runner.catch_up())
    assert done["morning_research"] == "SUCCESS"
    with session_scope() as s:
        jr = s.execute(select(JobRun).where(JobRun.run_key == "morning_research:2026-11-04")).scalar_one()
        assert jr.status == "SUCCESS" and jr.attempts == 2


def test_duplicate_job_execution_no_duplicate_orders(stack):
    ctx, svc, runner, fx = stack
    _arm_buy(ctx, fx)
    assert runner.monitor_tick() == "SUCCESS"
    assert runner.monitor_tick() == "ALREADY_DONE"  # same monitoring slot
    svc.scan()  # even a direct second scan cannot re-enter
    with session_scope() as s:
        assert len(s.execute(select(PaperPosition)).scalars().all()) == 1


def test_unexpected_restart_after_crash_mid_job(db, settings, clock):
    fx = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    runner = JobRunner(ctx, TradingService(ctx))
    with session_scope() as s:
        s.add(JobRun(job_name="daily_report", run_key="daily_report:2026-11-03", session_date=date(2026, 11, 3),
                     status="RUNNING", started_at=clock()))
        s.add(Signal(session_date=date(2026, 11, 3), symbol="TCS", label="WATCH", data_freshness="FRESH"))
    out = runner.startup()
    assert out["interrupted"] == 1
    done = dict(runner.catch_up())
    assert done["daily_report@2026-11-03"] == "SUCCESS"  # previous session's missed report generated


def test_suspend_through_close_squares_off_on_resume(stack, clock):
    """Laptop asleep 14:23 -> 17:51 with a position open (2026-11-06): on resume the
    heartbeat runs catch-up and final_review exits at the session's last price."""
    ctx, svc, runner, fx = stack
    _arm_buy(ctx, fx)
    assert runner.monitor_tick() == "SUCCESS"
    assert runner.heartbeat() is False  # first beat only records the time
    clock.advance(minutes=1)
    assert runner.heartbeat() is False  # normal one-minute beat
    clock.set(17, 51)
    assert runner.heartbeat() is True
    with session_scope() as s:
        pos = s.execute(select(PaperPosition)).scalar_one()
        assert pos.status == "CLOSED"
        trade = s.execute(select(Trade)).scalar_one()
        assert trade.exit_reason.startswith("SQUARE_OFF_LATE") and trade.data_freshness == "MARKET_CLOSED"
        jr = s.execute(select(JobRun).where(JobRun.run_key == "final_review:2026-11-04")).scalar_one()
        assert jr.status == "SUCCESS" and jr.trigger == "catchup"


def test_late_square_off_needs_a_closing_price(stack, clock):
    ctx, svc, runner, fx = stack
    _arm_buy(ctx, fx)
    runner.monitor_tick()
    clock.set(16, 0)
    fx.quote_age_seconds = 3 * 3600  # last price from 13:00, before the 15:15 square-off
    obs = svc.late_square_off()
    assert "no usable closing price" in obs[0]
    with session_scope() as s:
        assert s.execute(select(PaperPosition)).scalar_one().status == "OPEN"
