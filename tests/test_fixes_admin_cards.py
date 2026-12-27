from datetime import timedelta

import pytest
from sqlalchemy import select

from config.settings import get_settings
from models.admin import Ban
from models.base import utcnow
from models.card import Card
from models.transaction import CoinTransaction
from models.user import User
from models.user_card import UserCard
from models.v2_features import AdminRole
from services.admin_service import AdminService
from services.auction_wishlist_service import AuctionWishlistService
from services.card_level_service import CardLevelService
from services.card_service import CardService
from services.collection_service import CollectionService
from services.event_service import EventService
from services.gameplay_service import GameplayService
from services.ranking_service import RankingService
from services.search_service import SearchService
from services.security_backup_service import SecurityBackupService
from services.transfer_service import TransferService
from services.user_service import UserService
from utils.callback_data import AdmV2Cb, CollectionCb, GiveCb, SearchCb, safe_callback_text
from utils.constants import RankingMode
from utils.formatting import format_profile_message
from keyboards.v2 import admin_v2_cards_menu_kb
from keyboards.collection import collection_summary_kb


def test_admin_v2_cards_menu_keyboard_accepts_owner_only():
    markup = admin_v2_cards_menu_kb(7194951051)
    assert markup.inline_keyboard


def test_search_callback_text_with_colon_is_safe_and_collection_has_search():
    query = "Danganronpa: The Animation"
    safe_query = safe_callback_text(query)
    packed = SearchCb(owner_id=123, action="results", mode="cat_anime", query=safe_query, page=1).pack()
    unpacked = SearchCb.unpack(packed)

    assert ":" not in safe_query
    assert "Danganronpa" in safe_query
    assert ":" not in unpacked.query

    markup = collection_summary_kb(123)
    assert any(
        button.text == "🔍 QIDIRISH"
        for row in markup.inline_keyboard
        for button in row
    )


@pytest.mark.asyncio
async def test_duplicate_card_channel_posts_remove_extra(monkeypatch):
    from services import card_channel_service

    first = card_channel_service.CardChannelPost(
        card_id=123,
        chat_id=-100123,
        message_id=100,
        is_photo=True,
        cap_hash="first",
        img_hash="image",
    )
    first.id = 1
    extra = card_channel_service.CardChannelPost(
        card_id=123,
        chat_id=-100123,
        message_id=101,
        is_photo=True,
        cap_hash="second",
        img_hash="image",
    )
    extra.id = 2

    class Result:
        def scalars(self):
            return self

        def all(self):
            return [first, extra]

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def execute(self, _query):
            return Result()

        async def delete(self, post):
            Session.deleted.append(post)

        async def commit(self):
            Session.committed = True

    Session.deleted = []
    Session.committed = False

    monkeypatch.setattr(card_channel_service, "get_session", lambda: Session())

    class Bot:
        async def delete_message(self, chat_id, message_id):
            Bot.deleted.append((chat_id, message_id))
            return True

    Bot.deleted = []

    removed = await card_channel_service.remove_duplicate_channel_posts(Bot())

    assert removed == 1
    assert Session.deleted == [first]
    assert Bot.deleted == [(-100123, 100)]
    assert Session.committed is True


def test_admin_i18n_normalization():
    from webapp.admin_api import _clean_i18n

    clean = _clean_i18n({
        "en": {"character_name": "  Naruto Uzumaki  ", "anime_name": "Naruto", "description": " Ninja "},
        "ru": {"character_name": "Наруто Удзумаки", "anime_name": "Наруто"},
        "xx": {"character_name": "ignored"},
    })
    assert clean["en"]["character_name"] == "Naruto Uzumaki"
    assert clean["ru"]["anime_name"] == "Наруто"
    assert "xx" not in clean


def test_upload_deduplicates_identical_bytes(tmp_path, monkeypatch):
    from webapp import admin_api

    monkeypatch.setattr(admin_api, "UPLOAD_DIR", tmp_path)
    raw = b"\xff\xd8\xff\xe0" + b"same-image-content"
    first = admin_api._save_upload_bytes(raw)
    second = admin_api._save_upload_bytes(raw)
    assert first == second
    assert len(list(tmp_path.iterdir())) == 1


