import asyncio
import logging
from typing import Optional

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest

try:  # aiogram 3.x: SkipHandler joylashuvi versiyaga qarab farq qiladi
    from aiogram.dispatcher.event.bases import SkipHandler
except ImportError:  # pragma: no cover
    from aiogram.exceptions import SkipHandler  # type: ignore
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery, Message

from database.session import get_session
from models.card import Card
from models.user import User
from services.drop_service import DropService
from utils.callback_data import DropCb
from utils.constants import get_rarity_meta
from utils.fair_claim import claim_window
from utils.formatting import esc, format_drop_claimed_message, mline
from utils.tg_helpers import card_image_ref, safe_delete, schedule_delete

logger = logging.getLogger(__name__)
router = Router(name="drop")

# (chat_id, drop xabari ID) -> shu dropga yozilgan noto'g'ri urinishlar va bot javoblari ID lari
_WRONG_MSGS: dict = {}
# (chat_id, g'olib natija xabari ID) -> shu karta (personaj nomi tekshiruvi uchun): keyingi "to'g'ri" javoblarga "allaqachon topilgan" deymiz
_RESULT_MSGS: dict = {}

_ALREADY_FOUND = (
    "⚡ Bu karta allaqachon topib bo‘lingan!\n"
    "🍀 Yangi karta tez orada tushadi — keyingisini birinchi bo‘lib toping!"
)


def _reply_gone(exc: Exception) -> bool:
    t = str(exc).lower()
    return "replied not found" in t or "message to reply not found" in t or "reply message not found" in t


async def _safe_reply(message: Message, text: str, **kw):
    """Javob yuboradi. Foydalanuvchi xabarini o'chirib yuborgan bo'lsa (reply uchun xabar topilmasa) — oddiy xabar sifatida yuboradi."""
    try:
        return await message.reply(text, **kw)
    except TelegramBadRequest as exc:
        if not _reply_gone(exc):
            raise
        return await message.bot.send_message(message.chat.id, text, **kw)


async def _safe_reply_photo(message: Message, photo, caption: str, **kw):
    try:
        return await message.reply_photo(photo=photo, caption=caption, **kw)
    except TelegramBadRequest as exc:
        if not _reply_gone(exc):
            raise
        return await message.bot.send_photo(message.chat.id, photo=photo, caption=caption, **kw)


async def _announce_drop_claimed(msg: Message, result) -> None:
    claimed_text = format_drop_claimed_message(
        card=result.card,
        winner=result.winner,
        reward_coins=result.reward_coins,
    )
    try:
        if msg.photo:
            await msg.edit_caption(caption=claimed_text, reply_markup=None)
        else:
            await msg.edit_text(text=claimed_text, reply_markup=None)
    except TelegramBadRequest as exc:
        logger.debug("Could not edit drop message after claim: %s", exc)


def _claim_success_text(result) -> str:
    """Karta olinganda guruhga chiqadigan natija xabari (yangi karta yoki dublikat → daraja)."""
    from services.card_level_service import CardLevelService

    meta = get_rarity_meta(result.card.rarity)
    head = f"✅ <b>{esc(result.winner.display_name)}</b>, to‘g‘ri topdingiz!\n"
    card_line = (
        f"🎴 <b>{esc(result.card.character_name)}</b>\n"
        f"{mline(result.card.anime_name, meta.emoji + ' ' + esc(meta.name))}\n"
    )
    if result.is_duplicate:
        if result.maxed:
            tail = (
                f"👑 Karta allaqachon eng yuqori darajada!\n"
                f"🪙 <b>+{result.refund:,}</b> coin qaytarildi · ✨ <b>+20 XP</b>"
            )
        else:
            tail = (
                f"🔁 Bu karta sizda bor edi — <b>daraja ko‘tarildi!</b>\n"
                f"⬆️ {result.level_before} → <b>{result.level_after}</b> · {CardLevelService.title_text(result.level_after)}\n"
                f"✨ <b>+20 XP</b>"
            )
    else:
        tail = "✨ <b>+20 XP</b> berildi, karta kolleksiyangizga qo‘shildi!"
    return head + card_line + tail


