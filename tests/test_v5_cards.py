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


@pytest.mark.asyncio
async def test_rankless_media_types_have_no_rank_price_or_drop(db_session):
    from services.card_service import CardService
    from utils.constants import get_rarity_meta

    car = await CardService.create_card(
        db_session, "Toyota Supra", "Toyota", "https://x/supra.png", "Legend", 5000, drop_weight=40, media_type="car"
    )
    fb = await CardService.create_card(
        db_session, "Lionel Messi", "Inter Miami", "https://x/messi.png", "Epic", 9000, media_type="Football"
    )
    anime = await CardService.create_card(db_session, "Naruto", "Naruto", "https://x/n.png", "Epic", 1000)
    assert (car.media_type, car.rarity, car.base_value, car.drop_weight) == ("Car", "Car", 0, 0)
    assert car.anime_name == "" and fb.anime_name == "" and anime.anime_name == "Naruto"
    assert (fb.rarity, fb.base_value, fb.drop_weight) == ("Football", 0, 0)
    assert anime.rarity == "Epic" and anime.drop_weight > 0
    assert get_rarity_meta("Car").name == "Car" and get_rarity_meta("football").emoji == "⚽"
    fb.media_type = "Other"
    await db_session.flush()
    assert fb.rarity not in ("Football", "Car") and fb.drop_weight > 0


@pytest.mark.asyncio
async def test_unreleased_rankless_cards_hidden_from_catalog_search(db_session):
    from models.user import User
    from models.user_card import UserCard
    from services.card_service import CardService
    from services.search_service import SearchService

    hidden = await CardService.create_card(db_session, "Ronaldo Hidden", "Club", "https://x/r1.png", "Basic", 0, media_type="Football")
    given = await CardService.create_card(db_session, "Ronaldo Given", "Club", "https://x/r2.png", "Basic", 0, media_type="Football")
    user = User(telegram_id=991122, username="own", first_name="Own")
    db_session.add(user)
    await db_session.flush()
    db_session.add(UserCard(user_id=user.id, card_id=given.id, acquired_via="admin_give"))
    await db_session.flush()
    cards, _ = await SearchService.search_catalog_cards(db_session, "character", "Ronaldo")
    ids = {c.id for c in cards}
    assert given.id in ids and hidden.id not in ids


@pytest.mark.asyncio
async def test_rankless_power_follows_popularity_and_cards_not_merged(db_session, monkeypatch):
    from services.card_level_service import CardLevelService
    from services.card_service import CardService
    from services import external_lookup

    async def fake_pop(name):
        return {"Star Player": 95, "Unknown Guy": 10}.get(name)

    monkeypatch.setattr(external_lookup, "popularity_score", fake_pop)
    star = await CardService.create_card(db_session, "Star Player", "", "https://x/s.png", "Basic", 0, media_type="Football")
    minor = await CardService.create_card(db_session, "Unknown Guy", "", "https://x/u.png", "Basic", 0, media_type="Football")
    cfg = {"power_step": 0.15, "power_max": 10000}
    assert CardLevelService.power(star, 1, cfg) > CardLevelService.power(minor, 1, cfg)
    assert star.anime_id != minor.anime_id
    assert star.metadata_json["popularity"] == 95
    assert external_lookup.views_to_score(50) == 1 and external_lookup.views_to_score(2_000_000) == 100
