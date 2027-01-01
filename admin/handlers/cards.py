"""Kartalarni boshqarish: qo‘shish, guruhga tashlash, o‘chirish."""

import asyncio
import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, or_, select

from admin.filters import IsAdminFilter, has_admin_perm
from admin.handlers.common import AdminStates, _AdminRbacCallbackMiddleware
from database.session import get_session
from keyboards.admin import admin_pick_group_for_card_kb
from keyboards.v2 import admin_v2_cards_menu_kb
from models.card import Card
from models.group import Group
from services.admin_service import AdminService
from services.auction_wishlist_service import AuctionWishlistService
from services.card_service import CardService
from services.community_service import CommunityService
from services.drop_delivery import deliver_drop
from services.drop_service import DropService
from services.gameplay_service import GameplayService
from services.settings_service import SettingsService
from utils import admin_nav
from utils.card_text import same_character
from utils.callback_data import AdmV2Cb, AdminCb
from services.external_lookup import find_profile_any, supports_remote_profile
from utils.constants import MEDIA_TYPES, get_rarity_meta, is_rankless, media_type_button
from utils.formatting import esc, format_card_block, format_drop_message
from utils.image_check import ERR_FORMAT, validate_image_url
from utils.tg_helpers import NotCommandFilter, edit_or_answer, get_bot_username, send_card_message

logger = logging.getLogger(__name__)
router = Router(name="admin_cards")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())
router.callback_query.middleware(_AdminRbacCallbackMiddleware())

_CARD_IMAGE_ALBUMS: dict[int, dict] = {}


