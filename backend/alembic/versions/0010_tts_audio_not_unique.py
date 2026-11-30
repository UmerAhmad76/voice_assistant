"""tts_outputs: audio assets may be shared (drop UNIQUE(audio_asset_id), keep an index for the FK)

Identical synthesized text produces identical bytes, and audio is content-addressed, so two TTS outputs can
legitimately reference one asset. The FK still needs a child-side index (the unique constraint provided it).

Revision ID: 0010
Revises: 0009
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(op.f("ix_tts_outputs_audio_asset_id"), "tts_outputs", ["audio_asset_id"],
                        postgresql_concurrently=True, if_not_exists=True)
    op.drop_constraint(op.f("uq_tts_outputs_audio_asset_id"), "tts_outputs", type_="unique")


def downgrade() -> None:
    # Re-adding UNIQUE fails if duplicates now exist; that is the honest outcome, so we do not hide it.
    op.create_unique_constraint(op.f("uq_tts_outputs_audio_asset_id"), "tts_outputs", ["audio_asset_id"])
    with op.get_context().autocommit_block():
        op.drop_index(op.f("ix_tts_outputs_audio_asset_id"), table_name="tts_outputs",
                      postgresql_concurrently=True, if_exists=True)
