"""forced_channels.purpose ustunini production bazada qayta tiklash."""
from alembic import op

from database.schema_upgrade import upgrade_schema_sync

revision = "0008_repair_forced_channel_purpose"
down_revision = "0007_repair_bonus_subscription_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    upgrade_schema_sync(op.get_bind())


def downgrade() -> None:
    pass
