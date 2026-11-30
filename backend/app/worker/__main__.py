"""Run the worker:   python -m app.worker
Handles SIGTERM/SIGINT gracefully: the current job finishes, then the process exits."""
import signal

from prometheus_client import start_http_server

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_sessionmaker
from app.storage.local import get_storage
from app.worker.runner import Worker


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port)   # the worker is its own process => its own /metrics
    worker = Worker(get_sessionmaker(), get_storage(), settings)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: worker.stop())
    worker.run_forever()


if __name__ == "__main__":
    main()
