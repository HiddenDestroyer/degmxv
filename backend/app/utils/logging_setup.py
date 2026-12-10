# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Structured JSON logging with secret redaction."""
from __future__ import annotations

import json
import logging
import logging.handlers
import re
from datetime import datetime
from pathlib import Path

from app.config import IST

_TOKENISH = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}|(eyJ[A-Za-z0-9._\-]{20,})")
_KEYED = re.compile(
    r'(?i)("?(?:password|pin|totp|api[_-]?key|apikey|token|jwt|secret|feedtoken|refreshtoken|x-privatekey)"?\s*[:=]\s*"?)([^",\s}]+)'
)


class RedactingFilter(logging.Filter):
    """Removes configured secret values and token-shaped strings from records."""

    def __init__(self, secrets: list[str] | None = None) -> None:
        super().__init__()
        self.secrets = [s for s in (secrets or []) if s]

    def redact(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "***")
        text = _TOKENISH.sub(lambda m: (m.group(1) or "") + "***", text)
        text = _KEYED.sub(lambda m: m.group(1) + "***", text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redact(record.getMessage())
        record.args = ()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, IST).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in ("job", "symbol", "event", "provider"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(log_dir: Path, level: str = "INFO", secrets: list[str] | None = None) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level.upper())
    for h in list(root.handlers):
        root.removeHandler(h)
    redactor = RedactingFilter(secrets)
    fmt = JsonFormatter()
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "app.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    stream = logging.StreamHandler()
    for h in (file_handler, stream):
        h.setFormatter(fmt)
        h.addFilter(redactor)
        root.addHandler(h)
    for noisy in ("httpx", "httpcore", "apscheduler.executors.default", "websockets"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
