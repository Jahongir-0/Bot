"""Adminlar reytingda ko'rinishini boshqarish."""
from alembic import op

from database.schema_upgrade import ensure_model_columns_sync

revision = "0012_admin_ranking_visibility"
down_revision = "0011_admin_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ensure_model_columns_sync(op.get_bind())


def downgrade() -> None:
    pass
