# free signals: https://194-242-56-10.sslip.io/m/gh
"""Persisted runtime settings (dashboard-editable) and system event helpers."""
from __future__ import annotations

import logging
import traceback

from pydantic import ValidationError
from sqlalchemy import select

from app.config import RuntimeSettings
from app.database.models import AppError, AppSetting, SystemEvent
from app.database.session import session_scope
from app.utils.timeutils import now_utc

log = logging.getLogger(__name__)
KEY = "runtime"


def load_runtime() -> RuntimeSettings:
    with session_scope() as s:
        row = s.get(AppSetting, KEY)
        data = dict(row.value) if row else {}
    try:
        return RuntimeSettings(**data)
    except ValidationError as exc:
        log.error("stored settings invalid, using defaults: %s", exc)
        return RuntimeSettings()


def save_runtime(patch: dict) -> RuntimeSettings:
    """Merge ``patch`` into current settings, validate, persist. Raises ValidationError."""
    current = load_runtime().model_dump()
    for k, v in patch.items():
        if k == "fees" and isinstance(v, dict):
            current["fees"].update(v)
        elif k == "telegram_alerts" and isinstance(v, dict):
            current["telegram_alerts"].update({a: bool(b) for a, b in v.items() if a in current["telegram_alerts"]})
        elif k in current:
            current[k] = v
        else:
            raise ValueError(f"unknown setting: {k}")
    new = RuntimeSettings(**current)
    with session_scope() as s:
        row = s.get(AppSetting, KEY)
        if row is None:
            s.add(AppSetting(key=KEY, value=new.model_dump(), updated_at=now_utc()))
        else:
            row.value, row.updated_at = new.model_dump(), now_utc()
    record_event("settings_changed", f"settings updated: {sorted(patch)}")
    return new


def record_event(kind: str, message: str, level: str = "INFO", data: dict | None = None) -> None:
    try:
        with session_scope() as s:
            s.add(SystemEvent(kind=kind, message=message[:4000], level=level, data=data or {}))
    except Exception:  # never let event logging break the caller
        log.exception("failed to record event %s", kind)
    getattr(log, level.lower(), log.info)(message, extra={"event": kind})


def record_error(component: str, exc: BaseException) -> None:
    try:
        with session_scope() as s:
            s.add(AppError(component=component, error_type=type(exc).__name__, message=str(exc)[:4000],
                           traceback="".join(traceback.format_exception(exc))[-8000:]))
    except Exception:
        log.exception("failed to record error")
    log.error("%s failed: %s: %s", component, type(exc).__name__, exc)


def last_error() -> dict | None:
    with session_scope() as s:
        e = s.execute(select(AppError).order_by(AppError.id.desc()).limit(1)).scalar_one_or_none()
        if e is None:
            return None
        return {"ts": e.ts.isoformat(timespec="seconds"), "component": e.component, "type": e.error_type,
                "message": e.message}
