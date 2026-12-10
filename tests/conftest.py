# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Shared test fixtures: temp database, controllable clock, fixture market data."""
from __future__ import annotations

from datetime import datetime, time, timedelta

import numpy as np
import pandas as pd
import pytest

from app.config import IST, RuntimeSettings, Settings
from app.database.session import init_engine, run_migrations
from app.market_data.calendar import TradingCalendar
from app.market_data.fixture import FixtureProvider


class Clock:
    def __init__(self, dt: datetime) -> None:
        self.dt = dt

    def __call__(self) -> datetime:
        return self.dt

    def set(self, hh: int, mm: int, day=None) -> None:
        d = day or self.dt.date()
        self.dt = datetime.combine(d, time(hh, mm), tzinfo=IST)

    def advance(self, **kw) -> None:
        self.dt += timedelta(**kw)


# Wednesday 2026-11-04 is a regular NSE trading day.
TRADING_DAY = datetime(2026, 11, 4, 11, 0, tzinfo=IST)


@pytest.fixture
def clock() -> Clock:
    return Clock(TRADING_DAY)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(_env_file=None, app_mode="production", data_dir=tmp_path / "data", log_dir=tmp_path / "logs",
                    db_path=tmp_path / "data" / "test.db", news_enabled=False, yahoo_enabled=False,
                    market_data_providers="angelone,openalgo", angel_api_key="", telegram_enabled=False,
                    dashboard_token="", angel_scrip_master_url="", connectivity_check_url="")


@pytest.fixture
def db(settings):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    run_migrations(settings.db_path)
    engine = init_engine(settings.db_path)
    yield engine
    engine.dispose()


@pytest.fixture
def cfg() -> RuntimeSettings:
    return RuntimeSettings()


def make_trend_pullback_df(end_date, n: int = 260, base: float = 400.0, seed: int = 3,
                           calendar: TradingCalendar | None = None) -> pd.DataFrame:
    """Deterministic uptrend that pulls back to EMA20 on the last bars.

    Designed so the trend_pullback setup is valid on the final completed bar."""
    cal = calendar or TradingCalendar()
    days, d = [], end_date
    while len(days) < n:
        if cal.is_trading_day(d):
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    rng = np.random.default_rng(seed)
    closes = []
    price = base
    for i in range(n):
        if i < n - 6:
            price *= 1 + 0.0035 + rng.normal(0, 0.006)
        else:
            price *= 1 - 0.006  # gentle pullback over the last 6 sessions
        closes.append(price)
    rows = []
    for i, (day, c) in enumerate(zip(days, closes)):
        o = closes[i - 1] if i else c
        hi = max(o, c) * 1.008
        lo = min(o, c) * 0.992
        vol = 2_500_000 * (1.3 if i == n - 1 else 1.0)
        rows.append((datetime.combine(day, time(9, 15), tzinfo=IST), o, hi, lo, c, vol))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts").round(2)


@pytest.fixture
def fixture_provider(clock) -> FixtureProvider:
    return FixtureProvider(now_fn=clock)
