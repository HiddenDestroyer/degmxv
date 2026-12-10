"""Market overview: indices, sectors, regime, gaps and unusual movers.

Every number carries its source, data kind and timestamp. Missing data is
reported as unavailable rather than estimated.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime

from app.config import IST, Settings
from app.indicators.technical import sma
from app.market_data.base import ProviderError
from app.market_data.instruments import SECTOR_INDICES
from app.market_data.service import MarketDataService
from app.market_data.yahoo import YahooProvider

log = logging.getLogger(__name__)

GLOBAL = {"S&P 500": "^GSPC", "Nasdaq": "^IXIC", "Dow Jones": "^DJI", "Nikkei 225": "^N225",
          "Hang Seng": "^HSI", "FTSE 100": "^FTSE", "Brent crude": "BZ=F", "USD/INR": "INR=X"}


def _q(q) -> dict | None:
    if q is None:
        return None
    return {"ltp": q.ltp, "change_pct": round(q.change_pct, 2) if q.change_pct is not None else None,
            "prev_close": q.prev_close, "ts": q.quote_ts.astimezone(IST).isoformat(timespec="seconds"),
            "source": q.source, "data_kind": q.data_kind.value}


def index_overview(md: MarketDataService) -> dict:
    names = ["NIFTY 50", "NIFTY BANK", *SECTOR_INDICES]
    res = md.get_quotes(names)
    indices = {n: _q(res.quotes.get(n)) for n in ["NIFTY 50", "NIFTY BANK"]}
    sectors = sorted(
        [{"name": n, **_q(res.quotes[n])} for n in SECTOR_INDICES if n in res.quotes],
        key=lambda x: -(x["change_pct"] if x["change_pct"] is not None else -999),
    )
    return {"indices": indices, "sectors": sectors, "errors": res.errors}


def market_regime(md: MarketDataService) -> dict:
    """NIFTY 50 vs its SMA50 on completed daily candles."""
    cs = md.get_daily_candles("NIFTY 50", lookback_days=120)
    if cs.df.empty or len(cs.df) < 50:
        return {"regime_up": None, "detail": "NIFTY 50 daily candles unavailable", "source": cs.source}
    close = cs.df["close"]
    s50 = sma(close, 50).iloc[-1]
    last = float(close.iloc[-1])
    prev = float(close.iloc[-2])
    return {
        "regime_up": bool(last > s50),
        "detail": f"NIFTY 50 close {last:.2f} vs SMA50 {s50:.2f}",
        "last_session": cs.df.index[-1].date().isoformat(),
        "last_session_change_pct": round((last / prev - 1) * 100, 2),
        "source": cs.source, "data_kind": cs.data_kind.value,
    }


def global_markets(settings: Settings) -> dict:
    """Overnight global cues via Yahoo (DELAYED, best effort, optional)."""
    if not settings.yahoo_enabled:
        return {"available": False, "detail": "Yahoo fallback disabled; global cues unavailable", "items": []}
    y = YahooProvider(settings)
    items, errors = [], []
    try:
        for name, ysym in GLOBAL.items():
            try:
                res = y._get(ysym, {"range": "5d", "interval": "1d"})
                meta = res.get("meta", {})
                ltp, prev, ts = meta.get("regularMarketPrice"), meta.get("chartPreviousClose"), meta.get("regularMarketTime")
                closes = [c for c in (res.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c]
                if len(closes) >= 2:
                    prev = closes[-2]
                if ltp and prev:
                    items.append({"name": name, "last": ltp, "change_pct": round((ltp / prev - 1) * 100, 2),
                                  "ts": datetime.fromtimestamp(ts, IST).isoformat(timespec="minutes") if ts else None,
                                  "source": "yahoo", "data_kind": "DELAYED"})
            except ProviderError as exc:
                errors.append(f"{name}: {type(exc).__name__}")
                if "429" in str(exc) or "cooling" in str(exc):
                    break
    finally:
        y.close()
    return {"available": bool(items), "items": items, "errors": errors}


def gaps_and_movers(md: MarketDataService, symbols: list[str], quotes: dict) -> dict:
    gaps, movers = [], []
    for sym in symbols:
        q = quotes.get(sym)
        if not q or not q.prev_close:
            continue
        if q.open:
            gap = (q.open / q.prev_close - 1) * 100
            if abs(gap) >= 1.0:
                gaps.append({"symbol": sym, "gap_pct": round(gap, 2), "open": q.open, "prev_close": q.prev_close})
        cs = md.get_daily_candles(sym, lookback_days=60)
        avg_vol = float(cs.df["volume"].tail(20).mean()) if len(cs.df) >= 20 else None
        chg = q.change_pct
        rvol = (q.volume / avg_vol) if (q.volume and avg_vol) else None
        if (chg is not None and abs(chg) >= 2.0) or (rvol is not None and rvol >= 1.5):
            movers.append({"symbol": sym, "change_pct": round(chg, 2) if chg is not None else None,
                           "volume_vs_20d_avg": round(rvol, 2) if rvol and math.isfinite(rvol) else None,
                           "note": "intraday volume so far vs full-day average" })
    gaps.sort(key=lambda x: -abs(x["gap_pct"]))
    movers.sort(key=lambda x: -abs(x["change_pct"] or 0))
    return {"gaps": gaps, "movers": movers}
