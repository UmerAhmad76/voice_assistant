"""Queue SQL. Claiming uses FOR UPDATE SKIP LOCKED (many workers never block each other or double-claim).
Every state change after a claim is FENCED by (status='running' AND locked_by=worker): a worker whose lease
was taken over cannot overwrite the new owner's result."""
from datetime import timedelta
from uuid import UUID

from sqlalchemy import case, func, select, tuple_, update
from sqlalchemy.orm import Session, aliased

from app.db.enums import JobKind, JobStatus
from app.db.models import Job


def add_audio_turn(db: Session, *, user_id: UUID, conversation_id: UUID, audio_asset_id: UUID,
                   language_hint: str | None, max_attempts: int) -> Job:
    job = Job(kind=JobKind.PROCESS_AUDIO_TURN.value, user_id=user_id, conversation_id=conversation_id,
              audio_asset_id=audio_asset_id, language_hint=language_hint, max_attempts=max_attempts)
    db.add(job)
    db.flush()
    db.refresh(job)
    return job


def add_eval_run(db: Session, *, user_id: UUID, eval_run_id: UUID, max_attempts: int) -> Job:
    job = Job(kind=JobKind.EVAL_RUN.value, user_id=user_id, eval_run_id=eval_run_id, max_attempts=max_attempts)
    db.add(job)
    db.flush()
    db.refresh(job)
    return job


def get(db: Session, job_id: UUID, *, owner_id: UUID | None = None) -> Job | None:
    stmt = select(Job).where(Job.id == job_id)
    if owner_id is not None:
        stmt = stmt.where(Job.user_id == owner_id)
    return db.scalar(stmt)


def count_open_for_user(db: Session, user_id: UUID) -> int:
    return db.scalar(select(func.count()).select_from(Job).where(
        Job.user_id == user_id, Job.status.in_((JobStatus.QUEUED.value, JobStatus.RUNNING.value))))


def claim_next(db: Session, worker_id: str) -> Job | None:
    """Pick the oldest due job and mark it running (attempts+1). Jobs of ONE conversation run strictly one at a
    time and in creation order (an older unfinished job in the same conversation blocks the newer one)."""
    older = aliased(Job)
    blocked = (select(older.id).where(
        older.conversation_id == Job.conversation_id,
        older.status.in_((JobStatus.QUEUED.value, JobStatus.RUNNING.value)),
        tuple_(older.created_at, older.id) < tuple_(Job.created_at, Job.id)).exists())
    job_id = db.scalar(select(Job.id)
                       .where(Job.status == JobStatus.QUEUED.value, Job.run_after <= func.now(), ~blocked)
                       .order_by(Job.run_after, Job.id).limit(1).with_for_update(skip_locked=True))
    if job_id is None:
        return None
    return db.scalar(update(Job).where(Job.id == job_id).values(
        status=JobStatus.RUNNING.value, locked_at=func.now(), locked_by=worker_id, attempts=Job.attempts + 1)
        .returning(Job).execution_options(synchronize_session=False))


def _mine(job_id: UUID, worker_id: str):
    return (Job.id == job_id, Job.status == JobStatus.RUNNING.value, Job.locked_by == worker_id)


def lock_mine(db: Session, job_id: UUID, worker_id: str) -> Job | None:
    """Re-verify we still own the lease AND take the row lock for the rest of this transaction."""
    return db.scalar(select(Job).where(*_mine(job_id, worker_id)).with_for_update())


def heartbeat(db: Session, job_id: UUID, worker_id: str) -> bool:
    return db.execute(update(Job).where(*_mine(job_id, worker_id)).values(locked_at=func.now())).rowcount == 1


def finish_succeeded(db: Session, job_id: UUID, worker_id: str, *, user_turn_id: UUID | None = None,
                     assistant_turn_id: UUID | None = None) -> bool:
    return db.execute(update(Job).where(*_mine(job_id, worker_id)).values(
        status=JobStatus.SUCCEEDED.value, finished_at=func.now(), locked_at=None, locked_by=None, error_code=None,
        user_turn_id=user_turn_id, assistant_turn_id=assistant_turn_id)).rowcount == 1


def finish_failed(db: Session, job_id: UUID, worker_id: str, error_code: str) -> bool:
    return db.execute(update(Job).where(*_mine(job_id, worker_id)).values(
        status=JobStatus.FAILED.value, finished_at=func.now(), locked_at=None, locked_by=None,
        error_code=error_code)).rowcount == 1


def requeue(db: Session, job_id: UUID, worker_id: str, error_code: str, delay_seconds: int) -> bool:
    return db.execute(update(Job).where(*_mine(job_id, worker_id)).values(
        status=JobStatus.QUEUED.value, locked_at=None, locked_by=None, error_code=error_code,
        run_after=func.now() + timedelta(seconds=delay_seconds))).rowcount == 1


def recover_stale(db: Session, lease_seconds: int) -> list[Job]:
    """Jobs 'running' past their lease belong to a dead worker: re-queue them, or fail them if out of attempts."""
    exhausted = Job.attempts >= Job.max_attempts
    return list(db.scalars(update(Job).where(
        Job.status == JobStatus.RUNNING.value, Job.locked_at < func.now() - timedelta(seconds=lease_seconds)
    ).values(
        status=case((exhausted, JobStatus.FAILED.value), else_=JobStatus.QUEUED.value),
        finished_at=case((exhausted, func.now()), else_=None),
        locked_at=None, locked_by=None, error_code="LEASE_EXPIRED", run_after=func.now(),
    ).returning(Job).execution_options(synchronize_session=False)))
