"""Small in-memory sliding-window limiter (per key, e.g. client IP).
LIMITATION: state is per-process. With several workers/instances the effective limit multiplies;
move to Redis when scaling out. The per-ACCOUNT lockout lives in the DB, so it is shared."""
import threading
import time
from collections import defaultdict, deque

from app.core.errors import RateLimitedError


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: int = 60) -> None:
        self.limit, self.window = limit, window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._last_sweep = 0.0

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._last_sweep >= self.window:
                self._hits = defaultdict(deque, {k: h for k, h in self._hits.items() if h and now - h[-1] < self.window})
                self._last_sweep = now
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, int(self.window - (now - hits[0])))
                raise RateLimitedError("Too many requests, try again later",
                                       headers={"Retry-After": str(retry_after)})
            hits.append(now)