def test_cleanup_local_upload_only_removes_safe_file(tmp_path, monkeypatch):
    from webapp import admin_api

    monkeypatch.setattr(admin_api, "UPLOAD_DIR", tmp_path)
    orphan = tmp_path / "orphan.webp"
    orphan.write_bytes(b"orphan")
    assert admin_api._cleanup_local_upload_file("local:orphan.webp") is True
    assert not orphan.exists()
    assert admin_api._cleanup_local_upload_file("https://example.com/remote.webp") is False
    assert admin_api._cleanup_local_upload_file("local:../outside.webp") is False


@pytest.mark.asyncio
async def test_card_channel_missing_reconcile_has_safe_no_channel_result(monkeypatch):
    from services import card_channel_service

    # No configured channel means reconciliation must be a no-op.
    async def no_channels():
        return []

    monkeypatch.setattr(card_channel_service, "get_channels", no_channels)
    assert await card_channel_service.reconcile_missing_cards(None) == 0


def test_webapp_nav_permission_filter_is_present():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "webapp" / "static" / "admin.js").read_text(encoding="utf-8")
    assert "const NAV_PERMS" in source
    assert "function navAllowed(id)" in source
    assert "NAV.filter(([id]) => navAllowed(id))" in source
    assert 'p === "cards"' not in source


def test_webapp_simple_card_studio_is_present():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "webapp" / "static" / "admin.js").read_text(encoding="utf-8")
    assert "Media nomi" in source
    assert "Personaj ismi" in source
    assert "kind=char" not in source
    assert "Yana rasm qo‘shish" in source


def test_admin_panel_navigation_is_structured_and_dashboard_is_open():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "webapp" / "static" / "admin.js").read_text(encoding="utf-8")
    css = (Path(__file__).resolve().parents[1] / "webapp" / "static" / "admin.css").read_text(encoding="utf-8")
    assert '["dash", "📊", "Boshqaruv"]' in js
    assert '["studio", "➕", "Karta qo‘shish"]' in js
    assert 'if (id === "dash") return true;' in js
    assert "adm-nav-btn" in js
    assert ".adm-nav-btn" in css


def test_bot_trading_handlers_have_safe_error_paths():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    coin_gift = (root / "handlers" / "coin_gift.py").read_text(encoding="utf-8")
    offer = (root / "handlers" / "offer.py").read_text(encoding="utf-8")
    auction = (root / "handlers" / "auction.py").read_text(encoding="utf-8")
    assert "Coin gift confirm failed" in coin_gift
    assert "Offer accept failed" in offer
    assert "Offer reject failed" in offer
    assert "Auction bid failed" in auction
    assert "Auction custom bid failed" in auction


def test_duplicate_channel_config_is_deduplicated():
    from services.card_channel_service import dedupe_channels

    result = dedupe_channels([
        {"id": -100123, "auto": True},
        {"id": "-100123", "auto": False},
        {"id": -100456, "auto": True},
    ])

    assert [item["id"] for item in result] == [-100123, -100456]
    assert result[0]["auto"] is True


def test_startup_reconciles_card_channel_duplicates():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text(encoding="utf-8")
    assert "remove_duplicate_channel_posts(bot)" in source
    assert "refresh_shared_profiles_from_api" in source
    assert "sync_all_active_cards(bot, return_details=True)" in source
    assert "Karta ma’lumoti tekshirilmoqda" in source
    assert "Faqat shu xabar yangilanmoqda" in source
    assert "Yangilangan kanal postlari" in source
    assert source.count("await bot.send_message(") == 1
    assert source.count("sync_all_active_cards(bot, return_details=True)") == 1
    assert "reconcile_missing_cards(bot)" not in source


