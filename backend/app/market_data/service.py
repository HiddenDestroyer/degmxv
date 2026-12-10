# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""MarketDataService: provider fail-over, freshness, caching and persistence."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.config import IST
from app.database.models import MarketCandle, MarketSnapshot
from app.database.session import session_scope
from app.market_data.base import (
    AuthError,
    CandleSet,
    DataKind,
    Freshness,
    Instrument,
    InvalidData,
    MarketDataProvider,
    ProviderError,
    ProviderUnavailable,
    Quote,
    RateLimited,
    validate_candles,
)
from app.market_data.calendar import TradingCalendar
from app.market_data.instruments import InstrumentRegistry
from app.utils.ratelimit import retry

log = logging.getLogger(__name__)


@dataclass
class ProviderHealth:
    name: str
    configured: bool
    last_success: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    consecutive_failures: int = 0
    auth_ok: bool | None = None
    auth_detail: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "configured": self.configured,
            "last_success": self.last_success.isoformat(timespec="seconds") if self.last_success else None,
            "last_error": self.last_error,
            "last_error_at": self.last_error_at.isoformat(timespec="seconds") if self.last_error_at else None,
            "consecutive_failures": self.consecutive_failures,
            "auth_ok": self.auth_ok,
            "auth_detail": self.auth_detail,
        }


@dataclass
class QuoteResult:
    quotes: dict[str, Quote] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def classify_freshness(q: Quote | None, now: datetime, market_open: bool, stale_seconds: int) -> Freshness:
    if q is None:
        return Freshness.UNAVAILABLE
    if not market_open:
        return Freshness.MARKET_CLOSED
    if q.data_kind == DataKind.DELAYED:
        # Delayed sources (Yahoo) are never FRESH, whatever timestamp they report:
        # no paper trade may ever be opened or closed on delayed prices.
        return Freshness.STALE
    age = (now - q.quote_ts).total_seconds()
    return Freshness.FRESH if -60 <= age <= stale_seconds else Freshness.STALE


