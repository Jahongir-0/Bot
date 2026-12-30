import pytest

from keyboards.panel import PANEL, panel_text
from services.admin_overview import section_stats


@pytest.mark.asyncio
async def test_every_admin_section_has_live_numbers(db_session):
    for key in PANEL:
        stats = await section_stats(db_session, key)
        assert stats, key
        assert stats[0] in panel_text(key, stats)
