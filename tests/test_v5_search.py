import pytest

from models.card import Card
from services.search_service import SearchService, text_matches
from utils.search_text import normalize, tokenize


def test_words_match_without_apostrophes_and_short_words_only_at_start():
    assert text_matches(tokenize("ogil"), normalize("O‘g‘il bola"))
    assert not text_matches(["ai"], normalize("Jujutsu Kaisen"))
    assert text_matches(["ai"], normalize("Ai Hoshino"))


@pytest.mark.asyncio
async def test_translation_keys_are_not_searchable(db_session):
    db_session.add(Card(card_code="CRD-S1", character_name="Zzqx Tester", anime_name="Qqz", image="x",
                        rarity="Basic", base_value=1, i18n={"ru": {"name": "Тестер", "anime": "Кузь"}}, dropped_count=1))
    await db_session.flush()
    for wrong in ("name", "anime"):
        cards, _ = await SearchService.search_catalog_cards(db_session, mode="any", query=wrong)
        assert "Zzqx Tester" not in [c.character_name for c in cards]
    cards, _ = await SearchService.search_catalog_cards(db_session, mode="any", query="Тестер")
    assert [c.character_name for c in cards] == ["Zzqx Tester"]
