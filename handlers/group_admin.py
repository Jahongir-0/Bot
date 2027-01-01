"""BOSH ADMIN uchun guruhdagi tezkor buyruqlar.

Foydalanuvchi xabariga REPLY qilib (faqat bosh admin yozganda ishlaydi):
    +500 / -200 / 1000 coin / 2k     → coin berish yoki ayirish
    30 kun ban / ban / ban 2 soat    → ban (muddatli yoki umrbod)
    bandan ol / unban                → bandan chiqarish
    karta berish [ism | rank | kod]  → karta tanlash → daraja tanlash → berish
    vip                              → VIP berish (tarif va muddat tugmalari)
    info                             → foydalanuvchi paneli (barcha amallar tugmalarda)
Yordam: /gadmin
"""
from __future__ import annotations

import logging
import math
from typing import List, Optional, Tuple

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select

from database.session import get_session
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.admin_service import AdminService
from services.card_level_service import CardLevelService
from services.community_service import CommunityService
from services.security_backup_service import SecurityBackupService
from services.user_service import UserService
from utils.admin_cmd_parser import AdminCmd, parse_admin_text
from utils.callback_data import GAdmCb
from utils.constants import get_rarity_aliases, get_rarity_meta, list_rarities
from utils.formatting import esc, fmt_coins, sfx
from utils.tg_helpers import is_super_admin
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="group_admin")

PAGE = 8
SEARCH_LIMIT = 12

HELP_TEXT = (
    "🛡 <b>BOSH ADMIN — GURUH BUYRUQLARI</b>\n\n"
    "Foydalanuvchi xabariga <b>REPLY</b> qilib yozing:\n\n"
    "🪙 <code>+500</code> · <code>1000 coin</code> · <code>+2k</code> — coin berish\n"
    "💸 <code>-200</code> · <code>500 coin ol</code> — coin ayirish\n"
    "🚫 <code>30 kun ban</code> · <code>2 soat ban</code> · <code>ban</code> (umrbod) · <code>7 kun ban: spam</code>\n"
    "🔓 <code>bandan ol</code> · <code>unban</code>\n"
    "🎴 <code>karta berish</code> — rank tanlash\n"
    "🎴 <code>karta gojo</code> — ism bo‘yicha · <code>karta epic</code> — rank bo‘yicha · <code>karta CRD-0001</code> — kod\n"
    "💎 <code>vip</code> — VIP berish\n"
    "👤 <code>info</code> — to‘liq panel (barcha amallar tugmalarda)\n\n"
    "<i>Faqat bosh admin uchun. Oddiy suhbat buyruq hisoblanmaydi — adashib ban bo‘lib qolmaydi.</i>"
)


class SuperAdminReplyCmd(BaseFilter):
    """Faqat bosh admin, oddiy foydalanuvchiga reply qilgan va matn buyruq bo'lsa o'tadi (arzon: bazaga bormaydi)."""

    async def __call__(self, message: Message):
        u = message.from_user
        if u is None or u.is_bot or not is_super_admin(u):
            return False
        rep = message.reply_to_message
        if rep is None or rep.from_user is None or rep.from_user.is_bot:
            return False
        cmd = parse_admin_text(message.text or "")
        return {"admin_cmd": cmd} if cmd is not None else False


# ───────────────────────── yordamchilar ─────────────────────────

def _name(u: User) -> str:
    return esc(u.display_name)


def _cb(owner: int, t: int, a: str, x: str = "") -> str:
    return GAdmCb(owner_id=owner, t=t, a=a, x=x).pack()


def _btn(text: str, owner: int, t: int, a: str, x: str = "") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=_cb(owner, t, a, x))


async def _reply(message: Message, text: str, **kw) -> Optional[Message]:
    try:
        return await message.reply(text, **kw)
    except TelegramBadRequest:
        try:
            return await message.answer(text, **kw)
        except Exception:  # pragma: no cover
            return None


async def _dm(bot, tg_id: int, text: str) -> None:
    try:
        await bot.send_message(tg_id, text)
    except Exception as exc:  # foydalanuvchi botni to'xtatgan bo'lishi mumkin
        logger.debug("Admin xabari DM yuborilmadi (%s): %s", tg_id, exc)


