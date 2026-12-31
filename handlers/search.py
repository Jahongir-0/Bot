import logging
import re

from aiogram.exceptions import TelegramBadRequest
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    CallbackQuery,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedPhoto,
    InlineQueryResultPhoto,
    InputTextMessageContent,
    Message,
)

from sqlalchemy import func, select

from database.session import get_session
from keyboards.main_menu import back_home_kb
from keyboards.market import (
    search_catalog_inspect_kb,
    search_catalog_results_kb,
    search_inspect_kb,
    search_menu_kb,
    search_rarity_kb,
    search_results_kb,
)
from models.user import User
from services.auction_wishlist_service import AuctionWishlistService
from services.card_level_service import CardLevelService
from services.gameplay_service import GameplayService
from services.search_service import SearchService
from services.settings_service import SettingsService
from utils.callback_data import NavCb, SearchCb, safe_callback_text
from utils.constants import PAGE_SIZE, get_rarity_meta, sync_runtime_ranks
from utils.formatting import (
    esc,
    event_tag,
    fmt_coins,
    format_card_with_owners,
    format_v25_card_caption,
    header,
)
from utils.tg_helpers import NotCommandFilter, edit_or_answer, safe_delete, send_card_message

logger = logging.getLogger(__name__)
router = Router(name="search")


class SearchStates(StatesGroup):
    waiting_query = State()


def _search_guide(bot_user: str = "") -> str:
    tag = f"@{bot_user}" if bot_user else "@bot"
    return (
        "📖 <b>QANDAY QIDIRILADI?</b>\n"
        "• <b>Personaj ismi</b> — <code>Gojo</code>, <code>Naruto</code>\n"
        "• <b>Anime / asar nomi</b> — <code>Jujutsu Kaisen</code>\n"
        "• <b>Rank</b> — tugmadan tanlang (masalan Epic, Legendary)\n"
        "• <b>Karta kodi / ID</b> — <code>CRD-0001</code> yoki <code>12</code>\n"
        "• <b>Tez qidirish</b> — <code>/search Gojo</code>\n"
        f"• <b>Inline qidirish</b> — istalgan chatda <code>{tag} Gojo</code> deb yozing\n"
        "  (nom, anime, rank yoki kod bo‘yicha; bo‘sh qoldirsangiz tasodifiy kartalar chiqadi)\n\n"
        "ℹ️ Natijada kartaning <b>barcha egalari</b> va <b>eng yuqori daraja</b> ko‘rsatiladi."
    )


def _owners_brief(owners: list) -> str:
    """Qidiruv ro'yxati uchun qisqa egalar qatori."""
    if not owners:
        return "👤 Egasi: yo‘q"
    top = max(int(lv or 1) for _n, lv in owners)
    top_names = [n for n, lv in owners if int(lv or 1) == top]
    names = ", ".join(esc(n) for n in top_names[:3]) + (f" +{len(top_names) - 3}" if len(top_names) > 3 else "")
    return f"👥 Egalari: <b>{len(owners)}</b> ta · 🏅 Lvl <b>{top}</b>: {names}"


