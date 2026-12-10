# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Estimated Indian equity transaction costs (NSE cash segment).

These are ESTIMATES based on commonly published rates; statutory rates and
broker tariffs change. All rates are configurable in Settings -> fees and
should be checked against your broker's current charge sheet / contract notes.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from app.config import FeeSettings


@dataclass
class CostBreakdown:
    turnover: float
    brokerage: float
    stt: float
    exchange_txn: float
    sebi_fee: float
    stamp_duty: float
    gst: float
    dp_charges: float
    total: float

    def to_dict(self) -> dict:
        return {k: round(v, 4) for k, v in asdict(self).items()}


def estimate_costs(side: str, price: float, qty: int, fees: FeeSettings, product: str = "INTRADAY") -> CostBreakdown:
    """Costs for a single executed order (one leg)."""
    side = side.upper()
    if side not in ("BUY", "SELL") or price <= 0 or qty <= 0:
        raise ValueError("invalid order for cost estimate")
    turnover = price * qty
    brokerage = min(fees.brokerage_flat_inr, turnover * fees.brokerage_pct / 100)
    brokerage = max(brokerage, min(fees.brokerage_min_inr, turnover))
    if product == "INTRADAY":
        stt = turnover * fees.stt_intraday_sell_pct / 100 if side == "SELL" else 0.0
        stamp = turnover * fees.stamp_intraday_buy_pct / 100 if side == "BUY" else 0.0
        dp = 0.0
    else:
        stt = turnover * fees.stt_delivery_pct / 100
        stamp = turnover * fees.stamp_delivery_buy_pct / 100 if side == "BUY" else 0.0
        dp = fees.dp_charge_inr * (1 + fees.gst_pct / 100) if side == "SELL" else 0.0
    exch = turnover * fees.exchange_txn_pct / 100
    sebi = turnover * fees.sebi_fee_pct / 100
    gst = (brokerage + exch + sebi) * fees.gst_pct / 100
    total = brokerage + stt + exch + sebi + stamp + gst + dp
    return CostBreakdown(turnover, brokerage, stt, exch, sebi, stamp, gst, dp, total)


def round_trip_cost(entry: float, exit_: float, qty: int, fees: FeeSettings, product: str = "INTRADAY") -> float:
    return estimate_costs("BUY", entry, qty, fees, product).total + estimate_costs("SELL", exit_, qty, fees, product).total


def apply_slippage(price: float, side: str, bps: float) -> float:
    """Adverse slippage: buys fill higher, sells fill lower."""
    f = bps / 10_000
    return price * (1 + f) if side.upper() == "BUY" else price * (1 - f)


def round_to_tick(price: float, tick: float = 0.05) -> float:
    return round(round(price / tick) * tick, 2)
