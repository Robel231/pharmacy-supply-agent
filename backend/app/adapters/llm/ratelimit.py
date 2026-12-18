"""A token bucket per model tier, shared by every model call in the process, so the agent
stays inside the Gemini free tier's requests-per-minute."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class TokenBucket:
    """`rate_per_minute` tokens refill continuously up to `capacity`; `acquire` takes
    one, sleeping until it is available. Clock and sleep are injectable for tests."""

    def __init__(
        self,
        rate_per_minute: float,
        capacity: float | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rate = max(rate_per_minute, 1e-9) / 60.0
        self.capacity = capacity if capacity is not None else max(1.0, rate_per_minute)
        self.tokens = self.capacity
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self._clock()
        self.tokens = min(self.capacity, self.tokens + (now - self._last) * self.rate)
        self._last = now

    def acquire(self) -> float:
        """Take one token; returns the seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                self._refill()
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return waited
                wait = (1.0 - self.tokens) / self.rate
            self._sleep(wait)
            waited += wait


_buckets: dict[str, TokenBucket] = {}
_buckets_lock = threading.Lock()


def shared_bucket(key: str, rate_per_minute: float) -> TokenBucket:
    with _buckets_lock:
        if key not in _buckets:
            _buckets[key] = TokenBucket(rate_per_minute)
        return _buckets[key]