def test_card_detail_restores_admin_management_actions():
    card = Card(
        id=123,
        card_code="CRD-TEST",
        character_name="Admin Hero",
        anime_name="Admin Anime",
        image="https://x/admin.png",
        rarity="Epic",
        rank=100,
        base_value=1000,
        dropped_count=0,
        is_event_card=False,
        is_deleted=False,
        media_type="Anime",
    )
    from keyboards.v2 import admin_v2_card_detail_kb, admin_v2_edit_fields_kb

    detail = admin_v2_card_detail_kb(999999, card, is_super=True)
    detail_texts = [
        button.text
        for row in detail.inline_keyboard
        for button in row
    ]
    assert "🎁 Userga berish" in detail_texts
    assert "⭐ Lvl +" in detail_texts
    assert "🧬 Tur" in detail_texts
    assert "🎯 Eventga" in detail_texts
    assert "🏛 Bot do‘koni" in detail_texts
    assert "🔁 Karta holati" in detail_texts

    edit = admin_v2_edit_fields_kb(999999, 1)
    assert any(
        button.text == "💪 Kuch"
        for row in edit.inline_keyboard
        for button in row
    )


def test_card_gift_menu_routes_to_transfer_handler():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    menu = (root / "handlers" / "coin_gift.py").read_text(encoding="utf-8")
    transfer = (root / "handlers" / "transfer.py").read_text(encoding="utf-8")

    assert 'target="give_card"' in menu
    assert 'NavCb.filter(F.target == "give_card")' in transfer
    assert 'NavCb.filter(F.target == "give")' not in transfer


@pytest.mark.asyncio
async def test_character_profile_description_aliases_reconcile_across_variants(db_session):
    first = await CardService.create_card(
        db_session, "Shared Hero", "Shared Anime", "https://x/first.png", "Epic",
        1000,
        aliases=["Shared"],
        metadata_json={"description": "Canonical shared description"},
    )
    second = await CardService.create_card(
        db_session, "Shared Hero", "Shared Anime", "https://x/second.png", "Legend",
        1000,
        aliases=["Hero"],
        metadata_json={},
    )
    await db_session.flush()

    await CardService.reconcile_shared_profiles(db_session)
    await db_session.refresh(first)
    await db_session.refresh(second)

    assert first.aliases == ["Shared", "Hero"]
    assert second.aliases == ["Shared", "Hero"]
    assert (first.metadata_json or {}).get("description") == "Canonical shared description"
    assert (second.metadata_json or {}).get("description") == "Canonical shared description"


@pytest.mark.asyncio
async def test_character_profile_i18n_reconciles_across_variants(db_session):
    first = await CardService.create_card(
        db_session, "I18n Hero", "I18n Anime", "https://x/i18n-first.png", "Epic",
        1000,
        aliases=["I18n"],
        metadata_json={"description": "Shared description"},
    )
    first.i18n = {"en": {"character_name": "I18n Hero EN", "description": "English description"}}
    second = await CardService.create_card(
        db_session, "I18n Hero", "I18n Anime", "https://x/i18n-second.png", "Legend",
        1000,
        aliases=["Hero I18n"],
        metadata_json={},
    )
    second.i18n = {"ru": {"character_name": "Герой I18n", "description": "Русское описание"}}
    await db_session.flush()

    await CardService.reconcile_shared_profiles(db_session)
    await db_session.refresh(first)
    await db_session.refresh(second)

    for card in (first, second):
        i18n = card.i18n or {}
        assert i18n["en"]["character_name"] == "I18n Hero EN"
        assert i18n["ru"]["character_name"] == "Герой I18n"


@pytest.mark.asyncio
async def test_character_profile_uses_latest_variant_updates(db_session):
    older = await CardService.create_card(
        db_session, "Latest Hero", "Latest Anime", "https://x/latest-old.png", "Epic",
        1000,
        aliases=["Old alias"],
        metadata_json={"description": "Old description"},
    )
    newer = await CardService.create_card(
        db_session, "Latest Hero", "Latest Anime", "https://x/latest-new.png", "Legend",
        1000,
        aliases=["New alias"],
        metadata_json={"description": "Newest description"},
    )
    await db_session.flush()

    older.updated_at = utcnow() - timedelta(minutes=10)
    newer.updated_at = utcnow()
    await db_session.flush()

    await CardService.reconcile_shared_profiles(db_session)
    await db_session.refresh(older)
    await db_session.refresh(newer)

    assert older.aliases == ["Old alias", "New alias"]
    assert newer.aliases == ["Old alias", "New alias"]
    assert (older.metadata_json or {}).get("description") == "Newest description"
    assert (newer.metadata_json or {}).get("description") == "Newest description"


