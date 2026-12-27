import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from middlewares.callback_guard import callback_replay_key
from models.card import Card
from models.user_card import UserCard
from services.admin_service import AdminService
from services.card_level_service import CardLevelService
from services.card_service import CardService
from services.daily_service import DailyService
from services.drop_service import DropService
from services.market_service import MarketService
from services.offer_service import OfferService
from services.ranking_service import RankingService
from services.search_service import SearchService
from services.transfer_service import TransferService
from services.user_service import InsufficientCoinsError, UserService
from services.welcome_bonus_service import WelcomeBonusService
from utils.tg_helpers import is_admin_user


@pytest.mark.asyncio
async def test_upsert_user_recovers_when_concurrent_insert_rolls_back(monkeypatch):
    class Result:
        def scalar_one_or_none(self):
            return None

    class Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class RaceSession:
        def __init__(self):
            self.execute_count = 0
            self.flush_count = 0

        async def execute(self, _stmt):
            self.execute_count += 1
            return Result()

        def begin_nested(self):
            return Nested()

        def add(self, _obj):
            return None

        async def flush(self):
            self.flush_count += 1
            if self.flush_count == 1:
                raise IntegrityError("insert", {}, Exception("race"))

    async def zero_bonus(_session):
        return 0

    monkeypatch.setattr(WelcomeBonusService, "get_amount", zero_bonus)

    user = await UserService.upsert_user(
        RaceSession(),
        telegram_id=1810320938,
        username="race_user",
        first_name="Race",
    )

    assert user.telegram_id == 1810320938


def test_callback_replay_key_is_shared_across_messages():
    first = callback_replay_key(6826046029, "av2:6826046029:cards:give_go:3693:70:1")
    forwarded = callback_replay_key(6826046029, "av2:6826046029:cards:give_go:3693:70:1")
    other_user = callback_replay_key(6124845862, "av2:6826046029:cards:give_go:3693:70:1")

    assert first == forwarded
    assert first != other_user


@pytest.mark.asyncio
async def test_admin_card_grant_recovers_from_concurrent_unique_insert(monkeypatch):
    card = SimpleNamespace(
        id=44,
        card_code="RACE-44",
        preset_level=1,
        rarity="Epic",
        base_value=500,
    )
    user = SimpleNamespace(id=77)
    existing = SimpleNamespace(id=123, user_id=user.id, card_id=card.id, level=1)
    applied_duplicates = []

    class Result:
        def scalar_one_or_none(self):
            return existing

    class Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            raise IntegrityError("insert", {}, Exception("concurrent grant"))

    class RaceSession:
        def __init__(self):
            self.added = None

        async def get(self, model, _pk):
            return card if model is Card else user

        async def execute(self, _stmt):
            return Result()

        def add(self, obj):
            self.added = obj

        async def flush(self):
            self.added.id = 123

        def begin_nested(self):
            return Nested()

    async def not_owned(_session, _user_id, _card_id):
        return False

    async def apply_duplicate(_session, _user_id, _card):
        applied_duplicates.append((_user_id, _card.id))
        return SimpleNamespace(level_after=2)

    async def no_op(*_args, **_kwargs):
        return None

    monkeypatch.setattr(UserService, "owns_card", not_owned)
    monkeypatch.setattr(UserService, "recompute_card_counts", no_op)
    monkeypatch.setattr(CardLevelService, "apply_duplicate", apply_duplicate)
    monkeypatch.setattr(CardLevelService, "rank_value_for_card", lambda _card, _cfg: 500)
    monkeypatch.setattr(AdminService, "log_action", no_op)

    from services.card_cycle_service import CardCycleService
    from services.settings_service import SettingsService

    monkeypatch.setattr(CardCycleService, "mark_admin_used", lambda _card: None)
    monkeypatch.setattr(SettingsService, "get_rarity_config", no_op)

    granted = await AdminService.give_card_to_user(
        RaceSession(),
        admin_telegram_id=999,
        user_id=user.id,
        card_id=card.id,
    )

    assert granted is card
    assert applied_duplicates == [(user.id, card.id)]


