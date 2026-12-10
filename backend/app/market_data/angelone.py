# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Angel One SmartAPI market-data adapter (REST, read-only).

Implements login (client code + PIN + TOTP), profile check, batch quotes and
historical candles. There are intentionally NO order-placement methods here:
V1 is paper-trading only.

Tokens (JWT / feed token) are kept in memory only and never logged or stored.
"""
from __future__ import annotations

import logging
import socket
import threading
import uuid
from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pandas as pd
import pyotp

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

LOGIN_PATH = "/rest/auth/angelbroking/user/v1/loginByPassword"
PROFILE_PATH = "/rest/secure/angelbroking/user/v1/getProfile"
QUOTE_PATH = "/rest/secure/angelbroking/market/v1/quote/"  # trailing slash as in docs
CANDLE_PATH = "/rest/secure/angelbroking/historical/v1/getCandleData"

INTERVALS = {
    "1m": ("ONE_MINUTE", 30),
    "3m": ("THREE_MINUTE", 60),
    "5m": ("FIVE_MINUTE", 100),
    "10m": ("TEN_MINUTE", 100),
    "15m": ("FIFTEEN_MINUTE", 200),
    "30m": ("THIRTY_MINUTE", 200),
    "1h": ("ONE_HOUR", 400),
    "1d": ("ONE_DAY", 2000),
}
AUTH_ERROR_CODES = {"AG8001", "AG8002", "AG8003", "AB8050", "AB8051", "AB1010", "AB1011"}
QUOTE_BATCH = 50


def _local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _mac() -> str:
    node = uuid.getnode()
    return ":".join(f"{(node >> s) & 0xFF:02x}" for s in range(40, -8, -8))


class AngelOneProvider(MarketDataProvider):
    name = "angelone"
    data_kind = DataKind.LIVE

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.s = settings
        self.client = client or httpx.Client(base_url=settings.angel_base_url, timeout=15.0)
        self._jwt: str | None = None
        self._feed_token: str | None = None
        self._login_at: datetime | None = None
        self._lock = threading.Lock()
        # Conservative limits. SmartAPI docs (RateLimit page) list quote 10/s,
        # 500/min and getCandleData 2/s, 80/min, but the MarketData page says
        # 1 req/s for quotes - so we stay at the stricter values.
        self._login_rl = RateLimiter((1, 1.0))
        self._quote_rl = RateLimiter((1, 1.0), (400, 60.0))
        self._candle_rl = RateLimiter((1, 1.0), (75, 60.0))
        self._profile_rl = RateLimiter((1, 1.0))
        self._local_ip = _local_ip()
        self._mac = _mac()

    # ---------------------------------------------------------------- session
    def is_configured(self) -> bool:
        return self.s.angel_configured

    @property
    def authenticated(self) -> bool:
        return self._jwt is not None

    @property
    def feed_token(self) -> str | None:
        return self._feed_token

    @property
    def jwt(self) -> str | None:
        return self._jwt

    def _headers(self, auth: bool = True) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": self._local_ip,
            "X-ClientPublicIP": self._local_ip,
            "X-MACAddress": self._mac,
            "X-PrivateKey": self.s.angel_api_key,
        }
        if auth and self._jwt:
            h["Authorization"] = f"Bearer {self._jwt}"
        return h

    def login(self) -> None:
        if not self.is_configured():
            raise AuthError("Angel One credentials not configured (.env)")
        try:
            totp = pyotp.TOTP(self.s.angel_totp_secret).now()
        except Exception as exc:  # malformed base32 secret
            raise AuthError(f"invalid ANGEL_TOTP_SECRET format: {type(exc).__name__}") from None
        body = {"clientcode": self.s.angel_client_code, "password": self.s.angel_pin, "totp": totp}
        self._login_rl.acquire()
        data = self._request("POST", LOGIN_PATH, body, auth=False, allow_relogin=False)
        jwt = (data or {}).get("jwtToken")
        if not jwt:
            raise AuthError("login response missing jwtToken")
        self._jwt = jwt.removeprefix("Bearer ").strip()
        self._feed_token = data.get("feedToken")
        self._login_at = datetime.now(IST)
        log.info("Angel One login successful", extra={"provider": self.name})

    def ensure_session(self) -> None:
        with self._lock:
            # SmartAPI sessions expire daily; re-login once per IST day.
            if self._jwt and self._login_at and self._login_at.date() == datetime.now(IST).date():
                return
            self.login()

    def _request(
        self, method: str, path: str, body: dict | None, *, auth: bool = True, allow_relogin: bool = True
    ) -> Any:
        try:
            resp = self.client.request(method, path, json=body, headers=self._headers(auth))
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.NetworkError) as exc:
            raise ProviderUnavailable(f"Angel One unreachable: {type(exc).__name__}") from None
        text = resp.text or ""
        if resp.status_code == 429 or (resp.status_code == 403 and "rate" in text.lower()):
            raise RateLimited("Angel One rate limit hit", retry_after=1.5)
        if resp.status_code in (401, 403):
            # 403 without a rate-limit message is SmartAPI's TokenException.
            self._jwt = None
            if auth and allow_relogin:
                self.login()
                return self._request(method, path, body, auth=auth, allow_relogin=False)
            raise AuthError(f"Angel One returned HTTP {resp.status_code} (session invalid)")
        if resp.status_code >= 500:
            raise ProviderUnavailable(f"Angel One HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError:
            raise InvalidData(f"Angel One non-JSON response (HTTP {resp.status_code})") from None
        if not payload.get("status", False):
            code = str(payload.get("errorcode") or payload.get("errorCode") or "")
            msg = str(payload.get("message") or "")
            if auth and (code in AUTH_ERROR_CODES or "token" in msg.lower()):
                self._jwt = None
                if allow_relogin:
                    self.login()
                    return self._request(method, path, body, auth=auth, allow_relogin=False)
                raise AuthError(f"Angel One auth error {code}: {msg}")
            if "rate" in msg.lower() or "access denied" in msg.lower():
                raise RateLimited(f"Angel One: {msg}", retry_after=1.5)
            if not auth:
                raise AuthError(f"Angel One login failed {code}: {msg}")
            raise InvalidData(f"Angel One error {code}: {msg}")
        return payload.get("data")

    def check_auth(self) -> tuple[bool, str]:
        if not self.is_configured():
            return False, "not configured"
        try:
            self.ensure_session()
            self._profile_rl.acquire()
            data = self._request("GET", PROFILE_PATH, None)
            name = (data or {}).get("name", "")
            return True, f"authenticated ({'profile ok' if name else 'profile empty'})"
        except AuthError as exc:
            return False, f"auth failed: {exc}"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    # ----------------------------------------------------------------- quotes
    def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        self.ensure_session()
        by_token = {i.token: i for i in instruments if i.token}
        out: dict[str, Quote] = {}
        tokens = list(by_token)
        for start in range(0, len(tokens), QUOTE_BATCH):
            chunk = tokens[start : start + QUOTE_BATCH]
            body = {"mode": "FULL", "exchangeTokens": {"NSE": chunk}}
            self._quote_rl.acquire()
            data = self._request("POST", QUOTE_PATH, body) or {}
            for row in data.get("fetched", []) or []:
                inst = by_token.get(str(row.get("symbolToken")))
                if not inst:
                    continue
                q = self.parse_quote(inst, row)
                if q:
                    out[inst.symbol] = q
        return out

    def parse_quote(self, inst: Instrument, row: dict) -> Quote | None:
        try:
            ltp = float(row["ltp"])
        except (KeyError, TypeError, ValueError):
            return None
        if ltp <= 0:
            return None
        ts_raw = row.get("exchFeedTime") or row.get("exchTradeTime")
        try:
            ts = datetime.strptime(ts_raw, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except (TypeError, ValueError):
            # No exchange timestamp: treat freshness as unknown by using epoch.
            ts = datetime(1970, 1, 1, tzinfo=IST)

        def f(k: str) -> float | None:
            v = row.get(k)
            try:
                return float(v) if v is not None else None
            except (TypeError, ValueError):
                return None

        return Quote(
            symbol=inst.symbol,
            ltp=ltp,
            quote_ts=ts,
            source=self.name,
            data_kind=DataKind.LIVE,
            exchange=inst.exchange,
            open=f("open"),
            high=f("high"),
            low=f("low"),
            prev_close=f("close"),  # SmartAPI "close" in quote = previous close
            volume=f("tradeVolume"),
            vwap=f("avgPrice") if (f("avgPrice") or 0) > 0 else None,  # indices report 0 = unknown
            received_at=datetime.now(IST),
        )

    # ---------------------------------------------------------------- candles
    def get_candles(self, instrument: Instrument, interval: str, start: date, end: date) -> CandleSet:
        if interval not in INTERVALS:
            raise ValueError(f"unsupported interval {interval}")
        if not instrument.token:
            raise InvalidData(f"{instrument.symbol}: no Angel One token")
        self.ensure_session()
        api_interval, max_days = INTERVALS[interval]
        rows: list[list] = []
        cur = start
        while cur <= end:
            chunk_end = min(end, cur + timedelta(days=max_days - 1))
            body = {
                "exchange": instrument.exchange,
                "symboltoken": instrument.token,
                "interval": api_interval,
                "fromdate": f"{cur.isoformat()} 09:15",
                "todate": f"{chunk_end.isoformat()} 15:30",
            }
            self._candle_rl.acquire()
            data = self._request("POST", CANDLE_PATH, body)
            rows.extend(data or [])
            cur = chunk_end + timedelta(days=1)
        return CandleSet(
            symbol=instrument.symbol,
            interval=interval,
            df=self.parse_candles(rows, instrument.symbol, interval)[0],
            source=self.name,
            data_kind=DataKind.HISTORICAL,
        )

    @staticmethod
    def parse_candles(rows: list[list], symbol: str = "", interval: str = "") -> tuple[pd.DataFrame, list[str]]:
        if not rows:
            return validate_candles(pd.DataFrame(), symbol)
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
        df["ts"] = pd.to_datetime(df["ts"], utc=True, errors="coerce").dt.tz_convert(IST)
        if interval == "1d":
            # SmartAPI stamps daily bars 00:00 IST; every provider's daily bar is keyed
            # at 09:15 IST so cached candles from different sources never duplicate a day.
            df["ts"] = df["ts"].dt.normalize() + pd.Timedelta(hours=9, minutes=15)
        df = df.dropna(subset=["ts"]).set_index("ts")
        return validate_candles(df, symbol)

    def close(self) -> None:
        self.client.close()
