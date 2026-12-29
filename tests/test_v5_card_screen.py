from types import SimpleNamespace

from admin.permissions import required_perm
from keyboards.v2 import admin_v2_card_detail_kb, admin_v2_edit_fields_kb


def _texts(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


def test_card_screen_has_navigation_and_respects_permissions():
    card = SimpleNamespace(id=5, dropped_count=0, is_event_card=False, is_deleted=False)
    viewer = _texts(admin_v2_card_detail_kb(1, card, perms={"cards.view"}))
    assert "Keyingi karta ▶️" in viewer
    assert "✏️ Tahrirlash" not in viewer and "🗑 O‘chirish" not in viewer
    assert "🔄 AniList’dan yangilash" in _texts(admin_v2_edit_fields_kb(1, 5))


def test_new_card_actions_are_permission_checked():
    assert required_perm("av2:1:cards:nbr:5:next:1") == "cards.view"
    for act in ("chsync", "ani_ref", "ani_ok"):
        assert required_perm(f"av2:1:cards:{act}:5::1") == "cards.edit"
