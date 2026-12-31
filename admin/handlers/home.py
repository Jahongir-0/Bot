"""Admin paneli bosh sahifasi, /admin buyruqlari va statistika."""

import logging
from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select

from admin.filters import IsAdminFilter, has_admin_perm, resolve_admin_perms
from admin.handlers.common import _AdminRbacCallbackMiddleware
from admin.permissions import perm_ok
from database.session import get_session
from keyboards.v2 import admin_v2_home_kb
from models.card import Card
from models.group import Group
from models.user import User
from models.v2_features import CardSuggestion, SecurityIncident, SupportTicket
from services.admin_service import AdminService
from services.card_service import CardService
from services.community_service import CommunityService
from services.drop_delivery import deliver_drop
from services.drop_service import DropService
from services.gameplay_service import GameplayService
from services.settings_service import SettingsService
from utils.constants import BOT_VERSION
from utils.callback_data import AdminCb
from utils.formatting import format_drop_message
from utils.tg_helpers import edit_or_answer, get_bot_username

logger = logging.getLogger(__name__)
router = Router(name="admin_home")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())
router.callback_query.middleware(_AdminRbacCallbackMiddleware())


_HOME_CACHE: dict = {"t": 0.0, "data": None}
_HOME_TTL = 10.0  # soniya: admin paneli tez ochilsin (har bosishda so'rov yubormaymiz)


async def _home_numbers() -> dict:
    import time

    now = time.monotonic()
    if _HOME_CACHE["data"] and now - _HOME_CACHE["t"] < _HOME_TTL:
        return _HOME_CACHE["data"]
    async with get_session() as session:

        async def count(column, *where) -> int:
            return int((await session.execute(select(func.count(column)).where(*where))).scalar_one() or 0)

        maint = await SettingsService.get_value(session, "maintenance", {"enabled": False})
        data = {
            "users": await count(User.id),
            "groups": await count(Group.id, Group.is_active.is_(True), Group.bot_status == "active"),
            "cards": await count(Card.id, Card.is_deleted.is_(False)),
            "support": await count(SupportTicket.id, SupportTicket.status == "open"),
            "incidents": await count(SecurityIncident.id, SecurityIncident.is_resolved.is_(False)),
            "ideas": await count(CardSuggestion.id, CardSuggestion.status == "pending"),
            "maint": isinstance(maint, dict) and bool(maint.get("enabled")),
        }
    _HOME_CACHE.update(t=now, data=data)
    return data


def _home_text(data: dict, perms: set) -> str:
    """Har bir ko'rsatkich faqat shu bo'limga huquqi bor adminga chiqadi."""

    def can(key: str) -> bool:
        return perm_ok(perms, key)

    counts = []
    if can("users"):
        counts.append(f"👤 <b>{data['users']:,}</b> user")
    if can("groups"):
        counts.append(f"👥 <b>{data['groups']:,}</b> guruh")
    if can("cards"):
        counts.append(f"🎴 <b>{data['cards']:,}</b> karta")
    todo = []
    if data["support"] and can("support"):
        todo.append(f"💬 {data['support']} ta murojaat javob kutmoqda")
    if data["ideas"] and can("cards.add"):
        todo.append(f"💡 {data['ideas']} ta karta taklifi ko‘rilmagan")
    if data["incidents"] and can("security"):
        todo.append(f"🔐 {data['incidents']} ta xavfsizlik hodisasi ochiq")
    if data["maint"]:
        todo.append("🛠 Texnik rejim yoqilgan")
    head = f"🛡️ <b>ADMIN PANEL</b> · v{BOT_VERSION}\n━━━━━━━━━━━━━━━\n"
    if counts:
        head += " · ".join(counts) + "\n"
    attention = "\n".join(todo) if todo else "✅ Kutayotgan ish yo‘q"
    return f"{head}\n<b>E’tibor bering:</b>\n<blockquote>{attention}</blockquote>\n👇 Bo‘limni tanlang:"


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, admin_perms: set | None = None) -> None:
    await state.clear()
    perms = resolve_admin_perms(message.from_user, admin_perms)
    await message.answer(
        _home_text(await _home_numbers(), perms),
        reply_markup=admin_v2_home_kb(message.from_user.id, perms),
    )