async def _render_results(
    target,
    owner_id: int,
    mode: str,
    query: str,
    page: int,
) -> None:
    if mode == "unowned":
        # Hali hech kimda yo'q kartalar ro'yxati foydalanuvchiga ko'rsatilmaydi (faqat qidirilgan karta chiqadi)
        await edit_or_answer(
            target,
            f"{header('🔍 <b>KARTA QIDIRUVI</b>')}\nKarta nomini yozib qidiring.",
            reply_markup=search_menu_kb(owner_id),
        )
        return

    # «cat_...» rejimi: foydalanuvchilar kartalarini o'tkazib yuborib, faqat umumiy katalogni ko'rsatadi
    catalog_only = mode.startswith("cat_")
    real_mode = mode[4:] if catalog_only else mode
    async with get_session() as session:
        if catalog_only:
            items, total = [], 0
        else:
            items, total = await SearchService.search_global_cards(
                session=session,
                mode=real_mode,
                query=query,
                page=page,
                page_size=PAGE_SIZE,
            )
        catalog_cards = []
        catalog_total = 0
        owners_map: dict = {}
        if total == 0:
            catalog_cards, catalog_total = await SearchService.search_catalog_cards(
                session=session,
                mode=real_mode,
                query=query,
                page=page,
                page_size=PAGE_SIZE,
            )
            owners_map = await SearchService.get_card_owners_map(session, [c.id for c in catalog_cards])
        elif page == 1 and query.strip():
            _c, hint_total = await SearchService.search_catalog_cards(session=session, mode=real_mode, query=query, page=1, page_size=1)
            if hint_total > 0:
                catalog_total = hint_total

    if total > 0:
        lines = [header("🔍 <b>QIDIRUV NATIJALARI</b>"), f"📌 Topildi: <b>{total}</b> ta\n"]
        for item in items:
            meta = get_rarity_meta(item.card.rarity)
            status_line = (
                f"🟢 Sotuvda — <b>{fmt_coins(item.active_listing.price)} 🪙</b>"
                if item.active_listing is not None
                else "🔴 Sotuvda emas"
            )
            lines.append(
                f"🎴 {event_tag(item.card)}<b>{esc(item.card.character_name)}</b>\n"
                f"📺 {esc(item.card.anime_name)} · {meta.emoji} {esc(meta.name)}\n"
                f"👤 Egasi: {esc(item.owner.display_name)} · {status_line}\n"
            )
        kb = search_results_kb(
            owner_id=owner_id,
            items=items,
            mode=mode,
            query=query,
            page=page,
            total=total,
            page_size=PAGE_SIZE,
        )
        if catalog_total > 0 and not catalog_only:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    *kb.inline_keyboard,
                    [InlineKeyboardButton(
                        text=f"📖 Katalogdagi mos kartalar ({catalog_total})",
                        callback_data=SearchCb(
                            owner_id=owner_id,
                            action="results",
                            mode=f"cat_{real_mode}",
                            query=safe_callback_text(query),
                            page=1,
                        ).pack(),
                    )],
                ]
            )
        await edit_or_answer(target, "\n".join(lines), reply_markup=kb)
        return

    if catalog_cards:
        lines = [
            f"📖 <b>KATALOGDAN TOPILGAN KARTALAR</b> (Jami: {catalog_total})\n"
            "<i>Hali foydalanuvchilarda yo‘q, umumiy katalogdan topildi:</i>\n"
        ]
        for card in catalog_cards:
            meta = get_rarity_meta(card.rarity)
            lines.append(
                f"🎴 {event_tag(card)}<b>{esc(card.character_name)}</b> — {meta.emoji} {esc(meta.name)}\n"
                f"📺 {esc(card.anime_name)} · 💰 {fmt_coins(card.base_value)} 🪙 · <code>{esc(card.card_code)}</code>\n"
                f"{_owners_brief(owners_map.get(card.id, []))}\n"
            )
        await edit_or_answer(
            target,
            "\n".join(lines),
            reply_markup=search_catalog_results_kb(
                owner_id=owner_id,
                cards=catalog_cards,
                mode=mode,
                query=query,
                page=page,
                total=catalog_total,
                page_size=PAGE_SIZE,
            ),
        )
        return

    hidden = 0
    if query.strip() and real_mode in ("character", "anime", "any"):
        async with get_session() as session:
            _cards, hidden = await SearchService.search_catalog_cards(
                session=session, mode=real_mode, query=query, page=1, page_size=1, include_unreleased=True
            )
    note = (
        "🕒 Bunday karta botda <b>bor</b>, lekin hali hech kimga tushmagan."
        if hidden
        else "📭 Hech qanday karta topilmadi. Botda bunday karta yo‘q.\n\n💡 Ismni qisqartirib yoki boshqacha yozib ko‘ring."
    )
    text = f"{header('🔍 <b>QIDIRUV</b>')}\nSo‘rov: <code>{esc(query or mode)}</code>\n{note}"
    await edit_or_answer(
        target,
        text,
        reply_markup=search_results_kb(
            owner_id=owner_id,
            items=[],
            mode=mode,
            query=query,
            page=1,
            total=0,
            page_size=PAGE_SIZE,
        ),
    )


@router.message(Command("search"))
async def cmd_search(message: Message, state: FSMContext) -> None:
    await state.clear()
    parts = message.text.split(maxsplit=1) if message.text else []
    if len(parts) == 2 and parts[1].strip():
        q = parts[1].strip()
        await state.update_data(last_search_query=q, last_search_mode="any")
        await _render_results(message, message.from_user.id, "any", q, 1)
        return
    bot_user = await _bot_username(message.bot)
    await message.answer(
        f"{header('🔍 <b>KARTA QIDIRUVI</b>')}\n"
        "Hamma foydalanuvchilar kartalari va umumiy katalog bo‘yicha qidiring.\n\n"
        + _search_guide(bot_user),
        reply_markup=search_menu_kb(message.from_user.id),
    )


