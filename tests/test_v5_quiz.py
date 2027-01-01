from admin.permissions import required_perm


def test_channel_quiz_uses_the_quiz_permission():
    for act in ("quiz_manual", "quiz_auto", "quiz_stop", "quiz_confirm"):
        assert required_perm(f"av2:1:chub:{act}:0::1") == "quiz"
