from admin.permissions import required_perm
from services.anilist_search import media_type_of, parse_caption, pick_media, suggest_rank_index


def test_caption_and_rank_suggestion():
    assert parse_caption("Gojo  Satoru | Jujutsu Kaisen") == ("Gojo Satoru", "Jujutsu Kaisen", "")
    assert suggest_rank_index(0, 6) == 0
    assert suggest_rank_index(90_000, 6) == 5
    assert suggest_rank_index(90_000, 3) == 2


def test_media_choice_respects_the_typed_title():
    node = {"media": {"nodes": [
        {"type": "ANIME", "title": {"english": "Naruto"}},
        {"type": "MANGA", "countryOfOrigin": "KR", "title": {"english": "Solo Leveling"}},
    ]}}
    assert pick_media(node, "")["title"]["english"] == "Naruto"
    assert media_type_of(pick_media(node, "solo leveling")) == "Manhwa"
    assert pick_media(node, "Bleach") is None


def test_quick_add_needs_the_add_permission():
    for act in ("quick", "qpick", "qrank", "qdone"):
        assert required_perm(f"av2:1:cards:{act}:0::1") == "cards.add"
