from utils import nav_stack as n

C, U = 1, 2


def cb(*p):
    return ":".join(map(str, p))


def test_back_returns_exact_previous_screen():
    n.reset(C, U)
    lst3 = cb("col", U, "view", "all", "newest", 3, 0)
    det = cb("col", U, "card_detail", "d", "newest", 1, 2101)
    for d in (cb("nav", U, "home"), cb("nav", U, "cards"), cb("col", U, "view", "all", "newest", 1, 0), lst3, det):
        n.note_callback(C, U, d)
    assert n.resolve_back(C, U) == lst3
    assert n.resolve_back(C, U) == cb("nav", U, "cards")


def test_message_screen_falls_back_to_hardcoded():
    n.reset(C, U)
    n.note_callback(C, U, cb("nav", U, "search"))
    n.note_message(C, U)
    n.note_callback(C, U, cb("col", U, "card_detail", "srch", "newest", 1, 5))
    assert n.resolve_back(C, U) is None


def test_actions_are_never_replayed():
    n.reset(C, U)
    det = cb("col", U, "card_detail", "d", "newest", 1, 7)
    n.note_callback(C, U, cb("nav", U, "home"))
    n.note_callback(C, U, det)
    n.note_callback(C, U, cb("col", U, "lvl_do", "d", "newest", 1, 7))
    assert n.resolve_back(C, U) == det


def test_daily_back_goes_home():
    n.reset(C, U)
    n.note_callback(C, U, cb("nav", U, "home"))
    n.note_callback(C, U, cb("nav", U, "daily"))
    assert n.resolve_back(C, U) == cb("nav", U, "home")


def test_back_text_detection():
    assert n.is_back_text("⬅️ Orqaga")
    assert not n.is_back_text("⬅️")
    assert not n.is_back_text("➡️")


def test_function_level_permissions():
    from admin.permissions import normalize_toggle, perm_ok, required_perm

    assert required_perm("av2:1:cards:del_one:5::1") == "cards.delete"
    assert required_perm("av2:1:cards:unknown_act:0::1") == "cards"
    only_add = {"cards.add"}
    assert perm_ok(only_add, "cards") and perm_ok(only_add, "cards.add") and not perm_ok(only_add, "cards.delete")
    assert perm_ok({"cards"}, "cards.delete")
    assert sorted(normalize_toggle({"cards"}, "cards.delete"))[0] == "cards.add"


def test_search_text_normalize():
    from utils.search_text import normalize, tokenize

    assert normalize("Ōtsutsuki  Kaguya") == "otsutsuki kaguya"
    assert tokenize("Monkey D. Luffy") == ["monkey", "luffy"]
    assert tokenize("Eren O‘Brien") == ["eren", "obrien"]


def test_search_fuzzy_requires_all_words():
    from services.search_service import _fuzzy_match_score

    assert _fuzzy_match_score("Narutoo", ["Naruto"]) > 0.5
    assert _fuzzy_match_score("Naruto Uzumkai", ["Naruto Uzumaki"]) > 0.7
    assert _fuzzy_match_score("bunaqa pers", ["Naruto Uzumaki"]) == 0.0


def test_fine_permissions_for_all_sections():
    from admin.permissions import ALL_SUB_KEYS, perm_ok, required_perm

    assert required_perm("adm:1:groups:block_prompt:5:0:1") == "groups.block"
    assert required_perm("av2:1:season:end_go:0::1") == "season.end"
    assert required_perm("av2:1:quiz:v:0::1") is None  # menyu — bo'lim huquqi yetarli
    assert perm_ok({"groups.block"}, "groups") and not perm_ok({"groups.block"}, "groups.drop_now")
    assert len(ALL_SUB_KEYS) > 60


def test_copy_limits_per_rank():
    from utils.constants import get_rarity_meta

    expected = {"Basic": 6, "Elita": 5, "Epic": 4, "Legend": 3, "Mythic": 2, "Divine": 1, "Eternal": 1}
    for name, lim in expected.items():
        assert get_rarity_meta(name).default_drop_limit == lim


def test_translator_templates_and_words():
    from utils import translator as T

    T.load_dictionaries(force=True)
    assert T.translate_text("🏠 <b>BOSH MENU</b>", "en") == "🏠 <b>MAIN MENU</b>"
    assert T.translate_text("🪙 <b>10</b> coin  ·  ⚡ <b>3</b>-daraja  ·  🎴 <b>5</b> karta", "ru") == "🪙 <b>10</b> монет  ·  ⚡ уровень <b>3</b>  ·  🎴 карт: <b>5</b>"
    # so'z chegarasi: «Kartalaringiz» ichidagi «Karta» almashtirilmaydi; o'zbekcha tilda matn o'zgarmaydi
    assert T.translate_text("Kartalaringiz", "en") == "Kartalaringiz"
    assert T.translate_text("🏠 <b>BOSH MENU</b>", "uz") == "🏠 <b>BOSH MENU</b>"


def test_detect_lang():
    from utils.i18n import detect_lang

    assert detect_lang("ru-RU") == "ru" and detect_lang("en") == "en" and detect_lang("uz") == "uz" and detect_lang(None) == "uz"
