# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Time helpers. All business time is Asia/Kolkata; DB stores timezone-aware UTC."""
from __future__ import annotations

from datetime import date, datetime, timezone

from app.config import IST


def now_ist() -> datetime:
    return datetime.now(IST)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST)


def today_ist() -> date:
    return now_ist().date()


def iso(dt: datetime | None) -> str | None:
    return to_ist(dt).isoformat(timespec="seconds") if dt else None
