from unittest.mock import AsyncMock

import pytest

from services.anime_profile_service import AnimeProfileService
from services.card_service import CardService


@pytest.fixture(autouse=True)
def clear_anime_profile_cache(monkeypatch):
    from services import anime_profile_service

    anime_profile_service._CACHE.clear()
    anime_profile_service._PROFILE_CACHE.clear()
    anime_profile_service._TRANSLATION_CACHE.clear()
    translate = AsyncMock(side_effect=lambda value: (value, True))
    monkeypatch.setattr(anime_profile_service, "_translate_to_uzbek", translate)


@pytest.mark.asyncio
async def test_anilist_profile_matches_character_alias_and_cleans_description(monkeypatch):
    media = {
        "characters": {
            "nodes": [
                {
                    "id": 62,
                    "name": {
                        "full": "Naruto Uzumaki",
                        "native": "うずまきナルト",
                        "alternative": ["Uzumaki Naruto", "Seventh Hokage"],
                    },
                    "description": "**Ninja** from [Konoha](https://example.test).<br>Hokage.",
                    "dateOfBirth": {"year": 1990, "month": 10, "day": 10},
                    "age": "17",
                    "gender": "Male",
                    "bloodType": "B",
                }
            ]
        }
    }
    monkeypatch.setattr(AnimeProfileService, "_fetch_media", AsyncMock(return_value=media))
    fallback = AsyncMock()
    monkeypatch.setattr(AnimeProfileService, "_fetch_character", fallback)

    profile = await AnimeProfileService.find_profile("Naruto", "Uzumaki Naruto")

    assert profile == {
        "character_name": "Naruto Uzumaki",
        "description": "Ninja from Konoha. Hokage.",
        "aliases": ["Naruto Uzumaki", "うずまきナルト", "Uzumaki Naruto", "Seventh Hokage"],
        "facts": [
            {"label": "Tug‘ilgan sanasi", "value": "10-oktabr, 1990-yil"},
            {"label": "Jinsi", "value": "Erkak"},
            {"label": "Yoshi", "value": "17"},
            {"label": "Qon guruhi", "value": "B"},
        ],
        "language": "uz",
        "source": "AniList:62",
    }
    fallback.assert_not_called()


@pytest.mark.asyncio
async def test_anilist_lookup_uses_fallback_when_media_cast_does_not_match(monkeypatch):
    monkeypatch.setattr(
        AnimeProfileService,
        "_fetch_media",
        AsyncMock(return_value={"characters": {"nodes": []}}),
    )
    monkeypatch.setattr(
        AnimeProfileService,
        "_fetch_character",
        AsyncMock(return_value={
            "id": 391,
            "name": {"full": "Obscure Hero", "native": "英雄", "alternative": ["Hero"]},
            "description": "A rare character.",
            "media": {
                "nodes": [{"title": {"romaji": "Rare Anime", "english": None, "native": "レア"}}]
            },
        }),
    )

    profile = await AnimeProfileService.find_profile("Rare Anime", "Hero")

    assert profile["description"] == "A rare character."
    assert "Obscure Hero" in profile["aliases"]


@pytest.mark.asyncio
async def test_create_card_auto_fills_missing_profile_only_for_anime(db_session, monkeypatch):
    lookup = AsyncMock(return_value={
        "character_name": "Auto Hero",
        "description": "Automatically loaded description.",
        "aliases": ["Auto Hero", "AH"],
        "source": "AniList:1",
    })
    monkeypatch.setattr(AnimeProfileService, "find_profile", lookup)

    anime = await CardService.create_card(
        db_session,
        "Auto Hero",
        "Auto Anime",
        "https://x/auto-anime.png",
        "Epic",
        1000,
        auto_fill_profile=True,
    )
    manga = await CardService.create_card(
        db_session,
        "Manual Hero",
        "Auto Anime",
        "https://x/manual-manga.png",
        "Epic",
        1000,
        media_type="Manga",
        auto_fill_profile=True,
    )

    assert anime.aliases == ["Auto Hero", "AH"]
    assert anime.metadata_json["description"] == "Automatically loaded description."
    assert anime.metadata_json["profile_source"] == "AniList:1"
    assert manga.aliases == []
    assert manga.metadata_json == {}
    lookup.assert_awaited_once_with("Auto Anime", "Auto Hero")


