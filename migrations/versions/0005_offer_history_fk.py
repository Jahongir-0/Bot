"""Preserve cancelled offer history after its user-card is removed."""
from alembic import op

from database.schema_upgrade import upgrade_schema_sync

revision = "0005_offer_history_fk"
down_revision = "0004_v25_upgrade"
branch_labels = None
depends_on = None


def upgrade() -> None:
    upgrade_schema_sync(op.get_bind())


def downgrade() -> None:
    pass