class MarketDataService:
    def __init__(
        self,
        providers: list[MarketDataProvider],
        registry: InstrumentRegistry,
        calendar: TradingCalendar,
        now_fn: Callable[[], datetime] = lambda: datetime.now(IST),
        sleep: Callable[[float], None] | None = None,
        persist: bool = True,
    ) -> None:
        self.providers = providers
        self.registry = registry
        self.calendar = calendar
        self.now_fn = now_fn
        self.persist = persist
        self._sleep = sleep
        self.health = {p.name: ProviderHealth(p.name, p.is_configured()) for p in providers}
        self.latest: dict[str, Quote] = {}
        self._lock = threading.Lock()
        # Completed daily candles cannot change intraday: cache per (symbol, session, lookback).
        self._daily_cache: dict[tuple[str, date, int], CandleSet] = {}
        self.stream = None  # optional AngelWebSocketStream

    # -------------------------------------------------------------- utilities
    @property
    def active_providers(self) -> list[MarketDataProvider]:
        return [p for p in self.providers if p.is_configured()]

    @property
    def simulated(self) -> bool:
        return any(p.data_kind == DataKind.SIMULATED for p in self.active_providers)

    def _ok(self, p: MarketDataProvider) -> None:
        h = self.health[p.name]
        h.last_success, h.consecutive_failures = self.now_fn(), 0

    def _fail(self, p: MarketDataProvider, exc: Exception) -> None:
        h = self.health[p.name]
        h.last_error, h.last_error_at = f"{type(exc).__name__}: {exc}", self.now_fn()
        h.consecutive_failures += 1
        if isinstance(exc, AuthError):
            h.auth_ok, h.auth_detail = False, str(exc)

    def _call(self, p: MarketDataProvider, fn: Callable):
        kwargs = {"sleep": self._sleep} if self._sleep else {}
        return retry(fn, retry_on=(ProviderUnavailable, RateLimited), attempts=2, base=1.0, cap=5.0, **kwargs)

    def connected(self) -> bool:
        """True when at least one configured provider succeeded recently."""
        now = self.now_fn()
        for h in self.health.values():
            if h.configured and h.last_success and now - h.last_success < timedelta(minutes=15) and h.consecutive_failures == 0:
                return True
        return False

    def check_auth(self) -> dict[str, dict]:
        for p in self.providers:
            ok, detail = p.check_auth() if p.is_configured() else (None, "not configured")
            h = self.health[p.name]
            h.configured, h.auth_ok, h.auth_detail = p.is_configured(), ok, detail
        return {k: v.to_dict() for k, v in self.health.items()}

    def freshness(self, q: Quote | None, stale_seconds: int) -> Freshness:
        now = self.now_fn()
        return classify_freshness(q, now, self.calendar.status(now).is_open, stale_seconds)

    # ---------------------------------------------------------------- quotes
    def get_quotes(self, symbols: list[str]) -> QuoteResult:
        result = QuoteResult()
        remaining = [self.registry.get(s) for s in symbols]
        for p in self.active_providers:
            if not remaining:
                break
            try:
                got = self._call(p, lambda p=p, r=remaining: p.get_quotes(r))
                self._ok(p)
            except ProviderError as exc:
                self._fail(p, exc)
                result.errors.append(f"{p.name}: {type(exc).__name__}: {exc}")
                log.warning("quote fetch failed", extra={"provider": p.name})
                continue
            except Exception as exc:  # unexpected adapter bug - fail over, don't crash
                self._fail(p, exc)
                result.errors.append(f"{p.name}: unexpected {type(exc).__name__}: {exc}")
                log.exception("unexpected provider error", extra={"provider": p.name})
                continue
            result.quotes.update(got)
            remaining = [i for i in remaining if i.symbol not in got]
        if self.stream is not None:
            self._merge_stream(result.quotes)
        with self._lock:
            self.latest.update(result.quotes)
        if self.persist and result.quotes:
            self._store_snapshots(result.quotes.values())
        return result

    def _merge_stream(self, quotes: dict[str, Quote]) -> None:
        """Overlay newer WebSocket LTPs on the batched REST quotes. Only price and
        timestamp are taken from the stream; prev close, VWAP, volume and OHLC stay
        from REST (the LTP-mode stream does not carry them)."""
        now = self.now_fn()
        for sym, sq in self.stream.snapshot().items():
            if (now - sq.quote_ts).total_seconds() > 30:
                continue
            base = quotes.get(sym)
            if base is None:
                quotes[sym] = sq
            elif sq.quote_ts > base.quote_ts:
                base.ltp, base.quote_ts, base.source = sq.ltp, sq.quote_ts, "angelone_ws"
                if base.high is not None:
                    base.high = max(base.high, sq.ltp)
                if base.low is not None:
                    base.low = min(base.low, sq.ltp)

    def _store_snapshots(self, quotes) -> None:
        with session_scope() as s:
            for q in quotes:
                s.add(MarketSnapshot(
                    symbol=q.symbol, exchange=q.exchange, ltp=q.ltp, open=q.open, high=q.high, low=q.low,
                    prev_close=q.prev_close, volume=q.volume, vwap=q.vwap, quote_ts=q.quote_ts,
                    received_at=q.received_at or self.now_fn(), source=q.source, data_kind=q.data_kind.value,
                ))

    # --------------------------------------------------------------- candles
    def get_daily_candles(self, symbol: str, lookback_days: int = 400, as_of: date | None = None) -> CandleSet:
        """Completed daily candles up to the last completed session (never today's
        partial bar). Served from the SQLite cache and topped up from providers."""
        now = self.now_fn()
        last_session = as_of or self.calendar.last_completed_session(now)
        key = (symbol, last_session, lookback_days)
        hit = self._daily_cache.get(key)
        if hit is not None:
            return hit
        start = last_session - timedelta(days=int(lookback_days * 1.5))
        cached, source = self._load_candles(symbol, "1d", start, last_session)
        warnings: list[str] = []
        need_fetch = cached.empty or cached.index[-1].date() < last_session or len(cached) < lookback_days * 0.6
        if need_fetch:
            fetch_start = start if cached.empty or len(cached) < lookback_days * 0.6 else cached.index[-1].date() + timedelta(days=1)
            fetched = self._fetch_candles(symbol, "1d", fetch_start, last_session, warnings)
            if fetched is not None and not fetched.df.empty:
                df = fetched.df[fetched.df.index.date <= last_session]
                if self.persist:
                    self._store_candles(symbol, "1d", df, fetched.source)
                cached = pd.concat([cached, df])
                cached = cached[~cached.index.duplicated(keep="last")].sort_index()
                source = fetched.source
        cached, w = validate_candles(cached, symbol)
        warnings += [x for x in w if x != "no candles"]
        kind = DataKind.SIMULATED if source == "fixture" else DataKind.HISTORICAL
        if not cached.empty and cached.index[-1].date() < last_session:
            warnings.append(f"latest candle {cached.index[-1].date()} older than last session {last_session}")
        result = CandleSet(symbol, "1d", cached.tail(lookback_days), source or "none", kind, warnings)
        if not cached.empty and cached.index[-1].date() >= last_session:
            if len(self._daily_cache) > 2000:
                self._daily_cache.clear()
            self._daily_cache[key] = result  # only complete, up-to-date sets are cached
        return result

    def _fetch_candles(self, symbol: str, interval: str, start: date, end: date, warnings: list[str]) -> CandleSet | None:
        inst = self.registry.get(symbol)
        for p in self.active_providers:
            try:
                cs = self._call(p, lambda p=p: p.get_candles(inst, interval, start, end))
                self._ok(p)
                if not cs.df.empty:
                    return cs
            except (ProviderError, ValueError) as exc:
                if isinstance(exc, ProviderError):
                    self._fail(p, exc)
                warnings.append(f"{p.name}: {type(exc).__name__}: {exc}")
            except Exception as exc:
                self._fail(p, exc)
                warnings.append(f"{p.name}: unexpected {type(exc).__name__}")
                log.exception("unexpected candle error", extra={"provider": p.name, "symbol": symbol})
        return None

    def get_intraday_candles(self, symbol: str, interval: str = "5m") -> CandleSet | None:
        today = self.now_fn().date()
        return self._fetch_candles(symbol, interval, today, today, [])

    def _load_candles(self, symbol: str, interval: str, start: date, end: date) -> tuple[pd.DataFrame, str | None]:
        if not self.persist:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"]), None
        lo = datetime.combine(start, datetime.min.time(), tzinfo=IST)
        hi = datetime.combine(end, datetime.max.time(), tzinfo=IST)
        with session_scope() as s:
            rows = s.execute(
                select(MarketCandle).where(
                    MarketCandle.symbol == symbol, MarketCandle.interval == interval,
                    MarketCandle.ts >= lo, MarketCandle.ts <= hi,
                ).order_by(MarketCandle.ts)
            ).scalars().all()
        if not rows:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"]), None
        df = pd.DataFrame(
            [(r.ts.astimezone(IST), r.open, r.high, r.low, r.close, r.volume) for r in rows],
            columns=["ts", "open", "high", "low", "close", "volume"],
        ).set_index("ts")
        return df, rows[-1].source

    def _store_candles(self, symbol: str, interval: str, df: pd.DataFrame, source: str) -> None:
        if df.empty:
            return
        now = self.now_fn()
        rows = [
            dict(symbol=symbol, exchange="NSE", interval=interval, ts=ts.to_pydatetime(),
                 open=float(r.open), high=float(r.high), low=float(r.low), close=float(r.close),
                 volume=float(r.volume), source=source, fetched_at=now)
            for ts, r in df.iterrows()
        ]
        with session_scope() as s:
            stmt = sqlite_insert(MarketCandle.__table__).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=["symbol", "exchange", "interval", "ts"],
                set_={c: stmt.excluded[c] for c in ("open", "high", "low", "close", "volume", "source", "fetched_at")},
            )
            s.execute(stmt)

    def close(self) -> None:
        if self.stream is not None:
            self.stream.stop()
        for p in self.providers:
            try:
                p.close()
            except Exception:
                pass
