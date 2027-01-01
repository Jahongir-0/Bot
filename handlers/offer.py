import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from database.session import get_session
from keyboards.main_menu import back_home_kb
from keyboards.market import (
    incoming_offers_kb,
    outgoing_offers_kb,
    offer_confirm_card_kb,
    offer_decision_kb,
    offer_pick_card_kb,
    offer_type_kb,
)
from models.card import Card
from models.market import Offer
from models.user import User
from models.user_card import UserCard
from services.offer_service import OfferService
from services.search_service import SearchService
from utils.callback_data import OfferCb
from utils.constants import MAX_CARD_PRICE, MIN_CARD_PRICE, get_rarity_meta
from utils.formatting import header, esc, fmt_coins
from utils.tg_helpers import NotCommandFilter, edit_or_answer, is_private_chat

logger = logging.getLogger(__name__)
router = Router(name="offer")
OFFER_PAGE = 8


class OfferStates(StatesGroup):
    waiting_amount = State()


@router.callback_query(OfferCb.filter(F.action == "prompt"))
async def cb_offer_prompt(
    callback: CallbackQuery,
    callback_data: OfferCb,
    state: FSMContext,
    db_user: User,
) -> None:
    async with get_session() as session:
        item = await SearchService.inspect_user_card(session, callback_data.user_card_id)

    if item is None:
        await callback.answer("Karta topilmadi.", show_alert=True)
        return
    if item.owner.id == db_user.id:
        await callback.answer("O‘z kartangizga taklif yubora olmaysiz!", show_alert=True)
        return
    if item.user_card.is_locked:
        await callback.answer("Bu karta hozir marketda yoki band.", show_alert=True)
        return

    await state.clear()
    await edit_or_answer(
        callback,
        f"📩 <b>TAKLIF YUBORISH</b>\n\n"
        f"🎴 Karta: <b>{esc(item.card.character_name)}</b>\n"
        f"👤 Egasi: {esc(item.owner.display_name)}\n\n"
        "Evaziga nima taklif qilasiz?",
        reply_markup=offer_type_kb(callback.from_user.id, item.user_card.id),
    )


@router.callback_query(OfferCb.filter(F.action == "coin"))
async def cb_offer_coin(callback: CallbackQuery, callback_data: OfferCb, state: FSMContext) -> None:
    await state.set_state(OfferStates.waiting_amount)
    await state.update_data(user_card_id=callback_data.user_card_id, owner_tg_id=callback.from_user.id)
    await edit_or_answer(
        callback,
        f"🪙 <b>COIN TAKLIFI</b>\n\n"
        f"Miqdorni yozing ({MIN_CARD_PRICE:,} — {MAX_CARD_PRICE:,}):\n"
        "<i>Rad etilsa coinlar to‘liq qaytariladi. Bekor qilish: /cancel</i>",
        reply_markup=back_home_kb(callback.from_user.id, "search"),
    )


@router.callback_query(OfferCb.filter(F.action == "cards"))
async def cb_offer_cards(callback: CallbackQuery, callback_data: OfferCb, state: FSMContext, db_user: User) -> None:
    await state.clear()
    page = max(1, callback_data.page)
    async with get_session() as session:
        rows = (
            await session.execute(
                select(UserCard.id, Card.character_name, Card.rarity, UserCard.level)
                .join(Card, Card.id == UserCard.card_id)
                .where(
                    UserCard.user_id == db_user.id,
                    UserCard.is_locked.is_(False),
                    UserCard.id != callback_data.user_card_id,
                )
                .order_by(UserCard.id.desc())
                .offset((page - 1) * OFFER_PAGE)
                .limit(OFFER_PAGE + 1)
            )
        ).all()
    if not rows and page == 1:
        await callback.answer("Taklif qilish uchun bo‘sh kartangiz yo‘q.", show_alert=True)
        return
    items = [
        (uc_id, f"{get_rarity_meta(rarity).emoji} {name} · {level or 1}-daraja")
        for uc_id, name, rarity, level in rows[:OFFER_PAGE]
    ]
    await edit_or_answer(
        callback,
        "🎴 <b>Qaysi kartangizni taklif qilasiz?</b>",
        reply_markup=offer_pick_card_kb(
            callback.from_user.id, callback_data.user_card_id, items, page, len(rows) > OFFER_PAGE
        ),
    )


@router.callback_query(OfferCb.filter(F.action == "give"))
async def cb_offer_give(callback: CallbackQuery, callback_data: OfferCb, db_user: User) -> None:
    async with get_session() as session:
        mine = await SearchService.inspect_user_card(session, callback_data.offer_id)
        target = await SearchService.inspect_user_card(session, callback_data.user_card_id)
    if mine is None or target is None or mine.owner.id != db_user.id:
        await callback.answer("Karta topilmadi.", show_alert=True)
        return
    await edit_or_answer(
        callback,
        "🔄 <b>ALMASHUV TAKLIFI</b>\n\n"
        f"📤 Siz berasiz: <b>{esc(mine.card.character_name)}</b>\n"
        f"📥 Siz olasiz: <b>{esc(target.card.character_name)}</b>\n"
        f"👤 Egasi: {esc(target.owner.display_name)}\n\n"
        "<i>Javob kelguncha kartangiz band turadi.</i>",
        reply_markup=offer_confirm_card_kb(callback.from_user.id, callback_data.user_card_id, callback_data.offer_id),
    )