@pytest.mark.asyncio
async def test_shared_profile_requires_matching_media_type_anime_and_character(db_session):
    naruto = await CardService.create_card(
        db_session,
        "Naruto Uzumaki",
        "Naruto",
        "https://x/naruto-anime.png",
        "Epic",
        1000,
        media_type="Anime",
        aliases=["Naruto"],
        metadata_json={"description": "Anime ninja"},
    )
    sasuke = await CardService.create_card(
        db_session,
        "Sasuke Uchiha",
        "Naruto",
        "https://x/sasuke-anime.png",
        "Epic",
        1000,
        media_type="Anime",
        aliases=["Sasuke"],
        metadata_json={"description": "Sasuke description"},
    )
    naruto_manga = await CardService.create_card(
        db_session,
        "Naruto Uzumaki",
        "Naruto",
        "https://x/naruto-manga.png",
        "Legend",
        1000,
        media_type="Manga",
        aliases=["Manga Naruto"],
        metadata_json={"description": "Manga ninja"},
    )

    await CardService.apply_shared_profile(
        db_session, naruto, description="Updated anime profile", aliases=["Konoha Hero"]
    )
    await db_session.refresh(naruto)
    await db_session.refresh(sasuke)
    await db_session.refresh(naruto_manga)

    assert naruto.aliases == ["Konoha Hero"]
    assert (naruto.metadata_json or {}).get("description") == "Updated anime profile"
    assert sasuke.aliases == ["Sasuke"]
    assert (sasuke.metadata_json or {}).get("description") == "Sasuke description"
    assert naruto_manga.aliases == ["Manga Naruto"]
    assert (naruto_manga.metadata_json or {}).get("description") == "Manga ninja"


@pytest.mark.asyncio
async def test_card_creation_inherits_and_updates_only_exact_profile_variants(db_session):
    first = await CardService.create_card(
        db_session,
        "Exact Hero",
        "Exact Media",
        "https://x/exact-first.png",
        "Epic",
        1000,
        media_type="Anime",
        aliases=["Hero One"],
        metadata_json={"description": "First profile"},
    )
    second = await CardService.create_card(
        db_session,
        "Exact Hero",
        "Exact Media",
        "https://x/exact-second.png",
        "Legend",
        1000,
        media_type="Anime",
    )
    await db_session.refresh(first)
    await db_session.refresh(second)

    assert second.aliases == first.aliases == ["Hero One"]
    assert (second.metadata_json or {}).get("description") == "First profile"

    newest = await CardService.create_card(
        db_session,
        "Exact Hero",
        "Exact Media",
        "https://x/exact-newest.png",
        "Mythic",
        1000,
        media_type="Anime",
        aliases=["Hero Final"],
        metadata_json={"description": "Latest profile"},
    )
    await db_session.refresh(first)
    await db_session.refresh(second)
    await db_session.refresh(newest)

    assert all(card.aliases == ["Hero One", "Hero Final"] for card in (first, second, newest))
    assert all(
        (card.metadata_json or {}).get("description") == "Latest profile"
        for card in (first, second, newest)
    )

    anime_profile = await CardService.find_character_profile(
        db_session, "Exact Media", "Hero Final", "Anime"
    )
    manga_profile = await CardService.find_character_profile(
        db_session, "Exact Media", "Hero Final", "Manga"
    )
    assert anime_profile is not None
    assert manga_profile is None


