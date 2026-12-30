from admin.v2.json_import import build_ai_prompt


def test_ai_prompt_uses_the_six_public_ranks_only():
    prompt = build_ai_prompt()
    assert "6 = " in prompt and "85–100 ball" in prompt
    assert "Eternal" not in prompt
