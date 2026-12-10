# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Market-data interfaces shared by every provider adapter."""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from enum import Enum

import pandas as pd


class DataKind(str, Enum):
    """What kind of data a value is. Shown on the dashboard next to every price."""

    LIVE = "LIVE"  # real-time from an authenticated broker feed
    DELAYED = "DELAYED"  # public / unofficial source, may lag the exchange
    HISTORICAL = "HISTORICAL"  # end-of-day or past candles
    SIMULATED = "SIMULATED"  # fixtures / demo mode only


class Freshness(str, Enum):
    FRESH = "FRESH"
    STALE = "STALE"
    MARKET_CLOSED = "MARKET_CLOSED"  # last known price from a closed session
    UNAVAILABLE = "UNAVAILABLE"


class ProviderError(Exception):
    """Base error for market-data providers."""


class ProviderUnavailable(ProviderError):
    """Network failure / provider down."""


class AuthError(ProviderError):
    """Missing, invalid or expired credentials."""


class RateLimited(ProviderError):
    def __init__(self, msg: str, retry_after: float = 1.0) -> None:
        super().__init__(msg)
        self.retry_after = retry_after


class InvalidData(ProviderError):
    """Provider returned data that failed validation."""


@dataclass
class Instrument:
    symbol: str
    exchange: str = "NSE"
    token: str | None = None
    trading_symbol: str | None = None
    name: str = ""
    tick_size: float = 0.05
    lot_size: int = 1
    is_index: bool = False


@dataclass
class Quote:
    symbol: str
    ltp: float
    quote_ts: datetime  # exchange/provider timestamp (aware)
    source: str
    data_kind: DataKind
    exchange: str = "NSE"
    open: float | None = None
    high: float | None = None
    low: float | None = None
    prev_close: float | None = None
    volume: float | None = None
    vwap: float | None = None
    received_at: datetime | None = None

    @property
    def change_pct(self) -> float | None:
        if self.prev_close:
            return (self.ltp / self.prev_close - 1) * 100
        return None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["data_kind"] = self.data_kind.value
        d["change_pct"] = self.change_pct
        return d


@dataclass
class CandleSet:
    """OHLCV candles indexed by aware candle-open timestamp, ascending."""

    symbol: str
    interval: str
    df: pd.DataFrame
    source: str
    data_kind: DataKind = DataKind.HISTORICAL
    warnings: list[str] = field(default_factory=list)


OHLCV = ["open", "high", "low", "close", "volume"]


def validate_candles(df: pd.DataFrame, symbol: str = "") -> tuple[pd.DataFrame, list[str]]:
    """Normalise and validate raw candles. Drops invalid rows instead of repairing
    them - prices are never invented. Returns (clean_df, warnings)."""
    warnings: list[str] = []
    if df is None or df.empty:
        return pd.DataFrame(columns=OHLCV), ["no candles"]
    missing = [c for c in OHLCV if c not in df.columns]
    if missing:
        raise InvalidData(f"{symbol}: candle columns missing: {missing}")
    df = df[OHLCV].copy()
    for c in OHLCV:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[~df.index.duplicated(keep="last")].sort_index()
    bad = (
        df[["open", "high", "low", "close"]].isna().any(axis=1)
        | (df[["open", "high", "low", "close"]] <= 0).any(axis=1)
        | (df["high"] < df[["open", "close", "low"]].max(axis=1) - 1e-9)
        | (df["low"] > df[["open", "close", "high"]].min(axis=1) + 1e-9)
        | (df["volume"] < 0)
    )
    if bad.any():
        warnings.append(f"dropped {int(bad.sum())} invalid candle(s)")
        df = df[~bad]
    df["volume"] = df["volume"].fillna(0)
    return df, warnings


def finite(x: float | None) -> bool:
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


class MarketDataProvider(ABC):
    """A read-only market-data source. Providers never place orders."""

    name: str = "base"
    data_kind: DataKind = DataKind.DELAYED

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        """Batch quotes keyed by symbol. Missing symbols are simply absent."""

    @abstractmethod
    def get_candles(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> CandleSet: ...

    def check_auth(self) -> tuple[bool, str]:
        """Verify credentials with a harmless read-only call."""
        return self.is_configured(), "configured" if self.is_configured() else "not configured"

    def close(self) -> None:  # pragma: no cover - optional
        pass
