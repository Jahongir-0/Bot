import asyncio
import os
import sys
from pathlib import Path
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Ensure bot root is importable
BOT_ROOT = Path(__file__).resolve().parents[1]
if str(BOT_ROOT) not in sys.path:
    sys.path.insert(0, str(BOT_ROOT))

os.environ.setdefault("BOT_TOKEN", "123456:TEST_TOKEN_DO_NOT_USE")
os.environ.setdefault("ADMIN_IDS", "999999")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "")

from database.seed import seed_initial_data  # noqa: E402
from database.session import Base, create_engine_from_url  # noqa: E402
from services.settings_service import SettingsService  # noqa: E402
from utils.constants import DEFAULT_RANK_DEFINITIONS, sync_runtime_ranks  # noqa: E402

# Testlar tarixiy ravishda 100 coin bilan boshlanadigan foydalanuvchiga tayanadi.
# Real standart (2000) admin paneldan o'zgartiriladi, shuning uchun testda aniq qiymat belgilanadi.
TEST_WELCOME_BONUS = 100


@pytest.fixture(autouse=True)
def reset_runtime_ranks():
    sync_runtime_ranks(DEFAULT_RANK_DEFINITIONS)
    yield
    sync_runtime_ranks(DEFAULT_RANK_DEFINITIONS)


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    engine = create_engine_from_url("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        await seed_initial_data(session)
        await SettingsService.set_value(session, "welcome_bonus_coins", TEST_WELCOME_BONUS)
        await session.commit()
        yield session

    await engine.dispose()
