"""keyset-pagination indexes on conversations (built CONCURRENTLY)

Revision ID: 0008
Revises: 0007
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # CREATE/DROP INDEX CONCURRENTLY cannot run inside a transaction, so leave Alembic's one first.
    # On a live table this avoids blocking writes while the index builds. IF [NOT] EXISTS makes a
    # re-run after a partial failure safe.
    with op.get_context().autocommit_block():
        op.create_index("ix_conversations_user_id_started_at_id", "conversations",
                        ["user_id", "started_at", "id"], postgresql_concurrently=True, if_not_exists=True)
        op.create_index("ix_conversations_started_at_id", "conversations",
                        ["started_at", "id"], postgresql_concurrently=True, if_not_exists=True)
        op.drop_index("ix_conversations_user_id_started_at", table_name="conversations",
                      postgresql_concurrently=True, if_exists=True)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index("ix_conversations_user_id_started_at", "conversations",
                        ["user_id", "started_at"], postgresql_concurrently=True, if_not_exists=True)
        op.drop_index("ix_conversations_started_at_id", table_name="conversations",
                      postgresql_concurrently=True, if_exists=True)
        op.drop_index("ix_conversations_user_id_started_at_id", table_name="conversations",
                      postgresql_concurrently=True, if_exists=True)
