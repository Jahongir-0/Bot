"""Admin: JANG (duel) sozlamalari."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from services.battle_service import BattleService
from utils.callback_data import AdmV2Cb, NavCb
from utils.tg_helpers import edit_or_answer

router = Router(name="admin_v2_battle")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "battle"
OPTIONS = {
    "daily_limit": (3, 5, 10, 20),
    "card_daily_uses": (1, 2, 3, 5),
    "win_reward": (20, 40, 60, 100, 200),
    "loss_reward": (0, 5, 10, 20),
    "defense_reward": (0, 10, 15, 30),
    "type_bonus_pct": (0, 15, 30, 50),
    "match_range_pct": (20, 35, 50, 100),
}
LABELS = {
    "daily_limit": "⚔️ Kunlik jang soni",
    "card_daily_uses": "🃏 Karta kuniga necha marta",
    "win_reward": "🏆 G‘alaba mukofoti (coin)",
    "loss_reward": "💔 Mag‘lubiyat mukofoti (coin)",
    "defense_reward": "🛡 Himoya mukofoti (coin)",
    "type_bonus_pct": "🔥 Tur ustunligi (%)",
    "match_range_pct": "🎯 Raqib kuchi farqi (%)",
}


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_battle_cfg(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "games"):
        return
    await state.clear()
    o = callback.from_user.id
    act, ext = callback_data.act, callback_data.ext
    async with get_session() as session:
        cfg = await BattleService.get_config(session)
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
            await BattleService.set_config(session, **cfg)
            await session.commit()
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text=("🟢 YOQILGAN — o‘chirish" if cfg["enabled"] else "🔴 O‘CHIQ — yoqish"),
            callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="tog").pack(),
        )
    )
    lines = [
        "⚔️ <b>JANG SOZLAMALARI</b>\n━━━━━━━━━━━━━━━",
        f"Holat: <b>{'🟢 yoqilgan' if cfg['enabled'] else '🔴 o‘chiq'}</b>\n",
    ]
    for key, label in LABELS.items():
        lines.append(f"{label}: <b>{cfg[key]}</b>")
        b.row(InlineKeyboardButton(text=f"{label}: {cfg[key]}"[:60], callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="cyc", ext=key).pack()))
    lines.append(
        "\n💡 Tugmani bossangiz qiymat navbatdagisiga almashadi. Tur ustunligi: 🔥>🌍>🌊>🔥, ✨⇄🌑. "
        "Kartaning turini <b>karta tafsilotida</b> o‘zgartirasiz (belgilanmasa avtomatik)."
    )
    b.row(InlineKeyboardButton(text="⚖️ Coin balansi", callback_data=AdmV2Cb(owner_id=o, sec="hist", act="bal", ext="d7").pack()))
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="quiz_master").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
