"""OpenAlgo REST adapter (optional, read-only).

OpenAlgo is a separately installed, self-hosted broker bridge
(https://github.com/marketcalls/openalgo). When the user runs it locally and logs
into their broker there, this adapter reads quotes/history through its REST API.
Only market-data endpoints are used; no order endpoints are called.
"""
from __future__ import annotations

import logging
from datetime import date, datetime

import httpx
import pandas as pd

from app.config import IST, Settings
from app.market_data.base import (
    AuthError,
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

INTERVALS = {"1m": "1m", "3m": "3m", "5m": "5m", "10m": "10m", "15m": "15m", "30m": "30m", "1h": "1h", "1d": "D"}


class OpenAlgoProvider(MarketDataProvider):
    name = "openalgo"
    data_kind = DataKind.LIVE

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.s = settings
        self.client = client or httpx.Client(base_url=settings.openalgo_url or "http://127.0.0.1:5000", timeout=15.0)
        self._rl = RateLimiter((8, 1.0))

    def is_configured(self) -> bool:
        return self.s.openalgo_configured

    def _post(self, path: str, body: dict) -> dict | list:
        return self._post_raw(path, body).get("data")

    def _post_raw(self, path: str, body: dict) -> dict:
        if not self.is_configured():
            raise AuthError("OpenAlgo not configured (OPENALGO_URL / OPENALGO_API_KEY)")
        self._rl.acquire()
        try:
            resp = self.client.post(path, json={"apikey": self.s.openalgo_api_key, **body})
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderUnavailable(f"OpenAlgo unreachable: {type(exc).__name__}") from None
        if resp.status_code == 429:
            raise RateLimited("OpenAlgo rate limit", retry_after=1.0)
        if resp.status_code in (401, 403):
            raise AuthError(f"OpenAlgo rejected API key (HTTP {resp.status_code})")
        if resp.status_code >= 500:
            raise ProviderUnavailable(f"OpenAlgo HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError:
            raise InvalidData("OpenAlgo non-JSON response") from None
        if payload.get("status") != "success":
            msg = str(payload.get("message", "unknown error"))
            if "api key" in msg.lower() or "apikey" in msg.lower() or "auth" in msg.lower():
                raise AuthError(f"OpenAlgo: {msg}")
            raise InvalidData(f"OpenAlgo: {msg}")
        return payload

    def check_auth(self) -> tuple[bool, str]:
        if not self.is_configured():
            return False, "not configured"
        try:
            data = self._post("/api/v1/ping", {}) or {}
            broker = data.get("broker", "?") if isinstance(data, dict) else "?"
            mode = ""
            try:
                an = self._post("/api/v1/analyzer", {}) or {}
                mode = f", openalgo mode={an.get('mode', '?')}"
            except Exception:
                pass
            return True, f"pong from broker={broker}{mode} (orders are never sent through OpenAlgo)"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        out: dict[str, Quote] = {}
        by_sym = {i.symbol: i for i in instruments}
        try:
            payload = self._post_raw("/api/v1/multiquotes", {
                "symbols": [{"symbol": i.symbol, "exchange": i.exchange} for i in instruments]})
            for r in payload.get("results", []) or []:
                inst = by_sym.get(r.get("symbol"))
                q = self.parse_quote(inst, r.get("data") or {}) if inst else None
                if q:
                    out[inst.symbol] = q
            return out
        except InvalidData:
            log.info("OpenAlgo multiquotes unavailable; falling back to per-symbol quotes")
        for inst in instruments:
            data = self._post("/api/v1/quotes", {"symbol": inst.symbol, "exchange": inst.exchange})
            q = self.parse_quote(inst, data if isinstance(data, dict) else {})
            if q:
                out[inst.symbol] = q
        return out

    def parse_quote(self, inst: Instrument, d: dict) -> Quote | None:
        try:
            ltp = float(d["ltp"])
        except (KeyError, TypeError, ValueError):
            return None
        if ltp <= 0:
            return None
        now = datetime.now(IST)
        # OpenAlgo's quote payload carries no exchange timestamp; receipt time is used
        # and the dashboard labels the source as openalgo.
        return Quote(
            symbol=inst.symbol,
            ltp=ltp,
            quote_ts=now,
            source=self.name,
            data_kind=DataKind.LIVE,
            exchange=inst.exchange,
            open=d.get("open"),
            high=d.get("high"),
            low=d.get("low"),
            prev_close=d.get("prev_close"),
            volume=d.get("volume"),
            received_at=now,
        )

    def get_candles(self, instrument: Instrument, interval: str, start: date, end: date) -> CandleSet:
        if interval not in INTERVALS:
            raise ValueError(f"unsupported interval {interval}")
        data = self._post(
            "/api/v1/history",
            {
                "symbol": instrument.symbol,
                "exchange": instrument.exchange,
                "interval": INTERVALS[interval],
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            },
        )
        df = self.parse_candles(data if isinstance(data, list) else [], instrument.symbol, interval)
        return CandleSet(instrument.symbol, interval, df, self.name, DataKind.HISTORICAL)

    @staticmethod
    def parse_candles(rows: list[dict], symbol: str = "", interval: str = "1d") -> pd.DataFrame:
        if not rows:
            return validate_candles(pd.DataFrame(), symbol)[0]
        df = pd.DataFrame(rows)
        ts = df["timestamp"]
        numeric = pd.api.types.is_numeric_dtype(ts)
        idx = pd.to_datetime(ts, unit="s", utc=True) if numeric else pd.to_datetime(ts, utc=True, errors="coerce")
        if interval == "1d":
            # Epoch daily bars are stamped 00:00 UTC of the session date; ISO
            # strings carry their own offset. Key every daily bar at 09:15 IST.
            days = idx.dt.date if numeric else idx.dt.tz_convert(IST).dt.date
            idx = pd.to_datetime(days).dt.tz_localize(IST) + pd.Timedelta(hours=9, minutes=15)
        else:
            idx = idx.dt.tz_convert(IST)
        df.index = pd.DatetimeIndex(idx)
        df = df[df.index.notna()]
        return validate_candles(df, symbol)[0]

    def close(self) -> None:
        self.client.close()