@router.callback_query(DropCb.filter(F.action == "claim"))
async def cb_claim_drop(callback: CallbackQuery, callback_data: DropCb, db_user: User) -> None:
    """Eski tugmali droplar uchun backward compatibility."""
    async with get_session() as session:
        result = await DropService.claim_drop(
            session=session,
            drop_id=callback_data.drop_id,
            claimer_user_id=db_user.id,
        )
        if result.success:
            await session.commit()
        else:
            await session.rollback()

    if not result.success:
        if result.reason == "already_claimed":
            await callback.answer("⚡ Kechikdingiz! Bu karta allaqachon olingan.", show_alert=True)
        elif result.reason == "already_owned":
            await callback.answer("📌 Bu kartadan sizda bor! Bir xil kartadan faqat bitta nusxa olish mumkin.", show_alert=True)
        elif result.reason == "locked":
            await callback.answer("⏳ Boshqa foydalanuvchi hozirgina oldi!", show_alert=True)
        else:
            await callback.answer("❌ Karta topilmadi.", show_alert=True)
        return

    if callback.message is not None:
        await _announce_drop_claimed(callback.message, result)
        await callback.message.reply(
            f"🎉 {esc(result.winner.display_name)} — <b>{esc(result.card.character_name)}</b> kartasini oldi!"
        )
    await callback.answer(
        f"🔁 {result.card.character_name}: daraja {result.level_before} → {result.level_after}!" if result.is_duplicate
        else f"🎉 {result.card.character_name} kolleksiyangizga qo‘shildi!",
        show_alert=True,
    )


async def _notify_late(bot, chat_id: int, msg: Message) -> None:
    note = await _safe_reply(msg, "⚡ Bu karta allaqachon topib bo‘lingan! Yangi karta tushishini kuting 🍀")
    schedule_delete(bot, chat_id, [msg.message_id, note.message_id], delay=6)