@pytest.mark.asyncio
async def test_long_transaction_reference_is_safe_and_preserved(db_session):
    user = await UserService.upsert_user(db_session, 88001, "longref", "Long Ref")
    reference = "telegram:" + "x" * 300

    await UserService.credit_coins(
        db_session, user.id, 50, "long_reference_test", "Long reference", reference
    )
    transaction = (
        await db_session.execute(
            select(CoinTransaction).where(
                CoinTransaction.user_id == user.id,
                CoinTransaction.tx_type == "long_reference_test",
            )
        )
    ).scalar_one()

    assert len(transaction.reference_id) == 128
    assert transaction.reference_id != reference
    assert transaction.meta["original_reference_id"] == reference


@pytest.mark.asyncio
async def test_stale_transfer_lock_reconcile_and_manual_unlock(db_session):
    sender = await UserService.upsert_user(db_session, 70001, "sender70", "Sender")
    receiver = await UserService.upsert_user(db_session, 70002, "recv70", "Receiver")
    card = await CardService.create_card(
        db_session, "Gojo Lock", "JJK", "https://x/gojo.png", "Epic", 4000, drop_limit=5
    )
    uc = UserCard(user_id=sender.id, card_id=card.id, acquired_via="drop", card_state="OWNED")
    db_session.add(uc)
    await db_session.flush()

    # 1. Transfer yaratib, muddatini o'tkazamiz
    res = await TransferService.create_pending_transfer(
        db_session,
        sender.id,
        receiver.id,
        uc.id,
        price=0,
    )
    assert res.success and res.transfer is not None
    await db_session.refresh(uc)
    assert uc.is_locked is True

    kind, tr_id, _label = await CollectionService.get_card_lock_info(db_session, uc.id)
    assert kind == "transfer" and tr_id == res.transfer.id

    res.transfer.expires_at = utcnow() - timedelta(minutes=2)
    await db_session.flush()

    unlocked = await CollectionService.reconcile_user_card_locks(db_session, sender.id)
    assert unlocked >= 1
    await db_session.refresh(uc)
    assert uc.is_locked is False
    assert uc.card_state == "OWNED"

    # 2. Yetim (orphan) lockni ham avtomatik ochish
    uc.is_locked = True
    uc.card_state = "LOCKED"
    await db_session.flush()
    unlocked2 = await CollectionService.reconcile_user_card_locks(db_session, sender.id)
    assert unlocked2 >= 1
    await db_session.refresh(uc)
    assert uc.is_locked is False

    # 3. Faol transferni foydalanuvchi o'zi bekor qilishi
    res2 = await TransferService.create_pending_transfer(
        db_session,
        sender.id,
        receiver.id,
        uc.id,
        price=0,
    )
    assert res2.success
    ok_unlock, _ = await CollectionService.unlock_user_card_action(db_session, sender.id, uc.id)
    assert ok_unlock
    await db_session.refresh(uc)
    assert uc.is_locked is False and uc.card_state == "OWNED"