@router.callback_query(NavCb.filter(F.target == "search"))
@router.callback_query(SearchCb.filter(F.action == "menu"))
async def cb_search_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    bot_user = await _bot_username(callback.bot)
    await edit_or_answer(
        callback,
        f"{header('🔍 <b>KARTA QIDIRUVI</b>')}\n{_search_guide(bot_user)}",
        reply_markup=search_menu_kb(callback.from_user.id),
    )


@router.callback_query(SearchCb.filter(F.action == "mode"))
async def cb_search_mode(
    callback: CallbackQuery,
    callback_data: SearchCb,
    state: FSMContext,
) -> None:
    if callback_data.mode == "unowned":
        await state.clear()
        await callback.answer("Karta nomini yozib qidiring.", show_alert=False)
        return
    if callback_data.mode == "rarity":
        async with get_session() as session:
            sync_runtime_ranks(await GameplayService.get_rank_definitions(session))
        await edit_or_answer(
            callback,
            f"{header('⭐ <b>RANK BO‘YICHA QIDIRUV</b>')}\nRankni tanlang:",
            reply_markup=search_rarity_kb(callback.from_user.id),
        )
        return

    prompts = {
        "character": "🔍 Qahramon ismini yozing (masalan: <code>Gojo</code>):",
        "anime": "📺 Anime/Media nomini yozing (masalan: <code>Jujutsu Kaisen</code>):",
        "card_id": "🎴 Card ID yoki nusxa ID yozing (masalan: <code>CRD-0001</code> yoki <code>12</code>):",
    }
    await state.set_state(SearchStates.waiting_query)
    await state.update_data(search_mode=callback_data.mode, owner_tg_id=callback.from_user.id)
    await edit_or_answer(
        callback,
        prompts.get(callback_data.mode, "Qidiruv so‘zini yozing:") + "\n<i>Bekor qilish: /cancel</i>",
        reply_markup=back_home_kb(callback.from_user.id, "search"),
    )


