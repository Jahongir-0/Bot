"""Admin: TIZIM SOZLAMALARI — texnik rejim va reyting tartibi (eski umumiy sozlamalar ro'yxati o'rniga)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from admin.filters import IsAdminFilter
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from services.admin_service import AdminService
from services.ranking_service import RankingService
from services.settings_service import SettingsService
from utils.callback_data import AdmV2Cb, NavCb
from utils.constants import RankingMode
from utils.tg_helpers import edit_or_answer

router = Router(name="admin_v2_system_settings")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "sys"
RANK_LABELS = {
    RankingMode.WEIGHTED.value: "⚖️ Rank vazni bo‘yicha",
    RankingMode.UNIQUE_FIRST.value: "✨ Noyoblar birinchi",
    RankingMode.TOTAL_CARDS.value: "🎴 Jami kartalar soni",
}


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_system_settings(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "settings"):
        return
    await state.clear()
    o = callback.from_user.id
    async with get_session() as session:
        if callback_data.act == "maint":
            maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
            maint = dict(maint) if isinstance(maint, dict) else {"enabled": False}
            maint["enabled"] = not bool(maint.get("enabled", False))
            await SettingsService.set_value(session, "maintenance", maint)
            await AdminService.log_action(session, o, "set_maintenance", "settings", "maintenance", {"enabled": maint["enabled"]})
            await session.commit()
        elif callback_data.act == "rank" and callback_data.ext in RANK_LABELS:
            await SettingsService.set_ranking_mode(session, callback_data.ext)
            await AdminService.log_action(session, o, "set_ranking_mode", "settings", "ranking_mode", {"mode": callback_data.ext})
            await session.commit()
            RankingService.invalidate_cache()
        maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
        mode = await SettingsService.get_ranking_mode(session)
    maint_on = isinstance(maint, dict) and bool(maint.get("enabled"))
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text=("🔴 Texnik rejim YOQILGAN — o‘chirish" if maint_on else "🟢 Texnik rejim o‘chiq — yoqish"),
            callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="maint").pack(),
        )
    )
    for value, label in RANK_LABELS.items():
        b.row(
            InlineKeyboardButton(
                text=("✅ " if mode == value else "") + label,
                callback_data=AdmV2Cb(owner_id=o, sec=SEC, act="rank", ext=value).pack(),
            )
        )
    b.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=o, sec="hub", act="v", ext="co_admin").pack()),
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=o, target="home").pack()),
    )
    await edit_or_answer(
        callback,
        "⚙️ <b>TIZIM SOZLAMALARI</b>\n━━━━━━━━━━━━━━━\n"
        f"🛠 Texnik rejim: <b>{'🔴 yoqilgan (oddiy foydalanuvchilar uchun bot to‘xtagan)' if maint_on else '🟢 o‘chiq'}</b>\n"
        f"🏆 Reyting tartibi: <b>{RANK_LABELS.get(mode, mode)}</b>\n\n"
        "<i>Reyting tartibi guruh va umumiy reytingdagi o‘rinni belgilaydi.</i>",
        reply_markup=b.as_markup(),
    )
