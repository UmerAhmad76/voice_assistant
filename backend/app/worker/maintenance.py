"""Periodic housekeeping. Every purge deletes in BATCHES (never one giant DELETE that locks a hot table) and
each batch commits on its own, so it is safe to run while the API is serving traffic."""
import logging
import time
from collections.abc import Callable

from sqlalchemy import select, text

from app.core.config import Settings
from app.db.models import AudioAsset
from app.storage.base import AudioStorage

logger = logging.getLogger("app.maintenance")
BATCH = 1000


def _purge(session_factory: Callable, sql: str, params: dict) -> int:
    total = 0
    while True:
        with session_factory() as db:
            n = db.execute(text(sql), {**params, "n": BATCH}).rowcount
            db.commit()
        total += n
        if n < BATCH:
            return total


def purge_expired_idempotency_keys(session_factory: Callable) -> int:
    return _purge(session_factory, """DELETE FROM idempotency_keys WHERE ctid IN (
        SELECT ctid FROM idempotency_keys WHERE expires_at <= now() LIMIT :n)""", {})


def purge_dead_refresh_tokens(session_factory: Callable, retention_days: int = 7) -> int:
    """Expired or revoked tokens are kept a few days (replay detection needs them), then removed."""
    return _purge(session_factory, """DELETE FROM refresh_tokens WHERE ctid IN (
        SELECT ctid FROM refresh_tokens
        WHERE expires_at < now() - make_interval(days => :d) OR revoked_at < now() - make_interval(days => :d)
        LIMIT :n)""", {"d": retention_days})


def purge_finished_jobs(session_factory: Callable, retention_days: int) -> int:
    return _purge(session_factory, """DELETE FROM jobs WHERE ctid IN (
        SELECT ctid FROM jobs WHERE finished_at < now() - make_interval(days => :d) LIMIT :n)""", {"d": retention_days})


def purge_orphan_audio(session_factory: Callable, storage: AudioStorage, grace_seconds: int = 3600) -> int:
    """Delete stored files that no audio_assets row points at (left behind by a crash between 'file written' and
    'row committed'). Files younger than the grace period are skipped: their row may still be mid-commit."""
    cutoff = time.time() - grace_seconds
    old_keys = [k for k, mtime in storage.iter_keys() if mtime < cutoff]
    removed = 0
    for i in range(0, len(old_keys), 500):
        chunk = old_keys[i:i + 500]
        uris = {f"local://{k}": k for k in chunk}
        with session_factory() as db:
            referenced = set(db.scalars(select(AudioAsset.storage_uri).where(AudioAsset.storage_uri.in_(list(uris)))))
        for uri, key in uris.items():
            if uri not in referenced:
                storage.delete(key)
                removed += 1
    return removed


def run_maintenance(session_factory: Callable, storage: AudioStorage, settings: Settings) -> dict[str, int]:
    results: dict[str, int] = {}
    tasks = {
        "idempotency_keys_purged": lambda: purge_expired_idempotency_keys(session_factory),
        "refresh_tokens_purged": lambda: purge_dead_refresh_tokens(session_factory),
        "jobs_purged": lambda: purge_finished_jobs(session_factory, settings.job_retention_days),
        "orphan_audio_removed": lambda: purge_orphan_audio(session_factory, storage),
    }
    for name, task in tasks.items():
        try:
            results[name] = task()
        except Exception:   # one failing task must not stop the others
            logger.error("maintenance.task_failed", extra={"fields": {"task": name}}, exc_info=True)
            results[name] = -1
    logger.info("maintenance.completed", extra={"fields": results})
    return results
