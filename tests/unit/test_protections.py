# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Cost-aware filters and freqtrade-style protections in RiskManager."""
from datetime import date, datetime

from app.config import IST, RuntimeSettings
from app.market_data.base import Freshness
from app.risk.manager import ClosedTrade, PortfolioState, RiskManager, TradeProposal

NOW = datetime(2026, 12, 24, 11, 30, tzinfo=IST)
TODAY = NOW.date()


def _state(**kw):
    base = dict(equity=5000.0, cash=5000.0, open_symbols=set(), day_realized_net=0.0, day_unrealized=0.0)
    base.update(kw)
    return PortfolioState(**base)


def _prop(**kw):
    base = dict(symbol="ABC", entry=500.0, stop=490.0, target=520.0, strategy="t", freshness=Freshness.FRESH,
                avg_volume=2_000_000, avg_traded_value=1e9)
    base.update(kw)
    return TradeProposal(**base)


def _eval(prop=None, state=None, **protections):
    cfg = RuntimeSettings(protections=protections) if protections else RuntimeSettings()
    return RiskManager(cfg).evaluate(prop or _prop(), state or _state(), NOW, True)


def test_default_trade_passes_all_protections():
    d = _eval()
    assert d.approved, d.reasons
    for k in ("max_entries_per_day", "stoploss_guard", "low_profit_symbol", "min_position_value", "gain_vs_costs"):
        assert d.checks[k] is True


def test_one_entry_per_day():
    d = _eval(state=_state(entries_today=1))
    assert not d.approved and d.checks["max_entries_per_day"] is False
    assert _eval(state=_state(entries_today=1), max_entries_per_day=2).approved
    assert _eval(state=_state(entries_today=5), max_entries_per_day=0).approved  # 0 = off


def test_stoploss_guard_pauses_after_recent_stops():
    stops = [ClosedTrade("X", date(2026, 12, 22), -30.0, True), ClosedTrade("Y", date(2026, 12, 23), -30.0, True)]
    d = _eval(state=_state(recent_trades=stops))
    assert not d.approved and d.checks["stoploss_guard"] is False
    old = [ClosedTrade("X", date(2026, 12, 1), -30.0, True), ClosedTrade("Y", date(2026, 12, 2), -30.0, True)]
    assert _eval(state=_state(recent_trades=old)).checks["stoploss_guard"] is True  # outside the 5-day window
    sq = [ClosedTrade("X", date(2026, 12, 22), -30.0, False), ClosedTrade("Y", date(2026, 12, 23), -30.0, False)]
    assert _eval(state=_state(recent_trades=sq)).checks["stoploss_guard"] is True  # square-offs are not stops


def test_low_profit_symbol_blocked_only_for_that_symbol():
    hist = [ClosedTrade("ABC", date(2026, 12, 10), -12.0, False), ClosedTrade("ABC", date(2026, 12, 18), 4.0, False)]
    d = _eval(state=_state(recent_trades=hist))
    assert not d.approved and d.checks["low_profit_symbol"] is False
    assert any("LowProfitPairs" in r for r in d.reasons)
    assert _eval(_prop(symbol="XYZ"), _state(recent_trades=hist)).approved
    one = hist[:1]  # a single losing trade is not enough
    assert _eval(state=_state(recent_trades=one)).checks["low_profit_symbol"] is True
    win = [ClosedTrade("ABC", date(2026, 12, 10), -12.0, False), ClosedTrade("ABC", date(2026, 12, 18), 15.0, False)]
    assert _eval(state=_state(recent_trades=win)).checks["low_profit_symbol"] is True


def test_gain_must_cover_costs_three_times():
    # Rs 0.80 target on a Rs 500 stock: 5 shares gain ~Rs 2.5 against ~Rs 12 round-trip costs.
    d = _eval(_prop(entry=500.0, stop=499.4, target=501.0))
    assert not d.approved and d.checks["gain_vs_costs"] is False
    assert _eval(_prop(entry=500.0, stop=499.4, target=501.0), min_gain_to_cost_multiple=0,
                 min_position_value_inr=0).checks.get("gain_vs_costs") is None


def test_min_position_value():
    # Rs 60 stock, wide stop: risk budget allows only a few shares -> tiny order.
    d = _eval(_prop(entry=60.0, stop=55.0, target=75.0))
    assert d.qty > 0 and d.position_value < 1000
    assert not d.approved and d.checks["min_position_value"] is False


def test_master_switch_disables_everything():
    stops = [ClosedTrade("X", TODAY, -30.0, True)] * 3
    d = _eval(_prop(entry=500.0, stop=499.4, target=501.0), _state(entries_today=3, recent_trades=stops),
              enabled=False)
    assert d.approved, d.reasons


def test_backtest_respects_one_entry_per_day():
    """Backtester and live share RiskManager, so protections apply in backtests too."""
    from collections import Counter

    from app.backtesting.engine import run_backtest
    from app.market_data.fixture import synthetic_daily

    end = date(2026, 10, 30)
    u = {f"S{i:02d}": synthetic_daily(f"S{i:02d}", end, days=500, seed=11, drift=0.0008) for i in range(20)}
    off = RuntimeSettings(max_open_positions=3, protections={"enabled": False})
    on = RuntimeSettings(max_open_positions=3, protections={"max_entries_per_day": 1})
    a = run_backtest("breakout_20d", u, off, date(2025, 6, 1), date(2026, 10, 30))
    b = run_backtest("breakout_20d", u, on, date(2025, 6, 1), date(2026, 10, 30))
    per_day_off = Counter(t["date"] for t in a.trades)
    per_day_on = Counter(t["date"] for t in b.trades)
    assert max(per_day_off.values()) > 1, "fixture should produce multi-entry days without protections"
    assert max(per_day_on.values()) == 1
    assert len(b.trades) < len(a.trades)
    assert b.params["protections"]["max_entries_per_day"] == 1  # part of the trial hash
