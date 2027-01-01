"""Kartalar: qo‘shish (qo‘lda va JSON), ko‘rish, tahrirlash, o‘chirish, qidirish, tiklash."""

import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

from admin.filters import IsAdminFilter, has_admin_perm
from admin.permissions import perm_ok
from admin.v2.common import AdminV2States, _deny_if_no_perm
from database.session import get_session
from keyboards.panel import panel_text
from keyboards.v2 import (
    _cards_pager,
    admin_card_give_users_kb,
    admin_v2_add_choice_kb,
    admin_v2_card_detail_kb,
    admin_v2_cards_menu_kb,
    admin_v2_edit_fields_kb,
    admin_v2_media_titles_kb,
    admin_v2_title_cards_kb,
    admin_v2_view_cards_kb,
)
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.admin_service import AdminService
from services.auction_wishlist_service import AuctionWishlistService
from services.card_level_service import CardLevelService
from services.card_service import CardService
from services.community_service import CommunityService
from services.event_service import EventService
from services.gameplay_service import GameplayService
from utils import admin_nav
from utils.callback_data import AdmV2Cb, AdminCb
from utils.constants import MEDIA_GROUPS, MEDIA_TYPES, PAGE_SIZE, is_rankless, media_type_button, get_rarity_meta, get_runtime_ranks
from utils.formatting import esc, sfx, format_card_about, format_card_block
from utils.image_check import validate_image_url
from utils.tg_helpers import NotCommandFilter, edit_or_answer, is_super_admin, safe_delete, send_card_message
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_cards")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())


# ===========================================================================
# 1. CARDS V2 (Add choice, View Tabs, Media Titles, Edit, Delete, Search, Restore)
# ===========================================================================
@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "v")))
async def cb_v2_cards_menu(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await state.clear()
    admin_nav.set_mode(callback.from_user.id, admin_nav.MODE_VIEW)
    await edit_or_answer(
        callback,
        panel_text("card_master"),
        reply_markup=admin_v2_cards_menu_kb(callback.from_user.id),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "add_menu")))
async def cb_v2_add_choice(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await state.clear()
    await edit_or_answer(
        callback,
        "➕ <b>KARTA QO‘SHISH</b>\n━━━━━━━━━━━━━━━\nKartalarni qanday usulda qo‘shasiz?",
        reply_markup=admin_v2_add_choice_kb(callback.from_user.id),
    )


TG_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # Telegram Bot API: bot yuklab ola oladigan eng katta fayl


_TAB_TITLES = {
    "sent_group": "GURUHGA TUSHGANLAR (oxirgi yuborilganlar yuqorida)",
    "not_sent": "HALI TUSHMAGANLAR (guruhga tashlanmagan)",
    "owned": "FOYDALANUVCHILARDA BOR KARTALAR",
    "in_auction": "AUKSIONDA TURGAN KARTALAR",
    **{key: f"{g.label.upper()} KARTALARI" for key, g in MEDIA_GROUPS.items()},
    "event": "EVENT KARTALARI",
    "deleted": "O‘CHIRILGAN KARTALAR",
    "all": "BARCHA KARTALAR",
    "unowned": "HECH KIMDA YO‘Q KARTALAR (egasiz)",
    "prize": "MAXSUS / SOVRIN KARTALARI (boshqa joyda chiqmaydi)",
}


def _free_card_state(c) -> str:
    """Hech kimda yo'q (egasiz) kartaning aniq holati: nega u hozir tushmayotgani yoki tushishi mumkinligi."""
    if str(c.rarity or "").lower() == "eternal" or c.card_state == "PRIZE":
        return "🌌 sovrin"
    if c.card_state == "ADMIN_USED":
        return "⛔ admin ishlatgan"
    if c.is_event_card:
        return "🎯 event"
    if c.dropped_count >= c.drop_limit:
        return "💤 egasiz·ishlatilmaydi"
    if not c.is_available:
        return "🔒 yopiq"
    return "🟢 tushishi mumkin"


async def _render_cards_tab(callback: CallbackQuery, tab: str, page: int) -> None:
    owner = callback.from_user.id
    page = max(1, page)
    # pm.<oldingi> / pr.<oldingi>: media yoki rank tanlash paneli; ro'yxat esa oldingi filtr bo'yicha qoladi
    base_tab = tab.split(".", 1)[1] if tab[:3] in ("pm.", "pr.", "pe.") else tab
    query_tab = base_tab
    if base_tab.startswith("ri."):
        ranks = get_runtime_ranks()
        index = base_tab[3:]
        query_tab = f"rank.{ranks[int(index)]['name']}" if index.isdigit() and int(index) < len(ranks) else "all"
    async with get_session() as session:
        from keyboards.v2 import set_event_types
        from services.event_type_service import EventTypeService

        set_event_types([(c.id, c.name, c.emoji) for c in await EventTypeService.list_all(session)])
        cards, total = await AdminService.get_v2_cards_by_tab(session, tab=query_tab, page=page, page_size=PAGE_SIZE)
        if not cards and page > 1:
            page = max(1, -(-total // PAGE_SIZE))  # oxirgi sahifa
            cards, total = await AdminService.get_v2_cards_by_tab(session, tab=query_tab, page=page, page_size=PAGE_SIZE)
        counts = await AdminService.card_tab_counts(session)
        ids = [c.id for c in cards]
        owners = await AdminService.card_owner_counts(session, ids)
    extras = {}
    for c in cards:
        bits = []
        if c.dropped_count and base_tab in ("sent_group", "all", "prize") and not c.is_event_card:
            bits.append(f"📤{c.dropped_count}/{c.drop_limit}")
        if owners.get(c.id):
            bits.append(f"👥{owners[c.id]}")
        elif base_tab in ("all", "unowned", "not_sent"):
            bits.append(_free_card_state(c))
        extras[c.id] = " ".join(bits)
    admin_nav.remember(owner, "view_tabs", ext=base_tab, p=page)
    mode = admin_nav.get_mode(owner)
    if base_tab.startswith("evcat."):
        ev_name = next((f"{e} {n}" for i, n, e in __import__("keyboards.v2", fromlist=["_EVENT_TYPES_CACHE"])._EVENT_TYPES_CACHE if f"evcat.{i}" == base_tab), "EVENT")
        title = f"EVENT KARTALARI · {ev_name}"
    elif query_tab.startswith("rank."):
        title = f"{esc(query_tab.split('.', 1)[1].upper())} RANKDAGI KARTALAR"
    else:
        title = _TAB_TITLES.get(base_tab, base_tab.upper())
    txt = (
        f"{admin_nav.MODE_TITLES[mode]}\n"
        f"📂 <b>{title}</b>\n"
        f"Jami: <b>{total}</b> ta | sahifa {page} | {PAGE_SIZE}/sahifa"
    )
    if mode == admin_nav.MODE_EDIT:
        txt += "\n\n👇 Tahrirlash uchun kartani tanlang:"
    elif mode == admin_nav.MODE_DEL:
        txt += "\n\n👇 O‘chirish uchun kartani tanlang:"
    if not cards:
        txt += "\n\n📭 Bu bo‘limda kartalar yo‘q."
    await edit_or_answer(
        callback,
        txt,
        reply_markup=admin_v2_view_cards_kb(owner, cards, tab, page, total, page_size=PAGE_SIZE, counts=counts, extras=extras),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "view_tabs")))
async def cb_v2_view_cards(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await _render_cards_tab(callback, callback_data.ext or "all", callback_data.p)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "view_start")))
async def cb_v2_view_start(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    """Menyudan «Kartalarni ko‘rish» / «O‘chirilganlar» — ko‘rish rejimini boshlaydi."""
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    admin_nav.set_mode(callback.from_user.id, admin_nav.MODE_VIEW)
    await _render_cards_tab(callback, callback_data.ext or "sent_group", 1)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "titles_start")))
