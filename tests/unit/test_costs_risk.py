# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from datetime import datetime

import pytest

from app.config import IST, FeeSettings, RuntimeSettings
from app.market_data.base import Freshness
from app.risk.costs import apply_slippage, estimate_costs, round_to_tick, round_trip_cost
from app.risk.manager import PortfolioState, RiskManager, TradeProposal

NOW = datetime(2026, 11, 4, 11, 30, tzinfo=IST)
FEES = FeeSettings()


def test_intraday_costs_breakdown():
    buy = estimate_costs("BUY", 1000.0, 4, FEES, "INTRADAY")
    assert buy.turnover == 4000
    assert buy.brokerage == pytest.approx(5.0)  # 0.1% of 4000 = Rs 4, raised to the Rs 5 minimum
    assert buy.stt == 0 and buy.stamp_duty == pytest.approx(0.12)
    assert buy.exchange_txn == pytest.approx(4000 * 0.0030699 / 100)
    assert buy.gst == pytest.approx((buy.brokerage + buy.exchange_txn + buy.sebi_fee) * 0.18)
    sell = estimate_costs("SELL", 1000.0, 4, FEES, "INTRADAY")
    assert sell.stt == pytest.approx(1.0) and sell.stamp_duty == 0
    big = estimate_costs("BUY", 100000.0, 1, FEES)
    assert big.brokerage == 20.0  # capped


def test_delivery_costs_include_dp_and_stt_both_sides():
    s = estimate_costs("SELL", 500, 2, FEES, "DELIVERY")
    assert s.stt == pytest.approx(1.0) and s.dp_charges == pytest.approx(23.6)
    assert estimate_costs("BUY", 500, 2, FEES, "DELIVERY").stamp_duty == pytest.approx(0.15)


def test_costs_reject_invalid():
    with pytest.raises(ValueError):
        estimate_costs("BUY", 0, 1, FEES)
    with pytest.raises(ValueError):
        estimate_costs("HOLD", 10, 1, FEES)


def test_slippage_is_adverse_and_tick_rounding():
    assert apply_slippage(100, "BUY", 10) == pytest.approx(100.1)
    assert apply_slippage(100, "SELL", 10) == pytest.approx(99.9)
    assert round_to_tick(100.07, 0.05) == 100.05 and round_to_tick(100.08, 0.05) == 100.1


def _state(**kw):
    base = dict(equity=5000.0, cash=5000.0, open_symbols=set(), day_realized_net=0.0, day_unrealized=0.0)
    base.update(kw)
    return PortfolioState(**base)


def _prop(**kw):
    base = dict(symbol="ABC", entry=500.0, stop=490.0, target=520.0, strategy="t", freshness=Freshness.FRESH,
                avg_volume=2_000_000, avg_traded_value=1e9)
    base.update(kw)
    return TradeProposal(**base)


def test_position_size_formula_and_cost_aware():
    cfg = RuntimeSettings()
    d = RiskManager(cfg).evaluate(_prop(), _state(), NOW, True)
    assert d.approved
    # budget = min(1% * 5000, 50, daily remaining 50) = 50; per-share risk ~10.5 incl slippage -> 4 shares
    # before costs; the Rs 5 minimum brokerage per order leaves room for 3
    assert d.risk_amount == 50 and d.qty == 3
    assert d.max_loss_at_stop <= 50
    assert d.position_value <= 5000 * 0.9


def test_risk_does_not_grow_after_wins():
    cfg = RuntimeSettings()
    d = RiskManager(cfg).evaluate(_prop(), _state(equity=20000, cash=20000, day_realized_net=300), NOW, True)
    assert d.risk_amount == 50  # absolute cap holds regardless of equity / winning day


@pytest.mark.parametrize("prop_kw,state_kw,open_,now,reason", [
    (dict(stop=505.0), {}, True, NOW, "stop-loss must be below entry"),
    (dict(stop=400.0, target=800), {}, True, NOW, "wider than 10%"),
    (dict(target=505.0), {}, True, NOW, "reward/risk"),
    (dict(freshness=Freshness.STALE), {}, True, NOW, "STALE"),
    ({}, {}, False, NOW, "market is closed"),
    ({}, dict(open_symbols={"ABC"}), True, NOW, "already exists"),
    ({}, dict(open_symbols={"XYZ"}), True, NOW, "maximum open positions"),
    ({}, dict(day_realized_net=-50.0), True, NOW, "daily loss limit"),
    (dict(entry=20.0, stop=19.5, target=21.0), {}, True, NOW, "penny"),
    (dict(avg_traded_value=1e6), {}, True, NOW, "liquidity"),
    ({}, dict(cash=100.0), True, NOW, "position size is zero"),
    ({}, {}, True, NOW.replace(hour=15, minute=0), "no new entries after"),
    (dict(side="SELL"), {}, True, NOW, "only long"),
])
def test_rejections(prop_kw, state_kw, open_, now, reason):
    d = RiskManager(RuntimeSettings()).evaluate(_prop(**prop_kw), _state(**state_kw), now, open_)
    assert not d.approved and d.qty == 0
    assert any(reason in r for r in d.reasons), d.reasons


def test_daily_loss_budget_shrinks_risk():
    # Protections off: this test isolates the daily-loss budget (a Rs 30 budget fails the cost filters).
    cfg = RuntimeSettings(protections={"enabled": False})
    d = RiskManager(cfg).evaluate(_prop(), _state(day_realized_net=-20.0), NOW, True)
    assert d.approved and d.risk_amount == pytest.approx(30.0) and d.max_loss_at_stop <= 30.0


def test_round_trip_cost_positive():
    assert round_trip_cost(500, 510, 4, FEES) > 0


def test_angel_minimum_brokerage_applies_to_small_orders():
    fees = FeeSettings()
    assert fees.brokerage_min_inr == 5.0  # Angel One: Rs 5 minimum per executed order
    small = estimate_costs("BUY", 2300.0, 1, fees)  # 0.1% would be Rs 2.30
    assert small.brokerage == pytest.approx(5.0)
    mid = estimate_costs("BUY", 1000.0, 10, fees)  # 0.1% of Rs 10,000 = Rs 10
    assert mid.brokerage == pytest.approx(10.0)
    big = estimate_costs("BUY", 2500.0, 10, fees)  # 0.1% of Rs 25,000 = Rs 25, capped at Rs 20
    assert big.brokerage == pytest.approx(20.0)