@router.message(Command("drop"))
async def cmd_admin_instant_drop(message: Message, db_group: Optional[Group] = None, admin_perms: set | None = None) -> None:
    if not has_admin_perm(message.from_user, admin_perms, "cards") and not has_admin_perm(message.from_user, admin_perms, "groups"):
        return
    if db_group is None:
        await message.answer("⚠️ Bu buyruq guruh ichida ishlaydi.")
        return

    async with get_session() as session:
        group = await session.get(Group, db_group.id)
        card, forced = (None, False)
        drop = None
        if group is not None:
            card, forced = await DropService.pick_card_for_group(session, group)
        if card is not None:
            drop = await DropService.create_active_drop(session, group, card, force=forced)
        if group is None or card is None or drop is None:
            await message.answer("❌ Hozircha tashlash uchun mos karta mavjud emas.")
            return
        bot_username = await get_bot_username(message.bot)
        active_event = await CardService.get_active_event(session)
        ad_footer = await CommunityService.get_rendered_ad(
            session, bot_username=bot_username, user=None, placement="group"
        )
        await session.commit()

    caption = format_drop_message(card, active_event=active_event, ad_footer=ad_footer)
    try:
        await deliver_drop(message.bot, group.telegram_chat_id, card, drop.id, caption)
    except Exception as exc:
        logger.warning("Qo'lda drop yuborilmadi (%s): %s", group.telegram_chat_id, exc)
        await message.answer("❌ Kartani yuborib bo‘lmadi. Bot huquqlarini tekshiring.")


@router.callback_query(AdminCb.filter(F.section == "home"))
async def cb_admin_home(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    await state.clear()
    perms = resolve_admin_perms(callback.from_user, admin_perms)
    await edit_or_answer(
        callback,
        _home_text(await _home_numbers(), perms),
        reply_markup=admin_v2_home_kb(callback.from_user.id, perms),
    )


# ---------------------------------------------------------------------------
# STATISTICS
# ---------------------------------------------------------------------------
@router.callback_query(AdminCb.filter(F.section == "stats"))
async def cb_admin_stats(callback: CallbackQuery, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, "stats"):
        await callback.answer("⛔ Bu bo‘limga ruxsatingiz yo‘q.", show_alert=True)
        return
    async with get_session() as session:
        st = await AdminService.get_global_stats(session)
        rep = await AdminService.get_v2_activity_report(session)
    perms = resolve_admin_perms(callback.from_user, admin_perms)
    text = (
        "📊 <b>BOT STATISTIKASI</b>\n\n"
        f"👤 Jami foydalanuvchilar: <b>{st['total_users']:,}</b>\n"
        f"🟢 24 soat faollar: <b>{rep['active_users_24h']:,}</b>\n"
        f"🚫 Ban qilinganlar: <b>{st['banned_users']:,}</b>\n"
        f"👥 Faol guruhlar: <b>{st['total_groups']:,}</b>\n"
        f"🎴 Katalogdagi kartalar: <b>{st['total_cards']:,}</b>\n"
        f"📦 Foydalanuvchilardagi nusxalar: <b>{st['total_copies']:,}</b>\n"
        f"🛒 Faol market e’lonlari: <b>{st['active_listings']:,}</b>\n"
        f"🪙 Iqtisodiyotdagi jami coinlar: <b>{st['total_coins']:,}</b>\n"
        f"🎮 Bugungi o‘yinlar: <b>{rep['games_today']}</b> · 🎁 Daily: <b>{rep['daily_claims_today']}</b>"
    )
    await edit_or_answer(callback, text, reply_markup=admin_v2_home_kb(callback.from_user.id, perms))
