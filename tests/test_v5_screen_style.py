from utils.screen_style import DIVIDER, style_header


def test_only_capital_titles_get_a_divider():
    assert style_header("👤 <b>USER BOSHQARUVI</b>\n\nMatn") == f"👤 <b>USER BOSHQARUVI</b>\n{DIVIDER}\nMatn"
    assert style_header("✅ <b>Ali</b> qo‘shildi\n\nMatn") is None
    assert style_header("📢 <b>KANAL MARKAZI</b>\n" + DIVIDER + "\nMatn") is None