# ---------------------------------------------------------------------------
# CARD MANAGEMENT (Add Card 6-step, Drop to group, Delete confirm/exec, Edits)
# ---------------------------------------------------------------------------
@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "menu")))
async def cb_admin_cards_menu(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, "cards"):
        await callback.answer("⛔ Bu bo‘limga ruxsatingiz yo‘q.", show_alert=True)
        return
    await state.clear()
    await edit_or_answer(
        callback,
        "🎴 <b>CARD BO‘LIMI</b>\n\nKerakli bo‘limni tanlang:",
        reply_markup=admin_v2_cards_menu_kb(callback.from_user.id),
    )


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "drop_pick_grp")))
async def cb_admin_card_pick_group(callback: CallbackQuery, callback_data: AdminCb) -> None:
    from keyboards.admin import GROUP_PICK_PAGE
    from sqlalchemy import func as _func

    gpage = int(callback_data.extra[1:]) if (callback_data.extra or "").startswith("g") and callback_data.extra[1:].isdigit() else 1
    gpage = max(1, gpage)
    cond = (Group.is_active.is_(True), Group.is_banned.is_(False))
    async with get_session() as session:
        card = await session.get(Card, callback_data.target_id)
        total_groups = int((await session.execute(select(_func.count(Group.id)).where(*cond))).scalar_one() or 0)
        if total_groups and (gpage - 1) * GROUP_PICK_PAGE >= total_groups:
            gpage = max(1, -(-total_groups // GROUP_PICK_PAGE))
        groups = list(
            (
                await session.execute(
                    select(Group).where(*cond).order_by(Group.member_count.desc().nullslast(), Group.id.desc())
                    .offset((gpage - 1) * GROUP_PICK_PAGE).limit(GROUP_PICK_PAGE)
                )
            ).scalars().all()
        )
    if card is None:
        await callback.answer("Karta topilmadi.", show_alert=True)
        return
    if not groups:
        await edit_or_answer(
            callback,
            "❌ Hozircha faol guruhlar yo‘q. Avval botni guruhga qo‘shing.",
            reply_markup=admin_v2_cards_menu_kb(callback.from_user.id),
        )
        return
    await edit_or_answer(
        callback,
        f"📤 <b>GURUHGA TASHLASH</b>\n\n"
        f"🎴 Karta: <b>{esc(card.character_name)}</b> ({esc(card.card_code)})\n"
        f"👇 Qaysi guruhga tashlaymiz?",
        reply_markup=admin_pick_group_for_card_kb(
            callback.from_user.id, card.id, groups, page=gpage, total=total_groups, back_page=callback_data.page
        ),
    )


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "drop_exec")))
async def cb_admin_card_drop_to_group(callback: CallbackQuery, callback_data: AdminCb) -> None:
    group_id = int(callback_data.extra) if callback_data.extra.isdigit() else 0
    async with get_session() as session:
        card = await session.get(Card, callback_data.target_id)
        group = await session.get(Group, group_id)
        if card is None or group is None:
            await callback.answer("Karta yoki guruh topilmadi.", show_alert=True)
            return
        if card.is_event_card:
            await callback.answer("🎯 Event kartasi guruhga tashlanmaydi.", show_alert=True)
            return
        drop = await DropService.create_active_drop(session, group, card, force=True)
        bot_username = await get_bot_username(callback.bot)
        active_event = await CardService.get_active_event(session)
        ad_footer = await CommunityService.get_rendered_ad(
            session, bot_username=bot_username, user=None, placement="group"
        )
        await AdminService.log_action(
            session, callback.from_user.id, "manual_card_drop", "group", str(group.id), {"card_id": card.id, "card_code": card.card_code}
        )
        await session.commit()

    caption = format_drop_message(card, active_event=active_event, ad_footer=ad_footer)
    try:
        await deliver_drop(callback.bot, group.telegram_chat_id, card, drop.id, caption)
    except Exception as exc:
        logger.warning("Failed dropping card %s to group %s: %s", card.id, group.telegram_chat_id, exc)
        await callback.answer("❌ Guruhga yuborib bo‘lmadi.", show_alert=True)
        return

    await callback.answer(f"✅ {card.character_name} → {group.title} guruhiga tashlandi!", show_alert=True)
    await edit_or_answer(
        callback,
        f"✅ <b>KARTA GURUHGA TASHLANDI!</b>\n\n🎴 Karta: <b>{esc(card.character_name)}</b>\n👥 Guruh: <b>{esc(group.title)}</b>",
        reply_markup=admin_v2_cards_menu_kb(callback.from_user.id),
    )


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "delete_confirm")))
async def cb_admin_card_delete_confirm(callback: CallbackQuery, callback_data: AdminCb) -> None:
    async with get_session() as session:
        card = await session.get(Card, callback_data.target_id)
    title = f"{card.character_name} ({card.card_code})" if card else f"#{callback_data.target_id}"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📦 Arxivlab o‘chirish (userlarda qolsin)",
                    callback_data=AdminCb(
                        owner_id=callback.from_user.id, section="cards", action="delete_exec", target_id=callback_data.target_id, extra="archive"
                    ).pack(),
                )
            ],
            [
                InlineKeyboardButton(
                    text="🪙 To‘liq o‘chirish + Coin kompensatsiya",
                    callback_data=AdminCb(
                        owner_id=callback.from_user.id, section="cards", action="delete_exec", target_id=callback_data.target_id, extra="refund"
                    ).pack(),
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ BEKOR (ro‘yxat)",
                    callback_data=admin_nav.back_callback(callback.from_user.id),
                )
            ],
        ]
    )
    await edit_or_answer(
        callback,
        f"🗑 <b>KARTANI O‘CHIRISH: {esc(title)}</b>\n\nMavjud egalardagi nusxalar bilan qanday yo‘l tutamiz?",
        reply_markup=kb,
    )


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "delete_exec")))
async def cb_admin_card_delete_exec(callback: CallbackQuery, callback_data: AdminCb) -> None:
    mode = callback_data.extra or "archive"
    async with get_session() as session:
        affected = await CardService.soft_delete_card(session, callback_data.target_id, migration_mode=mode)
        await AdminService.log_action(
            session, callback.from_user.id, "soft_delete_card", "card", str(callback_data.target_id), {"mode": mode, "affected_copies": affected}
        )
        await session.commit()
    await callback.answer(f"✅ Karta o‘chirildi ({mode}).", show_alert=True)
    await edit_or_answer(
        callback,
        f"✅ Karta o‘chirildi (rejim: <b>{esc(mode)}</b>).\nO‘chirishni davom ettirish uchun ro‘yxatga qayting 👇",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📋 Ro‘yxatga qaytish", callback_data=admin_nav.back_callback(callback.from_user.id))],
                [InlineKeyboardButton(text="🎴 Kartalar menyusi", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="cards", act="v").pack())],
            ]
        ),
    )


