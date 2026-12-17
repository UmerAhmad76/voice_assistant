"""Every provider call goes through here: hard timeout, error classification, metrics, structured log."""
import logging
import time
from threading import BoundedSemaphore
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import TypeVar

from app.core.metrics import PROVIDER_CALLS, PROVIDER_DURATION
from app.ml.types import ProviderError, ProviderTimeout, ProviderUnavailable

logger = logging.getLogger("app.ml")
T = TypeVar("T")
# NOTE: a Python thread cannot be killed. On timeout we stop WAITING; the straggler finishes in the background.
# The pool is bounded so runaway calls cannot exhaust the process.
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ml-call")
_slots = BoundedSemaphore(8)


def call_provider(kind: str, provider: str, fn: Callable[..., T], *args, timeout: float, **kwargs) -> tuple[T, int]:
    """Returns (result, latency_ms). Raises ProviderError subclasses only."""
    started = time.perf_counter()
    outcome = "ok"
    try:
        if not _slots.acquire(blocking=False):
            raise ProviderUnavailable("Provider capacity is temporarily exhausted")
        try:
            future = _pool.submit(fn, *args, **kwargs)
        except BaseException:
            _slots.release()
            raise
        future.add_done_callback(lambda _: _slots.release())
        try:
            return future.result(timeout=timeout), int((time.perf_counter() - started) * 1000)
        except FutureTimeout as exc:
            future.cancel()
            outcome = "timeout"
            raise ProviderTimeout(f"{kind} provider '{provider}' exceeded {timeout}s") from exc
    except ProviderError as exc:
        outcome = outcome if outcome != "ok" else ("rejected" if not exc.transient else "unavailable")
        raise
    except Exception as exc:   # a bug or crash inside provider code: bounded retries, full stack in the log
        outcome = "error"
        logger.error("ml.provider_crashed", extra={"fields": {"kind": kind, "provider": provider}}, exc_info=True)
        raise ProviderUnavailable(f"{kind} provider '{provider}' crashed") from exc
    finally:
        elapsed = time.perf_counter() - started
        PROVIDER_CALLS.labels(kind, provider, outcome).inc()
        PROVIDER_DURATION.labels(kind, provider).observe(elapsed)
        logger.info("ml.provider_called", extra={"fields": {"kind": kind, "provider": provider, "outcome": outcome,
                                                            "duration_ms": round(elapsed * 1000, 1)}})
