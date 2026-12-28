"""Admin jamoasi profillari (kasb, XP, xabar sozlamalari, to'xtatish holati)."""
from alembic import op

from database.schema_upgrade import ensure_model_columns_sync, upgrade_schema_sync

revision = "0011_admin_profiles"
down_revision = "0010_sync_model_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    upgrade_schema_sync(conn)          # yangi jadvallarni yaratadi (admin_profiles)
    ensure_model_columns_sync(conn)


def downgrade() -> None:
    pass
