"""Clarification flow: when confidence is low, the assistant asks a question before acting."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Numeric, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, enum_check
from app.db.enums import ClarificationReason, ClarificationStatus


class Clarification(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One 'I'm not sure, did you mean...?' exchange: trigger turn -> question turn -> answer turn."""
    __tablename__ = "clarifications"

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trigger_turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)    # user turn with low confidence
    question_turn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)   # assistant's question
    # NULL = the user's answer has not arrived yet (state is also tracked by `status`).
    resolved_by_turn_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True, index=True)
    # NULL only for non-STT reasons (ambiguous intent); enforced by a CHECK below.
    stt_result_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("stt_results.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)  # observed score
    threshold: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)   # threshold at that moment
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=ClarificationStatus.PENDING.value)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # Composite FKs: all three turns must belong to THIS conversation (DB-enforced).
        ForeignKeyConstraint(["trigger_turn_id", "conversation_id"], ["turns.id", "turns.conversation_id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["question_turn_id", "conversation_id"], ["turns.id", "turns.conversation_id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["resolved_by_turn_id", "conversation_id"], ["turns.id", "turns.conversation_id"], ondelete="CASCADE"),
        UniqueConstraint("trigger_turn_id"),
        UniqueConstraint("question_turn_id"),
        CheckConstraint(enum_check("reason", ClarificationReason), name="reason_valid"),
        CheckConstraint(enum_check("status", ClarificationStatus), name="status_valid"),
        CheckConstraint("confidence BETWEEN 0 AND 1 AND threshold BETWEEN 0 AND 1", name="scores_range"),
        CheckConstraint("confidence < threshold", name="triggered_below_threshold"),
        CheckConstraint("trigger_turn_id <> question_turn_id", name="distinct_turns"),
        # Lifecycle: closed_at set iff not pending; resolved_by_turn_id set iff resolved.
        CheckConstraint("(status = 'pending') = (closed_at IS NULL)", name="closed_iff_not_pending"),
        CheckConstraint("(status = 'resolved') = (resolved_by_turn_id IS NOT NULL)", name="answer_iff_resolved"),
        CheckConstraint("reason = 'ambiguous_intent' OR stt_result_id IS NOT NULL", name="stt_reason_needs_result"),
    )
