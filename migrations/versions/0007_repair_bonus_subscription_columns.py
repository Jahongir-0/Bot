"""Bonus obuna ustunlarini qayta tekshirish va yetishmaganlarini qo'shish."""
from alembic import op

from database.schema_upgrade import upgrade_schema_sync

revision = "0007_repair_bonus_subscription_columns"
down_revision = "0006_bonus_subscriptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    upgrade_schema_sync(op.get_bind())


def downgrade() -> None:
    pass
