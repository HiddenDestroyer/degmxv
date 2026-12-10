# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Pre-market validation suite (docs/PRE_MARKET_VALIDATION_REPORT.md).

Everything here runs on fixture (SIMULATED) or mocked data with a simulated
clock - it validates logic, not live market availability.
"""
from __future__ import annotations

import ast
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import IST, PROJECT_ROOT
from app.database.models import PaperOrder, PaperPosition, Signal, Trade
from app.database.session import session_scope
from app.indicators.technical import compute_all
from app.market_data.base import DataKind, Freshness, Quote
from app.market_data.fixture import FixtureProvider
from app.paper_trading.analytics import value_portfolio
from app.paper_trading.broker import PaperBroker, get_active_account
from app.risk.costs import round_to_tick
from app.scheduler.jobs import JobRunner
from app.services.context import build_context
from app.services.settings_service import save_runtime
from app.services.trading_service import TradingService
from app.signals.labels import SignalLabel
from app.signals.strategies import TrendPullback
from tests.conftest import make_trend_pullback_df

DAY = date(2026, 11, 4)
PREV = date(2026, 11, 3)


@pytest.fixture
def env(db, settings, clock):
    fx = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    svc = TradingService(ctx)
    runner = JobRunner(ctx, svc)
    df = make_trend_pullback_df(PREV, seed=3)
    fx.set_daily("GOODCO", df)
    fx.set_daily("SECONDCO", make_trend_pullback_df(PREV, seed=3, base=380.0))
    save_runtime({"watchlist": ["GOODCO"], "starting_capital": 5000})
    setup = TrendPullback(ctx.runtime()).setup(compute_all(df))
    clock.set(11, 30)
    return ctx, svc, runner, fx, setup


def _open_position():
    with session_scope() as s:
        return s.execute(select(PaperPosition).where(PaperPosition.status == "OPEN")).scalar_one_or_none()


# ---------------------------------------------------------------- hand-checked costs

def _manual_leg_cost(side: str, price: float, qty: int) -> float:
    """Independent re-implementation of the default intraday fee schedule."""
    t = price * qty
    brokerage = max(min(20.0, t * 0.001), min(5.0, t))  # Rs 5 minimum per order
    stt = t * 0.00025 if side == "SELL" else 0.0
    stamp = t * 0.00003 if side == "BUY" else 0.0
    exch = t * 0.000030699
    sebi = t * 0.000001
    gst = (brokerage + exch + sebi) * 0.18
    return brokerage + stt + stamp + exch + sebi + gst


def test_stop_loss_exit_pnl_costs_cash_and_valuation(env):
    ctx, svc, runner, fx, setup = env
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    r = svc.scan()
    assert r["entries"] == ["GOODCO"], r
    pos = _open_position()
    qty, entry = pos.qty, pos.entry_price
    assert entry == round_to_tick((setup.trigger + 0.4) * 1.0005, 0.05)  # 5 bps adverse slippage
    assert pos.stop_loss == setup.stop and pos.target > entry > pos.stop_loss
    # max loss at stop incl. costs fits the Rs 50 budget
    stop_fill = round_to_tick(pos.stop_loss * 0.9995, 0.05)
    assert (entry - stop_fill) * qty + _manual_leg_cost("BUY", entry, qty) + _manual_leg_cost("SELL", stop_fill, qty) <= 50

    with session_scope() as s:
        acc = get_active_account(s, 5000)
        assert acc.cash == pytest.approx(5000 - entry * qty - _manual_leg_cost("BUY", entry, qty), abs=0.01)
        v = value_portfolio(s, acc, DAY)
        assert v.equity == pytest.approx(acc.cash + qty * fx.price_override["GOODCO"], abs=0.01)

    ctx.now_fn.set(12, 0)
    px = round(pos.stop_loss - 0.5, 2)
    fx.price_override["GOODCO"] = px
    r2 = svc.scan()
    assert r2["exits"][0]["reason"] == "STOP_LOSS"
    exit_fill = round_to_tick(px * 0.9995, 0.05)
    fees = _manual_leg_cost("BUY", entry, qty) + _manual_leg_cost("SELL", exit_fill, qty)
    with session_scope() as s:
        t = s.execute(select(Trade)).scalar_one()
        assert t.exit_price == exit_fill and t.outcome == "LOSS"
        assert t.gross_pnl == pytest.approx((exit_fill - entry) * qty, abs=0.01)
        assert t.fees == pytest.approx(fees, abs=0.01)
        assert t.net_pnl == pytest.approx((exit_fill - entry) * qty - fees, abs=0.02)
        acc = get_active_account(s, 5000)
        assert acc.cash == pytest.approx(5000 + t.net_pnl, abs=0.02)
        v = value_portfolio(s, acc, DAY)
        assert v.open_positions == 0 and v.equity == pytest.approx(acc.cash, abs=0.01)
        assert v.day_pnl == pytest.approx(t.net_pnl, abs=0.02)
        exit_sig = s.execute(select(Signal).where(Signal.label == SignalLabel.EXIT.value)).scalar_one()
        assert "STOP_LOSS" in exit_sig.risk_notes[0]


def test_target_exit(env):
    ctx, svc, runner, fx, setup = env
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    svc.scan()
    pos = _open_position()
    ctx.now_fn.set(13, 0)
    fx.price_override["GOODCO"] = pos.target + 1
    r = svc.scan()
    assert r["exits"][0]["reason"] == "TARGET"
    with session_scope() as s:
        t = s.execute(select(Trade)).scalar_one()
        assert t.outcome == "WIN" and t.net_pnl > 0 and t.r_multiple > 1


def test_square_off_before_close_no_overnight(env):
    ctx, svc, runner, fx, setup = env
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    svc.scan()
    ctx.now_fn.set(15, 16)
    r = svc.scan()
    assert r["exits"][0]["reason"] == "SQUARE_OFF" and _open_position() is None


def test_max_one_open_position_and_rejection_recorded(env):
    ctx, svc, runner, fx, setup = env
    save_runtime({"watchlist": ["GOODCO", "SECONDCO"]})
    two = TrendPullback(ctx.runtime()).setup(compute_all(fx.daily["SECONDCO"]))
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    fx.price_override["SECONDCO"] = round(two.trigger + 0.3, 2)
    r = svc.scan()
    assert len(r["entries"]) == 1 and len(r["rejected"]) == 1
    with session_scope() as s:
        assert len(s.execute(select(PaperPosition).where(PaperPosition.status == "OPEN")).scalars().all()) == 1
        rej = s.execute(select(PaperOrder).where(PaperOrder.status == "REJECTED")).scalars().all()
        assert any("maximum open positions" in o.reason for o in rej)


def test_risk_limit_rejection_when_risk_too_small(env):
    ctx, svc, runner, fx, setup = env
    save_runtime({"max_risk_per_trade_inr": 1.0})  # Rs 1 budget cannot fund even 1 share
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    r = svc.scan()
    assert r["entries"] == []
    with session_scope() as s:
        sig = s.execute(select(Signal).where(Signal.run_id == r["run_id"])).scalar_one()
        assert sig.label == SignalLabel.WATCH.value
        assert any("position size is zero" in n for n in sig.risk_notes)
        assert s.execute(select(PaperOrder).where(PaperOrder.status == "REJECTED")).scalars().first() is not None


def test_daily_loss_limit_blocks_new_entries(env):
    ctx, svc, runner, fx, setup = env
    # Protections off: this test isolates the daily loss limit (max_entries_per_day would also block entry #2).
    save_runtime({"max_daily_loss_inr": 30.0, "max_risk_per_trade_inr": 30.0, "watchlist": ["GOODCO", "SECONDCO"],
                  "protections": {"enabled": False}})
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    assert svc.scan()["entries"] == ["GOODCO"]
    pos = _open_position()
    ctx.now_fn.set(12, 0)
    fx.price_override["GOODCO"] = round(pos.stop_loss - 15, 2)  # gap through the stop -> loss beyond plan
    svc.scan()
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        assert value_portfolio(s, acc, DAY).day_pnl <= -20.0
    two = TrendPullback(ctx.runtime()).setup(compute_all(fx.daily["SECONDCO"]))
    fx.price_override["SECONDCO"] = round(two.trigger + 0.3, 2)
    ctx.now_fn.set(12, 30)
    r = svc.scan()
    assert r["entries"] == []
    with session_scope() as s:
        sig = s.execute(select(Signal).where(Signal.run_id == r["run_id"], Signal.symbol == "SECONDCO")).scalar_one()
        assert any("daily loss limit" in n for n in sig.risk_notes)


def test_duplicate_signal_protection(env):
    ctx, svc, runner, fx, setup = env
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    assert runner.monitor_tick() == "SUCCESS"
    assert runner.monitor_tick() == "ALREADY_DONE"  # same 5-minute slot
    svc.scan()  # direct re-run: idempotency key blocks a second entry
    pos = _open_position()
    ctx.now_fn.set(13, 0)
    fx.price_override["GOODCO"] = pos.target + 1
    svc.scan()  # exits at target
    ctx.now_fn.set(13, 30)
    fx.price_override["GOODCO"] = round(setup.trigger + 0.5, 2)  # setup triggers again same day
    assert svc.scan()["entries"] == []
    with session_scope() as s:
        assert len(s.execute(select(PaperPosition)).scalars().all()) == 1
        assert len(s.execute(select(PaperOrder).where(PaperOrder.side == "BUY", PaperOrder.status == "FILLED")).scalars().all()) == 1


class DelayedFixture(FixtureProvider):
    """Yahoo-like provider: DELAYED quotes, here with a perfectly recent timestamp."""

    name = "yahoo"
    data_kind = DataKind.DELAYED

    def get_quotes(self, instruments):
        out = super().get_quotes(instruments)
        for q in out.values():
            q.data_kind, q.source = DataKind.DELAYED, "yahoo"
        return out


def test_no_paper_trade_from_delayed_yahoo_data_even_with_fresh_timestamp(db, settings, clock):
    fx = DelayedFixture(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    svc = TradingService(ctx)
    df = make_trend_pullback_df(PREV, seed=3)
    fx.set_daily("GOODCO", df)
    save_runtime({"watchlist": ["GOODCO"]})
    trig = TrendPullback(ctx.runtime()).setup(compute_all(df)).trigger
    clock.set(11, 30)
    fx.price_override["GOODCO"] = round(trig + 0.4, 2)
    fx.quote_age_seconds = 5  # timestamp looks fresh
    r = svc.scan()
    assert r["entries"] == [] and r["labels"] == {"DATA UNAVAILABLE": 1}
    with session_scope() as s:
        sig = s.execute(select(Signal).where(Signal.run_id == r["run_id"])).scalar_one()
        assert "delayed source" in sig.risk_notes[0]
        assert not s.execute(select(PaperPosition)).scalars().all()


# ---------------------------------------------------------------- scheduler & recovery

def test_start_at_11am_no_retroactive_execution(env):
    ctx, svc, runner, fx, setup = env
    # A BUY CANDIDATE from yesterday sits in the DB: it must never be executed today.
    with session_scope() as s:
        s.add(Signal(session_date=PREV, generated_at=datetime(2026, 11, 3, 10, 0, tzinfo=IST), symbol="GOODCO",
                     label=SignalLabel.BUY_CANDIDATE.value, data_freshness="FRESH", entry_price=setup.trigger,
                     stop_loss=setup.stop, target=setup.target, suggested_qty=3, strategy="trend_pullback"))
    ctx.now_fn.set(11, 0)
    # Only the *previous* session's missed end-of-day work runs; nothing for today before 11:05.
    assert dict(runner.catch_up()) == {"journal@2026-11-03": "SUCCESS", "daily_report@2026-11-03": "SUCCESS"}
    # Price ran up during the unobserved morning: >1% above trigger -> not chased.
    fx.price_override["GOODCO"] = round(setup.trigger * 1.025, 2)
    assert runner.monitor_tick(trigger="catchup") == "SUCCESS"
    assert svc.last_scan["entries"] == []
    with session_scope() as s:
        sig = s.execute(select(Signal).where(Signal.run_id == svc.last_scan["run_id"])).scalar_one()
        assert sig.label == SignalLabel.WATCH.value and any("not chasing" in n for n in sig.risk_notes)
        assert not s.execute(select(PaperPosition)).scalars().all()
    # 11:05 morning research runs (scheduled time), nothing is back-filled for 09:15-11:00
    ctx.now_fn.set(11, 6)
    done = dict(runner.catch_up())
    assert done["morning_research"] == "SUCCESS"
    assert done["journal@2026-11-03"] == done["daily_report@2026-11-03"] == "ALREADY_DONE"  # idempotent


def test_market_closed_periods(env):
    ctx, svc, runner, fx, setup = env
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    for when in (datetime(2026, 11, 4, 16, 0, tzinfo=IST), datetime(2026, 11, 4, 9, 5, tzinfo=IST),
                 datetime(2026, 11, 7, 11, 30, tzinfo=IST), datetime(2026, 11, 10, 11, 30, tzinfo=IST)):
        ctx.now_fn.dt = when
        assert runner.monitor_tick() == "MARKET_CLOSED"
        r = svc.scan(trigger="manual")  # even a forced scan cannot enter while closed
        assert r["entries"] == [] and "BUY CANDIDATE" not in r["labels"]
    with session_scope() as s:
        assert not s.execute(select(PaperPosition)).scalars().all()


def test_restart_persistence_and_open_position_recovery(env, settings, clock):
    ctx, svc, runner, fx, setup = env
    fx.price_override["GOODCO"] = round(setup.trigger + 0.4, 2)
    svc.scan()
    before = _open_position()
    ctx.md.close()
    fx2 = FixtureProvider(now_fn=clock)
    fx2.set_daily("GOODCO", fx.daily["GOODCO"])
    ctx2 = build_context(settings, providers=[fx2], now_fn=clock)
    runner2 = JobRunner(ctx2, TradingService(ctx2))
    out = runner2.startup()
    assert out["checks"]["open_positions"] == [{"symbol": "GOODCO", "qty": before.qty, "session_date": DAY.isoformat()}]
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        assert acc.cash == pytest.approx(5000 - before.entry_price * before.qty - before.entry_fees, abs=0.01)


# ---------------------------------------------------------------- Angel token handling

def test_angel_session_relogins_on_new_ist_day(settings, monkeypatch):
    from app.market_data.angelone import AngelOneProvider

    p = AngelOneProvider(settings.model_copy(update=dict(angel_api_key="K", angel_client_code="C",
                                                         angel_pin="1", angel_totp_secret="JBSWY3DPEHPK3PXP")))
    calls = []
    monkeypatch.setattr(p, "login", lambda: (calls.append(1), setattr(p, "_jwt", "j"),
                                             setattr(p, "_login_at", datetime.now(IST))))
    p.ensure_session()
    p.ensure_session()
    assert len(calls) == 1  # reused within the same day
    p._login_at = datetime.now(IST) - timedelta(days=1)  # session from yesterday (expired at midnight)
    p.ensure_session()
    assert len(calls) == 2


# ---------------------------------------------------------------- real-order safety (static)

FORBIDDEN = re.compile(
    r"placeOrder|modifyOrder|cancelOrder|placeorder|modifyorder|cancelorder|placesmartorder|"
    r"/order/v1|secure/angelbroking/order|gtt/v1|convertPosition|/api/v1/(placeorder|placesmartorder|"
    r"basketorder|splitorder|modifyorder|cancelorder|cancelallorder|closeposition)", re.I)


def _source_files():
    for base in ("backend/app", "frontend", "scripts"):
        for p in (PROJECT_ROOT / base).rglob("*"):
            if p.suffix in (".py", ".js", ".html", ".sh") and "__pycache__" not in p.parts:
                yield p


def test_no_broker_order_endpoints_anywhere_in_application_code():
    hits = [f"{p.relative_to(PROJECT_ROOT)}:{i}" for p in _source_files()
            for i, line in enumerate(p.read_text(errors="ignore").splitlines(), 1) if FORBIDDEN.search(line)]
    assert hits == []


def test_broker_adapters_only_call_whitelisted_endpoints():
    from app.market_data import angelone

    assert {angelone.LOGIN_PATH, angelone.PROFILE_PATH, angelone.QUOTE_PATH, angelone.CANDLE_PATH} == {
        "/rest/auth/angelbroking/user/v1/loginByPassword", "/rest/secure/angelbroking/user/v1/getProfile",
        "/rest/secure/angelbroking/market/v1/quote/", "/rest/secure/angelbroking/historical/v1/getCandleData"}
    oa = (PROJECT_ROOT / "backend/app/market_data/openalgo.py").read_text()
    assert set(re.findall(r'"(/api/v1/[a-z]+)"', oa)) == {"/api/v1/ping", "/api/v1/analyzer", "/api/v1/quotes",
                                                          "/api/v1/multiquotes", "/api/v1/history"}
    for mod in ("angelone.py", "openalgo.py", "yahoo.py", "angel_ws.py"):
        tree = ast.parse((PROJECT_ROOT / "backend/app/market_data" / mod).read_text())
        names = [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        assert not [n for n in names if "order" in n.lower()], (mod, names)


def test_paper_broker_has_no_network_access():
    src = (PROJECT_ROOT / "backend/app/paper_trading/broker.py").read_text()
    assert not re.search(r"\b(httpx|requests|urllib|websocket|socket)\b", src)
    assert PaperBroker.__init__.__code__.co_varnames[:2] == ("self", "cfg")
