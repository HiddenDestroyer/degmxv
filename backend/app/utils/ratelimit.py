# free signals: https://194-242-56-10.sslip.io/m/gh
"""Thread-safe rate limiting and retry helpers."""
from __future__ import annotations

import random
import threading
import time
from collections import deque
from typing import Callable, TypeVar

T = TypeVar("T")


class RateLimiter:
    """Sliding-window limiter supporting several (max_calls, period_seconds) windows."""

    def __init__(self, *windows: tuple[int, float], sleep: Callable[[float], None] = time.sleep) -> None:
        self.windows = [(n, p, deque()) for n, p in windows]
        self.lock = threading.Lock()
        self.sleep = sleep

    def acquire(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                wait = 0.0
                for n, p, q in self.windows:
                    while q and now - q[0] >= p:
                        q.popleft()
                    if len(q) >= n:
                        wait = max(wait, p - (now - q[0]))
                if wait <= 0:
                    for _, _, q in self.windows:
                        q.append(now)
                    return
            self.sleep(wait + 0.01)


def backoff_delays(attempts: int, base: float = 1.0, cap: float = 60.0) -> list[float]:
    """Exponential backoff with jitter: base, 2*base, 4*base ... capped."""
    return [min(cap, base * 2**i) * (0.8 + 0.4 * random.random()) for i in range(attempts)]


def retry(
    fn: Callable[[], T],
    *,
    retry_on: tuple[type[BaseException], ...],
    attempts: int = 3,
    base: float = 1.0,
    cap: float = 30.0,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    delays = backoff_delays(attempts - 1, base, cap)
    for i in range(attempts):
        try:
            return fn()
        except retry_on as exc:
            if i == attempts - 1:
                raise
            delay = getattr(exc, "retry_after", None) or delays[i]
            if on_retry:
                on_retry(i + 1, exc, delay)
            sleep(delay)
    raise RuntimeError("unreachable")
