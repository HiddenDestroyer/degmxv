# free signals: https://194-242-56-10.sslip.io/m/gh
"""NSE trading calendar and session phases (Asia/Kolkata)."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from pathlib import Path

from app.config import IST, PROJECT_ROOT

log = logging.getLogger(__name__)

HOLIDAY_FILE = PROJECT_ROOT / "data" / "nse_holidays.json"

PRE_OPEN = time(9, 0)
OPEN = time(9, 15)
CLOSE = time(15, 30)


class SessionPhase(str, Enum):
    CLOSED_HOLIDAY = "CLOSED_HOLIDAY"
    CLOSED_WEEKEND = "CLOSED_WEEKEND"
    PRE_MARKET = "PRE_MARKET"
    PRE_OPEN = "PRE_OPEN"
    OPEN = "OPEN"
    POST_MARKET = "POST_MARKET"


@dataclass
class MarketStatus:
    phase: SessionPhase
    is_open: bool
    session_date: date
    now: datetime
    holiday_name: str | None
    next_open: datetime
    calendar_note: str

    def to_dict(self) -> dict:
        return {
            "phase": self.phase.value,
            "is_open": self.is_open,
            "session_date": self.session_date.isoformat(),
            "now": self.now.isoformat(timespec="seconds"),
            "holiday": self.holiday_name,
            "next_open": self.next_open.isoformat(timespec="seconds"),
            "calendar_note": self.calendar_note,
        }


class TradingCalendar:
    """Weekends + an editable NSE holiday list (data/nse_holidays.json).

    The holiday file is the user's responsibility to keep current each year; if a
    year is missing, weekdays are treated as trading days and a warning is shown.
    """

    def __init__(self, holiday_file: Path = HOLIDAY_FILE) -> None:
        self.holidays: dict[date, str] = {}
        self.years: set[int] = set()
        if holiday_file.exists():
            data = json.loads(holiday_file.read_text())
            for item in data.get("holidays", []):
                d = date.fromisoformat(item["date"])
                self.holidays[d] = item["name"]
            self.years = {int(y) for y in data.get("years", [])}
        else:
            log.warning("holiday file %s missing; only weekends treated as holidays", holiday_file)

    def note(self, d: date) -> str:
        if d.year in self.years:
            return f"NSE holiday list for {d.year} loaded"
        return f"No NSE holiday list for {d.year}: weekdays assumed open. Update data/nse_holidays.json"

    def is_trading_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def previous_trading_day(self, d: date) -> date:
        d -= timedelta(days=1)
        while not self.is_trading_day(d):
            d -= timedelta(days=1)
        return d

    def next_trading_day(self, d: date) -> date:
        d += timedelta(days=1)
        while not self.is_trading_day(d):
            d += timedelta(days=1)
        return d

    def status(self, now: datetime) -> MarketStatus:
        now = now.astimezone(IST)
        d, t = now.date(), now.time()
        holiday = self.holidays.get(d)
        if d.weekday() >= 5:
            phase = SessionPhase.CLOSED_WEEKEND
        elif holiday:
            phase = SessionPhase.CLOSED_HOLIDAY
        elif t < PRE_OPEN:
            phase = SessionPhase.PRE_MARKET
        elif t < OPEN:
            phase = SessionPhase.PRE_OPEN
        elif t < CLOSE:
            phase = SessionPhase.OPEN
        else:
            phase = SessionPhase.POST_MARKET
        if phase in (SessionPhase.PRE_MARKET, SessionPhase.PRE_OPEN):
            nd = d
        else:
            nd = self.next_trading_day(d)
        next_open = datetime.combine(nd, OPEN, tzinfo=IST)
        return MarketStatus(
            phase=phase,
            is_open=phase == SessionPhase.OPEN,
            session_date=d if self.is_trading_day(d) else self.previous_trading_day(d),
            now=now,
            holiday_name=holiday,
            next_open=next_open,
            calendar_note=self.note(d),
        )

    def last_completed_session(self, now: datetime) -> date:
        """Most recent session whose close has passed."""
        now = now.astimezone(IST)
        d = now.date()
        if self.is_trading_day(d) and now.time() >= CLOSE:
            return d
        return self.previous_trading_day(d)