async def _edit(callback: CallbackQuery, text: str, kb: Optional[InlineKeyboardMarkup] = None, final: bool = False) -> None:
    """Xabarni yangilaydi. Rasmli xabarda: yakuniy natija — izoh tahrirlanadi (rasm qoladi), boshqa holatda
    rasmli xabar o'chirilib matnli panel yuboriladi."""
    if callback.message is None:
        return
    try:
        if callback.message.photo:
            if final:
                await callback.message.edit_caption(caption=text[:1020], reply_markup=kb)
            else:
                chat_id = callback.message.chat.id
                await callback.message.answer(text, reply_markup=kb, disable_web_page_preview=True)
                try:
                    await callback.message.delete()
                except Exception:  # pragma: no cover
                    pass
            return
        await callback.message.edit_text(text, reply_markup=kb, disable_web_page_preview=True)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc).lower():
            logger.debug("gadmin edit: %s", exc)


async def _target(session, tg_user) -> User:
    return await UserService.upsert_user(
        session, tg_user.id, tg_user.username, tg_user.first_name or "Collector", getattr(tg_user, "language_code", None)
    )


# ───────────────────────── amallar (bazaga yozadi, matn qaytaradi) ─────────────────────────

async def op_coins(bot, admin_id: int, user_id: int, delta: int) -> Tuple[bool, str]:
    async with get_session() as session:
        ok, msg, bal = await AdminService.adjust_user_coins(session, admin_id, user_id, delta)
        user = await session.get(User, user_id)
        if not ok or user is None:
            await session.rollback()
            return False, f"❌ {esc(msg)}"
        await session.commit()
        name, tg_id = _name(user), user.telegram_id
    sign = "+" if delta > 0 else "−"
    await _dm(bot, tg_id, f"🎁 Admin balansingizni o‘zgartirdi: <b>{sign}{fmt_coins(abs(delta))}</b> 🪙\n💰 Balans: <b>{fmt_coins(bal)}</b> 🪙")
    verb = "berildi" if delta > 0 else "ayirildi"
    return True, f"✅ <b>{name}</b> — <b>{sign}{fmt_coins(abs(delta))}</b> 🪙 {verb}\n💰 Balans: <b>{fmt_coins(bal)}</b> 🪙"


async def op_ban(bot, admin_id: int, user_id: int, hours: Optional[int], reason: str) -> Tuple[bool, str]:
    reason = reason or "Admin qarori"
    async with get_session() as session:
        user = await session.get(User, user_id)
        if user is None:
            return False, "❌ Foydalanuvchi topilmadi."
        try:
            await SecurityBackupService.ban_user(session, admin_id, user, reason, hours)
        except (ValueError, PermissionError) as exc:
            await session.rollback()
            return False, f"⛔ {esc(str(exc))}"
        await session.commit()
        name, tg_id, until = _name(user), user.telegram_id, user.ban_until
    when = f"{fmt_tashkent(until)} gacha" if until else "umrbod"
    head = f"🚫 Siz {fmt_tashkent(until)} gacha bloklandingiz." if until else "🚫 Siz umrbod bloklandingiz."
    await _dm(bot, tg_id, f"{head}\nSabab: {esc(reason)}")
    return True, f"🚫 <b>{name}</b> bloklandi — <b>{when}</b>\n📝 Sabab: {esc(reason)}"


async def op_unban(bot, admin_id: int, user_id: int) -> Tuple[bool, str]:
    async with get_session() as session:
        user = await session.get(User, user_id)
        if user is None:
            return False, "❌ Foydalanuvchi topilmadi."
        if not user.is_banned:
            return False, f"ℹ️ <b>{_name(user)}</b> bloklanmagan."
        await AdminService.set_global_ban(session, admin_id, user_id, ban=False)
        await session.commit()
        name, tg_id = _name(user), user.telegram_id
    await _dm(bot, tg_id, "✅ Blokingiz olib tashlandi. Botdan foydalanishingiz mumkin.")
    return True, f"🔓 <b>{name}</b> bandan chiqarildi."


async def op_vip(bot, admin_id: int, user_id: int, tier: str, days: int) -> Tuple[bool, str]:
    async with get_session() as session:
        user = await session.get(User, user_id)
        cfg = await CommunityService.get_vip_config(session)
        info = (cfg.get("tiers") or {}).get(tier)
        if user is None or not info:
            return False, "❌ VIP tarifi yoki foydalanuvchi topilmadi."
        await CommunityService.grant_vip(session, user, tier, days)
        await CommunityService.log_audit(session, admin_id, "vip_grant", "user", str(user.id), details={"tier": tier, "days": days})
        await session.commit()
        name, tg_id, until = _name(user), user.telegram_id, user.vip_until
    label = f"{info.get('emoji', '💎')} {esc(str(info.get('name', tier)))}"
    await _dm(bot, tg_id, f"💎 Admin sizga <b>{label}</b> berdi ({days} kun).\n⏳ Muddat: {fmt_tashkent(until)}")
    return True, f"💎 <b>{name}</b> — <b>{label}</b> · {days} kun\n⏳ {fmt_tashkent(until)} gacha"


