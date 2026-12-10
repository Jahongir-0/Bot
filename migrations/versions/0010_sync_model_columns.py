"""Modellarda bor, lekin bazada yo'q barcha ustunlarni avtomatik qo'shish (forced_channels.purpose va boshqalar)."""
from alembic import op

from database.schema_upgrade import ensure_model_columns_sync, upgrade_schema_sync

revision = "0010_sync_model_columns"
down_revision = "0009_repair_forced_channel_purpose"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    upgrade_schema_sync(conn)
    ensure_model_columns_sync(conn)


def downgrade() -> None:
    pass
