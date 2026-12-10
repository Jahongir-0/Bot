from services.channel_quiz_service import (
    _matches,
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