async def op_give_card(bot, admin_id: int, user_id: int, card_id: int, level: int) -> Tuple[bool, str]:
    async with get_session() as session:
        card = await session.get(Card, card_id)
        user = await session.get(User, user_id)
        if card is None or user is None:
            return False, "❌ Karta yoki foydalanuvchi topilmadi."
        cfg = await CardLevelService.get_config(session)
        level = max(1, min(int(level), int(cfg["max_level"])))
        uc = (
            await session.execute(
                select(UserCard).where(UserCard.user_id == user_id, UserCard.card_id == card_id).order_by(UserCard.id).limit(1)
            )
        ).scalar_one_or_none()
        maxed = uc is not None and int(uc.level or 1) >= int(cfg["max_level"])
        if maxed:
            name, tg_id, cname = _name(user), user.telegram_id, esc(card.character_name)
            dm_text = f"👑 Sizda <b>{cname}</b> kartasi bor va uning darajasi maksimal qilingan. Karta qayta berilmadi."
            maxed_message = f"👑 Bu karta <b>{name}</b>da bor va darajasi maksimal qilingan. Karta qayta berilmadi."
        else:
            maxed_message = ""
            dm_text = ""
        if uc is not None:
            before = int(uc.level or 1)
            if maxed:
                outcome = "👑 Daraja maksimal qilingan."
            else:
                given = await AdminService.give_card_to_user(session, admin_id, user_id, card_id, level=level)
                if given is None:
                    await session.rollback()
                    return False, "❌ Karta darajasini oshirib bo‘lmadi."
                await session.refresh(uc)
                after = int(uc.level or 1)
                outcome = f"🔁 Kartasi bor edi — daraja <b>{before} → {after}</b>"
                dm_text = (
                    f"🎁 Admin sizdagi <b>{esc(card.character_name)}</b> "
                    f"kartasini <b>{before} → {after}</b> darajaga oshirdi."
                )
        else:
            given = await AdminService.give_card_to_user(session, admin_id, user_id, card_id, level=level)
            if given is None:
                await session.rollback()
                return False, "❌ Karta berib bo‘lmadi."
            outcome = f"🆕 Yangi karta, daraja <b>{level}</b>"
            dm_text = f"🎁 Admin sizga karta berdi: <b>{esc(card.character_name)}</b> ({get_rarity_meta(card.rarity).emoji})"
        if not maxed:
            await session.commit()
        name, tg_id, cname = _name(user), user.telegram_id, esc(card.character_name)
        emoji = get_rarity_meta(card.rarity).emoji
    await _dm(bot, tg_id, dm_text)
    if maxed:
        return False, maxed_message
    return True, f"✅ <b>{name}</b> ga <b>{emoji} {cname}</b> berildi\n{outcome}"


# ───────────────────────── panellar ─────────────────────────