@router.message(SearchStates.waiting_query, NotCommandFilter())
async def fsm_search_query(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    query = (message.text or "").strip()
    if not query:
        await message.answer("⚠️ Qidiruv so‘zini yozing.")
        return
    mode = data.get("search_mode", "character")
    await state.set_state(None)
    await state.update_data(last_search_query=query, last_search_mode=mode)
    await _render_results(message, message.from_user.id, mode, query, 1)


@router.callback_query(SearchCb.filter(F.action.in_({"results", "random"})))
async def cb_search_results(
    callback: CallbackQuery,
    callback_data: SearchCb,
    state: FSMContext,
) -> None:
    query = callback_data.query
    if callback_data.mode not in ("random", "rarity", "unowned"):
        data = await state.get_data()
        saved_q = data.get("last_search_query", "")
        if saved_q and (not query or saved_q.startswith(query)):
            query = saved_q
    await _render_results(
        callback,
        owner_id=callback.from_user.id,
        mode=callback_data.mode,
        query=query,
        page=callback_data.page,
    )


@router.callback_query(SearchCb.filter(F.action == "inspect"))
async def cb_search_inspect(
    callback: CallbackQuery,
    callback_data: SearchCb,
    db_user: User,
) -> None:
    async with get_session() as session:
        item = await SearchService.inspect_user_card(session, callback_data.user_card_id)
        lvl_cfg = await CardLevelService.get_config(session)
        rcfg = await SettingsService.get_rarity_config(session)

    if item is None:
        await callback.answer("Karta topilmadi.", show_alert=True)
        return

    lv = int(getattr(item.user_card, "level", 1) or 1)
    power = CardLevelService.power(item.card, lv, lvl_cfg)
    l_emoji, l_name = CardLevelService.title(lv)
    rank_val = CardLevelService.rank_value_for_card(item.card, rcfg)
    status = (
        f"🟢 Sotuvda — <b>{fmt_coins(item.active_listing.price)} 🪙</b>"
        if item.active_listing is not None
        else "🔒 Sotuvda emas"
    )
    caption = format_v25_card_caption(
        item.card,
        level=lv,
        max_level=int(lvl_cfg.get("max_level", 10)),
        power=power,
        level_title_emoji=l_emoji,
        level_title_name=l_name,
        acquired_price_coins=int(getattr(item.user_card, "acquired_price_coins", 0) or 0),
        acquired_price_stars=int(getattr(item.user_card, "acquired_price_stars", 0) or 0),
        rank_price_coins=rank_val,
        single_id=f"{item.card.card_code} · #{item.user_card.id}",
        owner_name=item.owner.display_name,
        status_line=f"📌 Holati: {status}",
    )
    kb = search_inspect_kb(
        owner_id=callback.from_user.id,
        item=item,
        is_self_owner=(item.owner.id == db_user.id),
        mode=callback_data.mode,
        query=callback_data.query,
        page=callback_data.page,
    )
    if callback.message:
        await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
        await send_card_message(callback.bot, callback.message.chat.id, item.card, caption, reply_markup=kb)
    await callback.answer()


@router.callback_query(SearchCb.filter(F.action == "cat"))
async def cb_search_catalog_inspect(
    callback: CallbackQuery,
    callback_data: SearchCb,
    db_user: User,
) -> None:
    async with get_session() as session:
        card = await SearchService.inspect_catalog_card(session, callback_data.user_card_id)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        w = await AuctionWishlistService.is_wishlisted(session, db_user.id, card.id)
        lvl_cfg = await CardLevelService.get_config(session)
        rcfg = await SettingsService.get_rarity_config(session)
        owners = (await SearchService.get_card_owners_map(session, [card.id])).get(card.id, [])

    extra = (
        "🎯 Limitli event kartasi"
        if card.is_event_card
        else f"🔁 Guruhlarga tashlanishi: <b>{card.dropped_count}/{card.drop_limit}</b>"
    )
    rank_val = CardLevelService.rank_value_for_card(card, rcfg)
    caption = format_card_with_owners(
        card,
        owners,
        max_level=int(lvl_cfg.get("max_level", 10)),
        power_fn=lambda lv: CardLevelService.power(card, lv, lvl_cfg),
        rank_price_coins=rank_val,
        status_line=f"📖 {extra}",
    )
    kb = search_catalog_inspect_kb(
        owner_id=callback.from_user.id,
        mode=callback_data.mode,
        query=callback_data.query,
        page=callback_data.page,
        card_id=card.id,
        notify_on=bool(w and w.notify_available),
    )
    if callback.message:
        await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
        await send_card_message(callback.bot, callback.message.chat.id, card, caption, reply_markup=kb)
    await callback.answer()


async def send_user_card_view(bot, chat_id: int, viewer_tg_id: int, viewer: User, user_card_id: int) -> bool:
    """Foydalanuvchi kartasining to'liq ko'rinishi (rasm + ma'lumot + tugmalar). Egasi o'zi ochsa — o'z tugmalari,
    boshqa odam ochsa — taklif yuborish / sotib olish / istaklarga qo'shish tugmalari (qidiruvdagi ko'rinish bilan bir xil)."""
    from utils.tg_helpers import send_card_message

    async with get_session() as session:
        item = await SearchService.inspect_user_card(session, user_card_id)
        lvl_cfg = await CardLevelService.get_config(session)
        rcfg = await SettingsService.get_rarity_config(session)
    if item is None:
        await bot.send_message(chat_id, "❌ Karta topilmadi (sotilgan yoki o‘chirilgan bo‘lishi mumkin).")
        return False
    lv = int(getattr(item.user_card, "level", 1) or 1)
    l_emoji, l_name = CardLevelService.title(lv)
    status = (
        f"🟢 Sotuvda — <b>{fmt_coins(item.active_listing.price)} 🪙</b>" if item.active_listing is not None else "🔒 Sotuvda emas"
    )
    caption = format_v25_card_caption(
        item.card,
        level=lv,
        max_level=int(lvl_cfg.get("max_level", 10)),
        power=CardLevelService.power(item.card, lv, lvl_cfg),
        level_title_emoji=l_emoji,
        level_title_name=l_name,
        acquired_price_coins=int(getattr(item.user_card, "acquired_price_coins", 0) or 0),
        acquired_price_stars=int(getattr(item.user_card, "acquired_price_stars", 0) or 0),
        rank_price_coins=CardLevelService.rank_value_for_card(item.card, rcfg),
        single_id=f"{item.card.card_code} · #{item.user_card.id}",
        owner_name=item.owner.display_name,
        status_line=f"📌 Holati: {status}",
    )
    kb = search_inspect_kb(
        owner_id=viewer_tg_id, item=item, is_self_owner=(item.owner.id == viewer.id), mode="any", query="", page=1
    )
    try:
        await send_card_message(bot, chat_id, item.card, caption, kb)
    except Exception:
        await bot.send_message(chat_id, caption, reply_markup=kb)
    return True


async def _answer_safe(inline_query: InlineQuery, results: list, **kw) -> None:
    """Inline javob. Telegram rasm identifikatorini rad etsa (eskirgan/noto'g'ri file_id) — rasmsiz (matnli)
    natijalar bilan qayta urinadi, shunda qidiruv xato bilan to'xtab qolmaydi."""
    try:
        await inline_query.answer(results, **kw)
        return
    except TelegramBadRequest as exc:
        logger.warning("Inline javob rad etildi (%s) — rasmsiz variant yuboriladi", exc)
    plain = []
    for r in results:
        cap = getattr(r, "caption", None)
        if cap is not None:
            plain.append(
                InlineQueryResultArticle(
                    id=r.id,
                    title=(getattr(r, "title", None) or "Karta")[:200],
                    description=getattr(r, "description", None),
                    input_message_content=InputTextMessageContent(message_text=cap),
                    reply_markup=getattr(r, "reply_markup", None),
                )
            )
        else:
            plain.append(r)
    await inline_query.answer(plain, **kw)


async def _collection_inline(inline_query: InlineQuery, owner_tg_id: int, offset: int) -> None:
    """«kol <telegram_id>» — foydalanuvchining kolleksiyasi (rasmli, daraja bo'yicha)."""
    from models.card import Card as _Card
    from models.user_card import UserCard as _UC

    viewer_tg = inline_query.from_user.id
    bot_user = await _bot_username(inline_query.bot)
    async with get_session() as session:
        lvl_cfg = await CardLevelService.get_config(session)
        rcfg = await SettingsService.get_rarity_config(session)
        owner = (await session.execute(select(User).where(User.telegram_id == owner_tg_id))).scalar_one_or_none()
        if owner is None:
            await inline_query.answer([], cache_time=5)
            return
        rows = (
            await session.execute(
                select(_UC, _Card)
                .join(_Card, _Card.id == _UC.card_id)
                .where(_UC.user_id == owner.id, _Card.is_deleted.is_(False))
                .order_by(_UC.level.desc(), _UC.id.desc())
                .offset(offset)
                .limit(INLINE_PAGE)
            )
        ).all()
        total = int((await session.execute(select(func.count(_UC.id)).where(_UC.user_id == owner.id))).scalar_one() or 0)
    results = []
    for uc, card in rows:
        lv = int(uc.level or 1)
        l_emoji, l_name = CardLevelService.title(lv)
        caption = format_v25_card_caption(
            card,
            level=lv,
            max_level=int(lvl_cfg.get("max_level", 10)),
            power=CardLevelService.power(card, lv, lvl_cfg),
            level_title_emoji=l_emoji,
            level_title_name=l_name,
            rank_price_coins=CardLevelService.rank_value_for_card(card, rcfg),
            single_id=f"{card.card_code} · #{uc.id}",
            owner_name=owner.display_name,
        )
        mine = owner.telegram_id == viewer_tg
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="🔧 Kartam (boshqarish)" if mine else "🔍 Batafsil · taklif · istak",
                        url=f"https://t.me/{bot_user}?start=uc_{uc.id}",
                    )
                ],
                [InlineKeyboardButton(text="📚 Kolleksiya", switch_inline_query_current_chat=f"kol {owner.telegram_id}")],
            ]
        )
        meta = get_rarity_meta(card.rarity)
        results.append(
            _inline_card_result(
                card, caption, f"{meta.emoji} {card.character_name} · Lvl {lv}", f"{card.anime_name} · {meta.name}", kb, f"col_{uc.id}"
            )
        )
    nxt = str(offset + INLINE_PAGE) if offset + len(rows) < total else ""
    await _answer_safe(inline_query, results, cache_time=5, is_personal=True, next_offset=nxt)