@router.message(F.chat.type.in_({"group", "supergroup"}), F.reply_to_message, F.text)
async def msg_reply_claim_drop(message: Message, db_user: User) -> None:
    """Guruhda drop xabariga personaj ismini REPLY qilib yozish orqali karta olish.

    - Noto'g'ri ism: "noto'g'ri" xabari chiqadi, bir necha soniyadan keyin u ham, javob ham o'chadi.
    - To'g'ri ism: karta HAQIQATDA birinchi yozgan odamga beriladi (xabar ID tartibi bo'yicha).
    """
    txt = (message.text or "").strip()
    if not txt or txt.startswith("/"):
        raise SkipHandler()
    replied = message.reply_to_message
    if replied is None or replied.from_user is None or not replied.from_user.is_bot:
        raise SkipHandler()

    chat_id = message.chat.id
    bot = message.bot

    done = _RESULT_MSGS.get((chat_id, replied.message_id))
    if done is not None:
        # Natija xabariga (karta allaqachon olingan) yozilgan javob
        async with get_session() as session:
            card_done = await session.get(Card, done)
        if card_done is not None and DropService.matches_character_guess(card_done, txt):
            note = await _safe_reply(message, _ALREADY_FOUND)
            schedule_delete(bot, chat_id, [message.message_id, note.message_id], delay=10)
            return
        raise SkipHandler()

    async with get_session() as session:
        found = await DropService.get_drop_by_message(session, chat_id, replied.message_id)
        if found is None:
            logger.info("Drop reply: reply xabar (%s) dropga mos emas (chat %s)", replied.message_id, chat_id)
            raise SkipHandler()
        target_drop, target_card = found
        drop_id = target_drop.id
        already_claimed = bool(target_drop.is_claimed)
        guessed_ok = DropService.matches_character_guess(target_card, txt)

    # ---- karta allaqachon olingan ----
    if already_claimed:
        if guessed_ok:
            note = await _safe_reply(message, _ALREADY_FOUND)
            schedule_delete(bot, chat_id, [message.message_id, note.message_id], delay=12)
        return

    # ---- noto'g'ri ism ----
    if not guessed_ok:
        wrong = await _safe_reply(message, "❌ <b>Noto‘g‘ri!</b> Qayta urinib ko‘ring.")
        bucket = _WRONG_MSGS.setdefault((chat_id, replied.message_id), [])
        bucket.extend([message.message_id, wrong.message_id])
        if len(_WRONG_MSGS) > 500:  # xotira to'lib ketmasligi uchun eng eskilarini tashlaymiz
            for k in list(_WRONG_MSGS.keys())[:250]:
                _WRONG_MSGS.pop(k, None)
        schedule_delete(bot, chat_id, [message.message_id, wrong.message_id], delay=6)
        return

    # ---- to'g'ri ism: adolatli tanlov (eng birinchi yozgan g'olib) ----
    ranked = await claim_window.join((chat_id, replied.message_id), message.message_id, (message, db_user.id))
    if ranked is None:
        return  # bu javobni oynani ochgan birinchi ishlovchi hal qiladi

    # Eng birinchi yozgan odam (xabar ID si eng kichigi) g'olib. Kartasi bor bo'lsa ham — kartani oladi
    # (claim_drop dublikatni avtomatik daraja ko'tarishga aylantiradi); boshqaga O'TKAZILMAYDI.
    first_msg, first_user_id = ranked[0][1]
    winner_msg: Optional[Message] = None
    result = None
    for _attempt in range(3):  # qayta urinish faqat kamyob texnik poyga (qulf/unique xato) uchun
        async with get_session() as session:
            res = await DropService.claim_drop(session=session, drop_id=drop_id, claimer_user_id=first_user_id)
            if res.success:
                await session.commit()
            else:
                await session.rollback()
        if res.success:
            winner_msg, result = first_msg, res
            break
        if res.reason not in ("already_owned", "locked"):
            break
        await asyncio.sleep(0.15)

    if result is None or winner_msg is None:
        # Karta boshqa yo'l bilan (masalan tugma orqali) olingan — hamma nomzodga "topib bo'lingan" deymiz
        await asyncio.gather(*[_notify_late(bot, chat_id, m) for _o, (m, _u) in ranked], return_exceptions=True)
        return

    # Yutqazganlarga (bir vaqtda to'g'ri yozganlarga) tushuntirish: kim oldinroq yozgani
    for _o, (cand_msg, _u) in ranked:
        if cand_msg is winner_msg:
            continue
        try:
            note = await _safe_reply(
                cand_msg,
                f"⚡ <b>{esc(result.winner.display_name)}</b> sizdan sal oldinroq to‘g‘ri yozdi — karta unga berildi.\n"
                "🍀 Keyingi kartada omad!",
            )
            schedule_delete(bot, chat_id, [cand_msg.message_id, note.message_id], delay=10)
        except Exception as exc:  # pragma: no cover
            logger.debug("Yutqazgan nomzodga xabar yuborilmadi: %s", exc)

    # ---- muvaffaqiyat: g'olibning xabariga REPLY qilib karta rasmi va ma'lumoti bilan natija yuboriladi ----
    result_text = format_drop_claimed_message(card=result.card, winner=result.winner, reward_coins=result.reward_coins)
    detail = _claim_success_text(result).split("\n", 3)[-1]  # daraja/XP qismi
    final_text = f"{result_text}\n\n{detail}"[:1020]
    # Faqat noto'g'ri urinishlar va bot "noto'g'ri" javoblari o'chadi; g'olibning to'g'ri yozuvi qoladi (unga reply qilinadi)
    stale = _WRONG_MSGS.pop((chat_id, replied.message_id), [])
    if stale:
        await asyncio.gather(*[safe_delete(bot, chat_id, mid) for mid in stale], return_exceptions=True)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📚 Kolleksiyasi", switch_inline_query_current_chat=f"kol {winner_msg.from_user.id}")]
        ]
    )
    sent = None
    try:
        sent = await _safe_reply_photo(winner_msg, card_image_ref(result.card), final_text, reply_markup=kb)
    except Exception as exc:  # rasm yuborilmasa matn bilan
        logger.debug("Drop natijasi rasm bilan yuborilmadi: %s", exc)
        sent = await _safe_reply(winner_msg, final_text, reply_markup=kb)
    if sent is not None:
        _RESULT_MSGS[(chat_id, sent.message_id)] = result.card.id
        if len(_RESULT_MSGS) > 1000:
            for k in list(_RESULT_MSGS.keys())[:500]:
                _RESULT_MSGS.pop(k, None)
    # Eski (sirli) karta tashlangan xabari o'chadi — natija g'olibning xabariga reply bo'lib qoladi
    await safe_delete(bot, chat_id, replied.message_id)