async def render_panel(owner: int, user_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    async with get_session() as session:
        u = await session.get(User, user_id)
        if u is None:
            return "❌ Foydalanuvchi topilmadi.", InlineKeyboardMarkup(inline_keyboard=[])
        cfg = await CommunityService.get_vip_config(session)
    vip = "yo‘q"
    if u.vip_tier and u.vip_until:
        t = (cfg.get("tiers") or {}).get(u.vip_tier, {})
        vip = f"{t.get('emoji', '💎')} {esc(str(t.get('name', u.vip_tier)))} · {fmt_tashkent(u.vip_until)} gacha"
    if u.is_banned:
        status = "🚫 Bloklangan" + (f" ({fmt_tashkent(u.ban_until)} gacha)" if u.ban_until else " (umrbod)")
        if u.ban_reason:
            status += f"\n📝 {esc(u.ban_reason)}"
    else:
        status = "🟢 Faol"
    uname = f" · @{esc(u.username)}" if u.username else ""
    text = (
        "🛡 <b>BOSH ADMIN PANELI</b>\n\n"
        f"👤 <b>{_name(u)}</b>{uname}\n"
        f"🆔 <code>{u.telegram_id}</code>\n\n"
        f"🪙 Coin: <b>{fmt_coins(u.coins)}</b>\n"
        f"🎴 Kartalar: <b>{u.total_cards}</b> · ⚡ Daraja: <b>{u.level}</b>\n"
        f"💎 VIP: {vip}\n"
        f"📌 Holat: {status}"
    )
    t = u.id
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn(f"+{n}", owner, t, "c", str(n)) for n in (100, 500, 1000, 5000)],
            [_btn(f"−{n}", owner, t, "c", str(-n)) for n in (100, 500, 1000, 5000)],
            [_btn("🚫 1 kun", owner, t, "b", "24"), _btn("🚫 7 kun", owner, t, "b", "168"),
             _btn("🚫 30 kun", owner, t, "b", "720"), _btn("🚫 Umrbod", owner, t, "b", "0")],
            [_btn("🔓 Bandan olish", owner, t, "u"), _btn("🎴 Karta berish", owner, t, "k"), _btn("💎 VIP", owner, t, "v")],
            [_btn("🔄 Yangilash", owner, t, "i"), _btn("✖️ Yopish", owner, t, "x")],
        ]
    )
    return text, kb


