"""RED metrics for HTTP: Rate and Errors (counter by route/status) and Duration (histogram)."""
from prometheus_client import Counter, Histogram

# `route` is the route TEMPLATE (/conversations/{id}), never the raw path: keeps cardinality bounded.
HTTP_REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_DURATION = Histogram(
    "http_request_duration_seconds", "HTTP request duration", ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

# --- ML providers and background jobs (labels are small fixed sets: no user data, bounded cardinality) ---
PROVIDER_CALLS = Counter("ml_provider_calls_total", "Calls to ML providers", ["kind", "provider", "outcome"])
PROVIDER_DURATION = Histogram("ml_provider_call_duration_seconds", "ML provider call duration", ["kind", "provider"],
                              buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60))
JOBS_PROCESSED = Counter("jobs_processed_total", "Background jobs finished by outcome", ["kind", "outcome"])
JOB_DURATION = Histogram("job_duration_seconds", "Background job wall time", ["kind"],
                         buckets=(0.1, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300))
