"""Deterministic SIMULATED market data for tests and demo mode.

Never used in production mode. Every value is labelled DataKind.SIMULATED and
the dashboard shows a "SIMULATED / DEMO" banner when this provider is active.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from app.config import IST
from app.market_data.base import CandleSet, DataKind, Instrument, MarketDataProvider, Quote, validate_candles
from app.market_data.calendar import TradingCalendar


def _seed(symbol: str, seed: int) -> int:
    return int(hashlib.sha256(f"{symbol}:{seed}".encode()).hexdigest()[:8], 16)


def synthetic_daily(symbol: str, end: date, days: int = 400, seed: int = 7, calendar: TradingCalendar | None = None,
                    base_price: float | None = None, drift: float | None = None) -> pd.DataFrame:
    """Geometric random walk with realistic intraday ranges. Deterministic per symbol."""
    cal = calendar or TradingCalendar()
    rng = np.random.default_rng(_seed(symbol, seed))
    dates: list[date] = []
    d = end
    while len(dates) < days:
        if cal.is_trading_day(d):
            dates.append(d)
        d -= timedelta(days=1)
    dates.reverse()
    price = base_price or float(rng.uniform(150, 1800))
    mu = drift if drift is not None else float(rng.normal(0.0004, 0.0006))
    vol = float(rng.uniform(0.010, 0.022))
    rows = []
    for dt_ in dates:
        ret = rng.normal(mu, vol)
        o = price * (1 + rng.normal(0, vol / 3))
        c = price * (1 + ret)
        hi = max(o, c) * (1 + abs(rng.normal(0, vol / 2)))
        lo = min(o, c) * (1 - abs(rng.normal(0, vol / 2)))
        v = float(rng.lognormal(14.5, 0.4))
        rows.append((datetime.combine(dt_, time(9, 15), tzinfo=IST), o, hi, lo, c, v))
        price = c
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")
    return df.round(2)


class FixtureProvider(MarketDataProvider):
    name = "fixture"
    data_kind = DataKind.SIMULATED

    def __init__(self, seed: int = 7, now_fn=None, calendar: TradingCalendar | None = None) -> None:
        self.seed = seed
        self.calendar = calendar or TradingCalendar()
        self.now_fn = now_fn or (lambda: datetime.now(IST))
        self.daily: dict[str, pd.DataFrame] = {}
        self.price_override: dict[str, float] = {}
        self.fail_with: Exception | None = None  # failure injection for tests
        self.quote_age_seconds: float = 0.0
        self.calls = {"quotes": 0, "candles": 0}

    def is_configured(self) -> bool:
        return True

    def set_daily(self, symbol: str, df: pd.DataFrame) -> None:
        self.daily[symbol] = df

    def _daily(self, symbol: str) -> pd.DataFrame:
        if symbol not in self.daily:
            end = self.calendar.last_completed_session(self.now_fn())
            self.daily[symbol] = synthetic_daily(symbol, end, seed=self.seed, calendar=self.calendar)
        return self.daily[symbol]

    def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        self.calls["quotes"] += 1
        if self.fail_with:
            raise self.fail_with
        now = self.now_fn()
        out = {}
        for inst in instruments:
            df = self._daily(inst.symbol)
            last = df.iloc[-1]
            prev_close = float(last["close"])
            if inst.symbol in self.price_override:
                ltp = self.price_override[inst.symbol]
            else:
                rng = np.random.default_rng(_seed(inst.symbol, self.seed + int(now.timestamp()) // 300))
                ltp = round(prev_close * (1 + rng.normal(0, 0.004)), 2)
            out[inst.symbol] = Quote(
                symbol=inst.symbol,
                ltp=ltp,
                quote_ts=now - timedelta(seconds=self.quote_age_seconds),
                source=self.name,
                data_kind=DataKind.SIMULATED,
                exchange=inst.exchange,
                open=prev_close,
                high=max(prev_close, ltp),
                low=min(prev_close, ltp),
                prev_close=prev_close,
                volume=float(df["volume"].tail(20).mean() * 0.5),
                vwap=round((prev_close + ltp) / 2, 2),
                received_at=now,
            )
        return out

    def get_candles(self, instrument: Instrument, interval: str, start: date, end: date) -> CandleSet:
        self.calls["candles"] += 1
        if self.fail_with:
            raise self.fail_with
        if interval != "1d":
            return CandleSet(instrument.symbol, interval, validate_candles(pd.DataFrame(), "")[0], self.name, DataKind.SIMULATED)
        df = self._daily(instrument.symbol)
        sel = df[(df.index.date >= start) & (df.index.date <= end)]
        return CandleSet(instrument.symbol, interval, sel.copy(), self.name, DataKind.SIMULATED)
