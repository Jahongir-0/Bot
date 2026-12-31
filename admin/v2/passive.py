"""Admin: PASSIV DAROMAD sozlamalari (coin iqtisodiyotini boshqarish)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from services.passive_income_service import PassiveIncomeService
from utils.callback_data import AdmV2Cb, NavCb
from utils.formatting import fmt_coins
from utils.tg_helpers import edit_or_answer

router = Router(name="admin_v2_passive")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "passive"
OPTIONS = {
    "max_hours": (4, 8, 12, 24),
    "daily_cap": (500, 1000, 2000, 5000, 0),
    "top_cards": (5, 10, 15, 30),
    "level_bonus_pct": (0, 5, 10, 20),
    "rate_mult": (0.5, 1.0, 1.5, 2.0),
}
LABELS = {
    "max_hours": "⏳ Omborxona (soat)",
    "daily_cap": "📅 Kunlik chegara",
    "top_cards": "🃏 Hisoblanadigan kartalar",
    "level_bonus_pct": "⭐ Daraja bonusi (%/lvl)",
    "rate_mult": "✖️ Umumiy koeffitsient",
}


def _fmt(key: str, val) -> str:
    if key == "daily_cap":
        return "cheklovsiz" if int(val) == 0 else f"{fmt_coins(int(val))} 🪙"
    if key == "rate_mult":
        return f"×{val:g}"
    if key == "level_bonus_pct":
        return f"+{val}%"
    return str(val)


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_passive(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "settings"):
        return
    await state.clear()
    o = callback.from_user.id
    act, ext = callback_data.act, callback_data.ext
    async with get_session() as session:
        cfg = await PassiveIncomeService.get_config(session)
        changed = False
        if act == "tog":
            cfg["enabled"] = not cfg["enabled"]
            changed = True
        elif act == "cyc" and ext in OPTIONS:
            opts = OPTIONS[ext]
            cur = cfg[ext]
            idx = opts.index(cur) if cur in opts else -1
            cfg[ext] = opts[(idx + 1) % len(opts)]
            changed = True
        if changed:
            await PassiveIncomeService.set_config(session, **cfg)
            await session.commit()
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text=("🟢 YOQILGAN — o‘chirish" if cfg["enabled"] else "🔴 O‘CHIQ — yoqish"),
            callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="tog").pack(),
        )
    )
    lines = [
        "💰 <b>PASSIV DAROMAD</b>\n━━━━━━━━━━━━━━━",
        f"Holat: <b>{'🟢 yoqilgan' if cfg['enabled'] else '🔴 o‘chiq'}</b>\n",
        "Kartalar soatiga coin to‘playdi, foydalanuvchi «💰 Daromad» orqali yig‘adi.\n",
    ]
    for key, label in LABELS.items():
        lines.append(f"{label}: <b>{_fmt(key, cfg[key])}</b>")
        b.row(
            InlineKeyboardButton(
                text=f"{label}: {_fmt(key, cfg[key])}"[:60],
                callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="cyc", ext=key).pack(),
            )
        )
    table = ", ".join(f"{i + 1}-rank {v}" for i, v in enumerate(cfg["rank_hourly"]))
    lines += [
        f"\n🎚 Rank bo‘yicha soatlik asos: <i>{table}</i>",
        "💡 Tugmani bossangiz qiymat navbatdagisiga almashadi. Coin ko‘payib ketsa «Umumiy koeffitsient» ni kamaytiring.",
    ]
    b.row(InlineKeyboardButton(text="⚖️ Coin balansi", callback_data=AdmV2Cb(owner_id=o, sec="hist", act="bal", ext="d7").pack()))
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="economist").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