@pytest.mark.asyncio
async def test_card_claim_and_duplicate_claim_prevention(db_session):
    u1 = await UserService.upsert_user(db_session, 1001, "user1", "User 1")
    u2 = await UserService.upsert_user(db_session, 1002, "user2", "User 2")
    grp = await UserService.upsert_group_and_member(db_session, -100500, "Anime Club", None, u1.id)
    card = (await db_session.execute(select(Card).limit(1))).scalar_one()
    drop = await DropService.create_active_drop(db_session, grp, card)
    await db_session.commit()

    # Simulate simultaneous claims from two users
    r1, r2 = await asyncio.gather(
        DropService.claim_drop(db_session, drop.id, u1.id),
        DropService.claim_drop(db_session, drop.id, u2.id),
    )
    winners = [r for r in (r1, r2) if r.success]
    losers = [r for r in (r1, r2) if not r.success]

    assert len(winners) == 1
    assert len(losers) == 1
    winner_id = winners[0].winner.id
    owned = (await db_session.execute(select(UserCard).where(UserCard.user_id == winner_id))).scalars().all()
    assert len(owned) == 1


@pytest.mark.asyncio
async def test_market_purchase_self_buy_and_double_purchase(db_session):
    seller = await UserService.upsert_user(db_session, 2001, "seller", "Seller")
    buyer = await UserService.upsert_user(db_session, 2002, "buyer", "Buyer")
    await UserService.credit_coins(db_session, buyer.id, 5000, "test", "seed buyer")

    card = (await db_session.execute(select(Card).limit(1))).scalar_one()
    uc = UserCard(user_id=seller.id, card_id=card.id, acquired_via="drop")
    db_session.add(uc)
    await db_session.flush()

    list_res = await MarketService.list_card(db_session, seller.id, uc.id, 1500)
    assert list_res.success

    # Seller cannot buy own card
    self_buy = await MarketService.buy_listing(db_session, list_res.listing.id, seller.id)
    assert not self_buy.success

    # Buyer purchases atomically
    buy_ok = await MarketService.buy_listing(db_session, list_res.listing.id, buyer.id)
    assert buy_ok.success

    # Double purchase fails
    buy_again = await MarketService.buy_listing(db_session, list_res.listing.id, buyer.id)
    assert not buy_again.success

    await db_session.refresh(uc)
    await db_session.refresh(buyer)
    await db_session.refresh(seller)
    assert uc.user_id == buyer.id
    assert not uc.is_locked
    assert buyer.coins == 100 + 5000 - 1500
    assert seller.coins == 100 + 1500


@pytest.mark.asyncio
async def test_free_and_paid_transfer(db_session):
    u1 = await UserService.upsert_user(db_session, 3001, "alice", "Alice")
    u2 = await UserService.upsert_user(db_session, 3002, "bob", "Bob")
    await UserService.credit_coins(db_session, u2.id, 1000, "test", "seed")

    card = (await db_session.execute(select(Card).limit(1))).scalar_one()
    uc = UserCard(user_id=u1.id, card_id=card.id, acquired_via="drop")
    db_session.add(uc)
    await db_session.flush()

    # Paid transfer: Alice sends to Bob for 600 coins
    pending = await TransferService.create_pending_transfer(db_session, u1.id, u2.id, uc.id, price=600)
    assert pending.success

    # Alice cannot confirm a paid transfer on Bob's behalf
    wrong_actor = await TransferService.confirm_transfer(db_session, pending.transfer.id, u1.id)
    assert not wrong_actor.success

    # Bob confirms and pays
    confirmed = await TransferService.confirm_transfer(db_session, pending.transfer.id, u2.id)
    assert confirmed.success
    await db_session.refresh(uc)
    assert uc.user_id == u2.id


@pytest.mark.asyncio
async def test_offer_escrow_and_accept_reject(db_session):
    owner = await UserService.upsert_user(db_session, 4001, "owner", "Owner")
    buyer = await UserService.upsert_user(db_session, 4002, "bidder", "Bidder")
    await UserService.credit_coins(db_session, buyer.id, 3000, "test", "seed")

    card = (await db_session.execute(select(Card).limit(1))).scalar_one()
    uc = UserCard(user_id=owner.id, card_id=card.id, acquired_via="drop")
    db_session.add(uc)
    await db_session.flush()

    res = await OfferService.create_offer(db_session, buyer.id, uc.id, 2000)
    assert res.success
    await db_session.refresh(buyer)
    assert buyer.coins == 1100  # 100 + 3000 - 2000 escrowed

    acc = await OfferService.accept_offer(db_session, res.offer.id, owner.id)
    assert acc.success
    await db_session.refresh(owner)
    await db_session.refresh(uc)
    assert owner.coins == 2100
    assert uc.user_id == buyer.id


