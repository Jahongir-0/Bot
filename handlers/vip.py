"""VIP imtiyozlar va do‘kon."""

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
)

from config.settings import get_settings
from database.session import get_session
from keyboards.v2 import vip_shop_kb
from models.user import User
from services.community_service import CommunityService
from utils.callback_data import VipCb
from utils.formatting import esc, header
from utils.tg_helpers import edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="vip")


# ------------------------------------------------------------------
# VIP (/vip)
# ------------------------------------------------------------------
async def _show_vip(target, owner_id: int, db_user: User) -> None:
    async with get_session() as session:
        cfg = await CommunityService.get_vip_config(session)
        u = await session.get(User, db_user.id) or db_user
    active_str = (
        f"💎 Faol: <b>{esc(u.vip_tier)}</b> ({fmt_tashkent(u.vip_until, '%d.%m.%Y')} gacha)"
        if CommunityService.is_vip_active(u)
        else "▫️ Hozircha oddiy status"
    )
    txt = (
        f"{header('💎 <b>VIP OBUNA</b>')}\n"
        f"📌 Holat: {active_str}\n\n"
        "✨ <b>VIP imtiyozlari</b>\n"
        "🎁 Kunlik bonus 1.5x – 3x ko‘proq\n"
        "🚫 Reklamalarsiz\n"
        "🔓 Majburiy obunalardan ozod (Gold/Diamond)\n"
        "🖼 Maxsus VIP ramkalar va 💎 nishon\n\n"
        "👇 Tarifni tanlang (coin yoki Stars bilan):"
    )
    await edit_or_answer(target, txt, reply_markup=vip_shop_kb(owner_id, cfg))


@router.message(Command("vip"))
async def cmd_vip(message: Message, db_user: User) -> None:
    await _show_vip(message, message.from_user.id, db_user)


@router.callback_query(VipCb.filter(F.act == "v"))
async def cb_vip(callback: CallbackQuery, db_user: User) -> None:
    await _show_vip(callback, callback.from_user.id, db_user)


@router.callback_query(VipCb.filter(F.act == "buy_coins"))
async def cb_vip_buy_coins(callback: CallbackQuery, callback_data: VipCb, db_user: User) -> None:
    async with get_session() as session:
        u = await session.get(User, db_user.id)
        ok, msg = await CommunityService.buy_vip_with_coins(session, u, callback_data.tier)
        if ok:
            await session.commit()
        else:
            await session.rollback()
    await callback.answer(msg[:190], show_alert=True)
    if ok:
        await _show_vip(callback, callback.from_user.id, db_user)


@router.callback_query(VipCb.filter(F.act == "buy_stars"))
async def cb_vip_buy_stars(callback: CallbackQuery, callback_data: VipCb) -> None:
    if not get_settings().enable_telegram_stars:
        await callback.answer("Telegram Stars vaqtincha o‘chirilgan.", show_alert=True)
        return
    async with get_session() as session:
        cfg = await CommunityService.get_vip_config(session)
    tier = (cfg.get("tiers") or {}).get(callback_data.tier)
    if not tier or int(tier.get("stars", 0)) <= 0:
        await callback.answer("VIP tarif topilmadi.", show_alert=True)
        return
    stars = int(tier["stars"])
    try:
        await callback.bot.send_invoice(
            chat_id=callback.from_user.id,
            title=f"💎 {tier.get('name', callback_data.tier)}",
            description=f"30 kunlik VIP obuna ({stars} Stars)",
            payload=f"vip:{callback_data.tier}:{callback.from_user.id}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label="VIP Obuna", amount=stars)],
        )
    except (TelegramForbiddenError, TelegramBadRequest):
        # Foydalanuvchi botni shaxsiy chatda hali ishga tushirmagan (guruhdan bosgan): start tugmasini beramiz
        me = await callback.bot.get_me()
        await callback.answer("Avval botning shaxsiy chatida Start bosing, keyin qayta urinib ko‘ring.", show_alert=True)
        if callback.message is not None and me.username:
            try:
                await callback.message.answer(
                    "💎 VIP to‘lov oynasini olish uchun avval botning shaxsiy chatida <b>Start</b> bosing:",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[[InlineKeyboardButton(text="▶️ Botni ochish", url=f"https://t.me/{me.username}?start=vip")]]
                    ),
                )
            except (TelegramForbiddenError, TelegramBadRequest) as send_exc:
                logger.info("VIP shaxsiy chat ko‘rsatmasini yuborib bo‘lmadi: %s", send_exc)
        return
    await callback.answer("💎 To‘lov oynasi shaxsiy chatga yuborildi!")
