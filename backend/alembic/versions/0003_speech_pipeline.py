"""speech pipeline (stt_results, language_segments, tts_outputs)

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NOW = sa.text("now()")
UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "stt_results",
        sa.Column("id", UUID, nullable=False),
        sa.Column("turn_id", UUID, nullable=False),
        sa.Column("model_id", UUID, nullable=False),
        sa.Column("model_kind", sa.Text(), server_default="stt", nullable=False),
        sa.Column("transcript", sa.Text(), nullable=False),
        sa.Column("detected_language_code", sa.Text(), nullable=False),
        sa.Column("language_confidence", sa.Numeric(4, 3), nullable=False),
        sa.Column("stt_confidence", sa.Numeric(4, 3), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("is_selected", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stt_results")),
        sa.ForeignKeyConstraint(["turn_id"], ["turns.id"], name=op.f("fk_stt_results_turn_id_turns"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["detected_language_code"], ["languages.code"], name=op.f("fk_stt_results_detected_language_code_languages"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["model_id", "model_kind"], ["ai_models.id", "ai_models.kind"], name=op.f("fk_stt_results_model_id_model_kind_ai_models"), ondelete="RESTRICT"),
        sa.UniqueConstraint("turn_id", "model_id", name=op.f("uq_stt_results_turn_id_model_id")),
        sa.CheckConstraint("model_kind = 'stt'", name=op.f("ck_stt_results_model_kind_is_stt")),
        sa.CheckConstraint("language_confidence BETWEEN 0 AND 1", name=op.f("ck_stt_results_language_conf_range")),
        sa.CheckConstraint("stt_confidence BETWEEN 0 AND 1", name=op.f("ck_stt_results_stt_conf_range")),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_stt_results_latency_non_negative")),
    )
    op.create_index(op.f("ix_stt_results_model_id"), "stt_results", ["model_id"])
    op.create_index(op.f("ix_stt_results_detected_language_code"), "stt_results", ["detected_language_code"])
    op.create_index(
        "uq_stt_results_one_selected_per_turn", "stt_results", ["turn_id"],
        unique=True, postgresql_where=sa.text("is_selected"),
    )

    op.create_table(
        "language_segments",
        sa.Column("id", UUID, nullable=False),
        sa.Column("stt_result_id", UUID, nullable=False),
        sa.Column("seg_index", sa.Integer(), nullable=False),
        sa.Column("language_code", sa.Text(), nullable=False),
        sa.Column("script", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 3), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_language_segments")),
        sa.ForeignKeyConstraint(["stt_result_id"], ["stt_results.id"], name=op.f("fk_language_segments_stt_result_id_stt_results"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["language_code"], ["languages.code"], name=op.f("fk_language_segments_language_code_languages"), ondelete="RESTRICT"),
        sa.UniqueConstraint("stt_result_id", "seg_index", name=op.f("uq_language_segments_stt_result_id_seg_index")),
        sa.CheckConstraint("script IN ('arabic', 'latin')", name=op.f("ck_language_segments_script_valid")),
        sa.CheckConstraint("start_ms >= 0", name=op.f("ck_language_segments_start_non_negative")),
        sa.CheckConstraint("end_ms > start_ms", name=op.f("ck_language_segments_end_after_start")),
        sa.CheckConstraint("confidence BETWEEN 0 AND 1", name=op.f("ck_language_segments_confidence_range")),
    )
    op.create_index(op.f("ix_language_segments_language_code"), "language_segments", ["language_code"])

    op.create_table(
        "tts_outputs",
        sa.Column("id", UUID, nullable=False),
        sa.Column("turn_id", UUID, nullable=False),
        sa.Column("model_id", UUID, nullable=False),
        sa.Column("model_kind", sa.Text(), server_default="tts", nullable=False),
        sa.Column("audio_asset_id", UUID, nullable=False),
        sa.Column("language_code", sa.Text(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tts_outputs")),
        sa.ForeignKeyConstraint(["turn_id"], ["turns.id"], name=op.f("fk_tts_outputs_turn_id_turns"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["audio_asset_id"], ["audio_assets.id"], name=op.f("fk_tts_outputs_audio_asset_id_audio_assets"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["language_code"], ["languages.code"], name=op.f("fk_tts_outputs_language_code_languages"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["model_id", "model_kind"], ["ai_models.id", "ai_models.kind"], name=op.f("fk_tts_outputs_model_id_model_kind_ai_models"), ondelete="RESTRICT"),
        sa.UniqueConstraint("turn_id", name=op.f("uq_tts_outputs_turn_id")),
        sa.UniqueConstraint("audio_asset_id", name=op.f("uq_tts_outputs_audio_asset_id")),
        sa.CheckConstraint("model_kind = 'tts'", name=op.f("ck_tts_outputs_model_kind_is_tts")),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_tts_outputs_latency_non_negative")),
    )
    op.create_index(op.f("ix_tts_outputs_model_id"), "tts_outputs", ["model_id"])
    op.create_index(op.f("ix_tts_outputs_language_code"), "tts_outputs", ["language_code"])


def downgrade() -> None:
    op.drop_table("tts_outputs")
    op.drop_table("language_segments")
    op.drop_table("stt_results")
