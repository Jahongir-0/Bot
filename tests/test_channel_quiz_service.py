import pytest

from services.hub_service import HubService
from services.channel_quiz_service import (
    _matches,
    _publish_question,
    _question_text,
    format_ranking,
    normalize,
    parse_answers,
)


def test_normalize_and_parse_answers():
    assert normalize("  Narutoʼ Uzumaki! ") == "naruto uzumaki"
    assert parse_answers("Naruto, Naruto Uzumaki; Sasuke\nSasuke") == [
        "naruto",
        "naruto uzumaki",
        "sasuke",
    ]


def test_matches_accepts_aliases_and_compact_spacing():
    assert _matches("Naruto-Uzumaki", ["naruto uzumaki"])
    assert _matches("narutouzumaki", ["Naruto Uzumaki"])
    assert not _matches("sasuke", ["naruto"])


def test_format_ranking_orders_and_uses_total():
    text = format_ranking(
        {
            "1": {"name": "Ali", "correct": 2, "coins": 400},
            "2": {"name": "Vali", "correct": 1, "coins": 200},
        },
        3,
    )
    assert "🥇 <b>Ali</b>" in text
    assert "2/3" in text
    assert "🥈 <b>Vali</b>" in text


def test_question_text_directs_answers_to_comments():
    assert "Javobni <b>izohda</b> yozing" in _question_text({"text": "Savol"}, 50)


@pytest.mark.asyncio
async def test_quiz_question_posts_without_inline_markup(monkeypatch):
    calls = []

    async def fake_post_to_channels(text, photo=None):
        calls.append((text, photo))
        return [(-100123, 456)]

    monkeypatch.setattr(HubService, "post_to_channels", staticmethod(fake_post_to_channels))

    posts = await _publish_question("Savol", {"photo": "photo-id"})

    assert calls == [("Savol", "photo-id")]
    assert posts == [(-100123, 456)]