async def cb_v2_titles_start(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    admin_nav.set_mode(callback.from_user.id, admin_nav.MODE_VIEW)
    await _render_media_titles(callback, callback_data.ext or "anime", 1)


async def _render_media_titles(callback: CallbackQuery, mgroup: str, page: int) -> None:
    owner = callback.from_user.id
    page = max(1, page)
    async with get_session() as session:
        titles, total = await AdminService.get_v2_media_titles(session, media_group=mgroup, page=page, page_size=PAGE_SIZE)
        if not titles and page > 1:
            page = max(1, -(-total // PAGE_SIZE))
            titles, total = await AdminService.get_v2_media_titles(session, media_group=mgroup, page=page, page_size=PAGE_SIZE)
    admin_nav.remember(owner, "titles", ext=mgroup, p=page)
    mode = admin_nav.get_mode(owner)
    txt = (
        f"{admin_nav.MODE_TITLES[mode]}\n"
        f"📁 <b>{esc(mgroup.upper())} NOMLARI</b> (karta soni bo‘yicha | Jami: <b>{total}</b> ta)\n\n"
        "Ichiga kirish uchun nomni tanlang:"
    )
    if not titles:
        txt = f"{admin_nav.MODE_TITLES[mode]}\n📁 <b>{esc(mgroup.upper())} NOMLARI</b>\n\n📭 Hozircha kartalar yo‘q."
    await edit_or_answer(
        callback,
        txt,
        reply_markup=admin_v2_media_titles_kb(owner, titles, mgroup, page, total, page_size=PAGE_SIZE),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "titles")))
async def cb_v2_media_titles(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await _render_media_titles(callback, callback_data.ext or "anime", callback_data.p)


async def _render_mtitle(target, owner: int, tid: int, mgroup: str, page: int) -> None:
    page = max(1, page)
    async with get_session() as session:
        title, cards, total = await AdminService.get_v2_cards_by_media_title(
            session, media_group=mgroup, rep_card_id=tid, page=page, page_size=PAGE_SIZE
        )
        if not cards and page > 1:
            page = max(1, -(-total // PAGE_SIZE))
            title, cards, total = await AdminService.get_v2_cards_by_media_title(
                session, media_group=mgroup, rep_card_id=tid, page=page, page_size=PAGE_SIZE
            )
    # Sarlavha ichidagi sahifa eslab qolinadi: kartadan orqaga qaytganda shu sarlavhada davom etamiz
    admin_nav.remember(owner, "mtitle", tid=tid, ext=mgroup, p=page)
    mode = admin_nav.get_mode(owner)
    hint = {
        admin_nav.MODE_VIEW: "Ko‘rish uchun kartani tanlang:",
        admin_nav.MODE_EDIT: "Tahrirlash uchun kartani tanlang:",
        admin_nav.MODE_DEL: "O‘chirish uchun kartani tanlang:",
    }[mode]
    txt = f"{admin_nav.MODE_TITLES[mode]}\n🎬 <b>{esc(title or mgroup.upper())}</b> (Jami: <b>{total}</b> ta karta)\n\n{hint}"
    if not cards:
        txt += "\n\n📭 Topilmadi."
    await edit_or_answer(
        target,
        txt,
        reply_markup=admin_v2_title_cards_kb(owner, cards, tid, mgroup, page, total, page_size=PAGE_SIZE),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "mtitle")))
async def cb_v2_media_title_cards(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await _render_mtitle(callback, callback.from_user.id, callback_data.tid, callback_data.ext or "anime", callback_data.p)


# ---- Sahifaga o'tish: raqamni yozib yuborish ----
@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "jump")))
async def cb_v2_page_jump(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    list_act, _, list_ext = (callback_data.ext or "").partition(".")
    list_act = {"v": "view_tabs", "t": "titles", "m": "mtitle", "s": "srch_res"}.get(list_act, list_act)
    await state.set_state(AdminV2States.waiting_page_jump)
    await state.update_data(
        owner_tg_id=callback.from_user.id, jump_act=list_act, jump_ext=list_ext, jump_tid=callback_data.tid,
        jump_prompt_id=callback.message.message_id if callback.message else 0,
    )
    await callback.answer()
    if callback.message:
        prompt = await callback.message.answer(
            f"🔢 Nechanchi sahifaga o‘tamiz? Raqamni yozing.\n<i>Hozir: {callback_data.p}-sahifa. Bekor: /cancel</i>"
        )
        await state.update_data(jump_ask_id=prompt.message_id)


@router.message(AdminV2States.waiting_page_jump, NotCommandFilter())
async def fsm_v2_page_jump(message: Message, state: FSMContext, admin_perms: set | None = None) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    if not has_admin_perm(message.from_user, admin_perms, "cards"):
        await state.clear()
        await message.answer("⛔ Bu bo‘limga ruxsatingiz yo‘q.")
        return
    raw = (message.text or "").strip()
    if not raw.isascii() or not raw.isdigit() or len(raw) > 9 or int(raw) < 1:
        await message.answer("⚠️ Sahifa raqamini yozing (masalan: <code>19</code>).")
        return
    page = int(raw)
    act, ext, tid = data.get("jump_act"), data.get("jump_ext") or "", int(data.get("jump_tid") or 0)
    await state.clear()
    owner = message.from_user.id
    for mid in (message.message_id, data.get("jump_ask_id")):  # yozilgan raqam va so'rov xabarini tozalaymiz
        if mid:
            await safe_delete(message.bot, message.chat.id, mid)
    old_list = data.get("jump_prompt_id")
    if old_list:
        await safe_delete(message.bot, message.chat.id, old_list)
    if act == "view_tabs":
        await _render_cards_tab(message, ext or "all", page)
    elif act == "titles":
        await _render_media_titles(message, ext or "anime", page)
    elif act == "mtitle":
        await _render_mtitle(message, owner, tid, ext or "anime", page)
    elif act == "srch_res":
        st = admin_nav.get_search(owner, "card")
        if st:
            await _render_card_search(message, owner, st["q"], st.get("next_act", "card_det"), page)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act.in_({"edit_list", "del_list"}))))
