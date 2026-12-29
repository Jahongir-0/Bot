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
from services.admin_service import AdminService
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
    cancel = InlineKeyboardButton(text="❌ Bekor qilish", callback_data=AdmV2Cb(owner_id=owner, sec="bulkcoin", act="cancel").pack())
    rows = [[cancel]]
    if confirm:
        rows.insert(0, [InlineKeyboardButton(text="✅ Hammasiga berish", callback_data=AdmV2Cb(owner_id=owner, sec="bulkcoin", act="go").pack())])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(AdmV2Cb.filter((F.sec == "bulkcoin") & (F.act == "v")))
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
