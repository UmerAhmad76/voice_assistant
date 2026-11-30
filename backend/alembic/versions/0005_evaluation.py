"""evaluation (eval_datasets, eval_samples, eval_runs, eval_results, mos_ratings)

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

NOW = sa.text("now()")
UUID = postgresql.UUID(as_uuid=True)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False)


def upgrade() -> None:
    op.create_table(
        "eval_datasets",
        sa.Column("id", UUID, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("domain", sa.Text(), nullable=False),
        sa.Column("created_by", UUID, nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_datasets")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_eval_datasets_created_by_users"), ondelete="RESTRICT"),
        sa.UniqueConstraint("name", name=op.f("uq_eval_datasets_name")),
        sa.CheckConstraint("domain IN ('healthcare', 'customer_support')", name=op.f("ck_eval_datasets_domain_valid")),
    )
    op.create_index(op.f("ix_eval_datasets_created_by"), "eval_datasets", ["created_by"])

    op.create_table(
        "eval_samples",
        sa.Column("id", UUID, nullable=False),
        sa.Column("dataset_id", UUID, nullable=False),
        sa.Column("audio_asset_id", UUID, nullable=False),
        sa.Column("reference_text", sa.Text(), nullable=False),
        sa.Column("reference_script", sa.Text(), nullable=False),
        sa.Column("language_profile", sa.Text(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_samples")),
        sa.ForeignKeyConstraint(["dataset_id"], ["eval_datasets.id"], name=op.f("fk_eval_samples_dataset_id_eval_datasets"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["audio_asset_id"], ["audio_assets.id"], name=op.f("fk_eval_samples_audio_asset_id_audio_assets"), ondelete="RESTRICT"),
        sa.UniqueConstraint("dataset_id", "audio_asset_id", name=op.f("uq_eval_samples_dataset_id_audio_asset_id")),
        sa.UniqueConstraint("id", "dataset_id", name=op.f("uq_eval_samples_id_dataset_id")),
        sa.CheckConstraint("reference_script IN ('arabic', 'latin')", name=op.f("ck_eval_samples_script_valid")),
        sa.CheckConstraint("language_profile IN ('ur', 'en', 'mixed')", name=op.f("ck_eval_samples_profile_valid")),
        sa.CheckConstraint("length(btrim(reference_text)) > 0", name=op.f("ck_eval_samples_reference_not_blank")),
    )
    op.create_index(op.f("ix_eval_samples_audio_asset_id"), "eval_samples", ["audio_asset_id"])

    op.create_table(
        "eval_runs",
        sa.Column("id", UUID, nullable=False),
        sa.Column("dataset_id", UUID, nullable=False),
        sa.Column("model_id", UUID, nullable=False),
        sa.Column("model_kind", sa.Text(), server_default="stt", nullable=False),
        sa.Column("normalization", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="running", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", UUID, nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_runs")),
        sa.ForeignKeyConstraint(["dataset_id"], ["eval_datasets.id"], name=op.f("fk_eval_runs_dataset_id_eval_datasets"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_eval_runs_created_by_users"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["model_id", "model_kind"], ["ai_models.id", "ai_models.kind"], name=op.f("fk_eval_runs_model_id_model_kind_ai_models"), ondelete="RESTRICT"),
        sa.UniqueConstraint("id", "dataset_id", name=op.f("uq_eval_runs_id_dataset_id")),
        sa.CheckConstraint("model_kind = 'stt'", name=op.f("ck_eval_runs_model_kind_is_stt")),
        sa.CheckConstraint("status IN ('running', 'completed', 'failed')", name=op.f("ck_eval_runs_status_valid")),
        sa.CheckConstraint("(status = 'running') = (finished_at IS NULL)", name=op.f("ck_eval_runs_finished_iff_not_running")),
        sa.CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name=op.f("ck_eval_runs_finished_after_started")),
    )
    op.create_index(op.f("ix_eval_runs_dataset_id"), "eval_runs", ["dataset_id"])
    op.create_index(op.f("ix_eval_runs_model_id"), "eval_runs", ["model_id"])
    op.create_index(op.f("ix_eval_runs_created_by"), "eval_runs", ["created_by"])

    op.create_table(
        "eval_results",
        sa.Column("id", UUID, nullable=False),
        sa.Column("run_id", UUID, nullable=False),
        sa.Column("sample_id", UUID, nullable=False),
        sa.Column("dataset_id", UUID, nullable=False),
        sa.Column("hypothesis_text", sa.Text(), nullable=False),
        sa.Column("ref_words", sa.Integer(), nullable=False),
        sa.Column("substitutions", sa.Integer(), nullable=False),
        sa.Column("deletions", sa.Integer(), nullable=False),
        sa.Column("insertions", sa.Integer(), nullable=False),
        sa.Column("wer", sa.Numeric(7, 4), nullable=False),
        sa.Column("cer", sa.Numeric(7, 4), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_results")),
        sa.ForeignKeyConstraint(["run_id", "dataset_id"], ["eval_runs.id", "eval_runs.dataset_id"], name=op.f("fk_eval_results_run_id_dataset_id_eval_runs"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sample_id", "dataset_id"], ["eval_samples.id", "eval_samples.dataset_id"], name=op.f("fk_eval_results_sample_id_dataset_id_eval_samples"), ondelete="RESTRICT"),
        sa.UniqueConstraint("run_id", "sample_id", name=op.f("uq_eval_results_run_id_sample_id")),
        sa.CheckConstraint("ref_words >= 1", name=op.f("ck_eval_results_ref_words_positive")),
        sa.CheckConstraint("substitutions >= 0 AND deletions >= 0 AND insertions >= 0", name=op.f("ck_eval_results_edits_non_negative")),
        sa.CheckConstraint("wer >= 0 AND cer >= 0", name=op.f("ck_eval_results_rates_non_negative")),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_eval_results_latency_non_negative")),
    )
    op.create_index(op.f("ix_eval_results_sample_id"), "eval_results", ["sample_id"])

    op.create_table(
        "mos_ratings",
        sa.Column("id", UUID, nullable=False),
        sa.Column("tts_output_id", UUID, nullable=False),
        sa.Column("rater_id", UUID, nullable=False),
        sa.Column("dimension", sa.Text(), nullable=False),
        sa.Column("score", sa.SmallInteger(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mos_ratings")),
        sa.ForeignKeyConstraint(["tts_output_id"], ["tts_outputs.id"], name=op.f("fk_mos_ratings_tts_output_id_tts_outputs"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rater_id"], ["users.id"], name=op.f("fk_mos_ratings_rater_id_users"), ondelete="RESTRICT"),
        sa.UniqueConstraint("tts_output_id", "rater_id", "dimension", name=op.f("uq_mos_ratings_tts_output_id_rater_id_dimension")),
        sa.CheckConstraint("dimension IN ('naturalness', 'intelligibility', 'pronunciation')", name=op.f("ck_mos_ratings_dimension_valid")),
        sa.CheckConstraint("score BETWEEN 1 AND 5", name=op.f("ck_mos_ratings_score_range")),
    )
    op.create_index(op.f("ix_mos_ratings_rater_id"), "mos_ratings", ["rater_id"])


def downgrade() -> None:
    op.drop_table("mos_ratings")
    op.drop_table("eval_results")
    op.drop_table("eval_runs")
    op.drop_table("eval_samples")
    op.drop_table("eval_datasets")