async def cb_v2_cards_action_list(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    """Tahrirlash / o‘chirish: «Kartalarni ko‘rish» dagi bir xil filtrli (tab, sarlavha) ro‘yxat ochiladi."""
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    mode = admin_nav.MODE_EDIT if callback_data.act == "edit_list" else admin_nav.MODE_DEL
    admin_nav.set_mode(callback.from_user.id, mode)
    await _render_cards_tab(callback, callback_data.ext or "all", callback_data.p)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "del_one")))
async def cb_v2_delete_one_confirm(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
    title = f"{card.character_name} ({card.card_code})" if card else f"#{callback_data.tid}"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📦 Arxivlab o‘chirish (userlarda qolsin)",
                    callback_data=AdminCb(owner_id=callback.from_user.id, section="cards", action="delete_exec", target_id=callback_data.tid, extra="archive").pack(),
                )
            ],
            [
                InlineKeyboardButton(
                    text="🪙 To‘liq o‘chirish + Coin kompensatsiya",
                    callback_data=AdminCb(owner_id=callback.from_user.id, section="cards", action="delete_exec", target_id=callback_data.tid, extra="refund").pack(),
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ ORQAGA (ro‘yxat)",
                    callback_data=admin_nav.back_callback(callback.from_user.id),
                )
            ],
        ]
    )
    if card is not None and card.image and (card.image.startswith("http") or len(card.image) > 20) and callback.message:
        cap = (
            f"{format_card_block(card, show_status=True)}\n\n"
            f"🗑 <b>KARTANI O‘CHIRISH</b>\nMavjud egalardagi nusxalar bilan qanday yo‘l tutamiz?"
        )[:1000]
        try:
            await send_card_message(callback.bot, callback.message.chat.id, card, cap, kb)
            await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
            await callback.answer()
            return
        except Exception:
            pass
    await edit_or_answer(
        callback,
        f"🗑 <b>KARTANI O‘CHIRISH: {esc(title)}</b>\n\nMavjud egalardagi nusxalar bilan qanday yo‘l tutamiz?",
        reply_markup=kb,
    )


async def _build_v2_card_detail_text(session, card: Card) -> str:
    owners_list, drops_sent, latest_uc = [], 0, None
    analytics: dict = {}
    try:
        owners_list, drops_sent = await AdminService.get_card_ownership_and_drops(session, card.id)
    except Exception:
        logger.exception("card_det: egalari/tashlanishlar o'qilmadi (card %s)", card.id)
        await session.rollback()
    try:
        latest_uc = (
            await session.execute(select(UserCard).where(UserCard.card_id == card.id).order_by(UserCard.id.desc()).limit(1))
        ).scalar_one_or_none()
    except Exception:
        logger.exception("card_det: oxirgi egasi o'qilmadi (card %s)", card.id)
        await session.rollback()
    try:
        analytics = await AdminService.get_card_admin_analytics(session, card.id)
    except Exception:
        analytics = {}
    max_lvl = 10
    power_line = ""
    try:
        cfg = await CardLevelService.get_config(session)
        max_lvl = max(1, int(cfg.get("max_level", 10)))
        power = CardLevelService.power(card, 1, cfg)
        manual = str(card.id) in cfg.get("_power_over", {})
        power_line = f"\n💪 <b>Kuch (1-daraja):</b> {power:,} ({'qo‘lda' if manual else 'avto'})"
    except Exception:
        pass

    owner_preview = ", ".join(f"{n} (×{q})" for n, q in owners_list[:4]) if owners_list else "Yo‘q (egasiz)"
    acq_line = ""
    try:
        acq = await AdminService.card_acquire_breakdown(session, card.id)
        if acq:
            names = {
                "drop": "drop", "market": "bozordan", "bot_store": "do‘kondan", "transfer": "sovg‘a/o‘tkazma",
                "offer": "taklif", "offer_trade": "almashuv", "event": "event", "auction": "auksion",
                "admin_grant": "admin bergan", "group_reward": "guruh mukofoti", "daily_random": "kunlik bonus",
                "merge": "birlashtirish", "season_prize": "sezon sovrini",
            }
            acq_line = "\n🧭 <b>Qanday olingan:</b> " + ", ".join(f"{names.get(k, k)} ×{v}" for k, v in sorted(acq.items(), key=lambda kv: -kv[1]))
    except Exception:
        acq_line = ""
    acquired = getattr(latest_uc, "acquired_at", None) if latest_uc is not None else None
    claimed_dt = fmt_tashkent(acquired, "%Y-%m-%d %H:%M") if acquired else "—"
    preset_lvl = max(1, int(getattr(card, "preset_level", 1) or 1))
    preset_line = (
        f"\n⭐ <b>Boshlang‘ich daraja:</b> Lvl {preset_lvl}/{max_lvl} (Auksion / Event / Sovg‘a)"
        if card.dropped_count == 0 and not card.is_event_card and not card.is_deleted
        else ""
    )
    an_lines = []
    wish_n = int(analytics.get("wishlist", 0))
    if wish_n > 0:
        an_lines.append(f"💖 <b>Istaklarda:</b> {wish_n} kishi")
    m_act = int(analytics.get("market_active", 0))
    if m_act > 0:
        an_lines.append(f"🛒 <b>Bozorda:</b> {m_act} ta ({analytics.get('market_min', 0):,}–{analytics.get('market_max', 0):,} 🪙)")
    s_cnt = int(analytics.get("sold_count", 0))
    if s_cnt > 0:
        an_lines.append(f"📈 <b>Sotilgan:</b> {s_cnt} ta (o‘rtacha {analytics.get('avg_sold', 0):,} 🪙)")
    if int(analytics.get("active_auction", 0)) > 0:
        an_lines.append(f"🔨 <b>Faol auksion:</b> {int(analytics['active_auction'])} ta")
    an_block = ("\n" + "\n".join(an_lines)) if an_lines else ""
    try:
        text = (
            f"{format_card_block(card, show_status=True, owner_name=owner_preview)}\n"
            f"📤 <b>Tashlangan:</b> {drops_sent} marta{acq_line}\n"
            f"🗓 <b>Oxirgi olingan sana:</b> <code>{claimed_dt}</code>"
            f"{power_line}{preset_line}{an_block}\n"
            f"🆔 <b>Card DB ID:</b> <code>{card.id}</code>"
        )
        return text[:1000]
    except Exception:
        logger.exception("card_det: matn tuzilmadi (card %s)", card.id)
        media_line = f"\n📺 {esc(card.anime_name)}" if card.anime_name else ""
        return f"🎴 <b>{esc(card.character_name)}</b>{media_line}{power_line}{preset_line}\n🆔 Card DB ID: <code>{card.id}</code>"


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "card_det")))
async def cb_v2_card_detail(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        text = await _build_v2_card_detail_text(session, card)
    kb = admin_v2_card_detail_kb(
        callback.from_user.id,
        card,
        tab=callback_data.ext or "all",
        page=callback_data.p,
        is_super=is_super_admin(callback.from_user), perms=admin_perms,
    )
    if callback.message and card.image and (card.image.startswith("http") or len(card.image) > 20):
        try:
            await send_card_message(callback.bot, callback.message.chat.id, card, text, kb)
            await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
            await callback.answer()
            return
        except Exception:
            logger.exception("card_det: rasm yuborilmadi (card %s)", card.id)
    await edit_or_answer(callback, text, reply_markup=kb)


_STATE_CHOICES = (
    ("AVAILABLE", "🟢 Mavjud (guruhlarga tushadi)"),
    ("PRIZE", "🌌 Maxsus sovrin"),
    ("UNRELEASED", "⚪ Hali chiqmagan"),
    ("ADMIN_USED", "⛔ Admin ishlatgan"),
    ("HIDDEN", "🔒 Yopiq (tushmaydi)"),
    ("PUBLIC", "🔓 Event/auksionga ruxsat (almashtirish)"),
)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act.in_({"state", "state_set"}))))
async def cb_v2_card_state(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    """Karta HOLATINI o'zgartirish — faqat bosh admin. Eternal/sovrin kartani ham event va auksionga qo'shish mumkin."""
    if not is_super_admin(callback.from_user):
        await callback.answer("⛔ Karta holatini faqat bosh admin o'zgartira oladi.", show_alert=True)
        return
    owner = callback.from_user.id
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        md = dict(card.metadata_json or {})
        if callback_data.act == "state":
            public = bool(md.get("allow_public"))
            lines = [
                f"🔁 <b>KARTA HOLATI</b> — {esc(card.character_name)}",
                f"📦 Hozirgi holat: <b>{esc(str(card.card_state))}</b> · "
                f"{'🟢 mavjud' if card.is_available else '🔴 yopiq'} · tushish og‘irligi {card.drop_weight}",
                f"🔓 Event/auksionga ruxsat: <b>{'bor' if public else 'yo‘q'}</b>",
                "\n<i>Eternal yoki sovrin kartani event/auksionga qo‘shish uchun «🔓 Ruxsat» ni yoqing.</i>",
            ]
            b = InlineKeyboardBuilder()
            for code, label in _STATE_CHOICES:
                text = label if code != "PUBLIC" else f"🔓 Ruxsat: {'O‘CHIRISH' if public else 'YOQISH'}"
                b.row(InlineKeyboardButton(text=text, callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="state_set", tid=card.id, ext=code, p=callback_data.p).pack()))
            b.row(InlineKeyboardButton(text="⬅️ Karta", callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="card_det", tid=card.id, ext="all", p=callback_data.p).pack()))
            await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
            return
        code = callback_data.ext
        from services.card_cycle_service import CardCycleService

        before = card.card_state
        if code == "AVAILABLE":
            md.pop("manual_prize", None)
            card.metadata_json = md
            await CardCycleService.reactivate(session, card)
            if str(card.rarity or "").lower() == "eternal":
                card.drop_weight = 0  # Eternal hech qachon guruhga tushmaydi
        elif code == "PRIZE":
            md["manual_prize"] = True
            card.metadata_json = md
            card.card_state, card.is_available, card.drop_weight = "PRIZE", False, 0
        elif code == "UNRELEASED":
            card.card_state, card.is_available = "UNRELEASED", False
        elif code == "ADMIN_USED":
            card.card_state, card.is_available = "ADMIN_USED", False
        elif code == "HIDDEN":
            card.is_available = False
        elif code == "PUBLIC":
            if md.get("allow_public"):
                md.pop("allow_public", None)
            else:
                md["allow_public"] = True
            card.metadata_json = md
        else:
            await callback.answer("Noto‘g‘ri holat.", show_alert=True)
            return
        await CommunityService.log_audit(session, owner, "set_card_state", "card", str(card.id),
                                         old_value={"state": before}, new_value={"state": card.card_state, "action": code},
                                         details={"character": card.character_name, "card_id": card.id})
        await session.commit()
    await callback.answer("✅ Holat o‘zgartirildi.")
    await cb_v2_card_state(callback, AdmV2Cb(owner_id=owner, sec="cards", act="state", tid=callback_data.tid, p=callback_data.p), admin_perms)


