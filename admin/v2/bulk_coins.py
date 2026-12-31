"""Ko'p foydalanuvchiga bir vaqtda coin berish: ro'yxat -> miqdor -> tasdiqlash."""
from __future__ import annotations

import asyncio
import logging
import re

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select

from admin.filters import IsAdminFilter, has_admin_perm
from database.session import get_session
from models.user import User
from services import giveaway_service as giveaway
from services.admin_service import AdminService
from services.hub_service import HubService
from utils.background import spawn
from utils.callback_data import AdmV2Cb
from utils.formatting import esc
from utils.tg_helpers import NotCommandFilter, edit_or_answer

logger = logging.getLogger(__name__)
router = Router(name="v2_bulk_coins")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

MAX_USERS = 200
MAX_AMOUNT = 10_000_000
_PERM = "users.balance"


class GiftStates(StatesGroup):
    count = State()
    amount = State()
    reason = State()
    checking = State()
    confirm = State()


class BulkCoins(StatesGroup):
    users = State()
    amount = State()
    confirm = State()


def parse_targets(text: str) -> list[str]:
    """@username, t.me havolasi yoki ID. Takrorlar olib tashlanadi, tartib saqlanadi."""
    result: list[str] = []
    seen: set[str] = set()
    for token in re.split(r"[\s,;]+", str(text or "")):
        token = re.sub(r"^(?:https?://)?t\.me/", "", token.strip(), flags=re.IGNORECASE).lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_]{3,32}", token) and token.casefold() not in seen:
            seen.add(token.casefold())
            result.append(token)
    return result


def _kb(owner: int, confirm: bool = False) -> InlineKeyboardMarkup:
    cancel = _btn(owner, "❌ Bekor qilish", "cancel")
    rows = [[cancel]]
    if confirm:
        rows.insert(0, [InlineKeyboardButton(text="✅ Hammasiga berish", callback_data=AdmV2Cb(owner_id=owner, sec="bulkcoin", act="go").pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _btn(owner: int, text: str, act: str, ext: str = "") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=AdmV2Cb(owner_id=owner, sec="bulkcoin", act=act, ext=ext).pack())


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "v")))
async def cb_bulk_menu(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, _PERM):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    await state.clear()
    owner = callback.from_user.id
    await edit_or_answer(
        callback,
        "💸 <b>KO‘PCHILIKKA COIN</b>\n\nKimlarga beramiz?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [_btn(owner, "📢 Rasmiy kanal a’zolariga", "ch")],
            [_btn(owner, "📋 Username ro‘yxati bo‘yicha", "list")],
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=owner, sec="hub", act="v", ext="economist").pack())],
        ]),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "list")))
async def cb_bulk_start(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, _PERM):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    await state.clear()
    await state.set_state(BulkCoins.users)
    await edit_or_answer(
        callback,
        "💸 <b>KO‘PCHILIKKA COIN</b>\n\n"
        "1-qadam: @username yoki ID larni yuboring — har birini alohida qatorga yoki probel bilan.\n\n"
        "<code>@ali\n@vali\n123456789</code>\n\n"
        f"<i>Bir martada {MAX_USERS} tagacha.</i>",
        reply_markup=_kb(callback.from_user.id),
    )


