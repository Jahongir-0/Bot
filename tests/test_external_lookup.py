import asyncio

from services import external_lookup as ext


def _run(coro):
    return asyncio.run(coro)


def test_provider_hint_routing():
    assert ext.provider_for_hint("Futbol") == "football"
    assert ext.provider_for_hint("mashina") == "car"
    assert ext.provider_for_hint("Jujutsu Kaisen") is None


def test_football_and_car_search_parse_api_payloads(monkeypatch):
    async def fake(url, params=None):
        if "sportsdb" in url:
            return {"player": [
                {"idPlayer": "1", "strPlayer": "Lionel Messi", "strSport": "Soccer", "strTeam": "Inter Miami",
                 "strPlayerAlternate": "Leo, La Pulga"},
                {"strPlayer": "Somebody", "strSport": "Basketball"},
            ]}
        if url.endswith("GetAllMakes"):
            return {"Results": [{"Make_Name": "TOYOTA"}, {"Make_Name": "ALFA ROMEO"}, {"Make_Name": "BMW"}]}
        return {"Results": [{"Model_Name": "Supra"}, {"Model_Name": "Camry"}]}

    monkeypatch.setattr(ext, "_get_json", fake)
    monkeypatch.setattr(ext, "_makes_cache", (0.0, {}))
    players = _run(ext.search_footballers("Messi"))
    assert [p["name"] for p in players] == ["Lionel Messi"] and players[0]["media_type"] == "Football"
    assert players[0]["titles"] == ["Inter Miami"]

    cars = _run(ext.search_cars("toyota sup"))
    assert [c["name"] for c in cars] == ["Toyota Supra"] and cars[0]["media_type"] == "Car"
    assert _run(ext.search_cars("unknownmake x")) == []
    assert _run(ext.build_external_profile(cars[0]))["aliases"][0] == "Toyota Supra"


def test_cas_check_and_failure(monkeypatch):
    ext._cas_cache.clear()

    async def banned(url, params=None):
        return {"ok": True, "result": {"offenses": 3}}

    monkeypatch.setattr(ext, "_get_json", banned)
    assert _run(ext.check_cas(111)) == {"banned": True, "offenses": 3}
    assert "spammerlar" in ext.cas_line({"banned": True, "offenses": 3})

    async def down(url, params=None):
        return None

    monkeypatch.setattr(ext, "_get_json", down)
    assert _run(ext.check_cas(222)) is None
    assert "tekshirib bo‘lmadi" in ext.cas_line(None)


def test_find_profile_any_routes_by_media_type(monkeypatch):
    import asyncio

    from services import external_lookup as ext

    async def fake_players(q):
        return [{"name": "Lionel Messi", "node": {"strPlayer": "Lionel Messi"}}]

    async def fake_profile(node):
        return {"character_name": "Lionel Messi", "description": "x"}

    monkeypatch.setattr(ext, "search_footballers", fake_players)
    monkeypatch.setattr(ext, "_football_profile", fake_profile)
    assert asyncio.run(ext.find_profile_any("Football", "", "Messi"))["character_name"] == "Lionel Messi"
    assert asyncio.run(ext.find_profile_any("Football", "", "Ronaldo")) is None
    assert asyncio.run(ext.find_profile_any("Other", "", "X")) is None
    assert ext.supports_remote_profile("Car") and not ext.supports_remote_profile("Other")


def test_wikipedia_profile_matches_title_and_media(monkeypatch):
    import asyncio

    from services import external_lookup as ext

    async def fake_get(url, params=None):
        return {"query": {"pages": {
            "1": {"index": 2, "title": "Other", "extract": "Nothing", "pageid": 1},
            "2": {"index": 1, "title": "Darth Vader", "extract": "Darth Vader from Star Wars.", "pageid": 2},
        }}}

    async def fake_tr(text):
        return "tarjima", True

    monkeypatch.setattr(ext, "_get_json", fake_get)
    monkeypatch.setattr(ext, "_translate_to_uzbek", fake_tr)
    profile = asyncio.run(ext.find_profile_any("Movie", "Star Wars", "Darth Vader"))
    assert profile["description"] == "tarjima" and profile["source"] == "Wikipedia:2"
    assert asyncio.run(ext.find_profile_any("Movie", "Matrix", "Darth Vader")) is None