async def _extract_image(message: Message):
    if message.photo:
        file_id = message.photo[-1].file_id
        return file_id, file_id, None
    if message.document is not None:
        return None, None, "⚠️ Rasmni <b>fayl</b> emas, oddiy <b>foto</b> sifatida yuboring (yoki to‘g‘ri havola yozing)."
    if message.text:
        ok, err = await validate_image_url(message.text)
        if ok:
            return message.text.strip(), None, None
        return None, None, err
    return None, None, ERR_FORMAT


def _clean_name(raw: str) -> str:
    return " ".join((raw or "").split())


def _media_type_pick_kb(owner_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for i in range(0, len(MEDIA_TYPES), 3):
        builder.row(
            *[
                InlineKeyboardButton(
                    text=media_type_button(mt),
                    callback_data=AdminCb(owner_id=owner_id, section="cards", action="add_mtype", extra=mt).pack(),
                )
                for mt in MEDIA_TYPES[i : i + 3]
            ]
        )
    builder.row(
        InlineKeyboardButton(text="❌ BEKOR", callback_data=AdmV2Cb(owner_id=owner_id, sec="cards", act="v").pack())
    )
    return builder.as_markup()


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_start")))
async def cb_admin_add_card_start(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, "cards"):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminStates.add_card_media_type)
    await edit_or_answer(
        callback,
        "➕ <b>YANGI KARTA QO‘SHISH</b>\n\n"
        "1/6: Avval <b>media turini</b> tanlang:",
        reply_markup=_media_type_pick_kb(callback.from_user.id),
    )


@router.message(AdminStates.add_card_character, NotCommandFilter())
async def fsm_add_card_char(message: Message, state: FSMContext) -> None:
    name = _clean_name(message.text or "")
    if not name or len(name) > 128:
        await message.answer("⚠️ Personaj ismini matn bilan yozing (1–128 belgi).")
        return
    await state.update_data(character_name=name)
    data = await state.get_data()
    async with get_session() as session:
        prof = await CardService.find_character_profile(
            session,
            data.get("anime_name", ""),
            name,
            data.get("media_type", "Anime"),
        )
    # Boshqa ismli kartaning (noto'g'ri alias orqali topilgan) ma'lumoti olinmaydi
    if prof and not same_character(prof.get("character_name"), name):
        prof = None
    remote_prof = None
    if supports_remote_profile(data.get("media_type", "Anime")) and (
        not prof or not prof.get("description") or not prof.get("aliases")
    ):
        remote_prof = await find_profile_any(data.get("media_type", "Anime"), data.get("anime_name", ""), name)
    if prof or remote_prof:
        aliases: list[str] = []
        for raw in [
            *(prof.get("aliases") or [] if prof else []),
            *(remote_prof.get("aliases") or [] if remote_prof else []),
        ]:
            alias = " ".join(str(raw or "").split())[:64]
            if alias and alias.casefold() not in {value.casefold() for value in aliases}:
                aliases.append(alias)
        description = str((prof or {}).get("description") or "").strip()
        if not description and remote_prof:
            description = str(remote_prof.get("description") or "").strip()[:1000]
        character_name = name  # admin yozgan ism hech qachon almashtirilmaydi
        metadata_json = {"description": description} if description else {}
        if remote_prof and not prof and remote_prof.get("source"):
            metadata_json["profile_source"] = remote_prof["source"]
        await state.update_data(
            character_name=character_name[:128],
            has_description=bool(description),
            has_aliases=bool(aliases),
            desc_done=False,
            alias_done=False,
            metadata_json=metadata_json,
            aliases=aliases[:20],
        )
    else:
        await state.update_data(
            has_description=False,
            has_aliases=False,
            desc_done=False,
            alias_done=False,
            metadata_json={},
            aliases=[],
        )
    await _next_profile_step(message, state, message.from_user.id)


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_mtype")))
async def cb_admin_add_card_mtype(callback: CallbackQuery, callback_data: AdminCb, state: FSMContext) -> None:
    mtype = callback_data.extra if callback_data.extra in MEDIA_TYPES else "Anime"
    await state.update_data(media_type=mtype)
    if is_rankless(mtype):  # Futbol/Mashina: media nomi yo'q — to'g'ridan-to'g'ri personaj ismi
        await state.update_data(
            anime_name="", has_description=False, has_aliases=False, desc_done=False, alias_done=False,
            metadata_json={}, aliases=[],
        )
        await state.set_state(AdminStates.add_card_character)
        await edit_or_answer(
            callback,
            f"✅ Tur: <b>{esc(mtype)}</b> · rank, narx va media nomi yo‘q\n\n"
            f"3/6: <b>{'Futbolchi' if mtype == 'Football' else 'Mashina'} nomini</b> yozing:",
        )
        return
    await state.set_state(AdminStates.add_card_anime)
    await edit_or_answer(
        callback,
        f"✅ Media turi: <b>{esc(mtype)}</b>\n\n"
        f"2/6: <b>{esc(mtype)} nomini</b> yozing (masalan: <code>Jujutsu Kaisen</code>):",
    )


