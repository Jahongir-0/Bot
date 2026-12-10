"""forced_channels.purpose ustunini qayta tiklash (0008 belgilangan bazalar uchun)."""
from alembic import op

from database.schema_upgrade import upgrade_schema_sync

revision = "0009_repair_forced_channel_purpose"
down_revision = "0008_repair_forced_channel_purpose"
branch_labels = None
depends_on = None


def upgrade() -> None:
    upgrade_schema_sync(op.get_bind())


def downgrade() -> None:
    pass
