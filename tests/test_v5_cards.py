import pytest
from services.admin_staff_logic import action_xp, canonical_action
from services.anime_profile_service import _looks_uzbek


def test_webapp_card_gives_same_xp_as_bot():
    name, details = canonical_action("webapp_add_card", {})
    assert name == "create_card" and details["source"] == "webapp"
    assert action_xp(name)[0] == action_xp("create_card")[0] > 0


def test_uzbek_detection():
    assert _looks_uzbek("U anime qahramoni bo‘lib, do‘stlari bilan yashaydi.")
    assert _looks_uzbek("Satoru kuchli sehrgar va maktabda o'qituvchi, uning kuchi cheksiz.")
    assert not _looks_uzbek("He is a sorcerer and the teacher of the school.")


def test_media_groups_cover_all_types_and_new_topics():
    from services.card_import_utils import _MEDIA_LOOKUP
    from utils.constants import MEDIA_GROUPS, MEDIA_TYPES, media_group_of

    assert len(MEDIA_TYPES) == len(set(MEDIA_TYPES))
    assert all(media_group_of(t) in MEDIA_GROUPS for t in MEDIA_TYPES)
    assert media_group_of("Football") == "football" and media_group_of("Car") == "car"
    assert media_group_of("Manhwa") == "manga"
    assert _MEDIA_LOOKUP["futbol"] == "Football" and _MEDIA_LOOKUP["mashina"] == "Car"


@pytest.mark.asyncio
async def test_unowned_card_picker_filters_owned_and_searches(db_session):
    from models.user import User
    from models.user_card import UserCard
    from services.admin_service import AdminService
    from services.card_service import CardService

    owned = await CardService.create_card(db_session, "Owned Hero", "Show A", "https://x/o.png", "Epic", 1000)
    free = await CardService.create_card(db_session, "Free Hero", "Show B", "https://x/f.png", "Epic", 1000)
    user = User(telegram_id=555001, first_name="T")
    db_session.add(user)
    await db_session.flush()
    db_session.add(UserCard(user_id=user.id, card_id=owned.id, level=1))
    await db_session.flush()

    cards, total = await AdminService.get_unowned_cards_paginated(db_session)
    assert free.id in {c.id for c in cards} and owned.id not in {c.id for c in cards}
    found, n = await AdminService.get_unowned_cards_paginated(db_session, query="show b")
    assert n == 1 and found[0].id == free.id
    _, beyond = await AdminService.get_unowned_cards_paginated(db_session, page=99)
    assert beyond == total