def _skip_kb(owner_id: int, action: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(
            text="⏭ O‘tkazib yuborish",
            callback_data=AdminCb(owner_id=owner_id, section="cards", action=action).pack(),
        )]]
    )


async def _next_profile_step(target, state: FSMContext, owner_id: int) -> None:
    """Personaj ma'lumoti/aliasi allaqachon bor bo'lsa — qayta SO'RAMAYDI. Faqat yo'qini so'raydi."""
    data = await state.get_data()
    msg = target.message if isinstance(target, CallbackQuery) else target
    if not data.get("has_description") and not data.get("desc_done"):
        await state.set_state(AdminStates.add_card_meta)
        await msg.answer(
            "4/6: <b>Personaj haqida ma’lumot</b> yozing (bu personajda hali yo‘q):\n"
            "<i>Qisqacha tavsif yozing yoki O‘tkazib yuborish tugmasini bosing.</i>",
            reply_markup=_skip_kb(owner_id, "add_meta_skip"),
        )
        return
    if not data.get("has_aliases") and not data.get("alias_done"):
        await state.set_state(AdminStates.add_card_alias)
        await msg.answer(
            "5/6: <b>Aliaslar</b> (boshqa nomlari) — vergul bilan yozing (bu personajda hali yo‘q):\n"
            "Masalan: <code>Gojo, Satoru, Satoru Gojo</code>",
            reply_markup=_skip_kb(owner_id, "add_alias_skip"),
        )
        return
    await _proceed_to_rarity_pick(target, state, owner_id)


@router.message(AdminStates.add_card_anime, NotCommandFilter())
async def fsm_add_card_anime(message: Message, state: FSMContext) -> None:
    anime = _clean_name(message.text or "")
    if not anime or len(anime) > 128:
        await message.answer("⚠️ Media nomini matn bilan yozing (1–128 belgi).")
        return
    data = await state.get_data()
    await state.update_data(
        anime_name=anime,
        has_description=False,
        has_aliases=False,
        desc_done=False,
        alias_done=False,
        metadata_json={},
        aliases=[],
    )
    await state.set_state(AdminStates.add_card_character)
    await message.answer(
        f"✅ Media: <b>{esc(data.get('media_type') or 'Anime')}</b> · <b>{esc(anime)}</b>\n\n"
        "3/6: <b>Personaj ismini</b> yozing:",
    )