async def _market_inline(inline_query: InlineQuery, query: str, offset: int) -> None:
    """«market [so'rov]» — bozordagi sotuvdagi kartalar (rasmli); tanlansa sotib olish ekrani botda ochiladi."""
    from services.market_service import MarketService

    bot_user = await _bot_username(inline_query.bot)
    async with get_session() as session:
        lvl_cfg = await CardLevelService.get_config(session)
        rcfg = await SettingsService.get_rarity_config(session)
        views, total = await MarketService.get_active_listings(
            session, page=offset // INLINE_PAGE + 1, page_size=INLINE_PAGE, query=query or None
        )
    results = []
    for v in views:
        card, lst = v.card, v.listing
        meta = get_rarity_meta(card.rarity)
        rank_val = CardLevelService.rank_value_for_card(card, rcfg)
        caption = (
            f"🛒 <b>{esc(card.character_name)}</b> · {meta.emoji} {esc(meta.name)}\n"
            f"📺 {esc(card.anime_name)} · <code>{esc(card.card_code)}</code>\n"
            f"💰 Narx: <b>{fmt_coins(lst.price)}</b> 🪙 (rank qiymati {fmt_coins(rank_val)})\n"
            f"👤 Sotuvchi: {esc(v.seller.display_name)}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🛒 Ko‘rish va sotib olish", url=f"https://t.me/{bot_user}?start=uc_{lst.user_card_id}")],
                [InlineKeyboardButton(text="🔍 Bozorda qidirish", switch_inline_query_current_chat="market ")],
            ]
        )
        results.append(
            _inline_card_result(
                card,
                caption,
                f"{meta.emoji} {card.character_name} — {lst.price:,} 🪙",
                f"{card.anime_name} · {meta.name} · {v.seller.display_name}",
                kb,
                f"mkt_{lst.id}",
            )
        )
    if not results and offset == 0:
        results.append(
            InlineQueryResultArticle(
                id="mkt_empty",
                title="📭 Bozorda mos karta topilmadi",
                input_message_content=InputTextMessageContent(message_text="📭 Bozorda mos karta topilmadi."),
            )
        )
    nxt = str(offset + INLINE_PAGE) if offset + len(views) < total else ""
    await _answer_safe(inline_query, results, cache_time=5, is_personal=True, next_offset=nxt)


