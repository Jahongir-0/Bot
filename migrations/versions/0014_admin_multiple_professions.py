"""Admin bir nechta kasbga ega bo'lishi uchun professions ustuni."""
from alembic import op

from database.schema_upgrade import ensure_model_columns_sync, upgrade_schema_sync

revision = "0014_admin_multiple_professions"
down_revision = "0013_event_types_puzzle_channel"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    upgrade_schema_sync(conn)
    ensure_model_columns_sync(conn)


def downgrade() -> None:
    pass
