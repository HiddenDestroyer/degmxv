# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""End-to-end simulated trading session (fixture data, real DB, real services).

Steps follow the acceptance checklist: Rs 5,000 capital -> data -> scanner ->
indicators -> signals -> risk controls (rejections) -> paper entry -> price
moves -> target/stop -> close -> costs -> portfolio -> journal -> daily report
-> persistence -> restart -> recovery.
"""
from datetime import date

import pytest
from sqlalchemy import select

from app.database.models import PaperOrder, PaperPosition, Signal, Trade
from app.database.session import init_engine, session_scope
from app.main import bootstrap
from app.market_data.fixture import FixtureProvider
from app.paper_trading.broker import get_active_account
from app.paper_trading.analytics import value_portfolio
from app.services.context import build_context
from app.services.settings_service import save_runtime
from app.signals.labels import SignalLabel
from tests.conftest import make_trend_pullback_df

LAST_SESSION = date(2026, 11, 3)


def _setup_market(fx: FixtureProvider):
    good = make_trend_pullback_df(LAST_SESSION, seed=3)
    good2 = make_trend_pullback_df(LAST_SESSION, seed=3, base=380.0)  # second valid setup -> max positions
    penny = make_trend_pullback_df(LAST_SESSION, seed=3, base=4.0)
    fx.set_daily("GOODCO", good)
    fx.set_daily("GOODTWO", good2)
    fx.set_daily("PENNY", penny)
    return good


def test_full_simulated_session_and_restart(settings, clock):
    # 1. initialise Rs 5,000 capital, fresh DB
    fx = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    ctx, svc, runner = bootstrap(settings, ctx)
    save_runtime({"watchlist": ["GOODCO", "GOODTWO", "PENNY", "RELIANCE", "TCS"], "starting_capital": 5000})
    runner.startup()

    # 2. load fixture market data
    good = _setup_market(fx)
    from app.indicators.technical import compute_all
    from app.signals.strategies import TrendPullback
    setup = TrendPullback(ctx.runtime()).setup(compute_all(good))
    assert setup.valid
    trigger = setup.trigger
    clock.set(11, 30)
    fx.price_override["GOODCO"] = round(trigger + 0.4, 2)
    two = TrendPullback(ctx.runtime()).setup(compute_all(fx.daily["GOODTWO"]))
    fx.price_override["GOODTWO"] = round(two.trigger + 0.3, 2)

    # 3-8. scan: indicators, signals, risk controls, one accepted paper trade
    s1 = svc.scan()
    assert s1["entries"] == ["GOODCO"] or s1["entries"] == ["GOODTWO"]
    entered = s1["entries"][0]
    other = "GOODTWO" if entered == "GOODCO" else "GOODCO"
    with session_scope() as s:
        sigs = {x.symbol: x for x in s.execute(select(Signal).where(Signal.run_id == s1["run_id"])).scalars()}
        assert sigs["PENNY"].label == SignalLabel.NO_TRADE.value  # rejected: penny filter
        assert sigs[entered].label == SignalLabel.BUY_CANDIDATE.value
        assert sigs[entered].bullish and sigs[entered].invalidation and sigs[entered].suggested_qty >= 1
        rejected = s.execute(select(PaperOrder).where(PaperOrder.status == "REJECTED")).scalars().all()
        assert any(r.symbol == other and "maximum open positions" in r.reason for r in rejected)
        pos = s.execute(select(PaperPosition).where(PaperPosition.status == "OPEN")).scalar_one()
        assert pos.symbol == entered and pos.stop_loss < pos.entry_price < pos.target
        target = pos.target
        acc = get_active_account(s, 5000)
        assert acc.cash < 5000

    # duplicate execution of the same scan slot does not double-enter
    s_dup = svc.scan()
    assert s_dup["entries"] == []
    with session_scope() as s:
        assert len(s.execute(select(PaperPosition)).scalars().all()) == 1

    # 9-11. price moves to target -> exit (the other setup has meanwhile fallen below its trigger)
    fx.price_override[other] = round((two.trigger if other == "GOODTWO" else trigger) - 3, 2)
    clock.set(12, 40)
    fx.price_override[entered] = target + 1
    s2 = svc.scan()
    assert s2["exits"] and s2["exits"][0]["reason"] == "TARGET"

    # 12-14. costs, portfolio, journal
    with session_scope() as s:
        t = s.execute(select(Trade)).scalar_one()
        assert t.fees > 0 and t.net_pnl == pytest.approx(t.gross_pnl - t.fees, abs=0.01)
        assert t.outcome == "WIN" and "TARGET" in t.exit_reason and t.entry_reason
        acc = get_active_account(s, 5000)
        v = value_portfolio(s, acc, clock().date())
        assert v.open_positions == 0
        assert v.equity == pytest.approx(5000 + t.net_pnl, abs=0.01)
        equity_before_restart = v.equity

    # re-entry the same day for the same symbol is blocked by the idempotency key
    fx.price_override[entered] = target - 5
    svc.scan()
    with session_scope() as s:
        assert len(s.execute(select(PaperPosition).where(PaperPosition.symbol == entered)).scalars().all()) == 1

    # 15. daily report
    clock.set(16, 40)
    svc.journal_and_evaluate()
    rep = svc.build_daily_report(send=False)
    text = open(rep["path"]).read()
    assert "Daily paper-trading report" in text and entered in text and "SIMULATED" in text

    # 16-18. persistence + restart + recovery
    ctx.md.close()
    init_engine(settings.db_path).dispose()
    fx2 = FixtureProvider(now_fn=clock)
    ctx2 = build_context(settings, providers=[fx2], now_fn=clock)
    ctx2, svc2, runner2 = bootstrap(settings, ctx2)
    out = runner2.startup()
    with session_scope() as s:
        acc = get_active_account(s, 5000)
        v = value_portfolio(s, acc, clock().date())
        assert v.equity == pytest.approx(equity_before_restart, abs=0.01)
        assert len(s.execute(select(Trade)).scalars().all()) == 1
    assert out["checks"]["database"]["ok"]


def test_open_position_survives_crash_and_is_exited_next_session(settings, clock):
    fx = FixtureProvider(now_fn=clock)
    ctx = build_context(settings, providers=[fx], now_fn=clock)
    ctx, svc, runner = bootstrap(settings, ctx)
    save_runtime({"watchlist": ["GOODCO"]})
    good = _setup_market(fx)
    from app.indicators.technical import compute_all
    from app.signals.strategies import TrendPullback
    trig = TrendPullback(ctx.runtime()).setup(compute_all(good)).trigger
    clock.set(11, 30)
    fx.price_override["GOODCO"] = round(trig + 0.4, 2)
    assert svc.scan()["entries"] == ["GOODCO"]
    # "laptop dies" at 11:31 - no square-off happened. Next trading day 10:00:
    ctx.md.close()
    clock.set(11, 5, day=date(2026, 11, 5))
    fx2 = FixtureProvider(now_fn=clock)
    fx2.set_daily("GOODCO", good)
    fx2.price_override["GOODCO"] = round(trig + 2, 2)
    ctx2 = build_context(settings, providers=[fx2], now_fn=clock)
    ctx2, svc2, runner2 = bootstrap(settings, ctx2)
    out = runner2.startup()
    assert out["checks"]["open_positions"][0]["symbol"] == "GOODCO"
    s = svc2.scan()
    assert s["exits"] and s["exits"][0]["reason"] == "OVERNIGHT_RECOVERY"
    with session_scope() as sess:
        t = sess.execute(select(Trade)).scalar_one()
        # carried position is costed as delivery (DP charge applies on sell)
        sell = sess.execute(select(PaperOrder).where(PaperOrder.side == "SELL")).scalar_one()
        assert sell.fee_breakdown["dp_charges"] > 0 and t.fees > 20
