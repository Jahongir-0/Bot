from admin.permissions import ALL_SUB_KEYS
from services import admin_staff_logic as L
from utils.constants import ADMIN_PERMISSION_SECTIONS


def test_profession_perms_are_valid_keys():
    valid = {k for k, _ in ADMIN_PERMISSION_SECTIONS} | ALL_SUB_KEYS
    for p in L.PROFESSIONS.values():
        assert p.perms, p.key
        assert all(x in valid for x in p.perms), (p.key, [x for x in p.perms if x not in valid])
        assert len(p.titles) == len(L.LEVEL_TIERS)


def test_level_curve():
    assert L.level_from_xp(0) == 1 and L.level_from_xp(49) == 1 and L.level_from_xp(50) == 2
    assert L.level_from_xp(200) == 3 and L.level_from_xp(4050) == 10
    lv, into, need = L.progress(120)
    assert lv == 2 and into == 70 and need == 150
    assert L.xp_bar(5, 10) == "▰▰▰▰▰▱▱▱▱▱"


def test_titles_grow_with_level():
    assert L.title_for("card_master", 1).endswith("Karta Shogirdi")
    assert L.title_for("card_master", 6).endswith("Karta Ustasi")
    assert L.title_for("card_master", 99).endswith("Karta Allomasi")
    assert L.title_for(None, 5) == "🛡 Admin"


def test_xp_depends_only_on_number_of_cards_added():
    """Karta qo'shish XP si faqat soniga bog'liq — usuli (bittalab/ZIP/ommaviy) farq qilmaydi."""
    per = L.CARD_ADD_XP
    assert L.action_xp("create_card") == (per, "cards_added", 1)
    assert L.action_xp("card_quick_add")[0] == per
    xp, stat, n = L.action_xp("zip_import", None, {"added": 40})
    assert (stat, n) == ("cards_added", 40) and xp == per * 40
    xp, _, n = L.action_xp("batch_add_cards", "12", {})
    assert n == 12 and xp == per * 12
    # 50 ta bittalab = 50 ta ZIP bilan
    assert per * 50 == L.action_xp("zip_import", None, {"added": 50})[0]
    assert L.action_xp("noma'lum_amal")[0] == L.DEFAULT_XP == 0


def test_edit_and_level_changes_give_no_xp():
    for act in ("edit_card", "set_card_preset_level", "give_card_level", "set_card_state", "soft_delete_card", "adjust_coins"):
        assert L.action_xp(act)[0] == 0, act


def test_xp_only_for_own_profession_functions():
    card_master = set(L.profession_perms("card_master"))
    assert L.xp_allowed("create_card", card_master)
    assert not L.xp_allowed("ban_user", card_master)       # karta ustasi ban qilib XP yig'a olmaydi
    warden = set(L.profession_perms("user_warden"))
    assert L.xp_allowed("ban_user", warden) and not L.xp_allowed("create_card", warden)
    assert L.xp_allowed("create_card", None)                # kasb/rol yo'q — cheklanmaydi


def test_danger_rules():
    rows = [("soft_delete_card", {}, 30)] * 3
    assert [(r.key, s) for r, _v, s in L.evaluate_rows(rows)] == [("card_delete", 1)]
    rows = [("soft_delete_card", {}, 30)] * 8
    assert [(r.key, s) for r, _v, s in L.evaluate_rows(rows)] == [("card_delete", 2)]
    # oyna tashqarisidagi (eski) harakatlar hisobga olinmaydi
    assert L.evaluate_rows([("soft_delete_card", {}, 99999)] * 20) == []
    coins = [("adjust_coins", {"delta": -300_000}, 10)]
    assert [r.key for r, _v, _s in L.evaluate_rows(coins)] == ["coin_take"]
    assert L.evaluate_rows([("adjust_coins", {"delta": 50_000}, 10)]) == []


def test_notify_defaults_are_quiet():
    # Ma'lumot beruvchi xabarlar standart holatda hech kimga kelmaydi
    for cat in ("drop_schedule", "group_events", "season", "live_feed", "network"):
        assert not L.notify_enabled(cat, {}, True) and not L.notify_enabled(cat, {}, False), cat
    # xavfsizlik bosh adminda o'chirilmaydi
    assert L.notify_enabled("security", {"security": False}, True)
    assert not L.notify_enabled("security", {}, False)
    # bosh admin admin uchun xabar toifasini yoqishi mumkin
    assert L.notify_enabled("drop_schedule", {"drop_schedule": True}, False)


def test_describe_action_is_human_readable():
    assert "Gojo" in L.describe_action("create_card", "card", "5", {"character": "Gojo", "rarity": "Epic"})
    assert "−500" in L.describe_action("adjust_coins", "user", "1", {"delta": -500, "balance_after": 10})
    assert "ta" in L.describe_action("zip_import", "cards", None, {"added": 12})
