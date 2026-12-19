from types import SimpleNamespace

from services.card_channel_service import build_caption


def _card(**kw):
    base = dict(character_name="Gojo", anime_name="Jujutsu Kaisen", media_type="Anime", rarity="Basic", base_value=1500,
                drop_limit=3, card_code="CRD-0001", metadata_json={}, event_category_id=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_caption_has_info_and_adder():
    cap = build_caption(_card(), "Ali", "🎴 Karta Ustasi")
    assert "Gojo" in cap and "Jujutsu Kaisen" in cap and "CRD-0001" in cap
    assert "Qo‘shgan" in cap and "Ali" in cap and "Karta Ustasi" in cap
    assert len(cap) <= 1024


def test_event_card_caption_and_limit():
    md = {"event_name": "New Year", "event_emoji": "🎄", "description": "x" * 5000}
    cap = build_caption(_card(event_category_id=1, metadata_json=md), None, None)
    assert "EVENT" in cap and "New Year" in cap and "Qo‘shgan" not in cap
    assert len(cap) <= 1024