INLINE_PAGE = 49  # Telegram bir javobda eng ko‘pi bilan 50 ta natija qabul qiladi (1 tasi yo‘riqnoma uchun zaxira)
_BOT_USERNAME: dict = {}


async def _bot_username(bot) -> str:
    if "u" not in _BOT_USERNAME:
        _BOT_USERNAME["u"] = (await bot.me()).username or ""
    return _BOT_USERNAME["u"]


def _inline_card_result(card, caption: str, title: str, desc: str, kb, result_id: str):
    """Rasmli inline natija (file_id yoki URL), rasm bo'lmasa matnli natija."""
    import os
    from config.settings import get_settings
    from utils.tg_helpers import card_image_ref

    caption = (caption or "")[:1020]
    ref = (card_image_ref(card) or "").strip()
    if ref.startswith("local:"):
        base = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
        if not base:
            rd = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
            if rd:
                base = f"https://{rd}"
        if base.startswith("https://"):
            from webapp.auth import sign

            tok = get_settings().bot_token
            ref = f"{base}/img/{card.id}?s={sign(card.id, tok)}"
        else:
            ref = ""
    if ref.startswith("http://") or ref.startswith("https://"):
        return InlineQueryResultPhoto(
            id=result_id, photo_url=ref, thumbnail_url=ref, title=title, description=desc, caption=caption, reply_markup=kb
        )
    if ref:
        return InlineQueryResultCachedPhoto(
            id=result_id, photo_file_id=ref, title=title, description=desc, caption=caption, reply_markup=kb
        )
    return InlineQueryResultArticle(
        id=result_id,
        title=title,
        description=desc,
        input_message_content=InputTextMessageContent(message_text=caption),
        reply_markup=kb,
    )


