"""ADOLATLI REYTING: hamma reytinglar uchun yagona qoidalar.

Nima to'g'rilandi (qisqacha):
  1. Reytingga faqat HAQIQATDA kamida 1 ta kartasi bor o'yinchi kiradi (bazadagi jonli tekshiruv,
     eskirib qolgan `total_cards` hisobiga ishonilmaydi).
  2. Mavsum balli = faollik balli + kolleksiya qiymati. Karta ko'p va kuchli bo'lsa — yuqorida,
     kartasi yo'q odam reytingda umuman yo'q.
  3. Faollik ballining kunlik limiti endi BAZADAN hisoblanadi (avval xotirada edi: bot qayta
     ishga tushsa limit nollanib, ball qayta-qayta yig'ilardi).
  4. Ikki akkaunt o'rtasida karta aylantirib savdo/XP/ball "nakrutka" qilish yopildi:
     bir juftlik bilan 7 kunda faqat 1 marta mukofot, yangi (24 soat) va o'zaro bog'langan
     (taklif qilgan/qilingan) akkauntlarga mukofot yo'q, bir kunda mukofotli savdolar soni cheklangan.
  5. «Savdogarlar» reytingi endi savdo SONI bilan emas, necha XIL odam bilan savdo qilgani bilan
     hisoblanadi — bitta do'st bilan 100 marta almashish 1 ta bo'lib sanaladi.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.base import utcnow
from models.card import Card
from models.rating import PeerEvent, SeasonPointLog
from models.user import User
from models.user_card import UserCard
from utils.constants import DEFAULT_RANK_DEFINITIONS, get_rarity_meta, get_runtime_ranks

logger = logging.getLogger(__name__)

# ---- qoidalar (bitta joyda; kerak bo'lsa shu yerdan o'zgartiriladi) ----
PAIR_COOLDOWN_DAYS = 7        # bir juftlik bilan mukofotli harakat orasidagi minimal masofa
DAILY_REWARDED_PEER = 4       # bitta o'yinchi kuniga eng ko'pi bilan shuncha mukofotli savdo/almashuv qila oladi
NEW_ACCOUNT_HOURS = 24        # yangi akkaunt savdodan mukofot olmaydi
STORE_RESELL_DAYS = 7         # do'konga sotgan kartasini qayta sotib olsa mukofot yo'q

REASON_TEXT = {
    "new_account": "yangi akkaunt (24 soatdan yosh)",
    "linked": "akkauntlar bir-biri bilan bog‘langan (taklif orqali)",
    "pair_cooldown": f"bu o‘yinchi bilan oxirgi {PAIR_COOLDOWN_DAYS} kunda mukofotli savdo bo‘lgan",
    "daily_cap": "bugungi mukofotli savdolar limiti tugagan",
    "store_resell": "kartani do‘konga sotib, qayta sotib olish mukofot bermaydi",
}


def today_local() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


# ======================================================================
# 1) Kolleksiya qiymati (SQL) — hamma reytinglar shuni ishlatadi
# ======================================================================
def live_owner_filter():
    """Haqiqatda kamida 1 ta kartasi bor (jonli tekshiruv)."""
    return exists(select(1).where(UserCard.user_id == User.id))


def collection_subquery(ranks: Optional[List[Dict[str, Any]]] = None):
    """uid, w (rank vazni bo'yicha kolleksiya qiymati), dc (har xil kartalar soni)."""
    per_rarity = (
        select(
            UserCard.user_id.label("uid"),
            Card.rarity.label("rarity"),
            func.count(func.distinct(UserCard.card_id)).label("cnt"),
        )
        .join(Card, Card.id == UserCard.card_id)
        .group_by(UserCard.user_id, Card.rarity)
        .subquery()
    )
    rank_list = list(ranks or get_runtime_ranks() or DEFAULT_RANK_DEFINITIONS)
    if not any(str(r.get("name", "")).lower() == "event" for r in rank_list):
        rank_list.append({"name": "Event", "rank_weight": 7})
    whens = []
    for r in rank_list:
        name = str(r.get("name") or "").strip()
        if not name:
            continue
        rw = int(r.get("rank_weight") or get_rarity_meta(name).rank_weight or 1)
        whens.append((func.lower(per_rarity.c.rarity) == name.lower(), rw))
    weight = case(*whens, else_=1) if whens else 1
    return (
        select(
            per_rarity.c.uid.label("uid"),
            func.sum(per_rarity.c.cnt * weight).label("w"),
            func.sum(per_rarity.c.cnt).label("dc"),
        )
        .group_by(per_rarity.c.uid)
        .subquery()
    )


# ======================================================================
# 2) Mavsum: kunlik limit bazadan
# ======================================================================
async def take_daily_budget(
    session: AsyncSession, season_id: int, user_id: int, source: str, want: int, cap: int
) -> int:
    """Manba bo'yicha bugungi qolgan limitdan `want` ni beradi va jurnalga yozadi. Berilgan ballni qaytaradi."""
    if want <= 0 or cap <= 0:
        return 0
    today = today_local()
    used = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(SeasonPointLog.points), 0)).where(
                    SeasonPointLog.user_id == user_id,
                    SeasonPointLog.source == source,
                    SeasonPointLog.day == today,
                )
            )
        ).scalar_one()
        or 0
    )
    give = max(0, min(want, cap - used))
    if give > 0:
        session.add(SeasonPointLog(season_id=season_id, user_id=user_id, source=source, points=give, day=today))
    return give


