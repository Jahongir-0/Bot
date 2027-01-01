from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from config.settings import get_settings
from database.session import get_session
from keyboards.main_menu import back_home_kb
from models.user import User
from services.daily_service import DailyService
from utils.callback_data import NavCb
from utils.constants import get_rarity_meta
from utils.formatting import esc, fmt_coins, header, sfx
from utils.tg_helpers import edit_or_answer, safe_delete, send_card_message

router = Router(name="daily")


def _week_dots(streak: int) -> str:
    """Haftalik seriya: 7 ta katak."""
    if streak <= 0:
        return "⬜" * 7
    filled = ((streak - 1) % 7) + 1
    return "🟩" * filled + "⬜" * (7 - filled)


def _time_left_text() -> str:
    tz = ZoneInfo(get_settings().timezone)
    now = datetime.now(tz)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    mins = max(1, int((nxt - now).total_seconds() // 60))
    h, m = divmod(mins, 60)
    return f"{h} soat {m} daqiqa" if h else f"{m} daqiqa"


async def _streak_card_note() -> str:
    """Admin «N kun ketma-ket» bonus kartasini yoqqan bo'lsagina tushuntirish chiqadi; o'chirilgan bo'lsa — hech narsa."""
    try:
        from services.prize_service import PrizeService

        async with get_session() as session:
            cfg = await PrizeService.get_daily_cfg(session)
        if cfg["enabled"] and cfg["card_ids"]:
            return f"\n🎴 <b>{cfg['every']} kun ketma-ket</b> kirsangiz — maxsus bonus karta sovg‘a qilinadi!"
    except Exception:
        pass
    return ""


async def _handle_daily(target, owner_id: int, db_user: User) -> None:
    group_bonus = 0
    group_pct = 0
    async with get_session() as session:
        res = await DailyService.claim_daily(session, db_user.id)
        if res.success:
            # Rasmiy (shaxsiy) guruh orqali olingan kunlik bonusga qo'shimcha foiz (iqtisodga zarar yetkazmaydigan kichik ustama)
            chat = target.message.chat if isinstance(target, CallbackQuery) and target.message is not None else getattr(target, "chat", None)
            if chat is not None and chat.type in ("group", "supergroup"):
                from services.hub_service import HubService
                from services.user_service import UserService

                hub = await HubService.get_config(session)
                if int(chat.id) in HubService.chat_ids(hub, "groups") and int(hub["group_daily_bonus_pct"]) > 0:
                    group_pct = int(hub["group_daily_bonus_pct"])
                    group_bonus = int(res.coins_awarded * group_pct / 100)
                    # Rasmiy guruh ustamasi ham umumiy chegaradan oshirib yubormasin
                    from services.settings_service import SettingsService as _SS

                    _cap = int((await _SS.get_daily_config(session)).get("max_total_coins", 0) or 0)
                    if _cap > 0:
                        group_bonus = max(0, min(group_bonus, _cap - int(res.coins_awarded)))
                    if group_bonus > 0:
                        await UserService.credit_coins(
                            session, db_user.id, group_bonus, "daily_bonus", "Rasmiy guruh kunlik bonus ustamasi",
                            meta={"group_bonus_pct": group_pct},
                        )
            await session.commit()
        else:
            await session.rollback()

    kb = back_home_kb(owner_id, "home")
    if not res.success:
        already = "Allaqachon" in res.message or "allaqachon" in res.message
        text = (
            f"{header('🎁 <b>KUNLIK BONUS</b>')}\n"
            f"{'✅ Bugungi bonusni olib bo‘ldingiz.' if already else '⏳ ' + esc(res.message)}\n\n"
            f"🔥 Seriya: <b>{res.streak}</b> kun\n{_week_dots(res.streak)}\n\n"
            f"⏰ Keyingi bonus: <b>{_time_left_text()}</b> dan keyin"
            f"{await _streak_card_note()}"
        )
        await edit_or_answer(target, text, reply_markup=kb)
        return

    group_line = f"👥 Rasmiy guruh ustamasi: <b>+{fmt_coins(group_bonus)}</b> 🪙 (+{group_pct}%)\n" if group_bonus else ""
    card_line = ""
    if res.card_awarded is not None:
        meta = get_rarity_meta(res.card_awarded.rarity)
        card_line = (
            f"\n🎴 <b>Tasodifiy karta:</b>\n"
            f"{meta.emoji} <b>{esc(res.card_awarded.character_name)}</b>{sfx(esc(res.card_awarded.anime_name))}\n"
        )
    streak_line = ""
    if getattr(res, "streak_card", None) is not None:
        sm = get_rarity_meta(res.streak_card.rarity)
        streak_line = (
            f"\n🎉 <b>{res.streak} kun ketma-ket kirdingiz — MAXSUS BONUS KARTA!</b>\n"
            f"{sm.emoji} <b>{esc(res.streak_card.character_name)}</b>{sfx(esc(res.streak_card.anime_name))}\n"
        )
    note = "" if streak_line else await _streak_card_note()
    text = (
        f"{header('🎁 <b>KUNLIK BONUS OLINDI!</b>')}\n"
        f"🪙 <b>+{fmt_coins(res.coins_awarded)}</b> coin   ⚡ <b>+15</b> XP\n"
        f"{group_line}"
        f"{card_line}{streak_line}\n"
        f"🔥 Seriya: <b>{res.streak}</b> kun\n{_week_dots(res.streak)}\n\n"
        "💡 Har kuni kiring: seriya uzaygan sari bonus oshadi!"
        f"{note}"
    )
    show_card = getattr(res, "streak_card", None) or res.card_awarded
    if show_card is not None:
        if isinstance(target, CallbackQuery) and target.message is not None:
            await target.answer()
            await safe_delete(target.bot, target.message.chat.id, target.message.message_id)
            await send_card_message(target.bot, target.message.chat.id, show_card, text, kb)
            return
        if isinstance(target, Message):
            await send_card_message(target.bot, target.chat.id, show_card, text, kb)
            return
    await edit_or_answer(target, text, reply_markup=kb)



@router.message(Command("daily"))
async def cmd_daily(message: Message, db_user: User) -> None:
    await _handle_daily(message, message.from_user.id, db_user)


@router.callback_query(NavCb.filter(F.target == "daily"))
async def cb_daily(callback: CallbackQuery, db_user: User) -> None:
    await _handle_daily(callback, callback.from_user.id, db_user)