@router.callback_query(OfferCb.filter(F.action == "give_go"))
async def cb_offer_give_go(callback: CallbackQuery, callback_data: OfferCb, db_user: User) -> None:
    async with get_session() as session:
        res = await OfferService.create_card_offer(
            session, db_user.id, callback_data.user_card_id, callback_data.offer_id
        )
        if res.success:
            await session.commit()
        else:
            await session.rollback()
    if not res.success:
        await callback.answer(f"❌ {res.message}", show_alert=True)
        return
    await edit_or_answer(
        callback,
        f"✅ Taklif yuborildi: <b>{esc(res.offered_card.character_name)}</b> ⇄ <b>{esc(res.card.character_name)}</b>",
        reply_markup=back_home_kb(callback.from_user.id, "search"),
    )
    try:
        await callback.bot.send_message(
            chat_id=res.owner.telegram_id,
            text=(
                "📩 <b>Yangi almashuv taklifi!</b>\n\n"
                f"📤 Siz berasiz: <b>{esc(res.card.character_name)}</b>\n"
                f"📥 Siz olasiz: <b>{esc(res.offered_card.character_name)}</b>\n"
                f"👤 Taklifchi: {esc(res.buyer.display_name)}"
            ),
            reply_markup=offer_decision_kb(res.owner.telegram_id, res.offer.id),
        )
    except Exception as exc:
        logger.debug("Could not DM owner %s about card offer: %s", res.owner.telegram_id, exc)


@router.message(OfferStates.waiting_amount, NotCommandFilter())
async def fsm_offer_amount(message: Message, state: FSMContext, db_user: User) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return

    raw = (message.text or "").strip().replace(",", "").replace(" ", "")
    if not raw.isdigit():
        # Guruhda oddiy suhbatga javob bermaymiz (spam bo'lmasin)
        if is_private_chat(message):
            await message.answer("⚠️ Iltimos, faqat musbat son kiriting. Bekor qilish: /cancel")
        return

    amount = int(raw)
    user_card_id = int(data["user_card_id"])

    async with get_session() as session:
        res = await OfferService.create_offer(
            session=session,
            buyer_id=db_user.id,
            user_card_id=user_card_id,
            amount=amount,
        )
        if res.success:
            await session.commit()
        else:
            await session.rollback()

    await state.clear()
    if not res.success:
        await message.answer(f"❌ {res.message}", reply_markup=back_home_kb(message.from_user.id, "search"))
        return

    await message.answer(
        f"✅ Taklif yuborildi!\n\n"
        f"“Men <b>{esc(res.card.character_name)}</b> kartasi uchun <b>{fmt_coins(amount)} coins</b> taklif qilaman.”",
        reply_markup=back_home_kb(message.from_user.id, "search"),
    )

    # Notify card owner via DM if bot can message them
    try:
        await message.bot.send_message(
            chat_id=res.owner.telegram_id,
            text=(
                f"📩 <b>Yangi taklif!</b>\n\n"
                f"🎴 {esc(res.card.character_name)}\n"
                f"💰 Offer: <b>{fmt_coins(amount)} coins</b>\n"
                f"👤 Xaridor: {esc(res.buyer.display_name)}"
            ),
            reply_markup=offer_decision_kb(res.owner.telegram_id, res.offer.id),
        )
    except Exception as exc:
        logger.debug("Could not DM owner %s about new offer: %s", res.owner.telegram_id, exc)


@router.callback_query(OfferCb.filter(F.action == "incoming"))
async def cb_incoming_offers(callback: CallbackQuery, db_user: User) -> None:
    async with get_session() as session:
        offers = await OfferService.get_incoming_offers(session, db_user.id)
        given: dict[int, str] = {}
        for off, _card, _buyer in offers[:8]:
            if off.offer_type == "card" and off.offered_user_card_id:
                item = await SearchService.inspect_user_card(session, off.offered_user_card_id)
                if item is not None:
                    given[off.id] = item.card.character_name
        await session.commit()

    if not offers:
        text = f"{header('📩 <b>KELGAN TAKLIFLAR</b>')}\n📭 Hozircha faol takliflar yo‘q."
    else:
        lines = [header("📩 <b>KELGAN TAKLIFLAR</b>"), f"📌 Jami: <b>{len(offers)}</b> ta\n"]
        for off, card, buyer in offers[:8]:
            offered = f"🎴 {esc(given[off.id])}" if off.id in given else f"{fmt_coins(off.amount)} 🪙"
            lines.append(f"• <b>{esc(card.character_name)}</b> ⇄ <b>{offered}</b> | 👤 {esc(buyer.display_name)}")
        text = "\n".join(lines)

    await edit_or_answer(
        callback,
        text,
        reply_markup=incoming_offers_kb(callback.from_user.id, offers, given),
    )


