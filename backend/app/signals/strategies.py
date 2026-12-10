# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Deterministic long-only strategy setups.

A setup is evaluated on *completed* daily bars only (the last row of ``ind`` is
the most recent finished session), so the same code drives live signals and the
backtester without look-ahead. The live engine then checks the intraday price
against the trigger; the backtester checks the next bar's high.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace

import pandas as pd

from app.config import RuntimeSettings
from app.risk.costs import round_to_tick


@dataclass
class Condition:
    name: str
    passed: bool
    detail: str


@dataclass
class Setup:
    strategy: str
    conditions: list[Condition] = field(default_factory=list)
    trigger: float | None = None
    stop: float | None = None
    target: float | None = None
    invalidation: list[str] = field(default_factory=list)
    description: str = ""

    @property
    def valid(self) -> bool:
        return bool(self.conditions) and all(c.passed for c in self.conditions) and self.trigger is not None

    @property
    def pass_ratio(self) -> float:
        return sum(c.passed for c in self.conditions) / len(self.conditions) if self.conditions else 0.0


Window = pd.DataFrame | list[dict]  # indicator frame (live) or list of row records (backtest)


def last_row(ind: Window) -> SimpleNamespace:
    """Last indicator row as a plain namespace (pandas row attribute access is slow)."""
    return SimpleNamespace(**(ind[-1] if isinstance(ind, list) else ind.iloc[-1].to_dict()))


def tail_values(ind: Window, col: str, n: int) -> list[float]:
    if isinstance(ind, list):
        return [r[col] for r in ind[-n:]]
    return ind[col].tail(n).tolist()


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def _levels(cfg: RuntimeSettings, trigger: float, atr: float, tick: float, resistance: float | None) -> tuple[float, float, float]:
    trigger = round_to_tick(trigger, tick)
    stop = round_to_tick(trigger - cfg.stop_atr_multiple * atr, tick)
    risk = trigger - stop
    target = trigger + cfg.target_r_multiple * risk
    if resistance and _ok(resistance) and resistance > trigger:
        target = min(target, resistance)  # don't assume price runs through resistance
    return trigger, stop, round_to_tick(target, tick)


class Strategy:
    name = "base"
    description = ""

    def __init__(self, cfg: RuntimeSettings) -> None:
        self.cfg = cfg

    def setup(self, ind: Window, tick: float = 0.05) -> Setup:
        raise NotImplementedError


class TrendPullback(Strategy):
    name = "trend_pullback"
    description = ("Uptrend (close above rising SMA50) that pulled back to the EMA20 zone with RSI 40-60; "
                   "entry when price takes out the last completed day's high.")

    def setup(self, ind: Window, tick: float = 0.05) -> Setup:
        r = last_row(ind)
        last3_low = min(tail_values(ind, "low", 3))
        s = Setup(self.name, description=self.description)
        c = s.conditions
        c.append(Condition("close_above_sma50", _ok(r.sma50) and r.close > r.sma50,
                           f"close {r.close:.2f} vs SMA50 {r.sma50:.2f}" if _ok(r.sma50) else "SMA50 n/a"))
        c.append(Condition("sma50_rising", _ok(r.sma50_slope) and r.sma50_slope > 0,
                           f"SMA50 5-day change {r.sma50_slope:.2f}" if _ok(r.sma50_slope) else "n/a"))
        touched = _ok(r.ema20) and last3_low <= r.ema20 * 1.01
        c.append(Condition("pullback_to_ema20", touched,
                           f"3-day low {last3_low:.2f} vs EMA20 {r.ema20:.2f}" if _ok(r.ema20) else "EMA20 n/a"))
        c.append(Condition("held_ema20", _ok(r.ema20) and r.close >= r.ema20 * 0.99,
                           f"close {r.close:.2f} vs 0.99*EMA20" if _ok(r.ema20) else "n/a"))
        c.append(Condition("rsi_40_60", _ok(r.rsi14) and 40 <= r.rsi14 <= 60,
                           f"RSI14 {r.rsi14:.1f}" if _ok(r.rsi14) else "n/a"))
        if _ok(r.atr14) and r.atr14 > 0:
            s.trigger, s.stop, s.target = _levels(self.cfg, r.high + tick, r.atr14, tick, r.resistance20)
            s.invalidation = [
                f"price trades below stop {s.stop:.2f}",
                f"daily close below EMA20 ({r.ema20:.2f}) breaks the pullback thesis" if _ok(r.ema20) else "",
                "NIFTY 50 falls below its SMA50 (market regime turns risk-off)",
                f"no trigger above {s.trigger:.2f} before {self.cfg.no_new_entries_after}",
            ]
        return s


class Breakout20D(Strategy):
    name = "breakout_20d"
    description = ("Close within 2% of the prior 20-day high in an uptrend with RSI 50-75 and volume at least "
                   "average; entry when price clears the 20-day high.")

    def setup(self, ind: Window, tick: float = 0.05) -> Setup:
        r = last_row(ind)
        s = Setup(self.name, description=self.description)
        c = s.conditions
        res = r.resistance20
        c.append(Condition("near_20d_high", _ok(res) and r.close >= res * 0.98,
                           f"close {r.close:.2f} vs 20d high {res:.2f}" if _ok(res) else "n/a"))
        c.append(Condition("close_above_sma50", _ok(r.sma50) and r.close > r.sma50,
                           f"close vs SMA50 {r.sma50:.2f}" if _ok(r.sma50) else "n/a"))
        c.append(Condition("rsi_50_75", _ok(r.rsi14) and 50 <= r.rsi14 <= 75,
                           f"RSI14 {r.rsi14:.1f}" if _ok(r.rsi14) else "n/a"))
        c.append(Condition("volume_expansion", _ok(r.rvol20) and r.rvol20 >= 1.0,
                           f"relative volume {r.rvol20:.2f}" if _ok(r.rvol20) else "n/a"))
        if _ok(r.atr14) and r.atr14 > 0 and _ok(res):
            level = max(res, r.high)
            s.trigger, s.stop, s.target = _levels(self.cfg, level + tick, r.atr14, tick, None)
            s.invalidation = [
                f"price trades below stop {s.stop:.2f}",
                f"price falls back below the breakout level {level:.2f} (failed breakout)",
                "NIFTY 50 falls below its SMA50 (market regime turns risk-off)",
            ]
        return s


STRATEGIES: dict[str, type[Strategy]] = {TrendPullback.name: TrendPullback, Breakout20D.name: Breakout20D}


def build_strategies(cfg: RuntimeSettings) -> list[Strategy]:
    return [STRATEGIES[n](cfg) for n in cfg.strategies]