async def _open_card_admin(message: Message, card_id: int, admin_perms: set | None, delete_cmd: bool = True) -> None:
    """Admin karta boshqaruv oynasini ochadi (tahrirlash, o'chirish, event, auksion, daraja, market, berish...)."""
    if not has_admin_perm(message.from_user, admin_perms, "cards"):
        return
    async with get_session() as session:
        card = await session.get(Card, card_id)
        if card is None:
            await message.answer("❌ Karta topilmadi.")
            return
        text = await _build_v2_card_detail_text(session, card)
    admin_nav.remember(message.from_user.id, "v")
    kb = admin_v2_card_detail_kb(message.from_user.id, card, tab="all", page=1, is_super=is_super_admin(message.from_user), perms=admin_perms)
    if delete_cmd:
        await safe_delete(message.bot, message.chat.id, message.message_id)
    try:
        await send_card_message(message.bot, message.chat.id, card, text, kb)
    except Exception:
        await message.answer(text, reply_markup=kb)


@router.message(Command("ac"))
async def cmd_admin_open_card(message: Message, admin_perms: set | None = None) -> None:
    """/ac <id> — admin karta boshqaruv oynasi."""
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("ℹ️ Foydalanish: <code>/ac KARTA_ID</code>")
        return
    await _open_card_admin(message, int(parts[1]), admin_perms)


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^ac_(\d+)$").as_("m")))
async def cmd_start_open_card(message: Message, m, admin_perms: set | None = None) -> None:
    """Admin inline natijadagi «🛠 Botda boshqarish» tugmasi (t.me/bot?start=ac_ID)."""
    await _open_card_admin(message, int(m.group(1)), admin_perms)


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^ace_(\d+)$").as_("m")))
async def cmd_start_edit_card(message: Message, m, admin_perms: set | None = None) -> None:
    """Kanal postidagi «Tahrirlash» tugmasi aynan shu kartaning tahrirlash bo‘limini ochadi."""
    if not has_admin_perm(message.from_user, admin_perms, "cards"):
        return
    card_id = int(m.group(1))
    async with get_session() as session:
        card = await session.get(Card, card_id)
    if card is None or card.is_deleted:
        await message.answer("❌ Karta topilmadi yoki o‘chirilgan.")
        return
    kb = admin_v2_edit_fields_kb(message.from_user.id, card_id)
    text = f"✏️ <b>KARTA #{card.id} TAHRIRLASH</b>\n\nQaysi maydonni o‘zgartirasiz?"
    if card.image and (card.image.startswith("http") or len(card.image) > 20):
        try:
            await send_card_message(message.bot, message.chat.id, card, text, kb)
            return
        except Exception:
            pass
    await message.answer(text, reply_markup=kb)


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^acd_(\d+)$").as_("m")))
async def cmd_start_delete_card(message: Message, m, admin_perms: set | None = None) -> None:
    """Kanal postidagi «O‘chirish» tugmasi: avval tasdiqlash so‘raladi."""
    if not has_admin_perm(message.from_user, admin_perms, "cards"):
        return
    card_id = int(m.group(1))
    async with get_session() as session:
        card = await session.get(Card, card_id)
    if card is None or card.is_deleted:
        await message.answer("❌ Karta topilmadi yoki allaqachon o‘chirilgan.")
        return
    owner = message.from_user.id
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Ha, o‘chirish",
                              callback_data=AdminCb(owner_id=owner, section="cards", action="delete_confirm", target_id=card_id).pack())],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="card_det", tid=card_id).pack())],
    ])
    cap = (f"{format_card_block(card, show_status=True)}\n\n"
           f"🗑 <b>KARTANI O‘CHIRISH</b>\nRostdan ham <b>#{card_id}</b> kartasini o‘chirmoqchimisiz?\n"
           f"<i>O‘chirilsa, kanaldagi posti ham o‘chadi.</i>")[:1000]
    try:
        await send_card_message(message.bot, message.chat.id, card, cap, kb)
    except Exception:
        await message.answer(cap, reply_markup=kb)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "lvl_info")))