async def log_unlimited_points(session: AsyncSession, season_id: int, user_id: int, source: str, points: int) -> None:
    if points > 0:
        session.add(SeasonPointLog(season_id=season_id, user_id=user_id, source=source, points=points, day=today_local()))


# ======================================================================
# 3) Ikki akkaunt orasidagi "nakrutka"ni to'sish
# ======================================================================
async def peer_reward_check(session: AsyncSession, a_id: int, b_id: int) -> Tuple[bool, Optional[str]]:
    """(mukofot beriladimi, rad etish sababi kaliti)."""
    if a_id == b_id:
        return False, "linked"
    now = utcnow()
    users = {
        u.id: u
        for u in (await session.execute(select(User).where(User.id.in_([a_id, b_id])))).scalars().all()
    }
    ua, ub = users.get(a_id), users.get(b_id)
    if ua is None or ub is None:
        return False, "linked"
    from models.base import ensure_utc

    for u in (ua, ub):
        if u.created_at and (now - ensure_utc(u.created_at)) < timedelta(hours=NEW_ACCOUNT_HOURS):
            return False, "new_account"
    if getattr(ua, "referred_by_id", None) == b_id or getattr(ub, "referred_by_id", None) == a_id:
        return False, "linked"

    since_pair = now - timedelta(days=PAIR_COOLDOWN_DAYS)
    pair_n = int(
        (
            await session.execute(
                select(func.count(PeerEvent.id)).where(
                    PeerEvent.rewarded.is_(True),
                    PeerEvent.created_at >= since_pair,
                    or_(
                        and_(PeerEvent.user_id == a_id, PeerEvent.other_id == b_id),
                        and_(PeerEvent.user_id == b_id, PeerEvent.other_id == a_id),
                    ),
                )
            )
        ).scalar_one()
        or 0
    )
    if pair_n > 0:
        return False, "pair_cooldown"

    since_day = now - timedelta(hours=24)
    for uid in (a_id, b_id):
        n = int(
            (
                await session.execute(
                    select(func.count(PeerEvent.id)).where(
                        PeerEvent.rewarded.is_(True),
                        PeerEvent.created_at >= since_day,
                        or_(PeerEvent.user_id == uid, PeerEvent.other_id == uid),
                    )
                )
            ).scalar_one()
            or 0
        )
        if n >= DAILY_REWARDED_PEER:
            return False, "daily_cap"
    return True, None


