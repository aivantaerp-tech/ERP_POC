"""In-process token-bucket rate limiter.

Day-1 implementation: state lives in the API process, so limits apply per replica. With several replicas
(or several uvicorn workers) move the buckets to Redis (e.g. a Lua script doing the same refill/take
atomically, keyed by the same strings) so all replicas share one budget.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict

from app.core.errors import AppError

_MAX_KEYS = 50_000   # bound memory under key-spraying (oldest buckets are evicted)


class TokenBucketLimiter:
    def __init__(self) -> None:
        self._buckets: "OrderedDict[str, tuple[float, float]]" = OrderedDict()   # key -> (tokens, last_ts)
        self._lock = threading.Lock()

    def take(self, key: str, per_minute: int, burst: int | None = None) -> float:
        """Consume one token. Returns 0 when allowed, else the seconds to wait before retrying."""
        if per_minute <= 0:
            return 0.0
        capacity = float(burst or per_minute)
        rate = per_minute / 60.0
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.pop(key, (capacity, now))
            tokens = min(capacity, tokens + (now - last) * rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                wait = 0.0
            else:
                self._buckets[key] = (tokens, now)
                wait = (1.0 - tokens) / rate
            while len(self._buckets) > _MAX_KEYS:
                self._buckets.popitem(last=False)
        return wait

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


limiter = TokenBucketLimiter()


def enforce(key: str, per_minute: int, burst: int | None = None) -> None:
    """Raise 429 RATE_LIMITED (with Retry-After) when the bucket for `key` is empty."""
    wait = limiter.take(key, per_minute, burst)
    if wait > 0:
        raise AppError(429, "RATE_LIMITED", "Too many requests, slow down",
                       {"retry_after_seconds": math.ceil(wait)}, headers={"Retry-After": str(math.ceil(wait))})