async def cb_v2_card_lvl_info(callback: CallbackQuery, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await callback.answer(
        "⭐ Hali guruhga tashlanmagan kartaning boshlang‘ich darajasi: Auksion, Event yoki Userga berishda shu Lvl bilan beriladi.",
        show_alert=True,
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "elem")))
async def cb_v2_card_element(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    """Karta turini (jang uchun element) navbatdagisiga almashtiradi. Shu personajning BARCHA kartalariga qo'llanadi."""
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    from sqlalchemy import select as _select

    from utils.elements import element_of, next_element

    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        new_el = next_element(element_of(card))
        siblings = (
            await session.execute(
                _select(Card).where(
                    func.lower(func.trim(Card.media_type)) == str(card.media_type or "Anime").strip().lower(),
                    func.lower(func.trim(Card.anime_name)) == str(card.anime_name or "").strip().lower(),
                    func.lower(func.trim(Card.character_name)) == str(card.character_name or "").strip().lower(),
                    Card.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        for c in siblings or [card]:
            meta = dict(c.metadata_json) if isinstance(c.metadata_json, dict) else {}
            meta["element"] = new_el
            c.metadata_json = meta
        await CommunityService.log_audit(
            session, callback.from_user.id, "set_card_element", "card", str(card.id), new_value={"element": new_el}
        )
        await session.commit()
        text = await _build_v2_card_detail_text(session, card)
    kb = admin_v2_card_detail_kb(
        callback.from_user.id, card, tab=callback_data.ext or "all", page=callback_data.p, is_super=is_super_admin(callback.from_user), perms=admin_perms
    )
    if getattr(callback.message, "photo", None):
        try:
            await callback.message.edit_caption(caption=text, reply_markup=kb)
            await callback.answer("🧬 Tur almashtirildi")
            return
        except Exception:
            pass
    await edit_or_answer(callback, text, reply_markup=kb)
    await callback.answer("🧬 Tur almashtirildi")


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act.in_({"lvl_inc", "lvl_dec"}))))
async def cb_v2_card_preset_level(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    delta = 1 if callback_data.act == "lvl_inc" else -1
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        if card.dropped_count != 0 or card.is_event_card or card.is_deleted:
            await callback.answer("⚠️ Faqat hali guruhga tashlanmagan kartada o‘zgartirish mumkin.", show_alert=True)
            return
        cfg = await CardLevelService.get_config(session)
        max_lvl = max(1, int(cfg.get("max_level", 10)))
        cur_lvl = max(1, int(getattr(card, "preset_level", 1) or 1))
        new_lvl = max(1, min(max_lvl, cur_lvl + delta))
        if new_lvl == cur_lvl:
            limit_msg = f"🔝 Maksimal daraja (Lvl {max_lvl})!" if delta > 0 else "🔻 Minimal daraja (Lvl 1)!"
            await callback.answer(limit_msg, show_alert=False)
            return
        card.preset_level = new_lvl
        await CommunityService.log_audit(
            session, callback.from_user.id, "set_card_preset_level", "card", str(card.id),
            old_value={"preset_level": cur_lvl}, new_value={"preset_level": new_lvl},
        )
        await session.commit()
        text = await _build_v2_card_detail_text(session, card)
    kb = admin_v2_card_detail_kb(
        callback.from_user.id,
        card,
        tab=callback_data.ext or "all",
        page=callback_data.p,
        is_super=is_super_admin(callback.from_user), perms=admin_perms,
    )
    if getattr(callback.message, "photo", None):
        try:
            await callback.message.edit_caption(caption=text, reply_markup=kb)
            await callback.answer(f"⭐ Boshlang‘ich daraja: Lvl {new_lvl}")
            return
        except Exception:
            pass
    await edit_or_answer(callback, text, reply_markup=kb)
    try:
        await callback.answer(f"⭐ Boshlang‘ich daraja: Lvl {new_lvl}")
    except Exception:
        pass


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "evt_go")))
async def cb_v2_card_to_event(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, "events"):
        await callback.answer("⛔ Event bo‘limiga ruxsatingiz yo‘q.", show_alert=True)
        return
    async with get_session() as session:
        card = (
            await session.execute(
                select(Card).where(Card.id == callback_data.tid, *EventService._candidate_conditions())
            )
        ).scalar_one_or_none()
    if card is None:
        await callback.answer("⚠️ Bu karta eventga mos emas (allaqachon tashlangan, o‘chirilgan yoki kimdadir bor).", show_alert=True)
        return
    from admin.handlers import AdminStates

    preset_lvl = max(1, int(getattr(card, "preset_level", 1) or 1))
    await state.set_state(AdminStates.evt_copies)
    await state.update_data(
        card_id=card.id,
        card_name=card.character_name,
        anime_name=card.anime_name,
        rarity=card.rarity,
        preset_level=preset_lvl,
    )
    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="card_det", tid=card.id).pack())]]
    )
    await edit_or_answer(
        callback,
        f"🎯 <b>YANGI EVENT</b>\n\n"
        f"🎴 Karta: <b>{esc(card.character_name)}</b>\n"
        f"⭐ Boshlang‘ich daraja: <b>Lvl {preset_lvl}</b>\n\n"
        f"📦 Necha nusxa sotiladi? Sonni kiriting:",
        reply_markup=cancel_kb,
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "give_u")))
async def cb_v2_card_give_users_list(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    back_tab = callback_data.ext or "all"
    page = max(1, callback_data.p)
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None or card.is_deleted:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        users, total = await AdminService.get_users_for_card_grant(
            session, callback.from_user.id, page=page, page_size=12
        )
    preset_lvl = max(1, int(getattr(card, "preset_level", 1) or 1))
    kb = admin_card_give_users_kb(
        callback.from_user.id,
        card.id,
        users,
        page=page,
        total=total,
        current_admin_tg_id=callback.from_user.id,
        back_tab=back_tab,
        page_size=12,
    )
    txt = (
        f"🎁 <b>KARTANI USERGA BERISH</b>\n\n"
        f"🎴 Karta: <b>{esc(card.character_name)}</b> (Lvl {preset_lvl})\n"
        f"👥 Faol userlar: <b>{total}</b> ta — kimga beramiz?"
    )
    await edit_or_answer(callback, txt, reply_markup=kb)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "give_us")))
