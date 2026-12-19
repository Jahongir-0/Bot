"""Event turlari, karta bo'laklari (puzzle), karta kanali postlari va kartalarga yangi ustunlar
(event_category_id, added_by)."""
from alembic import op

from database.schema_upgrade import ensure_model_columns_sync, upgrade_schema_sync

revision = "0013_event_types_puzzle_channel"
down_revision = "0012_admin_ranking_visibility"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    upgrade_schema_sync(conn)        # yangi jadvallar: event_categories, card_puzzles, user_puzzles, card_channel_posts
    ensure_model_columns_sync(conn)  # yangi ustunlar: cards.event_category_id, cards.added_by


def downgrade() -> None:
    pass
