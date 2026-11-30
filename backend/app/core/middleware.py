"""One ASGI middleware: trace id in/out, request log line, RED metrics, last-resort 500 handler."""
import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.context import trace_id_var
from app.core.errors import error_body
from app.core.metrics import HTTP_DURATION, HTTP_REQUESTS

logger = logging.getLogger("app.http")

# W3C traceparent: version-traceid(32 hex)-spanid(16 hex)-flags
_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")
_NOISY_PATHS = {"/health/live", "/health/ready", "/metrics"}  # probes: log at debug when healthy


def _trace_id_from(headers: Headers) -> str:
    match = _TRACEPARENT.match(headers.get("traceparent", ""))
    if match and match.group(1) != "0" * 32:
        return match.group(1)
    return uuid4().hex


class ObservabilityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        trace_id = _trace_id_from(Headers(scope=scope))
        token = trace_id_var.set(trace_id)
        started_at = time.perf_counter()
        status, response_started = 500, False

        async def send_with_trace(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status, response_started = message["status"], True
                MutableHeaders(scope=message)["X-Trace-Id"] = trace_id  # lets users quote it in bug reports
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace)
        except Exception:
            # Last resort for bugs nobody planned for: log with stack, return a generic body (no internals).
            logger.exception("request.unhandled_exception",
                             extra={"fields": {"method": scope["method"], "path": scope["path"]}})
            if not response_started:
                response = JSONResponse(status_code=500, content=error_body("INTERNAL_ERROR", "Internal server error"))
                await response(scope, receive, send_with_trace)
        finally:
            duration = time.perf_counter() - started_at
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            HTTP_REQUESTS.labels(scope["method"], route, str(status)).inc()
            HTTP_DURATION.labels(scope["method"], route).observe(duration)
            level = logging.WARNING if status >= 500 else logging.INFO
            if scope["path"] in _NOISY_PATHS and status < 400:
                level = logging.DEBUG
            # Path only, never the query string: it may carry tokens.
            logger.log(level, "request.completed", extra={"fields": {
                "method": scope["method"], "path": scope["path"], "route": route,
                "status": status, "duration_ms": round(duration * 1000, 2),
            }})
            trace_id_var.reset(token)