@router.message(BulkCoins.users, NotCommandFilter())
async def msg_bulk_users(message: Message, state: FSMContext) -> None:
    targets = parse_targets(message.text or "")
    if not targets or len(targets) > MAX_USERS:
        await message.answer(f"⚠️ 1 dan {MAX_USERS} tagacha @username yoki ID yuboring.", reply_markup=_kb(message.from_user.id))
        return
    ids = [int(t) for t in targets if t.isdigit()]
    names = [t.casefold() for t in targets if not t.isdigit()]
    async with get_session() as session:
        users = (await session.execute(
            select(User).where(or_(User.telegram_id.in_(ids), func.lower(User.username).in_(names)))
        )).scalars().all()
    by_id = {str(u.telegram_id): u for u in users}
    by_name = {u.username.casefold(): u for u in users if u.username}
    found: dict[int, str] = {}
    missing: list[str] = []
    for token in targets:
        user = by_id.get(token) if token.isdigit() else by_name.get(token.casefold())
        if user is None:
            missing.append(token)
        else:
            found[user.id] = f"@{user.username}" if user.username else str(user.telegram_id)
    if not found:
        await message.answer("❌ Hech kim topilmadi. Ular botga /start bosgan bo‘lishi kerak.", reply_markup=_kb(message.from_user.id))
        return
    await state.update_data(found=list(found.items()), missing=missing)
    await state.set_state(BulkCoins.amount)
    text = f"✅ Topildi: <b>{len(found)}</b> kishi\n{esc(', '.join(list(found.values())[:40]))}"
    if missing:
        text += f"\n\n❓ Topilmadi ({len(missing)}): <code>{esc(', '.join(missing[:30]))}</code>"
    await message.answer(text + "\n\n2-qadam: <b>har biriga</b> necha coin?", reply_markup=_kb(message.from_user.id))


@router.message(BulkCoins.amount, NotCommandFilter())
async def msg_bulk_amount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", "")
    if not raw.isdigit() or not 0 < int(raw) <= MAX_AMOUNT:
        await message.answer(f"⚠️ 1 dan {MAX_AMOUNT:,} gacha son yozing.", reply_markup=_kb(message.from_user.id))
        return
    data = await state.get_data()
    amount = int(raw)
    await state.update_data(amount=amount)
    await state.set_state(BulkCoins.confirm)
    count = len(data.get("found") or [])
    await message.answer(
        f"🧾 <b>Tasdiqlang</b>\n\n👥 {count} kishi\n🪙 Har biriga: <b>{amount:,}</b>\n💰 Jami: <b>{amount * count:,}</b>",
        reply_markup=_kb(message.from_user.id, confirm=True),
    )


async def _notify(bot: Bot, chat_ids: list[int], amount: int) -> None:
    for chat_id in chat_ids:
        try:
            await bot.send_message(chat_id, f"💰 Admin sizga <b>+{amount:,} 🪙</b> berdi!")
        except Exception:
            logger.debug("Coin xabari yetmadi: %s", chat_id)
        await asyncio.sleep(0.07)


@router.callback_query(BulkCoins.confirm, AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "go")))
async def cb_bulk_go(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, _PERM):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    data = await state.get_data()
    await state.clear()  # ikkinchi bosish qayta bermaydi
    found, amount = data.get("found") or [], int(data.get("amount") or 0)
    if not found or amount <= 0:
        await callback.answer("Ro‘yxat eskirgan.", show_alert=True)
        return
    await callback.answer("⏳ Berilmoqda...")
    chat_ids: list[int] = []
    # Bitta tranzaksiya: yo hammaga beriladi, yo hech kimga
    async with get_session() as session:
        for user_id, _label in found:
            ok, _msg, _balance = await AdminService.adjust_user_coins(session, callback.from_user.id, int(user_id), amount)
            if ok:
                user = await session.get(User, int(user_id))
                chat_ids.append(user.telegram_id)
        await session.commit()
    spawn(_notify(callback.bot, chat_ids, amount))
    await edit_or_answer(
        callback,
        f"✅ <b>{len(chat_ids)}</b> kishiga <b>{amount:,} 🪙</b> dan berildi.\nJami: <b>{amount * len(chat_ids):,} 🪙</b>",
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "cancel")))
async def cb_bulk_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await edit_or_answer(callback, "❌ Bekor qilindi.")