def _levels_kb(owner: int, t: int, card_id: int, max_level: int, back: str) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for lv in range(1, max_level + 1):
        row.append(_btn(f"Lvl {lv}", owner, t, "gv", f"{card_id}.{lv}"))
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([_btn("⬅️ Orqaga", owner, t, back[0], back[1:]), _btn("❌ Bekor qilish", owner, t, "x")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _card_btn(owner: int, t: int, c: Card) -> List[InlineKeyboardButton]:
    emoji = get_rarity_meta(c.rarity).emoji
    label = f"{emoji} {c.character_name[:24]}{sfx(c.anime_name[:16])}"
    return [_btn(label, owner, t, "cp", str(c.id))]


async def rank_menu(owner: int, t: int) -> Tuple[str, InlineKeyboardMarkup]:
    ranks = list_rarities()
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for idx, name in enumerate(ranks):
        row.append(_btn(f"{get_rarity_meta(name).emoji} {name}", owner, t, "rk", f"{idx}.1"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([_btn("⬅️ Panel", owner, t, "i")])
    text = (
        "🎴 <b>KARTA BERISH</b>\n\n"
        "⭐ Rankni tanlang yoki <b>ism / kod</b> bo‘yicha qidiring:\n"
        "<code>karta gojo</code> · <code>karta CRD-0001</code>\n(foydalanuvchi xabariga reply qilib yozing)"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def rank_cards(owner: int, t: int, idx: int, page: int) -> Tuple[str, InlineKeyboardMarkup]:
    ranks = list_rarities()
    if not (0 <= idx < len(ranks)):
        return await rank_menu(owner, t)
    name = ranks[idx]
    aliases = get_rarity_aliases(name)
    async with get_session() as session:
        base = select(Card).where(Card.is_deleted.is_(False), func.lower(Card.rarity).in_(aliases))
        total = (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        pages = max(1, math.ceil(total / PAGE))
        page = max(1, min(page, pages))
        cards = (await session.execute(base.order_by(Card.character_name).offset((page - 1) * PAGE).limit(PAGE))).scalars().all()
    rows = [_card_btn(owner, t, c) for c in cards]
    nav: List[InlineKeyboardButton] = []
    if page > 1:
        nav.append(_btn("◀️", owner, t, "rk", f"{idx}.{page - 1}"))
    nav.append(_btn(f"{page}/{pages}", owner, t, "i0"))
    if page < pages:
        nav.append(_btn("▶️", owner, t, "rk", f"{idx}.{page + 1}"))
    rows.append(nav)
    rows.append([_btn("⬅️ Ranklar", owner, t, "k")])
    meta = get_rarity_meta(name)
    text = f"🎴 <b>{meta.emoji} {esc(name)}</b> — {total} ta karta\n👇 Kartani tanlang:" if total else f"📭 <b>{esc(name)}</b> rankida karta yo‘q."
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def search_cards(owner: int, t: int, query: str) -> Tuple[str, InlineKeyboardMarkup]:
    q = query.strip()
    ranks = {r.lower(): i for i, r in enumerate(list_rarities())}
    if q.lower() in ranks:
        return await rank_cards(owner, t, ranks[q.lower()], 1)
    async with get_session() as session:
        code = (await session.execute(select(Card).where(Card.is_deleted.is_(False), func.lower(Card.card_code) == q.lower()))).scalars().first()
        if code is not None:
            cards = [code]
            total = 1
        else:
            cards, total = await AdminService.filter_cards(session, "search", q, page=1, page_size=SEARCH_LIMIT)
    if not cards:
        text = f"📭 «{esc(q)}» bo‘yicha karta topilmadi.\n💡 Qisqaroq yoki boshqacha yozib ko‘ring."
        return text, InlineKeyboardMarkup(inline_keyboard=[[_btn("⭐ Ranklar", owner, t, "k"), _btn("⬅️ Panel", owner, t, "i")]])
    rows = [_card_btn(owner, t, c) for c in cards[:SEARCH_LIMIT]]
    rows.append([_btn("⭐ Ranklar", owner, t, "k"), _btn("⬅️ Panel", owner, t, "i")])
    more = f"\n<i>Yana {total - len(cards)} ta bor — aniqroq yozing.</i>" if total > len(cards) else ""
    return f"🔎 «{esc(q)}» — <b>{total}</b> ta topildi\n👇 Kartani tanlang:{more}", InlineKeyboardMarkup(inline_keyboard=rows)


async def vip_menu(owner: int, t: int) -> Tuple[str, InlineKeyboardMarkup]:
    async with get_session() as session:
        cfg = await CommunityService.get_vip_config(session)
    rows = [
        [_btn(f"{i.get('emoji', '💎')} {i.get('name', k)}", owner, t, "vt", k)]
        for k, i in (cfg.get("tiers") or {}).items()
    ]
    rows.append([_btn("⬅️ Panel", owner, t, "i")])
    return "💎 <b>VIP BERISH</b>\n👇 Tarifni tanlang:", InlineKeyboardMarkup(inline_keyboard=rows)


# ───────────────────────── buyruq handlerlari ─────────────────────────

@router.message(Command("gadmin", "adminhelp"))
async def cmd_gadmin_help(message: Message) -> None:
    if not is_super_admin(message.from_user):
        return
    await _reply(message, HELP_TEXT)


@router.message(F.chat.type.in_({"group", "supergroup"}), F.reply_to_message, F.text, SuperAdminReplyCmd())
async def on_admin_cmd(message: Message, admin_cmd: AdminCmd) -> None:
    bot = message.bot
    admin_id = message.from_user.id
    tg_target = message.reply_to_message.from_user
    chat_id = message.chat.id

    async with get_session() as session:
        user = await _target(session, tg_target)
        await session.commit()
        uid = user.id

    kind = admin_cmd.kind
    panel = None
    if kind == "coins":
        ok, text = await op_coins(bot, admin_id, uid, admin_cmd.amount)
    elif kind == "ban":
        ok, text = await op_ban(bot, admin_id, uid, admin_cmd.hours, admin_cmd.reason)
    elif kind == "unban":
        ok, text = await op_unban(bot, admin_id, uid)
    elif kind == "info":
        panel = await render_panel(admin_id, uid)
    elif kind == "vip":
        panel = await vip_menu(admin_id, uid)
    elif kind == "give_card":
        panel = await (search_cards(admin_id, uid, admin_cmd.query) if admin_cmd.query else rank_menu(admin_id, uid))
    else:  # pragma: no cover
        return

    if panel is not None:
        await _reply(message, panel[0], reply_markup=panel[1])
        return
    sent = await _reply(message, text)
    # Natija xabari o'chmaydi: bosh admin nima bo'lganini keyin ham ko'ra oladi


# ───────────────────────── tugmalar ─────────────────────────

@router.callback_query(GAdmCb.filter())
async def on_admin_cb(callback: CallbackQuery, callback_data: GAdmCb) -> None:
    if not is_super_admin(callback.from_user) or callback.from_user.id != callback_data.owner_id:
        await callback.answer("⛔ Bu tugma faqat bosh admin uchun.", show_alert=True)
        return
    bot, owner, t, a, x = callback.bot, callback_data.owner_id, callback_data.t, callback_data.a, callback_data.x
    toast = ""
    try:
        if a == "x":
            if callback.message is not None:
                await callback.message.delete()
            await callback.answer()
            return
        if a == "i0":
            await callback.answer()
            return
        if a in ("c", "b", "u", "gv", "vg"):
            if a == "c":
                ok, toast = await op_coins(bot, owner, t, int(x))
            elif a == "b":
                h = int(x)
                ok, toast = await op_ban(bot, owner, t, h or None, "Admin qarori")
            elif a == "u":
                ok, toast = await op_unban(bot, owner, t)
            elif a == "gv":
                cid, lvl = x.split(".")
                ok, toast = await op_give_card(bot, owner, t, int(cid), int(lvl))
            else:
                tier, days = x.rsplit(".", 1)
                ok, toast = await op_vip(bot, owner, t, tier, int(days))
            if a in ("gv", "vg"):
                await _edit(callback, toast, InlineKeyboardMarkup(inline_keyboard=[[_btn("⬅️ Panel", owner, t, "i")]]), final=True)
                await callback.answer("✅ Bajarildi" if ok else "❌ Xato", show_alert=not ok)
                return
            text, kb = await render_panel(owner, t)
            await _edit(callback, f"{toast}\n\n{text}", kb)
            plain = _strip_html(toast)
            await callback.answer(plain[:190], show_alert=not ok)
            return
        if a == "i":
            text, kb = await render_panel(owner, t)
        elif a == "k":
            text, kb = await rank_menu(owner, t)
        elif a == "rk":
            idx, page = x.split(".")
            text, kb = await rank_cards(owner, t, int(idx), int(page))
        elif a == "cp":
            async with get_session() as session:
                card = await session.get(Card, int(x))
                cfg = await CardLevelService.get_config(session)
            if card is None:
                await callback.answer("❌ Karta topilmadi.", show_alert=True)
                return
            meta = get_rarity_meta(card.rarity)
            md = card.metadata_json if isinstance(card.metadata_json, dict) else {}
            if card.event_category_id:
                rank_line = f"🎯 <b>Event</b> · {esc(md.get('event_emoji', '🎯'))} {esc(md.get('event_name', ''))}"
            else:
                rank_line = f"{meta.emoji} <b>{esc(meta.name)}</b>"
            async with get_session() as session:
                target = await session.get(User, t)
            text = (
                f"🎴 <b>{esc(card.character_name)}</b>\n"
                + (f"📺 {esc(card.media_type or 'Anime')}: <b>{esc(card.anime_name)}</b>\n" if card.anime_name else "")
                + f"⭐ Rank: {rank_line}\n"
                f"💎 Qiymati: <b>{fmt_coins(card.base_value)}</b> 🪙\n"
                f"🆔 <code>{esc(card.card_code)}</code> · 📦 {esc(str(card.card_state))}\n"
                f"━━━━━━━━━━━━━━━\n"
                f"👤 Oluvchi: <b>{esc(target.display_name) if target else t}</b>\n"
                "⚡ <b>Qaysi darajada beramiz?</b> (tugmani bossangiz karta beriladi)\n"
                "<i>Kartasi bor bo‘lsa daraja ko‘tariladi; maksimal darajada qayta berilmaydi.</i>"
            )
            kb = _levels_kb(owner, t, card.id, int(cfg["max_level"]), "k")
            from utils.tg_helpers import card_image_ref

            ref = card_image_ref(card)
            if ref and callback.message is not None:
                try:
                    await callback.message.answer_photo(ref, caption=text[:1020], reply_markup=kb)
                    await callback.answer()
                    return
                except Exception as exc:
                    logger.debug("gadmin: karta rasmi yuborilmadi: %s", exc)
        elif a == "v":
            text, kb = await vip_menu(owner, t)
        elif a == "vt":
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_btn(f"{d} kun", owner, t, "vg", f"{x}.{d}") for d in (7, 30)],
                    [_btn(f"{d} kun", owner, t, "vg", f"{x}.{d}") for d in (90, 365)],
                    [_btn("⬅️ Orqaga", owner, t, "v")],
                ]
            )
            text = f"💎 <b>{esc(x)}</b> — necha kunga?"
        else:
            await callback.answer()
            return
        await _edit(callback, text, kb)
        await callback.answer()
    except Exception:
        logger.exception("gadmin callback xatosi: a=%s x=%s", a, x)
        await callback.answer("❌ Xatolik yuz berdi. Qayta urinib ko‘ring.", show_alert=True)


def _strip_html(text: str) -> str:
    import re

    return re.sub(r"<[^>]+>", "", text)
