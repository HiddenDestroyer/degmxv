# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Yahoo Finance public chart endpoint adapter (optional fallback).

Unofficial, unauthenticated and best-effort: Yahoo may delay NSE prices, throttle
(HTTP 429) or change the endpoint without notice. Data is labelled DELAYED and
the freshness check uses the timestamp Yahoo reports, so delayed prices are
automatically treated as stale for trade decisions. Personal, non-commercial use
only - review Yahoo's terms before relying on it.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

import httpx
import numpy as np
import pandas as pd

from app.config import IST, Settings
from app.market_data.base import (
    CandleSet,
    DataKind,
    Instrument,
    InvalidData,
    MarketDataProvider,
    ProviderUnavailable,
    Quote,
    RateLimited,
    validate_candles,
)
from app.utils.ratelimit import RateLimiter

log = logging.getLogger(__name__)

BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
INDEX_MAP = {"NIFTY 50": "^NSEI", "NIFTY BANK": "^NSEBANK"}
INTERVALS = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "60m", "1d": "1d"}


def yahoo_symbol(inst: Instrument) -> str:
    if inst.is_index:
        return INDEX_MAP.get(inst.symbol.upper(), "")
    suffix = ".BO" if inst.exchange == "BSE" else ".NS"
    return inst.symbol.replace("&", "%26") + suffix


class YahooProvider(MarketDataProvider):
    name = "yahoo"
    data_kind = DataKind.DELAYED

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.s = settings
        self.client = client or httpx.Client(
            timeout=15.0, headers={"User-Agent": "indian-stock-ai-agent/1.0 (personal research)"}
        )
        self._rl = RateLimiter((1, 1.5), (30, 60.0))
        self._cooldown_until: datetime | None = None

    def is_configured(self) -> bool:
        return self.s.yahoo_enabled

    def _get(self, ysym: str, params: dict) -> dict:
        now = datetime.now(IST)
        if self._cooldown_until and now < self._cooldown_until:
            raise RateLimited("Yahoo cooling down after 429", retry_after=(self._cooldown_until - now).total_seconds())
        self._rl.acquire()
        try:
            resp = self.client.get(BASE + ysym, params=params)
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderUnavailable(f"Yahoo unreachable: {type(exc).__name__}") from None
        if resp.status_code == 429:
            self._cooldown_until = now + timedelta(minutes=5)
            raise RateLimited("Yahoo HTTP 429", retry_after=300)
        if resp.status_code >= 400:
            raise ProviderUnavailable(f"Yahoo HTTP {resp.status_code}")
        try:
            result = resp.json()["chart"]["result"][0]
        except (ValueError, KeyError, IndexError, TypeError):
            raise InvalidData(f"Yahoo: unexpected payload for {ysym}") from None
        return result

    def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        out: dict[str, Quote] = {}
        for inst in instruments:
            ysym = yahoo_symbol(inst)
            if not ysym:
                continue
            # Two sessions of 5m candles: the previous close is derived from the prior
            # session's last candle (Yahoo's meta previousClose was observed to be stale).
            res = self._get(ysym, {"range": "2d", "interval": "5m"})
            q = self.parse_quote(inst, res)
            if q:
                out[inst.symbol] = q
        return out

    def parse_quote(self, inst: Instrument, res: dict) -> Quote | None:
        meta = res.get("meta", {})
        ltp, ts = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
        if not ltp or not ts:
            return None
        prev_close = meta.get("previousClose") or meta.get("chartPreviousClose")
        vwap = o = hi = lo = vol = None
        try:
            q = res["indicators"]["quote"][0]
            stamps = pd.to_datetime(pd.Series(res["timestamp"]), unit="s", utc=True).dt.tz_convert(IST)
            df = pd.DataFrame({k: pd.to_numeric(pd.Series(q[k]), errors="coerce") for k in
                               ("open", "high", "low", "close", "volume")})
            df["day"] = stamps.dt.date.values
            last_day = datetime.fromtimestamp(int(ts), IST).date()
            today = df[df["day"] == last_day].dropna(subset=["close"])
            earlier = df[df["day"] < last_day].dropna(subset=["close"])
            if not earlier.empty:
                prev_close = float(earlier["close"].iloc[-1])
            if not today.empty:
                o, hi, lo = float(today["open"].iloc[0]), float(today["high"].max()), float(today["low"].min())
                vol = float(today["volume"].fillna(0).sum()) or None
                tp = (today["high"] + today["low"] + today["close"]) / 3
                v = today["volume"].fillna(0)
                if v.sum() > 0:
                    vwap = float((tp * v).sum() / v.sum())
        except (KeyError, IndexError, TypeError, ValueError):
            pass
        return Quote(
            symbol=inst.symbol,
            ltp=float(ltp),
            quote_ts=datetime.fromtimestamp(int(ts), IST),
            source=self.name,
            data_kind=DataKind.DELAYED,
            exchange=inst.exchange,
            open=o if o is not None else meta.get("regularMarketOpen"),
            high=hi if hi is not None else meta.get("regularMarketDayHigh"),
            low=lo if lo is not None else meta.get("regularMarketDayLow"),
            prev_close=prev_close,
            volume=meta.get("regularMarketVolume") or vol,
            vwap=vwap,
            received_at=datetime.now(IST),
        )

    def get_candles(self, instrument: Instrument, interval: str, start: date, end: date) -> CandleSet:
        ysym = yahoo_symbol(instrument)
        if not ysym or interval not in INTERVALS:
            raise InvalidData(f"Yahoo: unsupported {instrument.symbol}/{interval}")
        p1 = int(datetime.combine(start, time(0, 0), tzinfo=IST).timestamp())
        p2 = int(datetime.combine(end + timedelta(days=1), time(0, 0), tzinfo=IST).timestamp())
        res = self._get(ysym, {"period1": p1, "period2": p2, "interval": INTERVALS[interval]})
        df = self.parse_candles(res, instrument.symbol, interval)
        return CandleSet(instrument.symbol, interval, df, self.name, DataKind.DELAYED)

    @staticmethod
    def parse_candles(res: dict, symbol: str = "", interval: str = "1d") -> pd.DataFrame:
        ts = res.get("timestamp") or []
        if not ts:
            return validate_candles(pd.DataFrame(), symbol)[0]
        q = res["indicators"]["quote"][0]
        df = pd.DataFrame({k: q.get(k) for k in ("open", "high", "low", "close", "volume")})
        idx = pd.to_datetime(pd.Series(ts), unit="s", utc=True).dt.tz_convert(IST)
        if interval == "1d":
            idx = idx.dt.normalize() + pd.Timedelta(hours=9, minutes=15)
        df.index = pd.DatetimeIndex(idx)
        return validate_candles(df, symbol)[0]

    def close(self) -> None:
        self.client.close()