@pytest.mark.asyncio
async def test_admin_unban_protection_and_exclusion_from_rankings_and_search(db_session):
    settings = get_settings()
    admin_tg = next(iter(settings.admin_ids)) if settings.admin_ids else 999999

    adm_user = await UserService.upsert_user(db_session, admin_tg, "boss_adm", "Boss")
    # Adminlar standart ko'rinadi; bu testda admin o'zini «yashirin» deb belgilaydi
    from services.settings_service import SettingsService as _SS

    await _SS.set_value(db_session, "admin_hidden_ids", [admin_tg, 70010])
    role_adm = await UserService.upsert_user(db_session, 70010, "rbac_adm", "RbacAdm")
    normal_u = await UserService.upsert_user(db_session, 70011, "normal_u", "Normal")

    db_session.add(
        AdminRole(
            telegram_id=role_adm.telegram_id,
            username="rbac_adm",
            role_name="Moderator",
            permissions=["users", "cards"],
            is_super_admin=False,
            is_active=True,
        )
    )
    await db_session.flush()

    # Admin tasodifan ban bo'lib qolgan holat -> ensure_admins_unbanned ochib beradi
    adm_user.is_banned = True
    adm_user.ban_reason = "accident"
    adm_user.is_frozen = True
    db_session.add(Ban(user_id=adm_user.id, banned_by_telegram_id=admin_tg, reason="accident", is_active=True))
    await db_session.flush()

    healed = await AdminService.ensure_admins_unbanned(db_session)
    assert healed >= 1
    await db_session.refresh(adm_user)
    assert adm_user.is_banned is False and adm_user.is_frozen is False

    # Adminni ban qilishga urinish rad etiladi
    with pytest.raises(PermissionError):
        await AdminService.set_global_ban(db_session, admin_tg, adm_user.id, ban=True)
    with pytest.raises(ValueError):
        await SecurityBackupService.ban_user(db_session, admin_tg, role_adm, "test")

    # Admin va oddiy userga karta/coin beramiz
    card = await CardService.create_card(
        db_session, "Ranking Hero", "Ranking Anime", "https://x/rh.png", "Mythic", 50000, drop_limit=5
    )
    await AdminService.give_card_to_user(db_session, admin_tg, adm_user.id, card.id, level=5)
    await AdminService.give_card_to_user(db_session, admin_tg, normal_u.id, card.id, level=1)
    adm_user.coins = 9_999_999
    normal_u.coins = 100
    await UserService.recompute_card_counts(db_session, adm_user.id)
    await UserService.recompute_card_counts(db_session, normal_u.id)
    await db_session.flush()

    # Rankinglardan adminlar chiqarilgan
    top_cards = await RankingService.get_global_top(db_session, limit=10)
    top_ids = {e.user.id for e in top_cards}
    assert adm_user.id not in top_ids
    assert role_adm.id not in top_ids
    assert normal_u.id in top_ids

    top_coins = await RankingService.get_extended_top(db_session, scope="coins", limit=10)
    assert adm_user.id not in {u.id for u, _ in top_coins}
    assert normal_u.id in {u.id for u, _ in top_coins}

    adm_rank, _ = await RankingService.get_user_ranks(db_session, adm_user.id)
    assert adm_rank == 0
    prof_txt = format_profile_message(adm_user, adm_rank)
    assert "Admin (reytingdan tashqari)" in prof_txt

    power_top = await CardLevelService.top_power(db_session, limit=10)
    assert adm_user.id not in {u.id for u, _ in power_top}
    assert normal_u.id in {u.id for u, _ in power_top}

    # SearchService admin kartalarini yashiradi
    s_global, _ = await SearchService.search_global_cards(db_session, mode="character", query="Ranking Hero", page=1, page_size=20)
    assert all(it.owner.id != adm_user.id for it in s_global)
    assert any(it.owner.id == normal_u.id for it in s_global)

    uc_adm = (
        await db_session.execute(select(UserCard).where(UserCard.user_id == adm_user.id, UserCard.card_id == card.id))
    ).scalar_one()
    insp = await SearchService.inspect_user_card(db_session, uc_adm.id)
    assert insp is None

    # Lekin oddiy foydalanuvchi adminga sovg'a yubora oladi
    gift_card = await CardService.create_card(
        db_session, "GiftToAdmin", "GiftAnime", "https://x/ga.png", "Basic", 500, drop_limit=5
    )
    uc_norm = UserCard(user_id=normal_u.id, card_id=gift_card.id, acquired_via="drop", card_state="OWNED")
    db_session.add(uc_norm)
    await db_session.flush()
    tr = await TransferService.create_pending_transfer(
        db_session, normal_u.id, adm_user.id, uc_norm.id, price=0
    )
    assert tr.success and tr.transfer is not None
    acc = await TransferService.confirm_transfer(db_session, tr.transfer.id, normal_u.id)
    assert acc.success
    assert await UserService.owns_card(db_session, adm_user.id, gift_card.id)


