from services import admin_staff_logic as L


def test_every_profession_is_listed_once():
    listed = [key for _title, keys in L.PROFESSION_GROUPS for key in keys]
    assert sorted(listed) == sorted(L.PROFESSIONS)


def test_new_professions_never_get_dangerous_rights():
    for p in L.PROFESSIONS.values():
        assert not {"users.balance", "memory", "admins"} & set(p.perms), p.key


def test_removing_a_profession_removes_its_rights():
    perms = L.perms_after_change(L.profession_perms("card_master") + ["support.reply"], ["card_master"], [])
    assert perms == ["support.reply"]
