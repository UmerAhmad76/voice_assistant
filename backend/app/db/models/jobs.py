"""Background jobs: a Postgres table used as the queue (claimed with FOR UPDATE SKIP LOCKED)."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, SmallInteger, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import JobKind, JobStatus


class Job(UUIDPrimaryKeyMixin, Base):
    """One unit of background work. Which columns are set depends on `kind` (enforced by a CHECK):
    process_audio_turn -> conversation_id + audio_asset_id ; eval_run -> eval_run_id."""
    __tablename__ = "jobs"

    kind: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id: Mapped[UUID | None] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True)
    audio_asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("audio_assets.id", ondelete="RESTRICT"), nullable=True, index=True)
    language_hint: Mapped[str | None] = mapped_column(ForeignKey("languages.code", ondelete="RESTRICT"), nullable=True)
    eval_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=True, index=True)

    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=JobStatus.QUEUED.value)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="3")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # Lease: set while a worker holds the job. A stale lease means the worker died; the job is re-queued.
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)   # short stable code, never raw provider text (PII)

    user_turn_id: Mapped[UUID | None] = mapped_column(ForeignKey("turns.id", ondelete="SET NULL"), nullable=True, index=True)
    assistant_turn_id: Mapped[UUID | None] = mapped_column(ForeignKey("turns.id", ondelete="SET NULL"), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(enum_check("kind", JobKind), name="kind_valid"),
        CheckConstraint(enum_check("status", JobStatus), name="status_valid"),
        CheckConstraint("max_attempts >= 1 AND attempts >= 0 AND attempts <= max_attempts", name="attempts_range"),
        CheckConstraint("(status = 'running') = (locked_at IS NOT NULL)", name="running_iff_locked"),
        CheckConstraint("(locked_at IS NULL) = (locked_by IS NULL)", name="lease_complete"),
        CheckConstraint("(status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL)", name="finished_iff_done"),
        CheckConstraint(
            "(kind = 'process_audio_turn' AND conversation_id IS NOT NULL AND audio_asset_id IS NOT NULL "
            "AND eval_run_id IS NULL) OR "
            "(kind = 'eval_run' AND eval_run_id IS NOT NULL AND conversation_id IS NULL AND audio_asset_id IS NULL)",
            name="kind_shape"),
        # Hot path: "next queued job that is due" and "running jobs with a stale lease".
        Index("ix_jobs_queued_run_after", "run_after", "id", postgresql_where=text("status = 'queued'")),
        Index("ix_jobs_running_locked_at", "locked_at", postgresql_where=text("status = 'running'")),
        Index("ix_jobs_finished_at", "finished_at", postgresql_where=text("finished_at IS NOT NULL")),
    )
