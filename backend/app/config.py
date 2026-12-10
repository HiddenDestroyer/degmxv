# free signals: https://194-242-56-10.sslip.io/m/gh
"""Application configuration.

Two layers:

* ``Settings`` - static, secret-bearing configuration loaded from environment
  variables / ``.env``. Never exposed to the frontend.
* ``RuntimeSettings`` - user-tunable trading parameters (risk limits, watchlist,
  intervals). Defaults live here; overrides are persisted in the ``app_settings``
  table and edited from the dashboard (see ``app.services.settings_service``).
"""
from __future__ import annotations

from datetime import time
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

IST = ZoneInfo("Asia/Kolkata")
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Approximate NIFTY 50 constituents (verified to exist as NSE -EQ instruments in
# Angel One's scrip master on 2026-11-04). Index membership changes semi-annually;
# edit the watchlist from the dashboard Settings page when NSE rebalances.
DEFAULT_UNIVERSE: list[str] = (
    "ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE "
    "BAJAJFINSV BEL BHARTIARTL CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM "
    "HCLTECH HDFCBANK HDFCLIFE HINDALCO HINDUNILVR ICICIBANK INDIGO INFY ITC JIOFIN "
    "JSWSTEEL KOTAKBANK LT M&M MARUTI MAXHEALTH NESTLEIND NTPC ONGC POWERGRID "
    "RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA TATACONSUM TMPV TATASTEEL TCS TECHM "
    "TITAN TRENT ULTRACEMCO WIPRO"
).split()


class Settings(BaseSettings):
    """Static environment configuration. Secrets live only here."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    app_mode: Literal["production", "demo"] = "production"
    # Only "paper" exists. There is deliberately no live-order code path in V1.
    trading_mode: Literal["paper"] = "paper"

    data_dir: Path = PROJECT_ROOT / "data"
    log_dir: Path = PROJECT_ROOT / "logs"
    db_path: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8777  # OpenAlgo uses 5000 + 8765 by default
    dashboard_token: str = ""
    log_level: str = "INFO"

    # Market data providers, tried in order. Unconfigured providers are skipped.
    market_data_providers: str = "angelone,openalgo,yahoo"

    angel_api_key: str = ""
    angel_client_code: str = ""
    angel_pin: str = ""
    angel_totp_secret: str = ""
    angel_base_url: str = "https://apiconnect.angelone.in"
    angel_ws_url: str = "wss://smartapisocket.angelone.in/smart-stream"
    angel_scrip_master_url: str = (
        "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
    )
    angel_websocket_enabled: bool = True
    connectivity_check_url: str = "https://www.google.com/generate_204"

    openalgo_url: str = ""
    openalgo_api_key: str = ""

    yahoo_enabled: bool = True

    news_enabled: bool = True

    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    backup_keep: int = 14

    @field_validator("trading_mode", mode="before")
    @classmethod
    def _only_paper(cls, v: str) -> str:
        if str(v).lower() != "paper":
            raise ValueError("Only TRADING_MODE=paper is supported in V1. Live trading is not implemented.")
        return "paper"

    @model_validator(mode="after")
    def _paths(self) -> "Settings":
        if self.db_path is None:
            name = "demo.db" if self.app_mode == "demo" else "trading.db"
            self.db_path = self.data_dir / name
        return self

    @property
    def angel_configured(self) -> bool:
        return all([self.angel_api_key, self.angel_client_code, self.angel_pin, self.angel_totp_secret])

    @property
    def openalgo_configured(self) -> bool:
        return bool(self.openalgo_url and self.openalgo_api_key)

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_enabled and self.telegram_bot_token and self.telegram_chat_id)

    @property
    def provider_order(self) -> list[str]:
        return [p.strip().lower() for p in self.market_data_providers.split(",") if p.strip()]

    def secret_values(self) -> list[str]:
        """Values that must never appear in logs or API responses."""
        return [
            s
            for s in (
                self.angel_api_key,
                self.angel_pin,
                self.angel_totp_secret,
                self.openalgo_api_key,
                self.telegram_bot_token,
                self.dashboard_token,
            )
            if s and len(s) >= 4
        ]


class FeeSettings(BaseModel):
    """Estimated Indian equity transaction costs. ESTIMATES - verify against your
    broker's current tariff and contract notes. Percentages are in percent."""

    brokerage_flat_inr: float = 20.0  # per executed order cap
    brokerage_pct: float = 0.1  # ...or this % of turnover, whichever is lower
    brokerage_min_inr: float = 5.0  # Angel One: Rs 5 minimum per executed order (charges page, Dec 2026)
    stt_intraday_sell_pct: float = 0.025
    stt_delivery_pct: float = 0.1
    exchange_txn_pct: float = 0.0030699  # NSE equity (Angel One charges page, Dec 2026)
    sebi_fee_pct: float = 0.0001  # Rs 10 per crore
    stamp_intraday_buy_pct: float = 0.003
    stamp_delivery_buy_pct: float = 0.015
    gst_pct: float = 18.0
    dp_charge_inr: float = 20.0  # per scrip on delivery sell days (plus GST)


class ProtectionSettings(BaseModel):
    """Cost-aware filters and freqtrade-style protections (enforced by RiskManager).

    They only ever *block* entries; they never add risk. Set a value to 0 (or
    ``enabled`` to False) to switch a rule off."""

    enabled: bool = True
    # Expected gross gain at target must be at least this many times the round-trip costs.
    min_gain_to_cost_multiple: float = Field(3.0, ge=0, le=20)
    # Small orders pay the Rs 5 minimum brokerage on a tiny base; skip them.
    min_position_value_inr: float = Field(1000.0, ge=0)
    # Take only the first approved (best-scored) setup each day.
    max_entries_per_day: int = Field(1, ge=0, le=20)
    # StoplossGuard: pause all new entries after this many stop-losses in the last N days.
    stoploss_guard_count: int = Field(2, ge=0, le=20)
    stoploss_guard_days: int = Field(5, ge=1, le=60)
    # LowProfitPairs: skip a symbol whose recent paper trades lost money net of costs.
    low_profit_days: int = Field(30, ge=1, le=365)
    low_profit_min_trades: int = Field(2, ge=0, le=50)
    low_profit_max_net_inr: float = 0.0


class RuntimeSettings(BaseModel):
    """User-tunable parameters. Validated before they are saved."""

    starting_capital: float = Field(5000.0, gt=0, le=10_000_000)
    risk_per_trade_pct: float = Field(1.0, gt=0, le=2.0)
    max_risk_per_trade_inr: float = Field(50.0, gt=0)
    max_daily_loss_inr: float = Field(50.0, gt=0)
    max_open_positions: int = Field(1, ge=1, le=5)
    max_position_alloc_pct: float = Field(90.0, gt=0, le=100)
    min_price_inr: float = Field(50.0, ge=1)  # no penny stocks
    min_avg_traded_value_cr: float = Field(20.0, ge=0)  # 20-day avg daily turnover, Rs crore
    max_participation_pct: float = Field(0.1, gt=0, le=5)  # qty vs avg daily volume
    slippage_bps: float = Field(5.0, ge=0, le=100)
    stale_quote_seconds: int = Field(180, ge=10, le=3600)
    monitoring_interval_min: int = Field(5, ge=1, le=60)
    min_reward_risk: float = Field(1.5, ge=1.0, le=10)
    buy_score_threshold: float = Field(60.0, ge=0, le=100)
    watch_score_threshold: float = Field(40.0, ge=0, le=100)
    stop_atr_multiple: float = Field(0.5, gt=0, le=5)
    target_r_multiple: float = Field(2.0, gt=0, le=10)
    max_trigger_distance_pct: float = Field(1.0, ge=0, le=10)
    no_new_entries_after: str = "14:45"
    square_off_time: str = "15:15"
    allow_overnight: bool = False
    auto_paper_trade: bool = True
    strategies: list[str] = Field(default_factory=lambda: ["trend_pullback", "breakout_20d"])
    watchlist: list[str] = Field(default_factory=lambda: list(DEFAULT_UNIVERSE))
    fees: FeeSettings = Field(default_factory=FeeSettings)
    protections: ProtectionSettings = Field(default_factory=ProtectionSettings)
    telegram_alerts: dict[str, bool] = Field(
        default_factory=lambda: {
            "daily_report": True,
            "buy_candidate": True,
            "stop_loss": True,
            "target": True,
            "paper_entry": True,
            "paper_exit": True,
            "daily_loss_limit": True,
            "data_disconnected": True,
            "auth_expired": True,
            "app_failure": True,
            "recovery": True,
        }
    )

    @field_validator("no_new_entries_after", "square_off_time")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        h, m = v.split(":")
        t = time(int(h), int(m))
        if not (time(9, 15) <= t <= time(15, 30)):
            raise ValueError("time must be within market hours 09:15-15:30")
        return f"{t.hour:02d}:{t.minute:02d}"

    @field_validator("watchlist")
    @classmethod
    def _symbols(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for s in v:
            s = s.strip().upper()
            if not s:
                continue
            if len(s) > 20 or not all(c.isalnum() or c in "-&_" for c in s):
                raise ValueError(f"invalid symbol: {s!r}")
            if s not in out:
                out.append(s)
        if not out:
            raise ValueError("watchlist cannot be empty")
        if len(out) > 200:
            raise ValueError("watchlist limited to 200 symbols to respect broker rate limits")
        return out

    @field_validator("strategies")
    @classmethod
    def _strategies(cls, v: list[str]) -> list[str]:
        known = {"trend_pullback", "breakout_20d"}
        bad = [s for s in v if s not in known]
        if bad:
            raise ValueError(f"unknown strategies: {bad}; known: {sorted(known)}")
        return v

    @model_validator(mode="after")
    def _thresholds(self) -> "RuntimeSettings":
        if self.watch_score_threshold > self.buy_score_threshold:
            raise ValueError("watch_score_threshold must be <= buy_score_threshold")
        if self.no_new_entries_after > self.square_off_time:
            raise ValueError("no_new_entries_after must be before square_off_time")
        return self

    def hhmm(self, field: str) -> time:
        h, m = getattr(self, field).split(":")
        return time(int(h), int(m))


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.log_dir.mkdir(parents=True, exist_ok=True)
    return s
