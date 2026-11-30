"""Speech pipeline: STT candidates, code-switch language segments, TTS outputs."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, Numeric, Text,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import Script

CONF = Numeric(4, 3)  # confidence 0.000 .. 1.000 (never float: exact, comparable to thresholds)


class SttResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One STT model's transcript of a user turn. Several models may transcribe the same turn."""
    __tablename__ = "stt_results"

    turn_id: Mapped[UUID] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), nullable=False)
    model_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    # Constant 'stt' + composite FK => DB guarantees model_id really is an STT model.
    model_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="stt")
    transcript: Mapped[str] = mapped_column(Text, nullable=False)
    detected_language_code: Mapped[str] = mapped_column(
        ForeignKey("languages.code", ondelete="RESTRICT"), nullable=False, index=True
    )
    language_confidence: Mapped[Decimal] = mapped_column(CONF, nullable=False)
    stt_confidence: Mapped[Decimal] = mapped_column(CONF, nullable=False)  # drives clarification (0004)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    __table_args__ = (
        ForeignKeyConstraint(["model_id", "model_kind"], ["ai_models.id", "ai_models.kind"], ondelete="RESTRICT"),
        UniqueConstraint("turn_id", "model_id"),  # also indexes turn_id lookups
        CheckConstraint("model_kind = 'stt'", name="model_kind_is_stt"),
        CheckConstraint("language_confidence BETWEEN 0 AND 1", name="language_conf_range"),
        CheckConstraint("stt_confidence BETWEEN 0 AND 1", name="stt_conf_range"),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        # At most ONE selected transcript per turn.
        Index("uq_stt_results_one_selected_per_turn", "turn_id", unique=True, postgresql_where=text("is_selected")),
    )


class LanguageSegment(UUIDPrimaryKeyMixin, Base):
    """A time span of a transcript in one language: this is how code-switching is represented."""
    __tablename__ = "language_segments"

    stt_result_id: Mapped[UUID] = mapped_column(ForeignKey("stt_results.id", ondelete="CASCADE"), nullable=False)
    seg_index: Mapped[int] = mapped_column(Integer, nullable=False)
    language_code: Mapped[str] = mapped_column(ForeignKey("languages.code", ondelete="RESTRICT"), nullable=False, index=True)
    script: Mapped[str] = mapped_column(Text, nullable=False)  # Urdu may be Arabic script or Roman
    text: Mapped[str] = mapped_column(Text, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(CONF, nullable=False)

    __table_args__ = (
        UniqueConstraint("stt_result_id", "seg_index"),
        CheckConstraint(enum_check("script", Script), name="script_valid"),
        CheckConstraint("start_ms >= 0", name="start_non_negative"),
        CheckConstraint("end_ms > start_ms", name="end_after_start"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
    )


class TtsOutput(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Synthesized speech for one assistant turn (exactly one per turn)."""
    __tablename__ = "tts_outputs"

    turn_id: Mapped[UUID] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), nullable=False)
    model_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, index=True)
    model_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="tts")
    audio_asset_id: Mapped[UUID] = mapped_column(ForeignKey("audio_assets.id", ondelete="RESTRICT"), nullable=False, index=True)
    language_code: Mapped[str] = mapped_column(ForeignKey("languages.code", ondelete="RESTRICT"), nullable=False, index=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(["model_id", "model_kind"], ["ai_models.id", "ai_models.kind"], ondelete="RESTRICT"),
        UniqueConstraint("turn_id"),
        CheckConstraint("model_kind = 'tts'", name="model_kind_is_tts"),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
    )
