"""Mavjud bazani V2 versiyaga ma'lumot yo'qotmasdan avtomatik moslashtirish (idempotent).

- yangi V2 jadvallarni yaratadi (checkfirst),
- mavjud jadvallarga yetishmayotgan ustunlarni ALTER TABLE bilan qo'shadi,
- eski yozuvlarni xavfsiz backfill qiladi (serial_number, media_type, card_state),
- Hech qachon DROP TABLE / DROP COLUMN qilmaydi.
"""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

logger = logging.getLogger(__name__)


def _col_defs(dialect: str):
    bool_false = "FALSE" if dialect == "postgresql" else "0"
    bool_true = "TRUE" if dialect == "postgresql" else "1"
    dt = "TIMESTAMP WITH TIME ZONE" if dialect == "postgresql" else "DATETIME"
    json_empty_obj = "'{}'" if dialect == "postgresql" else "'{}'"
    json_empty_arr = "'[]'" if dialect == "postgresql" else "'[]'"
    return {
        "cards": [
            ("i18n", "JSON"),
            ("drop_limit", "INTEGER NOT NULL DEFAULT 1"),
            ("dropped_count", "INTEGER NOT NULL DEFAULT 0"),
            ("is_event_card", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ("limited_copies", "INTEGER"),
            ("image_file_id", "VARCHAR(255)"),
            ("media_type", "VARCHAR(24) NOT NULL DEFAULT 'Anime'"),
            ("aliases", f"JSON NOT NULL DEFAULT {json_empty_arr}"),
            ("card_state", "VARCHAR(24) NOT NULL DEFAULT 'AVAILABLE'"),
            ("metadata_json", f"JSON NOT NULL DEFAULT {json_empty_obj}"),
            ("battle_stats", f"JSON NOT NULL DEFAULT {json_empty_obj}"),
            ("season_id", "INTEGER"),
            ("preset_level", "INTEGER NOT NULL DEFAULT 1"),
        ],
        "groups": [
            ("member_count", "INTEGER"),
            ("member_count_updated_at", dt),
            ("auto_drop_count", f"BOOLEAN NOT NULL DEFAULT {bool_true}"),
            ("add_reward_claimed", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ("added_by_user_id", "INTEGER"),
            ("is_banned", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ("ban_until", dt),
            ("ban_reason", "VARCHAR(500)"),
            ("bot_status", "VARCHAR(16) NOT NULL DEFAULT 'active'"),
            ("left_at", dt),
            ("status_reason", "VARCHAR(255)"),
        ],
        "users": [
            ("language", "VARCHAR(5) NOT NULL DEFAULT 'uz'"),
            ("referred_by_id", "INTEGER"),
            ("referral_count", "INTEGER NOT NULL DEFAULT 0"),
            ("locked_coins", "BIGINT NOT NULL DEFAULT 0"),
            ("is_frozen", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ("ban_until", dt),
            ("ban_reason", "VARCHAR(500)"),
            ("vip_tier", "VARCHAR(32)"),
            ("vip_until", dt),
            ("equipped_frame", "VARCHAR(64)"),
            ("equipped_title", "VARCHAR(64)"),
            ("equipped_badge", "VARCHAR(64)"),
            ("equipped_bg", "VARCHAR(64)"),
            ("suspicion_score", "INTEGER NOT NULL DEFAULT 0"),
            ("quiz_wins", "INTEGER NOT NULL DEFAULT 0"),
            ("game_wins", "INTEGER NOT NULL DEFAULT 0"),
            ("trade_count", "INTEGER NOT NULL DEFAULT 0"),
            ("auction_wins", "INTEGER NOT NULL DEFAULT 0"),
        ],
        "user_cards": [
            ("serial_number", "INTEGER"),
            ("is_showcased", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ("card_state", "VARCHAR(24) NOT NULL DEFAULT 'OWNED'"),
            ("level", "INTEGER NOT NULL DEFAULT 1"),
            ("acquired_price_coins", "BIGINT NOT NULL DEFAULT 0"),
            ("acquired_price_stars", "INTEGER NOT NULL DEFAULT 0"),
        ],
        "offers": [
            ("offer_type", "VARCHAR(16) NOT NULL DEFAULT 'coin'"),
            ("offered_user_card_id", "INTEGER"),
        ],
        "admin_actions": [
            ("old_value", f"JSON NOT NULL DEFAULT {json_empty_obj}"),
            ("new_value", f"JSON NOT NULL DEFAULT {json_empty_obj}"),
        ],
        "bans": [
            ("group_id", "INTEGER"),
            ("is_permanent", f"BOOLEAN NOT NULL DEFAULT {bool_true}"),
            ("ban_until", dt),
        ],
        "limited_events": [
            ("reward_coins", "INTEGER NOT NULL DEFAULT 0"),
            ("target_scope", "VARCHAR(24) NOT NULL DEFAULT 'all'"),
            ("card_level", "INTEGER NOT NULL DEFAULT 1"),
        ],
        "auctions": [
            ("card_level", "INTEGER NOT NULL DEFAULT 1"),
            ("last_bid_at", dt),
            ("ending_notified", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
        ],
        "wishlist_items": [
            ("notify_available", f"BOOLEAN NOT NULL DEFAULT {bool_true}"),
        ],
        "support_messages": [
            ("media_type", "VARCHAR(16)"),
            ("media_file_id", "VARCHAR(255)"),
        ],
        "active_drops": [
            ("expired_at", dt),
        ],
        "forced_channels": [
            ("channel_type", "VARCHAR(24) NOT NULL DEFAULT 'telegram'"),
            ("sub_mode", "VARCHAR(24) NOT NULL DEFAULT 'vip'"),
            ("expires_at", dt),
            ("purpose", "VARCHAR(12) NOT NULL DEFAULT 'forced'"),
            ("bonus_coins", "INTEGER NOT NULL DEFAULT 0"),
            ("link_kind", "VARCHAR(16)"),
        ],
        "quizzes": [
            ("target_scope", "VARCHAR(24) NOT NULL DEFAULT 'all'"),
            ("target_group_id", "INTEGER"),
            ("scheduled_at", dt),
            ("is_dispatched", f"BOOLEAN NOT NULL DEFAULT {bool_true}"),
        ],
        "quiz_questions": [
            ("accepted_answers", f"JSON NOT NULL DEFAULT {json_empty_arr}"),
        ],
        "scheduled_messages": [
            ("from_chat_id", "BIGINT"),
            ("forward_message_id", "BIGINT"),
        ],
        "ad_campaigns": [
            ("clicks_count", "INTEGER NOT NULL DEFAULT 0"),
            ("expires_at", dt),
        ],
    }


_DEFAULT_DROPS = {
    "Basic": 3,
    "Elita": 2,
    "Epic": 2,
    "Legend": 1,
    "Mythic": 1,
    "Divine": 1,
    "Common": 3,
    "Rare": 2,
    "Legendary": 1,
}


def _literal_default(value, dialect: str):
    """Python-darajadagi oddiy default qiymatni SQL literal ko'rinishiga o'tkazadi (topilmasa None)."""
    if isinstance(value, bool):
        if dialect == "postgresql":
            return "TRUE" if value else "FALSE"
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return None


def ensure_model_columns_sync(conn: Connection) -> list:
    """ORM modellarida bor, lekin bazada yo'q ustunlarni avtomatik qo'shadi (idempotent, hech narsani o'chirmaydi).

    Alembic/AUTO_SCHEMA_UPGRADE holatidan qat'i nazar har ishga tushganda ishlaydi, shuning uchun
    'column ... does not exist' kabi xatolar qaytib chiqmaydi.
    """
    import models  # noqa: F401
    from database.session import Base

    dialect = conn.dialect.name
    preparer = conn.dialect.identifier_preparer
    insp = inspect(conn)
    added: list = []

    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing or col.primary_key:
                continue
            try:
                col_type = col.type.compile(dialect=conn.dialect)
            except Exception as exc:  # pragma: no cover
                logger.warning("Ustun turi aniqlanmadi %s.%s: %s", table.name, col.name, exc)
                continue

            default_sql = None
            nullable = bool(col.nullable)
            if col.server_default is not None and getattr(col.server_default, "arg", None) is not None:
                arg = col.server_default.arg
                default_sql = str(arg) if not isinstance(arg, str) else "'" + arg.replace("'", "''") + "'"
            elif col.default is not None and getattr(col.default, "is_scalar", False):
                default_sql = _literal_default(col.default.arg, dialect)
            elif col.default is not None and getattr(col.default, "is_callable", False):
                # default=dict / default=list kabi holatlar (JSON ustunlar)
                try:
                    produced = col.default.arg(None)
                except Exception:
                    produced = None
                if isinstance(produced, dict):
                    default_sql = "'{}'"
                elif isinstance(produced, list):
                    default_sql = "'[]'"

            if not nullable and default_sql is None:
                # Eski qatorlar uchun default topilmadi — NOT NULL qo'ymaymiz, aks holda ALTER yiqiladi.
                nullable = True

            ddl = f"{col_type}"
            if default_sql is not None:
                ddl += f" DEFAULT {default_sql}"
            if not nullable:
                ddl += " NOT NULL"
            if_not = "IF NOT EXISTS " if dialect == "postgresql" else ""
            stmt = (
                f"ALTER TABLE {preparer.quote(table.name)} "
                f"ADD COLUMN {if_not}{preparer.quote(col.name)} {ddl}"
            )
            try:
                with conn.begin_nested():
                    conn.execute(text(stmt))
                added.append(f"{table.name}.{col.name}")
                logger.warning("Schema repair: %s.%s ustuni qo'shildi", table.name, col.name)
            except Exception as exc:
                logger.error("Schema repair xatosi (%s): %s", stmt, exc)

    if insp.has_table("forced_channels"):
        stmt = "CREATE INDEX IF NOT EXISTS ix_forced_channels_purpose ON forced_channels (purpose)"
        try:
            with conn.begin_nested():
                conn.execute(text(stmt))
        except Exception as exc:  # pragma: no cover
            logger.warning("forced_channels.purpose indeksi yaratilmadi (%s): %s", stmt, exc)
    return added


def upgrade_schema_sync(conn: Connection) -> None:
    import models  # noqa: F401
    from database.session import Base

    Base.metadata.create_all(conn)

    dialect = conn.dialect.name
    insp = inspect(conn)
    if insp.has_table("offers"):
        foreign_keys = insp.get_foreign_keys("offers")
        offer_card_fk = next(
            (fk for fk in foreign_keys if fk.get("constrained_columns") == ["user_card_id"]),
            None,
        )
        offer_card_column = next(
            (col for col in insp.get_columns("offers") if col["name"] == "user_card_id"),
            None,
        )
        if offer_card_column is not None and (
            not offer_card_column.get("nullable", False)
            or not offer_card_fk
            or str(offer_card_fk.get("options", {}).get("ondelete", "")).upper() != "SET NULL"
        ):
            from alembic.migration import MigrationContext
            from alembic.operations import Operations
            from sqlalchemy import Integer

            naming = {
                "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            }
            operations = Operations(MigrationContext.configure(conn))
            fk_name = (offer_card_fk or {}).get("name") or "fk_offers_user_card_id_user_cards"
            with operations.batch_alter_table("offers", naming_convention=naming) as batch:
                if offer_card_fk:
                    batch.drop_constraint(fk_name, type_="foreignkey")
                batch.alter_column(
                    "user_card_id",
                    existing_type=Integer(),
                    nullable=True,
                )
                batch.create_foreign_key(
                    "fk_offers_user_card_id_user_cards",
                    "user_cards",
                    ["user_card_id"],
                    ["id"],
                    ondelete="SET NULL",
                )

    added_drop_limit = False

    for table, cols in _col_defs(dialect).items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in cols:
            if name not in existing:
                if_not = "IF NOT EXISTS " if dialect == "postgresql" else ""
                with conn.begin_nested():
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN {if_not}{name} {ddl}'))
                logger.info("Schema upgrade: %s.%s qo'shildi", table, name)
                if table == "cards" and name == "drop_limit":
                    added_drop_limit = True

    if added_drop_limit:
        with conn.begin_nested():
            for rarity, drops in _DEFAULT_DROPS.items():
                conn.execute(text("UPDATE cards SET drop_limit = :d WHERE rarity = :r"), {"d": drops, "r": rarity})
            conn.execute(
                text(
                    "UPDATE cards SET dropped_count = "
                    "(SELECT COUNT(*) FROM active_drops WHERE active_drops.card_id = cards.id)"
                )
            )

    # PostgreSQL'da bans.user_id guruh banlari uchun NULL bo'la olishi kerak
    if dialect == "postgresql" and insp.has_table("bans"):
        try:
            for col in insp.get_columns("bans"):
                if col["name"] == "user_id" and not col.get("nullable", True):
                    with conn.begin_nested():
                        conn.execute(text("ALTER TABLE bans ALTER COLUMN user_id DROP NOT NULL"))
                    logger.info("Schema upgrade: bans.user_id nullable qilindi")
                    break
        except Exception as exc:  # pragma: no cover
            logger.warning("bans.user_id alter xato: %s", exc)

    # PostgreSQL'da offers.ck_offers_amount_positive ni amount >= 0 ga yumshatish (karta taklifi uchun 0 ruxsat)
    if dialect == "postgresql" and insp.has_table("offers"):
        try:
            with conn.begin_nested():
                conn.execute(text("ALTER TABLE offers DROP CONSTRAINT IF EXISTS ck_offers_amount_positive"))
                conn.execute(
                    text(
                        "DO $$ BEGIN "
                        "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_offers_amount_non_negative') THEN "
                        "ALTER TABLE offers ADD CONSTRAINT ck_offers_amount_non_negative CHECK (amount >= 0); "
                        "END IF; END $$;"
                    )
                )
        except Exception as exc:  # pragma: no cover
            logger.warning("offers check constraint upgrade xato: %s", exc)

    # Backfill serial_number, media_type, card_state, bot_status (idempotent)
    try:
        with conn.begin_nested():
            conn.execute(text("UPDATE user_cards SET serial_number = 10000 + id WHERE serial_number IS NULL"))
            conn.execute(text("UPDATE cards SET media_type = 'Anime' WHERE media_type IS NULL OR media_type = ''"))
            conn.execute(
                text(
                    "UPDATE cards SET card_state = CASE "
                    "WHEN is_deleted = TRUE THEN 'DELETED' "
                    "WHEN is_event_card = TRUE THEN 'EVENT' "
                    "ELSE 'AVAILABLE' END "
                    "WHERE card_state IS NULL OR card_state = ''"
                )
            )
            conn.execute(
                text("UPDATE cards SET anime_name = '' WHERE media_type IN ('Football', 'Car') AND anime_name <> ''")
            )
            conn.execute(
                text(
                    "UPDATE cards SET anime_id = 'anm_' || lower(media_type) || '_' || COALESCE(NULLIF(character_id, ''), CAST(id AS TEXT)) "
                    "WHERE media_type IN ('Football', 'Car') AND (anime_id IS NULL OR anime_id NOT LIKE 'anm_' || lower(media_type) || '_%')"
                )
            )
            conn.execute(
                text(
                    "UPDATE cards SET rarity = media_type, drop_weight = 0 "
                    "WHERE media_type IN ('Football', 'Car') AND event_category_id IS NULL "
                    "AND (rarity <> media_type OR drop_weight <> 0)"
                )
            )
            conn.execute(
                text(
                    "UPDATE user_cards SET card_state = CASE "
                    "WHEN is_locked = TRUE THEN 'LOCKED' ELSE 'OWNED' END "
                    "WHERE card_state IS NULL OR card_state = ''"
                )
            )
            conn.execute(
                text(
                    "UPDATE groups SET bot_status = CASE "
                    "WHEN is_active = FALSE THEN 'left' ELSE 'active' END "
                    "WHERE bot_status IS NULL OR bot_status = ''"
                )
            )
    except Exception as exc:  # pragma: no cover
        logger.warning("Backfill xato (e'tibor berilmadi): %s", exc)

    # Indekslar
    for stmt in (
        "CREATE INDEX IF NOT EXISTS ix_active_drops_group_created ON active_drops (group_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_active_drops_card_created ON active_drops (card_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_cards_media_state ON cards (media_type, card_state)",
        "CREATE INDEX IF NOT EXISTS ix_user_cards_serial ON user_cards (serial_number)",
        "CREATE INDEX IF NOT EXISTS ix_groups_bot_status ON groups (bot_status)",
        "CREATE INDEX IF NOT EXISTS ix_offers_offered_uc ON offers (offered_user_card_id)",
        "CREATE INDEX IF NOT EXISTS ix_bot_store_status_created ON bot_store_listings (status, created_at)",
    ):
        try:
            with conn.begin_nested():
                conn.execute(text(stmt))
        except Exception as exc:  # pragma: no cover
            logger.warning("Index yaratilmadi (%s): %s", stmt, exc)

    try:
        with conn.begin_nested():
            dup = conn.execute(
                text("SELECT 1 FROM user_cards GROUP BY user_id, card_id HAVING COUNT(*) > 1 LIMIT 1")
            ).first()
            if dup is None:
                conn.execute(
                    text("CREATE UNIQUE INDEX IF NOT EXISTS uq_user_cards_user_card ON user_cards (user_id, card_id)")
                )
            else:
                logger.warning(
                    "user_cards da dublikat nusxalar bor: UNIQUE indeks qo'yilmadi."
                )
    except Exception as exc:  # pragma: no cover
        logger.warning("UNIQUE indeks tekshiruvida xato: %s", exc)