async def cb_v2_card_give_user_search(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    await state.set_state(AdminV2States.waiting_card_give_user_search)
    await state.update_data(
        owner_tg_id=callback.from_user.id,
        give_card_id=callback_data.tid,
        back_tab=callback_data.ext or "all",
    )
    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="give_u", tid=callback_data.tid, ext=callback_data.ext or "all", p=1).pack())]]
    )
    await edit_or_answer(
        callback,
        "🔍 <b>USER QIDIRISH</b>\n\nTelegram ID, ism yoki <code>@username</code> yozing:\n<i>Bekor: /cancel</i>",
        reply_markup=cancel_kb,
    )


@router.message(AdminV2States.waiting_card_give_user_search, NotCommandFilter())
async def fsm_v2_card_give_user_search(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    q = (message.text or "").strip()
    card_id = int(data.get("give_card_id") or 0)
    back_tab = str(data.get("back_tab") or "all")
    await state.clear()
    async with get_session() as session:
        card = await session.get(Card, card_id)
        users, total = await AdminService.get_users_for_card_grant(
            session, message.from_user.id, page=1, page_size=12, query=q
        )
    if card is None:
        await message.answer("❌ Karta topilmadi.")
        return
    preset_lvl = max(1, int(getattr(card, "preset_level", 1) or 1))
    kb = admin_card_give_users_kb(
        message.from_user.id,
        card.id,
        users,
        page=1,
        total=total,
        current_admin_tg_id=message.from_user.id,
        back_tab=back_tab,
        page_size=12,
        query=q,
    )
    if not users:
        await message.answer(f"📭 <code>{esc(q)}</code> bo‘yicha foydalanuvchi topilmadi.", reply_markup=kb)
        return
    await message.answer(
        f"🔍 <b>Qidiruv natijasi ({total} ta)</b>\n🎴 Karta: <b>{esc(card.character_name)}</b> (Lvl {preset_lvl}):",
        reply_markup=kb,
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "give_go")))
async def cb_v2_card_give_exec(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    target_uid = int(callback_data.ext) if (callback_data.ext or "").isdigit() else 0
    if target_uid <= 0:
        await callback.answer("❌ Noto‘g‘ri foydalanuvchi.", show_alert=True)
        return
    async with get_session() as session:
        pending = await session.get(Card, callback_data.tid)
    if pending is not None and is_rankless(pending.media_type):
        from admin.handlers.users import ask_give_price

        await ask_give_price(callback, state, target_uid, pending)
        return
    async with get_session() as session:
        card = await AdminService.give_card_to_user(session, callback.from_user.id, target_uid, callback_data.tid)
        u = await session.get(User, target_uid) if card else None
        if card is None or u is None:
            await session.rollback()
            await callback.answer("❌ Karta yoki foydalanuvchi topilmadi.", show_alert=True)
            return
        preset_lvl = max(1, int(getattr(card, "preset_level", 1) or 1))
        await session.commit()
        text = await _build_v2_card_detail_text(session, card)

    lvl_note = f" (Lvl {preset_lvl})" if preset_lvl > 1 else ""
    if u.telegram_id != callback.from_user.id:
        try:
            await callback.bot.send_message(
                u.telegram_id,
                f"🎁 Admin sizga <b>{esc(card.character_name)}</b>{lvl_note} ({esc(get_rarity_meta(card.rarity).name)}) kartasini sovg‘a qildi!",
            )
        except Exception:
            pass
    await callback.answer(f"✅ {card.character_name}{lvl_note} → {u.display_name} ga berildi!", show_alert=True)
    kb = admin_v2_card_detail_kb(
        callback.from_user.id,
        card,
        tab="all",
        page=1,
        is_super=is_super_admin(callback.from_user), perms=admin_perms,
    )
    if callback.message and card.image and (card.image.startswith("http") or len(card.image) > 20):
        try:
            await send_card_message(callback.bot, callback.message.chat.id, card, text, kb)
            await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
            return
        except Exception:
            pass
    await edit_or_answer(callback, text, reply_markup=kb)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act.in_({"about", "owners", "hist", "restore"}))))
async def cb_v2_card_sub_actions(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    act = callback_data.act
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        if act == "about":
            text = format_card_about(card)
        elif act == "owners":
            owners, drops = await AdminService.get_card_ownership_and_drops(session, card.id)
            lines = [f"👤 <b>{esc(card.character_name)} EGALARI</b> (Tashlangan: {drops})\n"]
            for name, qty in owners[:20]:
                lines.append(f"• {esc(name)} — <b>{qty}</b> ta")
            if not owners:
                lines.append("📭 Hali hech kimda yo‘q.")
            text = "\n".join(lines)
        elif act == "hist":
            hist = await AuctionWishlistService.get_card_history(session, card.id, limit=20)
            lines = [f"📜 <b>KARTA TARIXI: {esc(card.character_name)}</b>\n"]
            for h in hist:
                dt = fmt_tashkent(h.created_at, "%d.%m %H:%M")
                lines.append(f"• <code>{dt}</code> — <b>{esc(h.event_type)}</b>" + (f" ({h.price:,} 🪙)" if h.price else ""))
            if not hist:
                lines.append("📭 Tarix yozuvlari yo‘q.")
            text = "\n".join(lines)
        else:
            if not is_super_admin(callback.from_user):
                await callback.answer("⛔ Faqat Super Admin tiklay oladi.", show_alert=True)
                return
            await CardService.restore_card(session, card.id)
            await CommunityService.log_audit(session, callback.from_user.id, "restore_card", "card", str(card.id))
            await session.commit()
            await callback.answer("♻️ Karta tiklandi!", show_alert=True)
            text = f"♻️ <b>{esc(card.character_name)}</b> muvaffaqiyatli tiklandi!"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Karta", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="card_det", tid=callback_data.tid).pack())]]
    )
    await edit_or_answer(callback, text, reply_markup=kb)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act.in_({"search", "edit_search", "del_search"}))))
async def cb_v2_card_search_prompt(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    next_map = {"edit_search": "edit_pick", "del_search": "del_one", "search": "card_det"}
    await state.set_state(AdminV2States.waiting_card_search)
    await state.update_data(owner_tg_id=callback.from_user.id, next_act=next_map.get(callback_data.act, "card_det"))
    await edit_or_answer(
        callback,
        "🔍 <b>KARTA QIDIRISH</b>\n\nPersonaj ismi, anime/media nomi, <code>CRD-...</code> yoki DB ID yozing:\n<i>Bekor qilish: /cancel</i>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor", callback_data=admin_nav.back_callback(callback.from_user.id))]]
        ),
    )