@router.callback_query(OfferCb.filter(F.action == "outgoing"))
async def cb_outgoing_offers(callback: CallbackQuery, db_user: User) -> None:
    async with get_session() as session:
        offers = await OfferService.get_outgoing_offers(session, db_user.id)
        given: dict[int, str] = {}
        for off, _card, _owner in offers[:8]:
            if off.offer_type == "card" and off.offered_user_card_id:
                item = await SearchService.inspect_user_card(session, off.offered_user_card_id)
                if item is not None:
                    given[off.id] = item.card.character_name
        await session.commit()

    if not offers:
        text = f"{header('📤 <b>YUBORGAN TAKLIFLARIM</b>')}\n📭 Hozircha faol takliflar yo‘q."
    else:
        lines = [
            header("📤 <b>YUBORGAN TAKLIFLARIM</b>"),
            f"📌 Jami: <b>{len(offers)}</b> ta\n",
        ]
        for off, card, owner in offers[:8]:
            offered = f"🎴 {esc(given[off.id])}" if off.id in given else f"{fmt_coins(off.amount)} 🪙"
            lines.append(f"• <b>{esc(card.character_name)}</b> ⇄ <b>{offered}</b> | 👤 {esc(owner.display_name)}")
        lines.append("\n<i>Adashib yuborgan bo‘lsangiz, «Bekor qilish» ni bosing — qiymat qaytariladi.</i>")
        text = "\n".join(lines)

    await edit_or_answer(
        callback,
        text,
        reply_markup=outgoing_offers_kb(callback.from_user.id, offers, given),
    )


@router.callback_query(OfferCb.filter(F.action == "cancel"))
async def cb_cancel_offer(callback: CallbackQuery, callback_data: OfferCb, db_user: User) -> None:
    try:
        async with get_session() as session:
            offer = await session.get(Offer, callback_data.offer_id)
            if offer is None or offer.buyer_id != db_user.id:
                await callback.answer("❌ Bu taklif sizniki emas.", show_alert=True)
                return
            res = await OfferService.reject_offer(session=session, offer_id=callback_data.offer_id, actor_user_id=db_user.id)
            if res.success:
                await session.commit()
            else:
                await session.rollback()
    except Exception as exc:
        logger.exception("Offer cancel failed: %s", exc)
        await callback.answer("❌ Taklifni bekor qilishda xatolik yuz berdi.", show_alert=True)
        return
    await callback.answer(res.message, show_alert=not res.success)
    await cb_outgoing_offers(callback, db_user)


@router.callback_query(OfferCb.filter(F.action == "accept"))
async def cb_accept_offer(callback: CallbackQuery, callback_data: OfferCb, db_user: User) -> None:
    try:
        async with get_session() as session:
            res = await OfferService.accept_offer(
                session=session,
                offer_id=callback_data.offer_id,
                actor_owner_id=db_user.id,
            )
            if res.success:
                await session.commit()
            else:
                await session.rollback()
    except Exception as exc:
        logger.exception("Offer accept failed: %s", exc)
        await callback.answer("❌ Taklifni qabul qilishda xatolik yuz berdi.", show_alert=True)
        return

    if not res.success:
        await callback.answer(f"❌ {res.message}", show_alert=True)
        return

    extra = ""
    if res.is_duplicate:
        if res.maxed:
            extra = f"\n👑 Xaridorda karta maksimal darajada edi — +{fmt_coins(res.refund)} 🪙 qaytarildi."
        else:
            extra = f"\n🔁 Xaridorda bu karta bor edi — daraja ko‘tarildi: <b>{res.level_before} → {res.level_after}</b>!"

    got = (
        f"➕ Sizga <b>{esc(res.offered_card.character_name)}</b> kartasi o‘tdi."
        if res.offer_type == "card" and res.offered_card is not None
        else f"➕ Sizga <b>{fmt_coins(res.amount)} 🪙</b> qo‘shildi."
    )
    await edit_or_answer(
        callback,
        f"✅ <b>TAKLIF QABUL QILINDI!</b>\n\n"
        f"🎴 <b>{esc(res.card.character_name)}</b> → {esc(res.buyer.display_name)} ga o‘tdi!\n"
        f"{got}{extra}",
        reply_markup=back_home_kb(callback.from_user.id, "cards"),
    )


@router.callback_query(OfferCb.filter(F.action == "reject"))
async def cb_reject_offer(callback: CallbackQuery, callback_data: OfferCb, db_user: User) -> None:
    try:
        async with get_session() as session:
            res = await OfferService.reject_offer(
                session=session,
                offer_id=callback_data.offer_id,
                actor_user_id=db_user.id,
            )
            if res.success:
                await session.commit()
            else:
                await session.rollback()
    except Exception as exc:
        logger.exception("Offer reject failed: %s", exc)
        await callback.answer("❌ Taklifni bekor qilishda xatolik yuz berdi.", show_alert=True)
        return

    await callback.answer(res.message, show_alert=not res.success)
    await edit_or_answer(
        callback,
        f"❌ {res.message}",
        reply_markup=back_home_kb(callback.from_user.id, "cards"),
    )