# --------------------------------------------------------------------------
# Rasmiy kanal a'zolariga sovg'a
# --------------------------------------------------------------------------
_running = asyncio.Lock()  # bir vaqtda bitta sovg'a


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "ch")))
async def cb_gift_channels(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, _PERM):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    async with get_session() as session:
        channels = (await HubService.get_config(session))["channels"]
    if not channels:
        await callback.answer(
            "Rasmiy kanal qo‘shilmagan. Foydalanuvchilar → Kanal va jamoa markazi bo‘limida qo‘shing.", show_alert=True
        )
        return
    owner = callback.from_user.id
    rows = [[_btn(owner, f"📢 {c.get('title') or c['id']}"[:60], "pick", str(c["id"]))] for c in channels]
    await edit_or_answer(
        callback, "📢 Qaysi rasmiy kanal?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows + [[_btn(owner, "❌ Bekor qilish", "cancel")]]),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "pick")))
async def cb_gift_mode(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext) -> None:
    await state.clear()
    await state.update_data(chat_id=int(callback_data.ext))
    owner = callback.from_user.id
    await edit_or_answer(
        callback, "🎁 Kimlar yutadi?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [_btn(owner, "🎲 Tasodifiy 1 kishi", "mode", "1")],
            [_btn(owner, "🎯 Tasodifiy bir nechta", "mode", "n")],
            [_btn(owner, "👥 Barcha a’zolar", "mode", "all")],
            [_btn(owner, "❌ Bekor qilish", "cancel")],
        ]),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "mode")))
async def cb_gift_count(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext) -> None:
    if not (await state.get_data()).get("chat_id"):
        await callback.answer("Qaytadan boshlang.", show_alert=True)
        return
    owner = callback.from_user.id
    if callback_data.ext == "n":
        await state.set_state(GiftStates.count)
        await edit_or_answer(callback, "🎯 Nechta g‘olib bo‘lsin? (2–1000)", reply_markup=_kb(owner))
        return
    await state.update_data(count=1 if callback_data.ext == "1" else 0)
    await state.set_state(GiftStates.amount)
    await edit_or_answer(callback, "🪙 Har bir g‘olibga necha coin?", reply_markup=_kb(owner))


@router.message(GiftStates.count, NotCommandFilter())
async def msg_gift_count(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or not 2 <= int(raw) <= 1000:
        await message.answer("⚠️ 2 dan 1000 gacha son yozing.", reply_markup=_kb(message.from_user.id))
        return
    await state.update_data(count=int(raw))
    await state.set_state(GiftStates.amount)
    await message.answer("🪙 Har bir g‘olibga necha coin?", reply_markup=_kb(message.from_user.id))


@router.message(GiftStates.amount, NotCommandFilter())
async def msg_gift_amount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", "")
    if not raw.isdigit() or not 0 < int(raw) <= MAX_AMOUNT:
        await message.answer(f"⚠️ 1 dan {MAX_AMOUNT:,} gacha son yozing.", reply_markup=_kb(message.from_user.id))
        return
    await state.update_data(amount=int(raw))
    await state.set_state(GiftStates.reason)
    await message.answer("📌 Sababini yozing. Masalan: <i>Yangi yil bayrami uchun!</i>", reply_markup=_kb(message.from_user.id))


@router.message(GiftStates.reason, NotCommandFilter())
async def msg_gift_reason(message: Message, state: FSMContext) -> None:
    reason = " ".join((message.text or "").split())
    if not 3 <= len(reason) <= 300:
        await message.answer("⚠️ Sabab 3–300 belgi bo‘lsin.", reply_markup=_kb(message.from_user.id))
        return
    data = await state.get_data()
    async with get_session() as session:
        users = (await session.execute(select(User).where(User.is_banned.is_(False)))).scalars().all()
    people = [{"id": u.id, "tg": u.telegram_id, "username": u.username, "name": u.first_name} for u in users]
    await state.set_state(GiftStates.checking)
    status = await message.answer(f"⏳ A’zolik tekshirilmoqda (0/{len(people)})...", reply_markup=_kb(message.from_user.id))

    async def progress(done: int, total: int) -> None:
        try:
            await status.edit_text(f"⏳ A’zolik tekshirilmoqda ({done}/{total})...", reply_markup=_kb(message.from_user.id))
        except Exception:
            pass

    members = await giveaway.find_members(message.bot, data["chat_id"], people, progress)
    if await state.get_state() != GiftStates.checking.state:
        return  # admin kutish paytida bekor qildi
    if not members:
        await state.clear()
        await message.answer("❌ Kanal a’zolari ichida bot foydalanuvchisi topilmadi. Bot kanalda admin ekanini tekshiring.")
        return
    count = int(data["count"])
    winners = min(count, len(members)) if count else len(members)
    await state.update_data(reason=reason, members=members)
    await state.set_state(GiftStates.confirm)
    owner = message.from_user.id
    await message.answer(
        "🧾 <b>Tasdiqlang</b>\n\n"
        f"👥 Kanal a’zosi (bot foydalanuvchisi): <b>{len(members)}</b>\n"
        f"🏆 G‘oliblar: <b>{winners}</b>\n"
        f"🪙 Har biriga: <b>{data['amount']:,}</b> · jami <b>{data['amount'] * winners:,}</b>\n"
        f"📌 Sabab: {esc(reason)}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [_btn(owner, "✅ O‘ynash va e’lon qilish", "gift_go")],
            [_btn(owner, "❌ Bekor qilish", "cancel")],
        ]),
    )


