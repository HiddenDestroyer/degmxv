# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Optional Telegram notifications (free Bot API).

Disabled unless TELEGRAM_ENABLED=true and TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
are set. When disabled, notifications are still recorded locally (status
SKIPPED) so the dashboard shows what would have been sent. The bot token is
part of the request URL, so exceptions are reduced to their type name before
they are logged.
"""
from __future__ import annotations

import logging
from typing import Callable

import httpx

from app.config import RuntimeSettings, Settings
from app.database.models import NotificationLog
from app.database.session import session_scope

log = logging.getLogger(__name__)

ALERT_KINDS = {
    "daily_report", "buy_candidate", "stop_loss", "target", "paper_entry", "paper_exit", "daily_loss_limit",
    "data_disconnected", "auth_expired", "app_failure", "recovery",
}


class Notifier:
    def __init__(self, settings: Settings, runtime: Callable[[], RuntimeSettings],
                 client: httpx.Client | None = None) -> None:
        self.s = settings
        self.runtime = runtime
        self.client = client or httpx.Client(timeout=10.0)

    def send(self, kind: str, message: str) -> str:
        if kind not in ALERT_KINDS:
            raise ValueError(f"unknown alert kind {kind}")
        status, detail = "SKIPPED", ""
        if not self.s.telegram_configured:
            detail = "telegram disabled or not configured"
        elif not self.runtime().telegram_alerts.get(kind, True):
            detail = f"alert type {kind} switched off in settings"
        else:
            status, detail = self._post(message)
        try:
            with session_scope() as s:
                s.add(NotificationLog(kind=kind, message=message[:4000], channel="telegram", status=status,
                                      detail=detail))
        except Exception:
            log.exception("could not record notification")
        return status

    def _post(self, message: str) -> tuple[str, str]:
        url = f"https://api.telegram.org/bot{self.s.telegram_bot_token}/sendMessage"
        try:
            r = self.client.post(url, json={"chat_id": self.s.telegram_chat_id, "text": message[:4000],
                                            "disable_web_page_preview": True})
            if r.status_code == 200 and r.json().get("ok"):
                return "SENT", ""
            desc = ""
            try:
                desc = str(r.json().get("description", ""))[:200]
            except ValueError:
                pass
            log.warning("telegram send failed: HTTP %s %s", r.status_code, desc)
            return "FAILED", f"HTTP {r.status_code} {desc}"
        except Exception as exc:
            log.warning("telegram send failed: %s", type(exc).__name__)
            return "FAILED", type(exc).__name__

    def test(self) -> str:
        return self.send("recovery", "Test message from Indian Stock AI Agent (paper trading).")