async def _proceed_to_rarity_pick(target, state: FSMContext, owner_id: int) -> None:
    data = await state.get_data()
    anime = data.get("anime_name", "")
    char_name = data.get("character_name", "")
    if is_rankless(data.get("media_type")):
        # Futbol/Mashina: rank ham, narx ham yo'q — to'g'ridan-to'g'ri rasm bosqichiga o'tamiz
        meta = get_rarity_meta(data["media_type"])
        await state.update_data(
            event_category_id=None, event_name=None, rarity=meta.name,
            rank_base_value=0, rank_drop_limit=1, rank_emoji=meta.emoji,
        )
        await state.set_state(AdminStates.add_card_image)
        msg = target.message if isinstance(target, CallbackQuery) else target
        await msg.answer(
            f"✅ Tur: {meta.emoji} <b>{esc(meta.name)}</b> · rank va narx yo‘q (guruhga tushmaydi)\n\n"
            "<b>Bitta yoki bir nechta karta rasmini</b> yuboring:\n"
            "• Bir nechta foto yuborsangiz, har biri alohida karta bo‘ladi\n"
            "• Telegram’da <b>foto</b> sifatida, yoki to‘g‘ri havola: <code>https://...jpg</code>"
        )
        return
    await state.set_state(AdminStates.add_card_rarity)
    from services.event_type_service import EventTypeService

    async with get_session() as session:
        ranks = await GameplayService.get_rank_definitions(session)
        cfg = await SettingsService.get_rarity_config(session)
        _has_events = bool(await EventTypeService.list_all(session, only_active=True))
        anime_exists = (
            await session.execute(
                select(Card.id).where(func.lower(func.trim(Card.anime_name)) == anime.lower(), Card.is_deleted.is_(False)).limit(1)
            )
        ).first()
        char_exists = (
            await session.execute(
                select(Card.id)
                .where(
                    func.lower(func.trim(Card.anime_name)) == anime.lower(),
                    func.lower(func.trim(Card.character_name)) == char_name.lower(),
                    Card.is_deleted.is_(False),
                )
                .limit(1)
            )
        ).first()
    hint = ""
    if char_exists:
        hint = "\nℹ️ Bu personaj shu bo‘limda allaqachon bor — yangi variant qo‘shiladi.\n"
    elif anime_exists:
        hint = "\nℹ️ Bu media bo‘limi mavjud — personaj shu bo‘limga qo‘shiladi.\n"

    builder = InlineKeyboardBuilder()
    for idx, r in enumerate(ranks):
        r_name = str(r["name"])
        r_emoji = str(r.get("emoji", "⭐"))
        r_drops = int(cfg.get(r_name, {}).get("drops", r.get("drop_limit", 1)))
        builder.row(
            InlineKeyboardButton(
                text=f"{r_emoji} {r_name} · {r.get('drop_probability', 0)}% · {r_drops} drop",
                callback_data=AdminCb(owner_id=owner_id, section="cards", action="add_rarity", extra=str(idx)).pack(),
            )
        )
    if _has_events:
        builder.row(
            InlineKeyboardButton(
                text="🎯 EVENT (event kartasi)",
                callback_data=AdminCb(owner_id=owner_id, section="cards", action="add_evt").pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(text="❌ BEKOR", callback_data=AdmV2Cb(owner_id=owner_id, sec="cards", act="v").pack())
    )
    text = (
        f"✅ {esc(char_name)}{' · ' + esc(anime) if anime else ''} ({esc(data.get('media_type', 'Anime'))})\n{hint}\n"
        "Oxirgi qadamlar: <b>Rankni</b> tanlang (yoki 🎯 EVENT), keyin rasm yuboring:"
    )
    if isinstance(target, CallbackQuery):
        await edit_or_answer(target, text, reply_markup=builder.as_markup())
    else:
        await target.answer(text, reply_markup=builder.as_markup())


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_meta_skip")))
async def cb_admin_add_meta_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(desc_done=True)
    await callback.answer()
    await _next_profile_step(callback, state, callback.from_user.id)


@router.message(AdminStates.add_card_meta, NotCommandFilter())
async def fsm_add_card_meta(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    await state.update_data(metadata_json={"description": raw} if raw else {}, desc_done=True)
    await _next_profile_step(message, state, message.from_user.id)


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_alias_skip")))
async def cb_admin_add_alias_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(alias_done=True)
    await callback.answer()
    await _next_profile_step(callback, state, callback.from_user.id)


@router.message(AdminStates.add_card_alias, NotCommandFilter())
async def fsm_add_card_alias(message: Message, state: FSMContext) -> None:
    aliases = []
    for a in (message.text or "").replace("\n", ",").split(","):
        a = _clean_name(a)
        if a and a.lower() not in {x.lower() for x in aliases}:
            aliases.append(a[:64])
    await state.update_data(aliases=aliases[:15], alias_done=True)
    await _next_profile_step(message, state, message.from_user.id)


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_same")))
async def cb_admin_add_same_character(callback: CallbackQuery, callback_data: AdminCb, state: FSMContext) -> None:
    """Shu personajning yana bir varianti (boshqa rank/rasm) — ism, media va ma'lumot qayta so'ralmaydi."""
    if not callback_data.extra.isdigit():
        await callback.answer("Karta topilmadi.", show_alert=True)
        return
    async with get_session() as session:
        card = await session.get(Card, int(callback_data.extra))
    if card is None:
        await callback.answer("Karta topilmadi.", show_alert=True)
        return
    await state.clear()
    await state.update_data(
        character_name=card.character_name, anime_name=card.anime_name, media_type=card.media_type,
        has_description=True, has_aliases=True, desc_done=True, alias_done=True,
        metadata_json={}, aliases=[],
    )
    await callback.answer()
    await _proceed_to_rarity_pick(callback, state, callback.from_user.id)


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action.in_({"add_evt", "add_evpick"}))))
async def cb_admin_add_card_event(callback: CallbackQuery, callback_data: AdminCb, state: FSMContext) -> None:
    """Karta qo'shishda rank o'rniga EVENT turini tanlash."""
    from services.event_type_service import EventTypeService

    data = await state.get_data()
    if "character_name" not in data or "anime_name" not in data:
        await callback.answer("Jarayon eskirgan. Qaytadan boshlang.", show_alert=True)
        return
    owner_id = callback.from_user.id
    async with get_session() as session:
        cats = await EventTypeService.list_all(session, only_active=True)
        ranks = await GameplayService.get_rank_definitions(session)
    if callback_data.action == "add_evt":
        b = InlineKeyboardBuilder()
        for c in cats:
            b.row(InlineKeyboardButton(
                text=f"{c.emoji} {c.name} · 💎 {c.value:,}"[:60],
                callback_data=AdminCb(owner_id=owner_id, section="cards", action="add_evpick", extra=str(c.id)).pack(),
            ))
        b.row(InlineKeyboardButton(text="⬅️ Ranklarga qaytish", callback_data=AdminCb(owner_id=owner_id, section="cards", action="add_back").pack()))
        await edit_or_answer(callback, "🎯 <b>EVENT TURINI TANLANG</b>\n\nKarta shu event kartasi bo‘ladi (guruhga tushmaydi, event orqali beriladi):",
                             reply_markup=b.as_markup())
        return
    cat = next((c for c in cats if str(c.id) == callback_data.extra), None)
    if cat is None or not ranks:
        await callback.answer("Event turi topilmadi.", show_alert=True)
        return
    from utils.constants import EVENT_RARITY

    await state.update_data(
        rarity=EVENT_RARITY, rank_base_value=int(cat.value), rank_drop_limit=1,
        rank_emoji=cat.emoji, event_category_id=int(cat.id), event_name=cat.name,
    )
    await state.set_state(AdminStates.add_card_image)
    await edit_or_answer(
        callback,
        f"✅ Tur: {cat.emoji} <b>EVENT · {esc(cat.name)}</b> · 💎 Qiymat: <b>{cat.value:,}</b>\n\n"
        "<b>Bitta yoki bir nechta karta rasmini</b> yuboring:\n"
        "• Bir nechta foto yuborsangiz, har biri alohida karta bo‘ladi\n"
        "• Telegram’da <b>foto</b> sifatida, yoki\n"
        "• to‘g‘ri havola: <code>https://...jpg</code> / png / webp",
    )


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_back")))
async def cb_admin_add_card_back(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(event_category_id=None, event_name=None)
    await _proceed_to_rarity_pick(callback, state, callback.from_user.id)


@router.callback_query(AdminCb.filter((F.section == "cards") & (F.action == "add_rarity")))
async def cb_admin_add_card_rarity(callback: CallbackQuery, callback_data: AdminCb, state: FSMContext) -> None:
    data = await state.get_data()
    if "character_name" not in data or "anime_name" not in data:
        await callback.answer("Jarayon eskirgan. Qaytadan boshlang.", show_alert=True)
        return
    async with get_session() as session:
        ranks = await GameplayService.get_rank_definitions(session)
    rank_obj = None
    if callback_data.extra.isdigit() and 0 <= int(callback_data.extra) < len(ranks):
        rank_obj = ranks[int(callback_data.extra)]
    else:
        rank_obj = next((r for r in ranks if str(r["name"]) == callback_data.extra), None)
    if rank_obj is None:
        await callback.answer("Rank topilmadi.", show_alert=True)
        return

    rarity = str(rank_obj["name"])
    await state.update_data(
        event_category_id=None,
        event_name=None,
        rarity=rarity,
        rank_base_value=int(rank_obj.get("base_value", 1000)),
        rank_drop_limit=int(rank_obj.get("drop_limit", 1)),
        rank_emoji=str(rank_obj.get("emoji", "⭐")),
    )
    await state.set_state(AdminStates.add_card_image)
    await edit_or_answer(
        callback,
        f"✅ Rank: {rank_obj.get('emoji', '⭐')} <b>{esc(rarity)}</b> · 🔁 Tashlash soni: <b>{rank_obj.get('drop_limit', 1)}</b> ta\n\n"
        "<b>Bitta yoki bir nechta karta rasmini</b> yuboring:\n"
        "• Bir nechta foto yuborsangiz, har biri alohida karta bo‘ladi\n"
        "• Telegram’da <b>foto</b> sifatida, yoki\n"
        "• to‘g‘ri havola: <code>https://...jpg</code> / png / webp",
    )


async def _create_manual_cards(message: Message, state: FSMContext, data: dict, items: list[tuple[str, str | None]]) -> None:
    await state.clear()
    created: list[Card] = []
    duplicates = 0

    async with get_session() as session:
        cfg_all = await SettingsService.get_rarity_config(session)
        r_cfg = cfg_all.get(data["rarity"], {})
        base_val = int(r_cfg.get("value", data.get("rank_base_value", 1000)))
        drop_lim = int(r_cfg.get("drops", data.get("rank_drop_limit", 1)))
        if is_rankless(data.get("media_type")):
            base_val, drop_lim = 0, 1

        for image_ref, file_id in items:
            existing = (
                await session.execute(
                    select(Card.id).where(
                        Card.is_deleted.is_(False),
                        or_(Card.image == image_ref, Card.image_file_id == file_id if file_id else False),
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if existing is not None:
                duplicates += 1
                continue

            card = await CardService.create_card(
                session=session,
                character_name=data["character_name"],
                anime_name=data["anime_name"],
                image=image_ref,
                rarity=data["rarity"],
                base_value=base_val,
                drop_limit=drop_lim,
                media_type=data.get("media_type", "Anime"),
                aliases=data.get("aliases") or [],
                metadata_json=data.get("metadata_json") or {},
                auto_fill_profile=True,
            )
            if file_id:
                card.image_file_id = file_id
            if data.get("event_category_id"):
                card.event_category_id = int(data["event_category_id"])
                card.rarity = "Event"
                card.metadata_json = {
                    **(card.metadata_json or {}),
                    "sale_value": int(data.get("rank_base_value", base_val)),
                    "event_name": data.get("event_name"),
                    "event_emoji": data.get("rank_emoji", "🎯"),
                }
                card.is_event_card = True
                card.drop_weight = 0
                card.base_value = int(data.get("rank_base_value", base_val))
            await AuctionWishlistService.record_history(
                session, card.id, "created", details={"admin_tg_id": message.from_user.id}
            )
            await AdminService.log_action(
                session,
                message.from_user.id,
                "create_card",
                "card",
                str(card.id),
                {
                    "code": card.card_code,
                    "character": card.character_name,
                    "rarity": f"Event: {data['event_name']}" if data.get("event_category_id") else card.rarity,
                    "media_type": card.media_type,
                    "card_id": card.id,
                },
            )
            created.append(card)

        await session.commit()

    base_kb = admin_v2_cards_menu_kb(message.from_user.id)
    if created:
        first = created[0]
        count_text = f"<b>{len(created)} ta karta qo‘shildi!</b>" if len(created) > 1 else "<b>Yangi karta qo‘shildi!</b>"
        text = f"✅ {count_text}\n\n{format_card_block(first, show_status=True)}"
        quick = [
            InlineKeyboardButton(
                text="➕ Yana shu personaj (boshqa rank)",
                callback_data=AdminCb(owner_id=message.from_user.id, section="cards", action="add_same", extra=str(first.id)).pack(),
            ),
            InlineKeyboardButton(
                text="➕ Yangi karta",
                callback_data=AdminCb(owner_id=message.from_user.id, section="cards", action="add_start").pack(),
            ),
        ]
        kb = InlineKeyboardMarkup(inline_keyboard=[quick] + list(base_kb.inline_keyboard))
        try:
            await send_card_message(message.bot, message.chat.id, first, text, kb)
        except Exception:
            await message.answer(text, reply_markup=kb)
    else:
        await message.answer(
            "⚠️ <b>Hech qanday karta qo‘shilmadi.</b>\nYuborilgan rasm bazada allaqachon mavjud.",
            reply_markup=base_kb,
        )

    if duplicates:
        await message.answer(f"♻️ {duplicates} ta takroriy rasm o‘tkazildi.")


@router.message(AdminStates.add_card_image, NotCommandFilter())
async def fsm_add_card_image(message: Message, state: FSMContext) -> None:
    image_ref, file_id, err = await _extract_image(message)
    if err:
        await message.answer(err)
        return
    data = await state.get_data()
    if not all(k in data for k in ("character_name", "anime_name", "rarity")):
        await state.clear()
        await message.answer("⚠️ Jarayon eskirgan.", reply_markup=admin_v2_cards_menu_kb(message.from_user.id))
        return
    media_group_id = getattr(message, "media_group_id", None)
    if media_group_id:
        batch = _CARD_IMAGE_ALBUMS.setdefault(
            message.from_user.id,
            {"group": media_group_id, "items": [], "data": data, "chat_id": message.chat.id, "task": None},
        )
        if batch["group"] != media_group_id:
            batch = _CARD_IMAGE_ALBUMS[message.from_user.id] = {
                "group": media_group_id, "items": [], "data": data, "chat_id": message.chat.id, "task": None
            }
        if not any(ref == image_ref for ref, _fid in batch["items"]):
            batch["items"].append((image_ref, file_id))

        async def _flush_album() -> None:
            await asyncio.sleep(1.2)
            pending = _CARD_IMAGE_ALBUMS.pop(message.from_user.id, None)
            if not pending or pending["task"] is not asyncio.current_task():
                return
            await _create_manual_cards(message, state, pending["data"], pending["items"])

        old_task = batch.get("task")
        if old_task:
            old_task.cancel()
        batch["task"] = asyncio.create_task(_flush_album())
        return

    await _create_manual_cards(message, state, data, [(image_ref, file_id)])