async def _send_all(bot: Bot, targets: list[tuple[int, str]]) -> None:
    for chat_id, text in targets:
        try:
            await bot.send_message(chat_id, text)
        except Exception:
            logger.debug("Sovg'a xabari yetmadi: %s", chat_id)
        await asyncio.sleep(0.07)


@router.callback_query(GiftStates.confirm, AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "gift_go")))
async def cb_gift_go(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, _PERM):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    async with _running:
        data = await state.get_data()
        await state.clear()  # ikkinchi bosish qayta o'ynamaydi
        members = data.get("members") or []
        if not members:
            await callback.answer("Ma’lumot eskirgan.", show_alert=True)
            return
        await callback.answer("🎲 O‘ynalmoqda...")
        amount, reason, count = int(data["amount"]), data["reason"], int(data["count"])
        everyone = count == 0
        winners = giveaway.draw(members, count)
        paid = []
        async with get_session() as session:  # yo hammaga beriladi, yo hech kimga
            for person in winners:
                ok, _msg, _balance = await AdminService.adjust_user_coins(session, callback.from_user.id, person["id"], amount)
                if ok:
                    paid.append(person)
            await session.commit()

    admin = giveaway.mention({
        "tg": callback.from_user.id, "username": callback.from_user.username, "name": callback.from_user.first_name,
    })
    post = giveaway.channel_post(admin, reason, amount, len(members), paid, everyone)
    button = await HubService.button_row("🎴 Botda o‘ynash", "ch_gift")
    sent = await HubService.send_to_chat(
        callback.bot, int(data["chat_id"]), post, None, InlineKeyboardMarkup(inline_keyboard=[button])
    )
    win_text = giveaway.winner_message(admin, reason, amount, len(members), len(paid), everyone)
    targets = [(p["tg"], win_text) for p in paid]
    if not everyone:
        won = {p["id"] for p in paid}
        rest_text = giveaway.others_message(admin, reason, amount, len(members), paid)
        targets += [(p["tg"], rest_text) for p in members if p["id"] not in won]
    spawn(_send_all(callback.bot, targets))
    note = "📢 Kanalga post yuborildi." if sent else "⚠️ Kanalga post yuborilmadi — botning kanaldagi huquqini tekshiring."
    await edit_or_answer(
        callback,
        f"✅ <b>{len(paid)}</b> kishiga <b>{amount:,} 🪙</b> dan berildi.\n{note}\n"
        f"📨 {len(targets)} kishiga xabar yuborilmoqda.",
    )