async def _admin_inline(inline_query: InlineQuery, rest: str) -> bool:
    """Admin uchun inline qidiruv (rasmli, tushmagan kartalar ham). Natija tagidagi tugma admin boshqaruv
    oynasini botda ochadi. Admin bo'lmaganlar uchun False qaytaradi (oddiy qidiruv ishlaydi)."""
    from services.community_service import CommunityService
    from services.history_service import HistoryService
    from utils.tg_helpers import is_super_admin

    tg = inline_query.from_user
    offset = int(inline_query.offset) if (inline_query.offset or "").isdigit() else 0
    try:
        bot_user = await _bot_username(inline_query.bot)
        async with get_session() as session:
            is_adm, perms = await CommunityService.get_admin_permissions(session, tg.id, tg.username)
            if not (is_adm or is_super_admin(tg)):
                return False
            results = []
            if offset == 0:
                results.append(
                    InlineQueryResultArticle(
                        id="adm_help",
                        title="🛠 Admin qidiruv",
                        description="admin <karta> · admin user <foydalanuvchi>",
                        input_message_content=InputTextMessageContent(
                            message_text=f"🛠 Admin inline: <code>@{bot_user} admin Gojo</code> (karta) yoki <code>@{bot_user} admin user @username</code>",
                        ),
                    )
                )
            next_offset = ""
            m_user = re.match(r"^(?:user|u|foydalanuvchi)\b\s*(.*)$", rest, re.I)
            if m_user:
                if "users" not in perms and not is_super_admin(tg):
                    return False
                users = await HistoryService.find_users(session, m_user.group(1).strip() or "a", limit=INLINE_PAGE)
                for u in users:
                    status = "🚫 ban" if u.is_banned else "✅ faol"
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[[InlineKeyboardButton(text="🛠 Botda boshqarish", url=f"https://t.me/{bot_user}?start=au_{u.id}")]]
                    )
                    results.append(
                        InlineQueryResultArticle(
                            id=f"adm_u_{u.id}",
                            title=f"👤 {u.display_name}",
                            description=f"ID {u.telegram_id} · 🪙 {u.coins:,} · 🎴 {u.total_cards} · {status}",
                            input_message_content=InputTextMessageContent(
                                message_text=f"👤 <b>{esc(u.display_name)}</b>\nID: <code>{u.telegram_id}</code>\n🪙 {u.coins:,} · 🎴 {u.total_cards} · {status}"
                            ),
                            reply_markup=kb,
                        )
                    )
            else:
                if "cards" not in perms and not is_super_admin(tg):
                    return False
                lvl_cfg = await CardLevelService.get_config(session)
                cards, total = await SearchService.search_catalog_cards(
                    session=session,
                    mode="any" if rest else "random",
                    query=rest,
                    page=offset // INLINE_PAGE + 1,
                    page_size=INLINE_PAGE,
                    include_unreleased=True,  # admin tushmagan kartalarni ham ko'radi
                )
                if offset + len(cards) < total and cards:
                    next_offset = str(offset + INLINE_PAGE)
                owners_map = await SearchService.get_card_owners_map(session, [c.id for c in cards])
                for c in cards:
                    meta = get_rarity_meta(c.rarity)
                    owners = owners_map.get(c.id, [])
                    state = "🟢 faol" if c.is_available else "🔴 o‘chiq"
                    sent = "tushgan" if c.dropped_count else "tushmagan"
                    caption = (
                        f"🛠 <b>{esc(c.character_name)}</b> · {meta.emoji} {esc(meta.name)}\n"
                        f"📺 {esc(c.anime_name)} · <code>{esc(c.card_code)}</code>\n"
                        f"{state} · {sent} · drop {c.dropped_count}/{c.drop_limit} · 👥 {len(owners)} ega"
                    )
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[[InlineKeyboardButton(text="🛠 Botda boshqarish", url=f"https://t.me/{bot_user}?start=ac_{c.id}")]]
                    )
                    results.append(
                        _inline_card_result(
                            c,
                            caption,
                            f"🛠 {meta.emoji} {c.character_name} · {c.card_code}",
                            f"{c.anime_name} · {meta.name} · {state} · {sent} · 👥 {len(owners)}",
                            kb,
                            f"adm_c_{c.id}",
                        )
                    )
        await _answer_safe(inline_query, results, cache_time=2, is_personal=True, next_offset=next_offset)
    except Exception as exc:
        logger.warning("Admin inline xatosi: %s", exc)
        return False
    return True


