"""Application context: wires configuration, providers and services together."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from app.config import IST, RuntimeSettings, Settings
from app.market_data.angelone import AngelOneProvider
from app.market_data.base import MarketDataProvider
from app.market_data.calendar import TradingCalendar
from app.market_data.fixture import FixtureProvider
from app.market_data.instruments import InstrumentRegistry
from app.market_data.openalgo import OpenAlgoProvider
from app.market_data.service import MarketDataService
from app.market_data.yahoo import YahooProvider
from app.notifications.telegram import Notifier
from app.services.settings_service import load_runtime

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    settings: Settings
    calendar: TradingCalendar
    registry: InstrumentRegistry
    md: MarketDataService
    notifier: Notifier
    now_fn: Callable[[], datetime]
    started_at: datetime = field(default_factory=lambda: datetime.now(IST))
    scheduler: object | None = None

    def runtime(self) -> RuntimeSettings:
        return load_runtime()

    def now(self) -> datetime:
        return self.now_fn()


def build_providers(settings: Settings, now_fn: Callable[[], datetime], calendar: TradingCalendar) -> list[MarketDataProvider]:
    if settings.app_mode == "demo":
        log.warning("DEMO MODE: using SIMULATED fixture market data")
        return [FixtureProvider(now_fn=now_fn, calendar=calendar)]
    registry = {"angelone": AngelOneProvider, "openalgo": OpenAlgoProvider, "yahoo": YahooProvider}
    out = []
    for name in settings.provider_order:
        if name == "fixture":
            raise ValueError("fixture provider is only allowed in APP_MODE=demo")
        if name in registry:
            out.append(registry[name](settings))
        else:
            log.warning("unknown market data provider %r ignored", name)
    return out


def build_context(settings: Settings, providers: list[MarketDataProvider] | None = None,
                  now_fn: Callable[[], datetime] | None = None, refresh_instruments: bool = False) -> AppContext:
    now_fn = now_fn or (lambda: datetime.now(IST))
    calendar = TradingCalendar()
    registry = InstrumentRegistry(settings.data_dir / "scrip_master.json", settings.angel_scrip_master_url)
    if refresh_instruments:
        registry.refresh()
    else:
        registry.load_cached()  # no network at boot; startup checks refresh it in the background
    providers = providers if providers is not None else build_providers(settings, now_fn, calendar)
    md = MarketDataService(providers, registry, calendar, now_fn=now_fn)
    notifier = Notifier(settings, load_runtime)
    return AppContext(settings, calendar, registry, md, notifier, now_fn)
