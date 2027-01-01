from keyboards.v2 import admin_rbac_sub_kb


def test_rbac_function_picker_builds_for_all_sections():
    from admin.permissions import SUB_PERMISSIONS

    kb = admin_rbac_sub_kb(1, 2, "", {"cards.add"})
    assert len(kb.inline_keyboard) == len(SUB_PERMISSIONS) + 1
    for sec in SUB_PERMISSIONS:
        assert admin_rbac_sub_kb(1, 2, sec, {sec}).inline_keyboard


def test_profession_guides_fit_telegram_limit():
    from services import admin_staff_logic as L

    for key in L.PROFESSIONS:
        assert 50 < len(L.profession_guide(key)) < 4000
    assert "Bosh adminga" in L.profession_guide("group_guardian")
