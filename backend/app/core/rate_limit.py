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

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, int(self.window - (now - hits[0])))
                raise RateLimitedError("Too many requests, try again later",
                                       headers={"Retry-After": str(retry_after)})
            hits.append(now)
            if not hits:
                self._hits.pop(key, None)
