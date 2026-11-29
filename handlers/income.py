"""Foydalanuvchi: «💰 Daromad» — kartalar to'plagan passiv coinni yig'ib olish."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.session import get_session
from models.user import User
from services.passive_income_service import PassiveIncomeService
from utils.callback_data import NavCb
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import edit_or_answer

router = Router(name="income")


class IncomeCb(CallbackData, prefix="inc"):
    owner_id: int
    act: str  # collect


def _fmt_hours(h: float) -> str:
    total_min = int(h * 60)
    return f"{total_min // 60} soat {total_min % 60} daq" if total_min >= 60 else f"{total_min} daq"


async def _render(target, db_user_id: int, owner: int, note: str = "") -> None:
    async with get_session() as session:
        user = await session.get(User, db_user_id)
        info = await PassiveIncomeService.status(session, user)
        await session.commit()
    cfg = info["cfg"]
    if not cfg["enabled"]:
        text = "💰 <b>DAROMAD</b>\n\nPassiv daromad hozircha o‘chirilgan."
    else:
        lines = [
            "💰 <b>PASSIV DAROMAD</b>\n━━━━━━━━━━━━━━━",
            "Kartalaringiz siz yo‘qligingizda ham coin to‘playdi!\n",
            f"⚙️ Soatiga: <b>{fmt_coins(info['hourly'])}</b> 🪙 ({info['counted']} ta eng daromadli karta)",
            f"⏳ To‘plangan: <b>{_fmt_hours(info['hours'])}</b> / {cfg['max_hours']} soat",
            f"🪙 Yig‘ish mumkin: <b>{fmt_coins(info['pending'])}</b>",
        ]
        if info["remaining"] is not None:
            lines.append(f"📅 Bugun qolgan chegara: <b>{fmt_coins(info['remaining'])}</b> 🪙")
        if info["top"]:
            lines.append("\n🏆 <b>Eng daromadli kartalar:</b>")
            for name, lvl, h in info["top"]:
                lines.append(f"• {esc(name)} (Lvl {lvl}) — {fmt_coins(h)}/soat")
        lines.append("\n💡 Daraja va rank qanchalik baland bo‘lsa, daromad shuncha ko‘p.")
        if info["hours"] >= cfg["max_hours"]:
            lines.append("⚠️ Omborxona to‘ldi — yig‘ib oling, aks holda yangi coin to‘planmaydi!")
        text = ("\n".join(lines))
    if note:
        text = f"{note}\n\n{text}"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💰 Yig‘ib olish", callback_data=IncomeCb(owner_id=owner, act="collect").pack())],
            [InlineKeyboardButton(text="🏠 Bosh Menu", callback_data=NavCb(owner_id=owner, target="home").pack())],
        ]
    )
    await edit_or_answer(target, text, reply_markup=kb)


@router.callback_query(NavCb.filter(F.target == "income"))
async def cb_income(callback: CallbackQuery, db_user: User) -> None:
    await _render(callback, db_user.id, callback.from_user.id)


@router.message(Command("income"))
async def cmd_income(message: Message, db_user: User) -> None:
    await _render(message, db_user.id, message.from_user.id)


@router.callback_query(IncomeCb.filter(F.act == "collect"))
async def cb_collect(callback: CallbackQuery, db_user: User) -> None:
    async with get_session() as session:
        user = await session.get(User, db_user.id)
        ok, msg, amount = await PassiveIncomeService.collect(session, user)
        await session.commit()
    if not ok:
        await callback.answer(msg, show_alert=True)
        return
    await callback.answer(f"+{amount:,} 🪙", show_alert=False)
    await _render(callback, db_user.id, callback.from_user.id, note=f"✅ <b>+{fmt_coins(amount)}</b> 🪙 yig‘ildi!")
