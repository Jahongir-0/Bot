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


def test_caption_owners_and_editors():
    cap = build_caption(_card(), "Ali", None, owners=["@a", "@b", "Vali"], editors=["@admin1", "@admin2"])
    assert "Egalari (3)" in cap and "@a, @b, Vali" in cap
    assert "Tahrirlagan" in cap and "@admin1, @admin2" in cap
    assert "hali hech kimda yo‘q" in build_caption(_card(), "Ali", None, owners=[], editors=[])


def test_caption_formats_uzbek_profile_facts():
    cap = build_caption(_card(metadata_json={
        "description": "Karasuno voleybol jamoasining qahramoni.",
        "profile_facts": [
            {"label": "Tug‘ilgan sanasi", "value": "21-iyun, 1996-yil"},
            {"label": "Bo‘yi", "value": "164,2 sm"},
        ],
    }))

    assert "📝 <b>Tavsif:</b>" in cap
    assert "📖 <b>Asosiy ma’lumotlar</b>" in cap
    assert "Tug‘ilgan sanasi" in cap
    assert "164,2 sm" in cap


def test_caption_many_owners_fits_limit():
    owners = [f"@foydalanuvchi_{i}" for i in range(300)]
    cap = build_caption(_card(metadata_json={"description": "x" * 500}), "Ali", "👑 Bosh admin", owners=owners, editors=["@e1", "@e2"])
    assert len(cap) <= 1024
    assert "Egalari (300)" in cap and "+" in cap
    assert cap.count("<b>") == cap.count("</b>") and cap.count("<i>") == cap.count("</i>")
