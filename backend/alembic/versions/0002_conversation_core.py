"""conversation core (audio_assets, conversations, turns)

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "audio_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storage_uri", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("sample_rate_hz", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audio_assets")),
        sa.UniqueConstraint("storage_uri", name=op.f("uq_audio_assets_storage_uri")),
        sa.UniqueConstraint("sha256", name=op.f("uq_audio_assets_sha256")),
        sa.CheckConstraint("sample_rate_hz > 0", name=op.f("ck_audio_assets_sample_rate_positive")),
        sa.CheckConstraint("duration_ms >= 0", name=op.f("ck_audio_assets_duration_non_negative")),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_audio_assets_size_positive")),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_audio_assets_sha256_hex")),
    )

    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("domain", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_conversations_user_id_users"), ondelete="RESTRICT"),
        sa.CheckConstraint("domain IN ('healthcare', 'customer_support')", name=op.f("ck_conversations_domain_valid")),
        sa.CheckConstraint("status IN ('active', 'completed', 'abandoned')", name=op.f("ck_conversations_status_valid")),
        sa.CheckConstraint("(status = 'active') = (ended_at IS NULL)", name=op.f("ck_conversations_ended_iff_not_active")),
        sa.CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name=op.f("ck_conversations_ended_after_started")),
    )
    op.create_index("ix_conversations_user_id_started_at", "conversations", ["user_id", "started_at"])

    op.create_table(
        "turns",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("audio_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("language_code", sa.Text(), nullable=False),
        sa.Column("is_code_switched", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_turns")),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], name=op.f("fk_turns_conversation_id_conversations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["audio_asset_id"], ["audio_assets.id"], name=op.f("fk_turns_audio_asset_id_audio_assets"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["language_code"], ["languages.code"], name=op.f("fk_turns_language_code_languages"), ondelete="RESTRICT"),
        sa.UniqueConstraint("conversation_id", "seq", name=op.f("uq_turns_conversation_id_seq")),
        sa.CheckConstraint("seq >= 1", name=op.f("ck_turns_seq_positive")),
        sa.CheckConstraint("speaker IN ('user', 'assistant')", name=op.f("ck_turns_speaker_valid")),
    )
    op.create_index(op.f("ix_turns_audio_asset_id"), "turns", ["audio_asset_id"])
    op.create_index(op.f("ix_turns_language_code"), "turns", ["language_code"])


def downgrade() -> None:
    op.drop_table("turns")
    op.drop_table("conversations")
    op.drop_table("audio_assets")
