"""Evaluation: STT benchmarking (WER/CER on labelled datasets) and TTS MOS ratings."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Integer, Numeric, SmallInteger, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import Domain, LanguageProfile, MosDimension, RunStatus, Script


class EvalDataset(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A named, labelled set of audio clips used to benchmark STT models."""
    __tablename__ = "eval_datasets"

    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("name"),
        CheckConstraint(enum_check("domain", Domain), name="domain_valid"),
    )


class EvalSample(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One clip + its human-written reference transcript (the ground truth for WER)."""
    __tablename__ = "eval_samples"

    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("eval_datasets.id", ondelete="CASCADE"), nullable=False)
    audio_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("audio_assets.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    reference_text: Mapped[str] = mapped_column(Text, nullable=False)
    reference_script: Mapped[str] = mapped_column(Text, nullable=False)   # Urdu WER depends on script/normalization
    language_profile: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "audio_asset_id"),
        UniqueConstraint("id", "dataset_id"),  # target for eval_results composite FK
        CheckConstraint(enum_check("reference_script", Script), name="script_valid"),
        CheckConstraint(enum_check("language_profile", LanguageProfile), name="profile_valid"),
        CheckConstraint("length(btrim(reference_text)) > 0", name="reference_not_blank"),
    )


class EvalRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One execution of one STT model over one dataset."""
    __tablename__ = "eval_runs"

    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("eval_datasets.id", ondelete="RESTRICT"), nullable=False, index=True)
    model_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    model_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="stt")
    # Text normalization recipe used before scoring (e.g. 'urdu-v1'); results are only comparable per recipe.
    normalization: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=RunStatus.RUNNING.value)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)

    __table_args__ = (
        ForeignKeyConstraint(["model_id", "model_kind"], ["ai_models.id", "ai_models.kind"], ondelete="RESTRICT"),
        UniqueConstraint("id", "dataset_id"),  # target for eval_results composite FK
        CheckConstraint("model_kind = 'stt'", name="model_kind_is_stt"),
        CheckConstraint(enum_check("status", RunStatus), name="status_valid"),
        # finished_at is set iff the run is no longer running.
        CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="finished_iff_not_running"),
        CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="finished_after_started"),
    )


class EvalResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Score of one sample in one run. Raw edit counts are stored so corpus WER is computed correctly."""
    __tablename__ = "eval_results"

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    sample_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    # Same dataset_id in both composite FKs => sample and run must belong to the same dataset.
    dataset_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    hypothesis_text: Mapped[str] = mapped_column(Text, nullable=False)
    ref_words: Mapped[int] = mapped_column(Integer, nullable=False)
    substitutions: Mapped[int] = mapped_column(Integer, nullable=False)
    deletions: Mapped[int] = mapped_column(Integer, nullable=False)
    insertions: Mapped[int] = mapped_column(Integer, nullable=False)
    wer: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False)   # can exceed 1.0 (many insertions)
    cer: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(["run_id", "dataset_id"], ["eval_runs.id", "eval_runs.dataset_id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["sample_id", "dataset_id"], ["eval_samples.id", "eval_samples.dataset_id"], ondelete="RESTRICT"),
        UniqueConstraint("run_id", "sample_id"),  # one score per sample per run
        CheckConstraint("ref_words >= 1", name="ref_words_positive"),
        CheckConstraint("substitutions >= 0 AND deletions >= 0 AND insertions >= 0", name="edits_non_negative"),
        CheckConstraint("wer >= 0 AND cer >= 0", name="rates_non_negative"),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
    )


class MosRating(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A human rater's 1-5 Mean Opinion Score for one TTS output on one quality dimension."""
    __tablename__ = "mos_ratings"

    tts_output_id: Mapped[UUID] = mapped_column(ForeignKey("tts_outputs.id", ondelete="CASCADE"), nullable=False)
    rater_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    dimension: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)  # NULL = rater left no comment

    __table_args__ = (
        UniqueConstraint("tts_output_id", "rater_id", "dimension"),  # one vote per rater per dimension
        CheckConstraint(enum_check("dimension", MosDimension), name="dimension_valid"),
        CheckConstraint("score BETWEEN 1 AND 5", name="score_range"),
    )
