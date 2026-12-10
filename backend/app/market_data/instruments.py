# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Instrument registry built from Angel One's public scrip master.

The scrip master (~36 MB JSON, public, no auth) maps NSE symbols to the numeric
tokens SmartAPI needs. It is cached under data/ and refreshed at most daily;
if the download fails the cached copy is used.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import httpx

from app.market_data.base import Instrument

log = logging.getLogger(__name__)

# Display name -> Angel scrip-master index symbol (exch_seg NSE, instrumenttype AMXIDX)
INDICES: dict[str, str] = {
    "NIFTY 50": "Nifty 50",
    "NIFTY BANK": "Nifty Bank",
    "NIFTY IT": "Nifty IT",
    "NIFTY AUTO": "Nifty Auto",
    "NIFTY PHARMA": "Nifty Pharma",
    "NIFTY FMCG": "Nifty FMCG",
    "NIFTY METAL": "Nifty Metal",
    "NIFTY REALTY": "Nifty Realty",
    "NIFTY ENERGY": "Nifty Energy",
    "NIFTY FIN SERVICE": "Nifty Fin Service",
    "NIFTY PSU BANK": "Nifty PSU Bank",
    "NIFTY MEDIA": "Nifty Media",
    "NIFTY INFRA": "Nifty Infra",
}
SECTOR_INDICES = [k for k in INDICES if k not in ("NIFTY 50", "NIFTY BANK")]

# Known tokens (verified against the scrip master on 2026-11-04) so the app can
# run before the first master download completes.
FALLBACK_INDEX_TOKENS = {
    "NIFTY 50": "99926000", "NIFTY BANK": "99926009", "NIFTY IT": "99926008", "NIFTY AUTO": "99926029",
    "NIFTY PHARMA": "99926023", "NIFTY FMCG": "99926021", "NIFTY METAL": "99926030", "NIFTY REALTY": "99926018",
    "NIFTY ENERGY": "99926020", "NIFTY FIN SERVICE": "99926037", "NIFTY PSU BANK": "99926025",
    "NIFTY MEDIA": "99926031", "NIFTY INFRA": "99926019",
}


class InstrumentRegistry:
    def __init__(self, cache_path: Path, url: str, max_age_hours: float = 20.0) -> None:
        self.cache_path = cache_path
        self.url = url
        self.max_age = max_age_hours * 3600
        self.equities: dict[str, Instrument] = {}
        self.indices: dict[str, Instrument] = {
            k: Instrument(symbol=k, token=v, trading_symbol=INDICES[k], name=INDICES[k], is_index=True)
            for k, v in FALLBACK_INDEX_TOKENS.items()
        }
        self.loaded_from: str = "fallback"

    @property
    def compact_path(self) -> Path:
        return self.cache_path.with_name("instruments_nse.json")

    def load_cached(self) -> str:
        """Load the compact cache without any network access (used at boot)."""
        if self.compact_path.exists():
            self.load_rows(json.loads(self.compact_path.read_text()))
            self.loaded_from = "cache"
        return self.loaded_from

    def refresh(self, force: bool = False) -> str:
        """Load NSE instruments. Downloads the full master at most daily and keeps only
        a compact NSE subset on disk (the full file is ~36 MB / 150k rows)."""
        compact = self.compact_path
        fresh = compact.exists() and time.time() - compact.stat().st_mtime < self.max_age
        if self.url and (force or not fresh):
            try:
                with httpx.stream("GET", self.url, timeout=60.0) as r:
                    r.raise_for_status()
                    tmp = self.cache_path.with_suffix(".tmp")
                    with tmp.open("wb") as f:
                        for chunk in r.iter_bytes():
                            f.write(chunk)
                rows = json.loads(tmp.read_text())
                tmp.unlink()
                keep = [r for r in rows if r.get("exch_seg") == "NSE" and (
                    str(r.get("symbol", "")).endswith("-EQ") or r.get("instrumenttype") == "AMXIDX")]
                if len(keep) < 500:
                    raise ValueError(f"scrip master looks truncated ({len(keep)} NSE rows)")
                ctmp = compact.with_suffix(".tmp")
                ctmp.write_text(json.dumps(keep))
                ctmp.replace(compact)
                self.cache_path.unlink(missing_ok=True)  # legacy full copy no longer needed
                self.loaded_from = "download"
            except Exception as exc:
                log.warning("scrip master download failed (%s); using cache if present", type(exc).__name__)
                self.loaded_from = "cache"
        else:
            self.loaded_from = "cache"
        if compact.exists():
            self.load_rows(json.loads(compact.read_text()))
        else:
            self.loaded_from = "fallback"
        return self.loaded_from

    def load_rows(self, rows: list[dict]) -> None:
        eq: dict[str, Instrument] = {}
        idx_by_name = {v: k for k, v in INDICES.items()}
        for r in rows:
            if r.get("exch_seg") != "NSE":
                continue
            sym = r.get("symbol", "")
            if sym.endswith("-EQ"):
                base = sym[:-3]
                tick = float(r.get("tick_size") or 5) / 100  # paise -> rupees
                eq[base] = Instrument(
                    symbol=base, token=str(r["token"]), trading_symbol=sym, name=r.get("name", base),
                    tick_size=tick if tick > 0 else 0.05, lot_size=int(float(r.get("lotsize") or 1)),
                )
            elif r.get("instrumenttype") == "AMXIDX" and sym in idx_by_name:
                k = idx_by_name[sym]
                self.indices[k] = Instrument(symbol=k, token=str(r["token"]), trading_symbol=sym, name=sym, is_index=True)
        self.equities = eq

    def get(self, symbol: str) -> Instrument:
        symbol = symbol.upper()
        if symbol in self.indices:
            return self.indices[symbol]
        if symbol in self.equities:
            return self.equities[symbol]
        # Unknown token: Yahoo/OpenAlgo can still serve it by symbol.
        return Instrument(symbol=symbol, name=symbol)

    def known(self, symbol: str) -> bool:
        return not self.equities or symbol.upper() in self.equities or symbol.upper() in self.indices
