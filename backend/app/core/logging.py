"""Structured JSON logging with trace_id on every line and secret redaction at the logger."""
import json
import logging
import sys
from datetime import datetime, timezone

from app.core.config import Settings
from app.core.context import trace_id_var

# Keys whose values must never reach logs, however deeply nested.
REDACT_KEYS = {"password", "password_hash", "token", "access_token", "refresh_token",
               "authorization", "cookie", "secret", "api_key"}


def _redact(value):
    if isinstance(value, dict):
        return {k: "[REDACTED]" if str(k).lower() in REDACT_KEYS else _redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(v) for v in value]
    return value


def redact(value):
    """Public helper: also used to hide secrets inside model configs returned by the API."""
    return _redact(value)


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, version: str, environment: str) -> None:
        super().__init__()
        self._static = {"service": service, "version": version, "environment": environment}

    def format(self, record: logging.LogRecord) -> str:
        core = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": "warn" if record.levelname == "WARNING" else record.levelname.lower(),
            "event": record.getMessage(),   # short past-tense name, e.g. "request.completed"
            "trace_id": trace_id_var.get(),
            **self._static,
        }
        extra = _redact(getattr(record, "fields", None) or {})
        payload = {**extra, **core}          # core keys always win over caller fields
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(settings.service_name, settings.service_version, settings.app_env))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level.upper())
    # Our middleware emits one structured line per request; silence uvicorn's plain-text access log.
    logging.getLogger("uvicorn.access").disabled = True
    # Route uvicorn's own lifecycle lines through our JSON handler too (no plain-text lines in the stream).
    for name in ("uvicorn", "uvicorn.error"):
        uv = logging.getLogger(name)
        uv.handlers.clear()
        uv.propagate = True
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
