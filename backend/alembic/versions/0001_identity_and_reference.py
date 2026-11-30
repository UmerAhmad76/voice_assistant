"""identity and reference tables (users, languages, ai_models, language_model_routes)

Revision ID: 0001
Revises:
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), server_default="end_user", nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
        sa.CheckConstraint("role IN ('admin', 'operator', 'rater', 'end_user')", name=op.f("ck_users_role_valid")),
        sa.CheckConstraint("status IN ('active', 'suspended')", name=op.f("ck_users_status_valid")),
    )

    languages = op.create_table(
        "languages",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_languages")),
        sa.UniqueConstraint("name", name=op.f("uq_languages_name")),
        sa.CheckConstraint("direction IN ('ltr', 'rtl')", name=op.f("ck_languages_direction_valid")),
    )
    # Tiny, stable reference data the whole app depends on (FKs point here), so seeding it
    # in the same migration is intentional. Larger/changing data belongs in a separate script.
    op.bulk_insert(languages, [
        {"code": "ur", "name": "Urdu", "direction": "rtl"},
        {"code": "en", "name": "English", "direction": "ltr"},
    ])

    op.create_table(
        "ai_models",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_models")),
        sa.UniqueConstraint("kind", "name", "version", name=op.f("uq_ai_models_kind_name_version")),
        sa.UniqueConstraint("id", "kind", name=op.f("uq_ai_models_id_kind")),
        sa.CheckConstraint("kind IN ('stt', 'tts', 'language_id', 'llm')", name=op.f("ck_ai_models_kind_valid")),
        sa.CheckConstraint("status IN ('active', 'deprecated')", name=op.f("ck_ai_models_status_valid")),
    )

    op.create_table(
        "language_model_routes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("language_code", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("model_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("priority", sa.SmallInteger(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_language_model_routes")),
        sa.ForeignKeyConstraint(
            ["language_code"], ["languages.code"],
            name=op.f("fk_language_model_routes_language_code_languages"), ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["model_id", "kind"], ["ai_models.id", "ai_models.kind"],
            name=op.f("fk_language_model_routes_model_id_kind_ai_models"), ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("language_code", "kind", "priority", name=op.f("uq_language_model_routes_language_code_kind_priority")),
        sa.CheckConstraint("kind IN ('stt', 'tts')", name=op.f("ck_language_model_routes_kind_valid")),
        sa.CheckConstraint("priority >= 0", name=op.f("ck_language_model_routes_priority_non_negative")),
    )
    # New (empty) table, so a plain index is safe. On a hot table use CREATE INDEX CONCURRENTLY.
    op.create_index(op.f("ix_language_model_routes_model_id"), "language_model_routes", ["model_id"])


def downgrade() -> None:
    op.drop_table("language_model_routes")
    op.drop_table("ai_models")
    op.drop_table("languages")
    op.drop_table("users")
