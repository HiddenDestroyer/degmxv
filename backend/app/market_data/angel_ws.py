"""Optional Angel One SmartAPI WebSocket v2 stream for a small shortlist.

Used only for shortlisted symbols (default <= 10) so the scanner can react
between REST polls. Mode 1 (LTP) packets are parsed; anything unexpected is
ignored. On disconnect the thread reconnects with exponential backoff, and the
REST poller remains the source of truth, so a dead stream only means slower
updates - never fabricated prices.

Packet layout (little-endian, SmartAPI WebSocket2 docs):
  [0] subscription mode (u8) [1] exchange type (u8) [2:27] token (null-padded)
  [27:35] sequence number (i64) [35:43] exchange timestamp ms (i64)
  [43:51] last traded price in paise (i64)
"""
from __future__ import annotations

import json
import logging
import ssl
import struct
import threading
import time
from datetime import datetime

from app.config import IST
from app.market_data.base import DataKind, Instrument, Quote
from app.utils.ratelimit import backoff_delays

log = logging.getLogger(__name__)

NSE_CM = 1
MODE_LTP = 1


def parse_ltp_packet(buf: bytes) -> tuple[str, datetime, float] | None:
    if len(buf) < 51:
        return None
    mode, _exch = buf[0], buf[1]
    if mode not in (1, 2, 3):
        return None
    token = buf[2:27].split(b"\x00", 1)[0].decode("ascii", errors="ignore")
    (_seq, ts_ms, ltp_paise) = struct.unpack("<qqq", buf[27:51])
    if ltp_paise <= 0 or ts_ms <= 0:
        return None
    return token, datetime.fromtimestamp(ts_ms / 1000, IST), ltp_paise / 100.0


def subscribe_message(tokens: list[str], action: int = 1) -> str:
    return json.dumps({
        "correlationID": "shortlist01",
        "action": action,
        "params": {"mode": MODE_LTP, "tokenList": [{"exchangeType": NSE_CM, "tokens": tokens}]},
    })


class AngelWebSocketStream:
    def __init__(self, url: str, api_key: str, client_code: str, auth_provider) -> None:
        self.url = url
        self.api_key = api_key
        self.client_code = client_code
        self.auth = auth_provider  # AngelOneProvider (holds jwt + feed token in memory)
        self.instruments: dict[str, Instrument] = {}
        self.quotes: dict[str, Quote] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.connected = False
        self.last_message_at: datetime | None = None
        self.last_error: str | None = None

    def set_shortlist(self, instruments: list[Instrument]) -> None:
        with self._lock:
            self.instruments = {i.token: i for i in instruments[:10] if i.token}
        self._resubscribe = True

    def snapshot(self) -> dict[str, Quote]:
        with self._lock:
            return dict(self.quotes)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="angel-ws", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        from websockets.sync.client import connect

        attempt = 0
        while not self._stop.is_set():
            if not self.instruments:
                time.sleep(2)
                continue
            try:
                self.auth.ensure_session()
                headers = {
                    "Authorization": self.auth.jwt or "",
                    "x-api-key": self.api_key,
                    "x-client-code": self.client_code,
                    "x-feed-token": self.auth.feed_token or "",
                }
                # ping_interval=None: Angel's server does not answer protocol-level pings, so the
                # library's keepalive closed the socket every ~40 s (1011). The documented text
                # "ping" heartbeat below keeps the connection alive instead.
                with connect(self.url, additional_headers=headers, ssl=ssl.create_default_context(),
                             open_timeout=15, close_timeout=3, ping_interval=None) as ws:
                    self.connected, attempt, self._resubscribe = True, 0, False
                    ws.send(subscribe_message(list(self.instruments)))
                    last_ping = time.monotonic()
                    while not self._stop.is_set():
                        if self._resubscribe:
                            ws.send(subscribe_message(list(self.instruments)))
                            self._resubscribe = False
                        if time.monotonic() - last_ping > 25:
                            ws.send("ping")
                            last_ping = time.monotonic()
                        try:
                            msg = ws.recv(timeout=5)
                        except TimeoutError:
                            continue
                        if isinstance(msg, bytes):
                            self._handle(msg)
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("Angel WebSocket disconnected: %s", type(exc).__name__)
            self.connected = False
            delay = backoff_delays(attempt + 1, base=2.0, cap=60.0)[-1]
            attempt = min(attempt + 1, 6)
            self._stop.wait(delay)

    def _handle(self, msg: bytes) -> None:
        parsed = parse_ltp_packet(msg)
        if not parsed:
            return
        token, ts, ltp = parsed
        inst = self.instruments.get(token)
        if not inst:
            return
        now = datetime.now(IST)
        with self._lock:
            prev = self.quotes.get(inst.symbol)
            self.quotes[inst.symbol] = Quote(
                symbol=inst.symbol, ltp=ltp, quote_ts=ts, source="angelone_ws", data_kind=DataKind.LIVE,
                prev_close=prev.prev_close if prev else None, received_at=now,
            )
        self.last_message_at = now
