"""clarifications (low-confidence question/answer flow)

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

NOW = sa.text("now()")
UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    # Needed so clarifications can FK to (turn id, conversation id) pairs.
    # `turns` is still empty at this point in the project, so a plain constraint is safe.
    # On a large live table, build a UNIQUE INDEX CONCURRENTLY first, then attach it.
    op.create_unique_constraint(op.f("uq_turns_id_conversation_id"), "turns", ["id", "conversation_id"])

    op.create_table(
        "clarifications",
        sa.Column("id", UUID, nullable=False),
        sa.Column("conversation_id", UUID, nullable=False),
        sa.Column("trigger_turn_id", UUID, nullable=False),
        sa.Column("question_turn_id", UUID, nullable=False),
        sa.Column("resolved_by_turn_id", UUID, nullable=True),
        sa.Column("stt_result_id", UUID, nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 3), nullable=False),
        sa.Column("threshold", sa.Numeric(4, 3), nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_clarifications")),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], name=op.f("fk_clarifications_conversation_id_conversations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["stt_result_id"], ["stt_results.id"], name=op.f("fk_clarifications_stt_result_id_stt_results"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["trigger_turn_id", "conversation_id"], ["turns.id", "turns.conversation_id"], name=op.f("fk_clarifications_trigger_turn_id_conversation_id_turns"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["question_turn_id", "conversation_id"], ["turns.id", "turns.conversation_id"], name=op.f("fk_clarifications_question_turn_id_conversation_id_turns"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resolved_by_turn_id", "conversation_id"], ["turns.id", "turns.conversation_id"], name=op.f("fk_clarifications_resolved_by_turn_id_conversation_id_turns"), ondelete="CASCADE"),
        sa.UniqueConstraint("trigger_turn_id", name=op.f("uq_clarifications_trigger_turn_id")),
        sa.UniqueConstraint("question_turn_id", name=op.f("uq_clarifications_question_turn_id")),
        sa.CheckConstraint("reason IN ('low_stt_confidence', 'low_language_confidence', 'ambiguous_intent')", name=op.f("ck_clarifications_reason_valid")),
        sa.CheckConstraint("status IN ('pending', 'resolved', 'abandoned')", name=op.f("ck_clarifications_status_valid")),
        sa.CheckConstraint("confidence BETWEEN 0 AND 1 AND threshold BETWEEN 0 AND 1", name=op.f("ck_clarifications_scores_range")),
        sa.CheckConstraint("confidence < threshold", name=op.f("ck_clarifications_triggered_below_threshold")),
        sa.CheckConstraint("trigger_turn_id <> question_turn_id", name=op.f("ck_clarifications_distinct_turns")),
        sa.CheckConstraint("(status = 'pending') = (closed_at IS NULL)", name=op.f("ck_clarifications_closed_iff_not_pending")),
        sa.CheckConstraint("(status = 'resolved') = (resolved_by_turn_id IS NOT NULL)", name=op.f("ck_clarifications_answer_iff_resolved")),
        sa.CheckConstraint("reason = 'ambiguous_intent' OR stt_result_id IS NOT NULL", name=op.f("ck_clarifications_stt_reason_needs_result")),
    )
    op.create_index(op.f("ix_clarifications_conversation_id"), "clarifications", ["conversation_id"])
    op.create_index(op.f("ix_clarifications_resolved_by_turn_id"), "clarifications", ["resolved_by_turn_id"])
    op.create_index(op.f("ix_clarifications_stt_result_id"), "clarifications", ["stt_result_id"])


def downgrade() -> None:
    op.drop_table("clarifications")
    op.drop_constraint(op.f("uq_turns_id_conversation_id"), "turns", type_="unique")