async def peer_gate(
    session: AsyncSession, kind: str, a_id: int, b_id: int, card_id: Optional[int] = None
) -> Tuple[bool, Optional[str]]:
    """Tekshiradi va harakatni jurnalga yozadi. True bo'lsa — XP/ball/savdo soni beriladi."""
    ok, reason = await peer_reward_check(session, a_id, b_id)
    try:
        session.add(PeerEvent(kind=kind[:16], user_id=a_id, other_id=b_id, card_id=card_id, rewarded=ok))
        await session.flush()
    except Exception:  # jurnal xatosi asosiy amalni buzmasin
        logger.exception("PeerEvent yozilmadi")
    return ok, reason


async def store_buy_rewarded(session: AsyncSession, buyer_id: int, card_id: int, seller_user_id: Optional[int]) -> bool:
    """Bot do'konidan olish: kartani o'zi do'konga sotgan bo'lsa (aylantirib ball yig'ish) — mukofot yo'q."""
    from models.v2_features import BotStoreListing

    if seller_user_id is not None and seller_user_id == buyer_id:
        return False
    since = utcnow() - timedelta(days=STORE_RESELL_DAYS)
    n = int(
        (
            await session.execute(
                select(func.count(BotStoreListing.id)).where(
                    BotStoreListing.seller_user_id == buyer_id,
                    BotStoreListing.card_id == card_id,
                    BotStoreListing.created_at >= since,
                )
            )
        ).scalar_one()
        or 0
    )
    return n == 0


# ======================================================================
# 4) Statistikani tiklash (eskirgan/buzilgan hisoblarni to'g'rilaydi)
# ======================================================================
async def resync_card_counts(session: AsyncSession) -> None:
    """Hamma o'yinchining karta sonlarini haqiqiy kartalaridan qayta hisoblaydi (bitta so'rov)."""
    total_sq = select(func.count(UserCard.id)).where(UserCard.user_id == User.id).scalar_subquery()
    uniq_sq = select(func.count(func.distinct(UserCard.card_id))).where(UserCard.user_id == User.id).scalar_subquery()
    await session.execute(update(User).values(total_cards=total_sq, unique_cards=uniq_sq))


async def resync_trade_counts(session: AsyncSession) -> int:
    """Savdo sonini «necha xil odam bilan almashgan» ga keltiradi (eski sun'iy ko'paytirilgan sonlar tuzaladi)."""
    from models.v2_features import CardTrade

    rows = (
        await session.execute(
            select(CardTrade.initiator_user_id, CardTrade.partner_user_id).where(CardTrade.status == "accepted")
        )
    ).all()
    partners: Dict[int, set] = {}
    for a, b in rows:
        partners.setdefault(a, set()).add(b)
        partners.setdefault(b, set()).add(a)
    await session.execute(update(User).where(User.trade_count > 0).values(trade_count=0))
    for uid, others in partners.items():
        await session.execute(update(User).where(User.id == uid).values(trade_count=len(others)))
    return len(partners)


async def run_one_time_repairs(session: AsyncSession) -> None:
    """Bot yangilangach bir marta: karta sonlari va savdo sonlari tuzatiladi."""
    from services.settings_service import SettingsService

    key = "fair_rating_repair_v1"
    if await SettingsService.get_value(session, key, False):
        return
    await resync_card_counts(session)
    n = await resync_trade_counts(session)
    await SettingsService.set_value(session, key, True)
    logger.info("Adolatli reyting: statistika tiklandi (savdo qilgan o‘yinchilar: %s)", n)


