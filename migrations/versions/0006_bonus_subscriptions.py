"""Bonus obuna kanallari (forced_channels.purpose/bonus_coins/link_kind) va bonus_sub_claims jadvali."""
from alembic import op

from database.schema_upgrade import upgrade_schema_sync

revision = "0006_bonus_subscriptions"
down_revision = "0005_offer_history_fk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    upgrade_schema_sync(op.get_bind())


def downgrade() -> None:
    pass
