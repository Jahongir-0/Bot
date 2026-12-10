import pytest
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from database.schema_upgrade import ensure_model_columns_sync


@pytest.mark.asyncio
async def test_missing_forced_channel_columns_are_repaired():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE forced_channels (id INTEGER PRIMARY KEY, chat_id BIGINT NOT NULL, "
                "username VARCHAR(64), title VARCHAR(255) NOT NULL, invite_link VARCHAR(255), "
                "channel_type VARCHAR(24) NOT NULL DEFAULT 'telegram', sub_mode VARCHAR(24) NOT NULL DEFAULT 'vip', "
                "is_active BOOLEAN NOT NULL DEFAULT 1, current_subscribers INTEGER NOT NULL DEFAULT 0, "
                "created_at DATETIME, updated_at DATETIME)"
            )
        )
        added = await conn.run_sync(ensure_model_columns_sync)
        cols = await conn.run_sync(lambda c: {x["name"] for x in inspect(c).get_columns("forced_channels")})
    await engine.dispose()
    assert "purpose" in cols and "bonus_coins" in cols and "link_kind" in cols
    assert "forced_channels.purpose" in added