SEARCH_PAGE = 10


async def _render_card_search(target, owner: int, q: str, next_act: str, page: int = 1) -> None:
    page = max(1, page)
    async with get_session() as session:
        cards, total = await AdminService.get_v2_cards_by_tab(session, tab="all", query=q, page=page, page_size=SEARCH_PAGE)
        if not cards and total > 0 and page > 1:
            page = max(1, -(-total // SEARCH_PAGE))
            cards, total = await AdminService.get_v2_cards_by_tab(session, tab="all", query=q, page=page, page_size=SEARCH_PAGE)
    if not cards:
        await edit_or_answer(
            target,
            f"📭 <code>{esc(q)}</code> bo‘yicha karta topilmadi.",
            reply_markup=admin_v2_cards_menu_kb(owner),
        )
        return
    admin_nav.set_search(owner, "card", q, next_act=next_act)
    admin_nav.remember(owner, "srch_res", p=page)  # karta ichidan «orqaga» aynan shu sahifaga qaytaradi
    b = InlineKeyboardBuilder()
    for c in cards:
        meta = get_rarity_meta(c.rarity)
        b.row(
            InlineKeyboardButton(
                text=f"{meta.emoji} {c.character_name[:22]}{sfx(c.anime_name[:16])} ({c.card_code})"[:60],
                callback_data=AdmV2Cb(owner_id=owner, sec="cards", act=next_act, tid=c.id).pack(),
            )
        )
    _cards_pager(b, owner, page, max(1, -(-total // SEARCH_PAGE)), "srch_res", 0, "")
    b.row(
        InlineKeyboardButton(text="🔍 Yangi qidiruv", callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="search").pack()),
        InlineKeyboardButton(text="⬅️ Karta bo‘limi", callback_data=AdmV2Cb(owner_id=owner, sec="hub", act="v", ext="card_master").pack()),
    )
    await edit_or_answer(
        target,
        f"🔍 <b>{esc(q)}</b> — topildi: <b>{total}</b> ta karta · sahifa {page}/{max(1, -(-total // SEARCH_PAGE))}",
        reply_markup=b.as_markup(),
    )


@router.message(AdminV2States.waiting_card_search, NotCommandFilter())
async def fsm_v2_card_search(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    q = (message.text or "").strip()
    next_act = data.get("next_act", "card_det")
    await state.clear()
    await _render_card_search(message, message.from_user.id, q, next_act)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "srch_res")))
async def cb_v2_card_search_results(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    """Karta ichidan «orqaga» bosilganda oxirgi qidiruv natijalari qayta ochiladi."""
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    st = admin_nav.get_search(callback.from_user.id, "card")
    if not st:
        await callback.answer("Qidiruv eskirgan. Qaytadan qidiring.", show_alert=True)
        return
    await _render_card_search(callback, callback.from_user.id, st["q"], st.get("next_act", "card_det"), callback_data.p)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "edit_pick")))
async def cb_v2_edit_fields(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
    kb = admin_v2_edit_fields_kb(callback.from_user.id, callback_data.tid)
    if card is not None and card.image and (card.image.startswith("http") or len(card.image) > 20) and callback.message:
        cap = (
            f"{format_card_block(card, show_status=True)}\n\n"
            f"✏️ <b>KARTA #{card.id} TAHRIRLASH</b>\nQaysi maydonni o‘zgartirasiz?"
        )[:1000]
        try:
            await send_card_message(callback.bot, callback.message.chat.id, card, cap, kb)
            await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
            await callback.answer()
            return
        except Exception:
            pass
    await edit_or_answer(
        callback,
        f"✏️ <b>KARTA #{callback_data.tid} TAHRIRLASH</b>\n\nQaysi maydonni o‘zgartirasiz?",
        reply_markup=kb,
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "edit_f")))
async def cb_v2_edit_field_start(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    field = callback_data.ext
    cid = callback_data.tid
    if field == "power":
        if not perm_ok(admin_perms, "cards.power", is_super_admin(callback.from_user)):
            await callback.answer("⛔ Kuchni o‘zgartirish ruxsati sizda yo‘q. Bosh adminga murojaat qiling.", show_alert=True)
            return
        async with get_session() as session:
            card = await session.get(Card, cid)
            cfg = await CardLevelService.get_config(session)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        manual = str(cid) in cfg.get("_power_over", {})
        auto = CardLevelService.power(card, 1, {**cfg, "_power_over": {}})
        now = CardLevelService.power(card, 1, cfg)
        await state.set_state(AdminV2States.waiting_card_edit_val)
        await state.update_data(owner_tg_id=callback.from_user.id, edit_card_id=cid, edit_field="power")
        await edit_or_answer(
            callback,
            f"💪 <b>{esc(card.character_name)}</b> kuchi (1-daraja)\n\n"
            f"Hozir: <b>{now:,}</b> {'(qo‘lda belgilangan)' if manual else '(formula bo‘yicha)'}\n"
            f"Formula bo‘yicha: <b>{auto:,}</b>\n\n"
            "Yangi kuchni yozing (butun son). Har bir daraja shu kuchni umumiy foizga oshiradi.\n"
            "Formulaga qaytarish uchun <code>0</code> yozing.\n<i>Bekor: /cancel</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="❌ Bekor (kartaga qaytish)",
                callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="edit_pick", tid=cid).pack(),
            )]]),
        )
        return
    if field == "mtype":
        b = InlineKeyboardBuilder()
        for i in range(0, len(MEDIA_TYPES), 3):
            b.row(*[InlineKeyboardButton(text=media_type_button(m), callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="set_mtype", tid=cid, ext=m).pack()) for m in MEDIA_TYPES[i : i + 3]])
        b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="edit_pick", tid=cid).pack()))
        await edit_or_answer(callback, "🎬 Yangi Media Type tanlang:", reply_markup=b.as_markup())
        return
    if field == "rank":
        async with get_session() as session:
            ranks = await GameplayService.get_rank_definitions(session)
        b = InlineKeyboardBuilder()
        for idx, r in enumerate(ranks):
            b.row(
                InlineKeyboardButton(
                    text=f"{r.get('emoji', '⭐')} {r['name']} ({r.get('drop_limit', 1)} drop)",
                    callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="set_rank", tid=cid, ext=str(idx)).pack(),
                )
            )
        b.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="edit_pick", tid=cid).pack()))
        await edit_or_answer(callback, "⭐ Yangi Rank tanlang:", reply_markup=b.as_markup())
        return

    prompts = {
        "char": "👤 Yangi personaj ismini yozing:",
        "anime": "📺 Yangi media/anime nomini yozing:",
        "img": "🖼 Yangi rasmni foto sifatida yuboring yoki URL yozing:",
        "desc": "📝 Yangi tavsif (description) matnini yozing:",
        "alias": "🏷 Aliaslarni vergul bilan yozing (masalan: <code>Gojo, Satoru</code>):",
        "limit": "🔁 Guruhga nechta tushish sonini (drop limit) yozing (masalan: <code>3</code>):",
        "value": "💎 Yangi coin qiymatini kiriting (musbat son):",
        "tr_en": "🇬🇧 English tarjimani yozing:\n1-qator: personaj nomi\n2-qator: media/anime nomi\n3-qator va keyin: tavsif (ixtiyoriy)",
        "tr_ru": "🇷🇺 Русский перевод:\n1-qator: personaj nomi\n2-qator: media/anime nomi\n3-qator va keyin: tavsif (ixtiyoriy)",
    }
    await state.set_state(AdminV2States.waiting_card_edit_val)
    await state.update_data(owner_tg_id=callback.from_user.id, edit_card_id=cid, edit_field=field)
    await edit_or_answer(
        callback,
        prompts.get(field, "Yangi qiymatni yozing:") + "\n<i>Bekor: /cancel</i>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(
                text="❌ Bekor (kartaga qaytish)",
                callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="edit_pick", tid=cid).pack(),
            )]]
        ),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act.in_({"set_mtype", "set_rank"}))))
