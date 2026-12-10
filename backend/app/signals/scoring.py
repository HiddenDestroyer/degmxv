# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Transparent quality score (0-100).

score = 100 * (sum of weights of satisfied checks) / (sum of weights of checks
whose inputs are available). It ranks how many independent, commonly used
confirmations agree - it is NOT a probability of profit and is never presented
as one. Weights are documented in docs/STRATEGY_AND_SIGNALS.md.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from app.signals.strategies import Window, last_row, tail_values

WEIGHTS = {
    "trend_alignment": 20,
    "ema_stack": 10,
    "rsi_zone": 15,
    "macd_momentum": 15,
    "relative_volume": 10,
    "volatility_band": 10,
    "above_vwap": 10,
    "market_regime": 10,
}


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


@dataclass
class Score:
    value: float
    earned: float
    available: float
    components: dict[str, dict] = field(default_factory=dict)
    bullish: list[str] = field(default_factory=list)
    bearish: list[str] = field(default_factory=list)


def quality_score(ind: Window, ltp: float | None = None, vwap: float | None = None,
                  market_regime_up: bool | None = None) -> Score:
    r = last_row(ind)
    prev_hist = tail_values(ind, "macd_hist", 2)[0] if len(ind) > 1 else float("nan")
    comps: dict[str, dict] = {}
    bull: list[str] = []
    bear: list[str] = []

    def add(name: str, frac: float | None, good: str, bad: str) -> None:
        if frac is None:
            comps[name] = {"weight": WEIGHTS[name], "earned": None, "note": "input unavailable - excluded"}
            return
        comps[name] = {"weight": WEIGHTS[name], "earned": WEIGHTS[name] * frac, "note": good if frac > 0 else bad}
        (bull if frac >= 0.5 else bear).append(good if frac >= 0.5 else bad)

    if _ok(r.sma50):
        if _ok(r.sma200):
            frac = 1.0 if r.close > r.sma50 > r.sma200 else 0.5 if r.close > r.sma50 else 0.0
        else:
            frac = 0.5 if r.close > r.sma50 else 0.0
        add("trend_alignment", frac, f"price above SMA50 ({r.sma50:.2f})" + (" and SMA50 above SMA200" if frac == 1 else ""),
            f"price below SMA50 ({r.sma50:.2f}) - trend not supportive")
    else:
        add("trend_alignment", None, "", "")
    if _ok(r.ema20) and _ok(r.ema50):
        add("ema_stack", 1.0 if r.ema20 > r.ema50 else 0.0, "EMA20 above EMA50 (short-term uptrend)",
            "EMA20 below EMA50 (short-term downtrend)")
    else:
        add("ema_stack", None, "", "")
    if _ok(r.rsi14):
        v = r.rsi14
        frac = 1.0 if 45 <= v <= 65 else 0.5 if (40 <= v < 45 or 65 < v <= 70) else 0.0
        add("rsi_zone", frac, f"RSI14 {v:.1f} in healthy momentum zone",
            f"RSI14 {v:.1f} " + ("overbought (>70)" if v > 70 else "weak (<40)"))
    else:
        add("rsi_zone", None, "", "")
    if _ok(r.macd_hist):
        frac = (2 / 3 if r.macd_hist > 0 else 0.0) + (1 / 3 if _ok(prev_hist) and r.macd_hist > prev_hist else 0.0)
        add("macd_momentum", frac, f"MACD histogram {r.macd_hist:.2f}" + (" rising" if _ok(prev_hist) and r.macd_hist > prev_hist else ""),
            f"MACD histogram {r.macd_hist:.2f} negative/falling")
    else:
        add("macd_momentum", None, "", "")
    if _ok(r.rvol20):
        frac = 1.0 if r.rvol20 >= 1.2 else 0.5 if r.rvol20 >= 0.8 else 0.0
        add("relative_volume", frac, f"relative volume {r.rvol20:.2f}x 20-day average",
            f"low participation: relative volume {r.rvol20:.2f}x")
    else:
        add("relative_volume", None, "", "")
    if _ok(r.atr_pct):
        add("volatility_band", 1.0 if 1.0 <= r.atr_pct <= 3.5 else 0.0, f"ATR {r.atr_pct:.2f}% of price (tradeable range)",
            f"ATR {r.atr_pct:.2f}% of price " + ("too volatile" if r.atr_pct > 3.5 else "too quiet"))
    else:
        add("volatility_band", None, "", "")
    if ltp is not None and vwap:
        add("above_vwap", 1.0 if ltp > vwap else 0.0, f"price {ltp:.2f} above intraday VWAP {vwap:.2f}",
            f"price {ltp:.2f} below intraday VWAP {vwap:.2f} (intraday sellers in control)")
    else:
        add("above_vwap", None, "", "")
    if market_regime_up is not None:
        add("market_regime", 1.0 if market_regime_up else 0.0, "NIFTY 50 above its SMA50 (supportive market)",
            "NIFTY 50 below its SMA50 (risk-off market)")
    else:
        add("market_regime", None, "", "")

    earned = sum(c["earned"] for c in comps.values() if c["earned"] is not None)
    available = sum(c["weight"] for c in comps.values() if c["earned"] is not None)
    value = round(100 * earned / available, 1) if available else 0.0
    return Score(value, earned, available, comps, bull, bear)