@pytest.mark.asyncio
async def test_undropped_card_preset_level_for_event_auction_and_grant(db_session):
    settings = get_settings()
    admin_tg = next(iter(settings.admin_ids)) if settings.admin_ids else 999999
    adm_user = await UserService.upsert_user(db_session, admin_tg, "boss_adm2", "Boss2")
    buyer = await UserService.upsert_user(db_session, 70021, "buyer70", "Buyer")
    buyer.coins = 500_000
    await db_session.flush()

    # 1. Eventga qo'yishda preset_level saqlanishi
    c_evt = await CardService.create_card(
        db_session, "Preset Event Hero", "PresetAnime", "https://x/pe.png", "Legend", 5000, drop_limit=3
    )
    c_evt.preset_level = 4
    await db_session.flush()

    ev_res = await EventService.create_event(
        db_session, admin_telegram_id=admin_tg, card_id=c_evt.id, total_copies=2, price_coins=1000, price_stars=None
    )
    assert ev_res.success and ev_res.event is not None and ev_res.event.card_level == 4
    buy_res = await EventService.buy_with_coins(db_session, ev_res.event.id, buyer.id)
    assert buy_res.success
    uc_evt = (
        await db_session.execute(select(UserCard).where(UserCard.user_id == buyer.id, UserCard.card_id == c_evt.id))
    ).scalar_one()
    assert uc_evt.level == 4

    # 2. Auksionga qo'yishda preset_level saqlanishi
    c_auc = await CardService.create_card(
        db_session, "Preset Auc Hero", "PresetAnime", "https://x/pa.png", "Legend", 5000, drop_limit=3
    )
    c_auc.preset_level = 3
    await db_session.flush()
    ok_auc, _, auc = await AuctionWishlistService.create_auction(
        db_session, card_id=c_auc.id, start_price=1000, hours=1, created_by_tg_id=admin_tg
    )
    assert ok_auc and auc is not None and auc.card_level == 3
    ok_bid, _ = await AuctionWishlistService.place_bid(db_session, auc.id, buyer, 1500)
    assert ok_bid
    ok_fin, _ = await AuctionWishlistService.admin_finalize_auction(db_session, auc.id)
    assert ok_fin
    uc_auc = (
        await db_session.execute(select(UserCard).where(UserCard.user_id == buyer.id, UserCard.card_id == c_auc.id))
    ).scalar_one()
    assert uc_auc.level == 3

    # 3. Userga berish (o'ziga ham) + user ro'yxatida o'zi birinchi chiqishi
    c_gift = await CardService.create_card(
        db_session, "Preset Gift Hero", "PresetAnime", "https://x/pg.png", "Epic", 3000, drop_limit=3
    )
    c_gift.preset_level = 5
    await db_session.flush()

    users_list, total = await AdminService.get_users_for_card_grant(db_session, admin_tg, page=1, page_size=12)
    assert total >= 2 and users_list[0].telegram_id == admin_tg

    granted = await AdminService.give_card_to_user(db_session, admin_tg, adm_user.id, c_gift.id)
    assert granted is not None
    uc_self = (
        await db_session.execute(select(UserCard).where(UserCard.user_id == adm_user.id, UserCard.card_id == c_gift.id))
    ).scalar_one()
    assert uc_self.level == 5


def test_new_callbacks_within_64_bytes():
    samples = [
        AdmV2Cb(owner_id=1234567890, sec="cards", act="lvl_inc", tid=99999, ext="sent_group", p=10).pack(),
        AdmV2Cb(owner_id=1234567890, sec="cards", act="lvl_dec", tid=99999, ext="not_sent", p=10).pack(),
        AdmV2Cb(owner_id=1234567890, sec="cards", act="evt_go", tid=99999, ext="", p=1).pack(),
        AdmV2Cb(owner_id=1234567890, sec="cards", act="give_u", tid=99999, ext="sent_group", p=10).pack(),
        AdmV2Cb(owner_id=1234567890, sec="cards", act="give_us", tid=99999, ext="sent_group", p=1).pack(),
        AdmV2Cb(owner_id=1234567890, sec="cards", act="give_go", tid=99999, ext="999999", p=10).pack(),
        CollectionCb(owner_id=1234567890, action="unlock", filter_val="d", page=10, item_id=99999).pack(),
        GiveCb(owner_id=1234567890, action="unlock", user_card_id=99999).pack(),
    ]
    for packed in samples:
        assert len(packed.encode("utf-8")) <= 64, f"Callback exceeds 64 bytes: {packed}"