@pytest.mark.asyncio
async def test_existing_complete_local_profile_avoids_api_lookup(db_session, monkeypatch):
    await CardService.create_card(
        db_session,
        "Local Hero",
        "Local Anime",
        "https://x/local-first.png",
        "Epic",
        1000,
        aliases=["Local Alias"],
        metadata_json={"description": "Local description"},
    )
    lookup = AsyncMock()
    monkeypatch.setattr(AnimeProfileService, "find_profile", lookup)

    card = await CardService.create_card(
        db_session,
        "Local Hero",
        "Local Anime",
        "https://x/local-second.png",
        "Legend",
        1000,
        auto_fill_profile=True,
    )

    assert card.aliases == ["Local Alias"]
    assert card.metadata_json["description"] == "Local description"
    lookup.assert_not_called()


@pytest.mark.asyncio
async def test_api_profile_updates_new_and_previously_blank_exact_variants(db_session, monkeypatch):
    first = await CardService.create_card(
        db_session,
        "Blank Hero",
        "Blank Anime",
        "https://x/blank-first.png",
        "Epic",
        1000,
    )
    second = await CardService.create_card(
        db_session,
        "Blank Hero",
        "Blank Anime",
        "https://x/blank-second.png",
        "Legend",
        1000,
    )
    unrelated = await CardService.create_card(
        db_session,
        "Other Hero",
        "Blank Anime",
        "https://x/other-person.png",
        "Epic",
        1000,
    )
    lookup = AsyncMock(return_value={
        "character_name": "Blank Hero",
        "description": "API description",
        "aliases": ["Blank Hero", "BH"],
        "source": "AniList:99",
    })
    monkeypatch.setattr(AnimeProfileService, "find_profile", lookup)

    third = await CardService.create_card(
        db_session,
        "Blank Hero",
        "Blank Anime",
        "https://x/blank-third.png",
        "Mythic",
        1000,
        auto_fill_profile=True,
    )
    for card in (first, second, third):
        await db_session.refresh(card)

    assert all(card.aliases == ["Blank Hero", "BH"] for card in (first, second, third))
    assert all(
        card.metadata_json.get("description") == "API description"
        for card in (first, second, third)
    )
    assert unrelated.aliases == []
    assert unrelated.metadata_json == {}


@pytest.mark.asyncio
async def test_startup_api_refresh_updates_every_exact_variant_and_reports_progress(
    db_session, monkeypatch
):
    cards = [
        await CardService.create_card(
            db_session,
            "Startup Hero",
            "Startup Anime",
            f"https://x/startup-{index}.png",
            "Epic",
            1000,
            aliases=["Old"] if index == 1 else [],
            metadata_json={"description": "Old description"} if index == 1 else {},
        )
        for index in range(1, 3)
    ]
    async def lookup(anime, character):
        if anime == "Startup Anime" and character == "Startup Hero":
            return {
                "character_name": "Startup Hero",
                "description": "Fresh API description",
                "aliases": ["Startup Hero", "Fresh Alias"],
                "source": "AniList:500",
            }
        return None

    monkeypatch.setattr(AnimeProfileService, "find_profile", lookup)
    progress = []

    async def report(updated, total, character, anime):
        progress.append((updated, total, character, anime))

    stats = await CardService.refresh_shared_profiles_from_api(db_session, report)
    for card in cards:
        await db_session.refresh(card)

    assert stats["updated_cards"] == 2
    assert stats["api_profiles"] == 1
    assert [item[0] for item in progress] == list(range(1, stats["total_cards"] + 1))
    assert progress[-1][:2] == (stats["total_cards"], stats["total_cards"])
    assert all(card.aliases == ["Startup Hero", "Fresh Alias"] for card in cards)
    assert all(
        card.metadata_json["description"] == "Fresh API description"
        for card in cards
    )


@pytest.mark.asyncio
async def test_startup_profile_keeps_uzbek_facts_and_language(db_session, monkeypatch):
    card = await CardService.create_card(
        db_session,
        "Fact Hero",
        "Fact Anime",
        "https://x/fact.png",
        "Epic",
        1000,
    )
    monkeypatch.setattr(
        AnimeProfileService,
        "find_profile",
        AsyncMock(
            side_effect=lambda anime, character: {
                "character_name": "Fact Hero",
                "description": "Bu qahramon haqida o‘zbekcha tavsif.",
                "aliases": ["Fact Hero"],
                "facts": [{"label": "Bo‘yi", "value": "164,2 sm"}],
                "language": "uz",
                "source": "AniList:700",
            }
            if (anime, character) == ("Fact Anime", "Fact Hero")
            else None
        ),
    )

    stats = await CardService.refresh_shared_profiles_from_api(db_session)
    await db_session.refresh(card)

    assert stats["updated_cards"] == 1
    assert card.metadata_json["profile_language"] == "uz"
    assert card.metadata_json["profile_facts"] == [
        {"label": "Bo‘yi", "value": "164,2 sm"},
    ]
