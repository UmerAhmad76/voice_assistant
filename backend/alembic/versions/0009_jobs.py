"""jobs (Postgres-backed background queue)

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", UUID, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("conversation_id", UUID, nullable=True),
        sa.Column("audio_asset_id", UUID, nullable=True),
        sa.Column("language_hint", sa.Text(), nullable=True),
        sa.Column("eval_run_id", UUID, nullable=True),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.SmallInteger(), server_default="3", nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("user_turn_id", UUID, nullable=True),
        sa.Column("assistant_turn_id", UUID, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_jobs_user_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], name=op.f("fk_jobs_conversation_id_conversations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["audio_asset_id"], ["audio_assets.id"], name=op.f("fk_jobs_audio_asset_id_audio_assets"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["language_hint"], ["languages.code"], name=op.f("fk_jobs_language_hint_languages"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["eval_run_id"], ["eval_runs.id"], name=op.f("fk_jobs_eval_run_id_eval_runs"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_turn_id"], ["turns.id"], name=op.f("fk_jobs_user_turn_id_turns"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assistant_turn_id"], ["turns.id"], name=op.f("fk_jobs_assistant_turn_id_turns"), ondelete="SET NULL"),
        sa.CheckConstraint("kind IN ('process_audio_turn', 'eval_run')", name=op.f("ck_jobs_kind_valid")),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name=op.f("ck_jobs_status_valid")),
        sa.CheckConstraint("max_attempts >= 1 AND attempts >= 0 AND attempts <= max_attempts", name=op.f("ck_jobs_attempts_range")),
        sa.CheckConstraint("(status = 'running') = (locked_at IS NOT NULL)", name=op.f("ck_jobs_running_iff_locked")),
        sa.CheckConstraint("(locked_at IS NULL) = (locked_by IS NULL)", name=op.f("ck_jobs_lease_complete")),
        sa.CheckConstraint("(status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL)", name=op.f("ck_jobs_finished_iff_done")),
        sa.CheckConstraint(
            "(kind = 'process_audio_turn' AND conversation_id IS NOT NULL AND audio_asset_id IS NOT NULL "
            "AND eval_run_id IS NULL) OR "
            "(kind = 'eval_run' AND eval_run_id IS NOT NULL AND conversation_id IS NULL AND audio_asset_id IS NULL)",
            name=op.f("ck_jobs_kind_shape")),
    )
    # The table is brand new (empty), so plain CREATE INDEX is safe here.
    op.create_index(op.f("ix_jobs_user_id"), "jobs", ["user_id"])
    op.create_index(op.f("ix_jobs_conversation_id"), "jobs", ["conversation_id"])
    op.create_index(op.f("ix_jobs_audio_asset_id"), "jobs", ["audio_asset_id"])
    op.create_index(op.f("ix_jobs_eval_run_id"), "jobs", ["eval_run_id"])
    op.create_index(op.f("ix_jobs_user_turn_id"), "jobs", ["user_turn_id"])
    op.create_index(op.f("ix_jobs_assistant_turn_id"), "jobs", ["assistant_turn_id"])
    op.create_index("ix_jobs_queued_run_after", "jobs", ["run_after", "id"], postgresql_where=sa.text("status = 'queued'"))
    op.create_index("ix_jobs_running_locked_at", "jobs", ["locked_at"], postgresql_where=sa.text("status = 'running'"))
    op.create_index("ix_jobs_finished_at", "jobs", ["finished_at"], postgresql_where=sa.text("finished_at IS NOT NULL"))


def downgrade() -> None:
    op.drop_table("jobs")
