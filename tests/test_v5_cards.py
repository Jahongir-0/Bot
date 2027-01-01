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