async def run_event_card_repair(session: AsyncSession) -> None:
    """Bir marta: Event turidagi kartalar «Basic» bo'lib qolgan edi — endi rank = Event, qiymati saqlanadi.
    Eventga/rasmiy auksionga qo'yilgan kartalarning berilgan qiymati botga sotish narxi bo'lib qoladi."""
    from models.limited_event import LimitedEvent
    from models.v2_features import Auction
    from services.settings_service import SettingsService

    key = "event_card_repair_v1"
    if await SettingsService.get_value(session, key, False):
        return
    cards = (await session.execute(select(Card).where(Card.event_category_id.is_not(None)))).scalars().all()
    for c in cards:
        c.rarity = "Event"
        md = dict(c.metadata_json or {})
        if not md.get("sale_value") and int(c.base_value or 0) > 0:
            md["sale_value"] = int(c.base_value)
        c.metadata_json = md
    n_ev = 0
    for ev in (await session.execute(select(LimitedEvent).order_by(LimitedEvent.id.asc()))).scalars().all():
        if ev.price_coins:
            c = await session.get(Card, ev.card_id)
            if c is not None:
                c.metadata_json = {**(c.metadata_json or {}), "sale_value": int(ev.price_coins)}
                c.base_value = int(ev.price_coins)
                n_ev += 1
    for au in (
        await session.execute(select(Auction).where(Auction.seller_user_id.is_(None)).order_by(Auction.id.asc()))
    ).scalars().all():
        c = await session.get(Card, au.card_id)
        if c is not None:
            c.metadata_json = {**(c.metadata_json or {}), "sale_value": int(au.start_price)}
            c.base_value = int(au.start_price)
    await SettingsService.set_value(session, key, True)
    logger.info("Event kartalari tuzatildi: %s ta tur kartasi, %s ta event qiymati", len(cards), n_ev)


async def run_event_value_repair_v2(session: AsyncSession) -> None:
    """Har ishga tushganda: Event turidagi kartalar doim «Event» rankida bo'lsin (Basic bo'lib qolmasin).
    Bir marta: Stars narxli eventlar Stars tarifidagi coin qiymatiga, yakunlangan admin auksionlari yakuniy narxga keltiriladi."""
    from models.limited_event import LimitedEvent
    from models.v2_features import Auction
    from services.card_level_service import CardLevelService
    from services.settings_service import SettingsService

    await session.execute(
        update(Card).where(Card.event_category_id.is_not(None), func.lower(Card.rarity) != "event").values(rarity="Event")
    )
    key = "event_value_repair_v2"
    if await SettingsService.get_value(session, key, False):
        return
    packages = await SettingsService.get_stars_packages(session)
    for ev in (await session.execute(select(LimitedEvent).order_by(LimitedEvent.id.asc()))).scalars().all():
        if not ev.price_coins and ev.price_stars:
            c = await session.get(Card, ev.card_id)
            val = CardLevelService.stars_to_coins(int(ev.price_stars), packages)
            if c is not None and val > 0:
                c.metadata_json = {**(c.metadata_json or {}), "sale_value": val}
                c.base_value = val
    for au in (
        await session.execute(
            select(Auction).where(Auction.seller_user_id.is_(None), Auction.highest_bidder_id.is_not(None)).order_by(Auction.id.asc())
        )
    ).scalars().all():
        c = await session.get(Card, au.card_id)
        if c is not None and int(au.current_price or 0) > 0:
            c.metadata_json = {**(c.metadata_json or {}), "sale_value": int(au.current_price)}
            c.base_value = int(au.current_price)
    await SettingsService.set_value(session, key, True)


async def run_admin_xp_repair(session: AsyncSession) -> None:
    """Bir marta: adminlar XP/darajasi yangi adolatli qoidalar bilan jurnaldan qayta hisoblanadi."""
    from services.admin_staff_service import AdminStaffService
    from services.settings_service import SettingsService

    key = "admin_xp_rules_v3"
    if await SettingsService.get_value(session, key, False):
        return
    from sqlalchemy import update

    from models.admin import AdminAction
    from services.admin_staff_logic import WEB_ALIASES

    # Eski WebApp yozuvlari ham hisobga kirsin (avval ular uchun XP berilmagan)
    for old, new in WEB_ALIASES.items():
        await session.execute(update(AdminAction).where(AdminAction.action_type == old).values(action_type=new))
    cnt = await AdminStaffService.recalc_all(session)
    await SettingsService.set_value(session, key, True)
    logger.info("Adminlar XP si yangi qoidalar bilan qayta hisoblandi: %s ta profil", cnt)