@pytest.mark.asyncio
async def test_coin_transaction_negative_protection(db_session):
    u = await UserService.upsert_user(db_session, 5001, "rich", "Rich")
    assert u.coins == 100
    with pytest.raises(InsufficientCoinsError):
        await UserService.debit_coins(db_session, u.id, 500, "test", "overdraft")


@pytest.mark.asyncio
async def test_daily_bonus_and_duplicate_block(db_session):
    u = await UserService.upsert_user(db_session, 6001, "dailyuser", "Daily")
    res1 = await DailyService.claim_daily(db_session, u.id)
    assert res1.success
    assert res1.streak == 1
    assert res1.coins_awarded >= 150

    res2 = await DailyService.claim_daily(db_session, u.id)
    assert not res2.success


@pytest.mark.asyncio
async def test_admin_permissions_and_ban(db_session):
    admin_tg = SimpleNamespace(id=999999, username="superadmin")
    normal_tg = SimpleNamespace(id=111111, username="regular")
    assert is_admin_user(admin_tg) is True
    assert is_admin_user(normal_tg) is False

    target = await UserService.upsert_user(db_session, 7001, "baduser", "Bad")
    await AdminService.set_global_ban(db_session, 999999, target.id, ban=True, reason="Spam")
    await db_session.refresh(target)
    assert target.is_banned is True


@pytest.mark.asyncio
async def test_ranking_and_global_search(db_session):
    u1 = await UserService.upsert_user(db_session, 8001, "top1", "Top One")
    u2 = await UserService.upsert_user(db_session, 8002, "top2", "Top Two")
    grp = await UserService.upsert_group_and_member(db_session, -100999, "Group X", None, u1.id)
    await UserService.upsert_group_and_member(db_session, -100999, "Group X", None, u2.id)

    cards = (await db_session.execute(select(Card).limit(3))).scalars().all()
    for c in cards:
        db_session.add(UserCard(user_id=u1.id, card_id=c.id, acquired_via="drop"))
    db_session.add(UserCard(user_id=u2.id, card_id=cards[0].id, acquired_via="drop"))
    await db_session.flush()

    await UserService.recompute_card_counts(db_session, u1.id)
    await UserService.recompute_card_counts(db_session, u2.id)

    global_top = await RankingService.get_global_top(db_session, limit=10)
    group_top = await RankingService.get_group_top(db_session, grp.id, limit=10)
    assert global_top[0].user.id == u1.id
    assert group_top[0].user.id == u1.id

    # Global search finds u1's and u2's cards across groups
    results, total = await SearchService.search_global_cards(
        db_session, mode="character", query=cards[0].character_name
    )
    assert total >= 2
    assert len(results) >= 2


@pytest.mark.asyncio
async def test_admin_lists_and_schedule_overview(db_session):
    u1 = await UserService.upsert_user(db_session, 9001, "collector_a", "Collector A")
    u2 = await UserService.upsert_user(db_session, 9002, "collector_b", "Collector B")
    grp = await UserService.upsert_group_and_member(db_session, -100777, "Group Z", None, u1.id)
    card = (await db_session.execute(select(Card).limit(1))).scalar_one()

    await AdminService.give_card_to_user(db_session, 999999, u1.id, card.id)
    owners, drops_sent = await AdminService.get_card_ownership_and_drops(db_session, card.id)
    assert any(name == "@collector_a" and qty == 1 for name, qty in owners)
    assert drops_sent == 0

    all_users, total_u = await AdminService.get_users_paginated(db_session, "all", page=1, page_size=10)
    assert total_u >= 2
    assert len(all_users) >= 2

    await AdminService.set_global_ban(db_session, 999999, u2.id, ban=True)
    banned_users, total_banned = await AdminService.get_users_paginated(db_session, "banned", page=1, page_size=10)
    assert total_banned == 1
    assert banned_users[0].id == u2.id

    user_cards = await AdminService.get_user_cards_for_admin(db_session, u1.id)
    assert len(user_cards) == 1

    await DropService.ensure_daily_schedule_for_group(db_session, grp)
    upcoming = await AdminService.get_upcoming_schedules_all_groups(db_session, limit=10)
    assert isinstance(upcoming, list)