@router.inline_query()
async def inline_card_search(inline_query: InlineQuery) -> None:
    """Inline qidiruv: @botusername <so'rov>. Natijada karta egalari va eng yuqori daraja ko'rinadi.
    Bir personajning barcha rasmlari (50 tagacha, keyingilari sahifalab) chiqadi, har natija tagida tugmalar bor."""
    q = (inline_query.query or "").strip()
    offset = int(inline_query.offset) if (inline_query.offset or "").isdigit() else 0
    m_adm = re.match(r"^(?:admin|adm)\b\s*(.*)$", q, re.I)
    if m_adm:
        if await _admin_inline(inline_query, m_adm.group(1).strip()):
            return
    m_col = re.match(r"^(?:kol|kolleksiya|col)\s+(\d+)\s*$", q, re.I)
    if m_col:
        try:
            await _collection_inline(inline_query, int(m_col.group(1)), offset)
        except Exception as exc:
            logger.warning("Kolleksiya inline xatosi: %s", exc)
            await inline_query.answer([], cache_time=3)
        return
    m_mkt = re.match(r"^(?:market|bozor)\b\s*(.*)$", q, re.I)
    if m_mkt:
        try:
            await _market_inline(inline_query, m_mkt.group(1).strip(), offset)
        except Exception as exc:
            logger.warning("Market inline xatosi: %s", exc)
            await inline_query.answer([], cache_time=3)
        return
    try:
        bot_user = await _bot_username(inline_query.bot)
        async with get_session() as session:
            lvl_cfg = await CardLevelService.get_config(session)
            rcfg = await SettingsService.get_rarity_config(session)
            cards, total = await SearchService.search_catalog_cards(
                session=session,
                mode="any" if q else "random",
                query=q,
                page=offset // INLINE_PAGE + 1,
                page_size=INLINE_PAGE,
            )
            owners_map = await SearchService.get_card_owners_map(session, [c.id for c in cards])
    except Exception as exc:
        logger.warning("Inline query error: %s", exc)
        await inline_query.answer([], cache_time=5)
        return

    results = []
    if offset == 0:
        tag = f"@{bot_user}" if bot_user else "@bot"
        results.append(
            InlineQueryResultArticle(
                id="help_search",
                title="❓ Qanday qidiriladi?",
                description="Ism · anime · rank · karta kodi bo‘yicha qidiring",
                input_message_content=InputTextMessageContent(
                    message_text=(
                        "🔍 Qanday qidiriladi?\n"
                        f"• {tag} Gojo — personaj ismi (barcha rasmlari chiqadi)\n"
                        f"• {tag} Jujutsu Kaisen — anime nomi\n"
                        f"• {tag} Epic — rank\n"
                        f"• {tag} CRD-0001 — karta kodi\n"
                        "Bo‘sh qoldirsangiz — tasodifiy kartalar chiqadi."
                    )
                ),
            )
        )
    for card in cards:
        meta = get_rarity_meta(card.rarity)
        rank_val = CardLevelService.rank_value_for_card(card, rcfg)
        owners = owners_map.get(card.id, [])
        caption = format_card_with_owners(
            card,
            owners,
            max_level=int(lvl_cfg.get("max_level", 10)),
            power_fn=lambda lv, c=card: CardLevelService.power(c, lv, lvl_cfg),
            rank_price_coins=rank_val,
            status_line="",
        )
        top = max((int(lv or 1) for _n, lv in owners), default=0)
        top_names = ", ".join(n for n, lv in owners if int(lv or 1) == top)[:40]
        owners_desc = f"👥 {len(owners)} ta egasi · 🏅 Lvl {top}: {top_names}" if owners else "👤 Egasi yo‘q"
        desc = f"{card.anime_name} · {meta.name} · {rank_val:,} 🪙 | {owners_desc}"[:250]
        title = f"{meta.emoji} {card.character_name} · {card.card_code}" + (f" 🏅Lvl {top}" if top else "")
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🔍 Yana qidirish", switch_inline_query_current_chat=card.character_name[:60]),
                    InlineKeyboardButton(text="🤖 Botni ochish", url=f"https://t.me/{bot_user}"),
                ]
            ]
        )
        results.append(_inline_card_result(card, caption, title, desc, kb, f"card_{card.id}"))

    next_offset = str(offset + INLINE_PAGE) if cards and offset + len(cards) < total else ""
    await _answer_safe(inline_query, results, cache_time=10, is_personal=False, next_offset=next_offset)
