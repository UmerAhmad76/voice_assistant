"""The background worker: claims jobs from Postgres, runs them, and decides retry vs fail.
Design rules: (1) no DB transaction is held while calling third parties; (2) every post-claim write is fenced by the
lease; (3) transient failures retry with exponential backoff up to max_attempts, permanent ones fail at once;
(4) a job whose worker died is recovered when its lease expires."""
import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from uuid import UUID, uuid4

from app.core.config import Settings
from app.core.metrics import JOB_DURATION, JOBS_PROCESSED
from app.db.enums import JobKind, JobStatus, RunStatus
from app.ml.types import ProviderError, ReplyGenerator
from app.repositories import evaluation as eval_repo
from app.repositories import jobs as jobs_repo
from app.services.eval_runner import process_eval_run
from app.services.job_errors import LeaseLost, PermanentFailure
from app.services.pipeline import AudioTurnPipeline
from app.storage.base import AudioStorage
from app.worker.maintenance import run_maintenance

logger = logging.getLogger("app.worker")
MAX_BACKOFF_S = 300


class Worker:
    def __init__(self, session_factory: Callable, storage: AudioStorage, settings: Settings,
                 worker_id: str | None = None, replier: ReplyGenerator | None = None) -> None:
        self.session_factory, self.storage, self.s = session_factory, storage, settings
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:6]}"
        self.pipeline = AudioTurnPipeline(session_factory, storage, settings, replier)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    # ----------------------------------------------------------------- one job
    def run_once(self) -> bool:
        """Claim and fully process at most one job. Returns False when the queue had nothing due."""
        with self.session_factory() as db:
            job = jobs_repo.claim_next(db, self.worker_id)
            if job is None:
                return False
            job_id, kind, attempts, max_attempts, run_id = job.id, job.kind, job.attempts, job.max_attempts, job.eval_run_id
            db.commit()   # the claim is durable BEFORE any slow work starts
        self._execute(job_id, kind, attempts, max_attempts, run_id)
        return True

    def _execute(self, job_id: UUID, kind: str, attempts: int, max_attempts: int, run_id: UUID | None) -> None:
        started, outcome = time.perf_counter(), JobStatus.SUCCEEDED.value
        code: str | None = None
        try:
            if kind == JobKind.PROCESS_AUDIO_TURN.value:
                self.pipeline.run(job_id, self.worker_id)
            else:
                process_eval_run(self.session_factory, self.storage, self.s, job_id, self.worker_id)
        except LeaseLost:
            outcome = "lease_lost"
            logger.warning("job.lease_lost", extra={"fields": {"job_id": str(job_id)}})
        except PermanentFailure as exc:
            outcome, code = "failed", exc.code
            self._fail(job_id, kind, run_id, exc.code)
        except ProviderError as exc:
            code = exc.code
            outcome = self._retry_or_fail(job_id, kind, run_id, attempts, max_attempts, exc.code) if exc.transient \
                else (self._fail(job_id, kind, run_id, exc.code) or "failed")
        except Exception:   # a bug: keep the stack, retry a bounded number of times
            code = "INTERNAL_ERROR"
            logger.error("job.crashed", extra={"fields": {"job_id": str(job_id), "kind": kind}}, exc_info=True)
            outcome = self._retry_or_fail(job_id, kind, run_id, attempts, max_attempts, code)
        finally:
            duration = time.perf_counter() - started
            JOBS_PROCESSED.labels(kind, outcome).inc()
            JOB_DURATION.labels(kind).observe(duration)
            logger.info("job.finished", extra={"fields": {"job_id": str(job_id), "kind": kind, "outcome": outcome,
                                                          "attempt": attempts, "error_code": code,
                                                          "duration_ms": round(duration * 1000, 1)}})

    def _retry_or_fail(self, job_id: UUID, kind: str, run_id: UUID | None, attempts: int, max_attempts: int, code: str) -> str:
        if attempts >= max_attempts:
            self._fail(job_id, kind, run_id, code)
            return "failed"
        delay = min(MAX_BACKOFF_S, self.s.job_backoff_base_s * 2 ** (attempts - 1))
        with self.session_factory() as db:
            ok = jobs_repo.requeue(db, job_id, self.worker_id, code, delay)
            db.commit()
        return "retried" if ok else "lease_lost"

    def _fail(self, job_id: UUID, kind: str, run_id: UUID | None, code: str) -> None:
        with self.session_factory() as db:
            if jobs_repo.finish_failed(db, job_id, self.worker_id, code) and kind == JobKind.EVAL_RUN.value and run_id:
                eval_repo.finish_run(db, run_id, RunStatus.FAILED)   # the run must not stay 'running' forever
            db.commit()

    # ----------------------------------------------------------------- recovery
    def recover_stale(self) -> int:
        with self.session_factory() as db:
            rows = jobs_repo.recover_stale(db, self.s.job_lease_seconds)
            for j in rows:
                if j.status == JobStatus.FAILED.value and j.kind == JobKind.EVAL_RUN.value and j.eval_run_id:
                    eval_repo.finish_run(db, j.eval_run_id, RunStatus.FAILED)
            db.commit()
            n = len(rows)
        if n:
            logger.warning("worker.recovered_stale_jobs", extra={"fields": {"count": n}})
        return n

    # ----------------------------------------------------------------- loop
    def run_forever(self) -> None:
        logger.info("worker.started", extra={"fields": {"worker_id": self.worker_id}})
        last_recover = last_maintenance = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            try:
                if now - last_recover >= 30:
                    self.recover_stale()
                    last_recover = now
                if now - last_maintenance >= self.s.maintenance_interval_s:
                    run_maintenance(self.session_factory, self.storage, self.s)
                    last_maintenance = now
                worked = self.run_once()
            except Exception:   # e.g. database briefly unavailable: back off, do not die
                logger.error("worker.loop_error", exc_info=True)
                worked = False
            if not worked:
                self._stop.wait(self.s.worker_poll_interval_s)
        logger.info("worker.stopped", extra={"fields": {"worker_id": self.worker_id}})
