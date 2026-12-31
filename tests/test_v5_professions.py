from services import admin_staff_logic as L


def test_removing_a_profession_removes_its_rights():
    perms = L.perms_after_change(L.profession_perms("card_master") + ["support.reply"], ["card_master"], [])
    assert perms == ["support.reply"]
