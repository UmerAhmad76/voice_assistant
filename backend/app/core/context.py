"""Per-request context shared by logs, errors and metrics (one trace_id end to end)."""
from contextvars import ContextVar

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