async def cb_v2_edit_inline_field(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        if callback_data.act == "set_mtype":
            old = card.media_type
            card.media_type = callback_data.ext
            await CardService.apply_shared_profile(session, card)
            await CommunityService.log_audit(session, callback.from_user.id, "edit_card", "card", str(card.id), {"media_type": old}, {"media_type": card.media_type}, {"character": card.character_name, "code": card.card_code, "field": "media_type", "field_label": "media turi"})
        else:
            ranks = await GameplayService.get_rank_definitions(session)
            r_obj = ranks[int(callback_data.ext)] if callback_data.ext.isdigit() and 0 <= int(callback_data.ext) < len(ranks) else None
            new_rank = str(r_obj["name"]) if r_obj else callback_data.ext
            old = card.rarity
            card.rarity = new_rank
            if r_obj:
                card.drop_limit = int(r_obj.get("drop_limit", card.drop_limit))
                card.drop_weight = int(r_obj.get("drop_probability", card.drop_weight))
            else:
                card.drop_weight = get_rarity_meta(new_rank).drop_weight
            await CommunityService.log_audit(session, callback.from_user.id, "edit_card", "card", str(card.id), {"rarity": old}, {"rarity": card.rarity}, {"character": card.character_name, "code": card.card_code, "field": "rarity", "field_label": "ranki"})
        await session.commit()
    await callback.answer("✅ Yangilandi!")
    kb = admin_v2_edit_fields_kb(callback.from_user.id, callback_data.tid)
    if card.image and (card.image.startswith("http") or len(card.image) > 20) and callback.message:
        cap = (
            f"{format_card_block(card, show_status=True)}\n\n"
            f"✅ <b>Karta #{card.id} yangilandi!</b>"
        )[:1000]
        try:
            await send_card_message(callback.bot, callback.message.chat.id, card, cap, kb)
            await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
            return
        except Exception:
            pass
    await edit_or_answer(callback, f"✅ Karta #{callback_data.tid} yangilandi!", reply_markup=kb)


@router.message(AdminV2States.waiting_card_edit_val, NotCommandFilter())
async def fsm_v2_edit_card_val(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("owner_tg_id") != message.from_user.id:
        return
    cid = int(data["edit_card_id"])
    field = data["edit_field"]
    async with get_session() as session:
        card = await session.get(Card, cid)
        if card is None:
            await state.clear()
            await message.answer("❌ Karta topilmadi.")
            return
        if field == "img":
            if message.photo:
                fid = message.photo[-1].file_id
                card.image = fid
                card.image_file_id = fid
            elif message.text:
                ok, err = await validate_image_url(message.text)
                if not ok:
                    await message.answer(err)
                    return
                card.image = message.text.strip()[:512]
                card.image_file_id = None
            else:
                await message.answer("⚠️ Foto yoki to‘g‘ri URL yuboring.")
                return
        elif field == "char":
            card.character_name = " ".join((message.text or "").split())[:128]
        elif field == "anime":
            card.anime_name = " ".join((message.text or "").split())[:128]
        elif field == "desc":
            from services.card_service import CardService as _CS

            n_cards = await _CS.apply_shared_profile(session, card, description=(message.text or "").strip())
        elif field == "alias":
            from services.card_service import CardService as _CS

            n_cards = await _CS.apply_shared_profile(
                session, card, aliases=[a.strip() for a in (message.text or "").replace("\n", ",").split(",") if a.strip()]
            )
        elif field in ("tr_en", "tr_ru"):
            from services.card_i18n_service import parse_translation_input, refresh_card_names

            parsed = parse_translation_input(message.text or "")
            if not parsed.get("character_name"):
                await message.answer("⚠️ Kamida 1-qatorga personaj nomini yozing.")
                return
            tr_map = dict(card.i18n or {})
            tr_map[field[3:]] = parsed
            card.i18n = tr_map
            await session.flush()
            await refresh_card_names(session)
        elif field == "limit":
            raw = (message.text or "").strip()
            if not raw.isdigit() or int(raw) < 1:
                await message.answer("⚠️ Kamida 1 butun son kiriting.")
                return
            card.drop_limit = int(raw)
        elif field == "value":
            raw = (message.text or "").strip()
            if not raw.isdigit():
                await message.answer("⚠️ Musbat butun son kiriting.")
                return
            card.base_value = int(raw)
        elif field == "power":
            raw = (message.text or "").strip().replace(" ", "").replace(",", "")
            if not raw.isdigit():
                await message.answer("⚠️ Butun son kiriting (formulaga qaytarish uchun 0).")
                return
            try:
                await CardLevelService.set_card_power(session, cid, int(raw) or None)
            except ValueError as exc:
                await message.answer(f"⚠️ {esc(str(exc))}")
                return
        _labels = {"img": "rasmi", "char": "personaj ismi", "anime": "media nomi", "desc": "ma’lumoti", "alias": "aliaslari",
                   "limit": "drop limiti", "value": "narxi", "power": "kuchi", "tr_en": "inglizcha tarjimasi", "tr_ru": "ruscha tarjimasi"}
        await CommunityService.log_audit(
            session, message.from_user.id, "edit_card", "card", str(card.id), new_value={"field": field},
            details={"character": card.character_name, "code": card.card_code, "field": field,
                     "field_label": _labels.get(field, field),
                     "affected_copies": locals().get("n_cards", 0) if field in ("desc", "alias") else 0},
        )
        await session.commit()
    await state.clear()
    extra = f" ({locals().get('n_cards', 0)} ta kartada)" if field in ("desc", "alias") else ""
    await message.answer(f"✅ Karta maydoni yangilandi{extra}!", reply_markup=admin_v2_edit_fields_kb(message.from_user.id, cid))
