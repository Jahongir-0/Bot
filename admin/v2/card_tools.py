"""Karta oynasidagi qo'shimcha qulayliklar: oldingi/keyingi karta, kanalni yangilash, AniList'dan yangilash."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select

from admin.filters import IsAdminFilter
from admin.v2.cards import cb_v2_card_detail
from admin.v2.common import _deny_if_no_perm
from database.session import get_session
from models.card import Card
from services.admin_service import AdminService
from services.anilist_search import build_profile, search_characters
from services.card_channel_service import mark_dirty
from services.card_service import CardService
from utils.callback_data import AdmV2Cb
from utils.formatting import esc

router = Router(name="v2_card_tools")
router.callback_query.filter(IsAdminFilter())


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "nbr")))
async def cb_card_neighbour(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    """ext: «prev» yangiroq karta, «next» eskiroq karta."""
    newer = callback_data.ext == "prev"
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        stmt = select(Card.id).where(Card.is_deleted.is_(card.is_deleted))
        stmt = stmt.where(Card.id > card.id).order_by(Card.id.asc()) if newer else stmt.where(Card.id < card.id).order_by(Card.id.desc())
        neighbour = (await session.execute(stmt.limit(1))).scalar_one_or_none()
    if neighbour is None:
        await callback.answer("Bu yo‘nalishda boshqa karta yo‘q.")
        return
    target = callback_data.model_copy(update={"act": "card_det", "tid": neighbour, "ext": "", "p": 1})
    await cb_v2_card_detail(callback, target, admin_perms)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "chsync")))
async def cb_card_channel_sync(callback: CallbackQuery, callback_data: AdmV2Cb, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    mark_dirty(callback_data.tid)
    await callback.answer("📢 Kanal posti bir necha soniyada yangilanadi.", show_alert=True)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "ani_ref")))
async def cb_card_anilist_preview(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    """AniList'dagi ma'lumotni avval ko'rsatadi; admin tasdiqlamaguncha hech narsa o'zgarmaydi."""
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
    if card is None:
        await callback.answer("Karta topilmadi.", show_alert=True)
        return
    await callback.answer("⏳ AniList’dan olinmoqda...")
    wanted = set(card.character_name.casefold().split())
    found = await search_characters(card.character_name, card.anime_name)
    item = next((i for i in found if set(i["name"].casefold().split()) == wanted), None)
    if item is None:
        await callback.message.answer(
            f"🔍 AniList’da <b>{esc(card.character_name)}</b> ({esc(card.anime_name)}) aniq topilmadi. "
            "Ism va asar nomini tekshiring."
        )
        return
    profile = await build_profile(item["node"], item["name"])
    await state.update_data(ani_card=card.id, ani_profile=profile)
    owner = callback.from_user.id
    description = profile["description"] or "(o‘zbekcha tarjima olinmadi — tavsif o‘zgarmaydi)"
    await callback.message.answer(
        f"🔄 <b>{esc(card.character_name)}</b> — AniList ma’lumoti\n\n"
        f"📝 {esc(description[:900])}\n\n"
        f"🏷 {esc(', '.join(profile['aliases'][:12]) or 'alias yo‘q')}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Qo‘llash", callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="ani_ok", tid=card.id).pack()),
            InlineKeyboardButton(text="❌ Bekor", callback_data=AdmV2Cb(owner_id=owner, sec="cards", act="card_det", tid=card.id).pack()),
        ]]),
    )


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "ani_ok")))
async def cb_card_anilist_apply(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "cards"):
        return
    data = await state.get_data()
    profile = data.get("ani_profile")
    if not profile or data.get("ani_card") != callback_data.tid:
        await callback.answer("Ko‘rib chiqish eskirgan, qaytadan bosing.", show_alert=True)
        return
    async with get_session() as session:
        card = await session.get(Card, callback_data.tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        aliases = list(dict.fromkeys([*(card.aliases or []), *profile["aliases"]]))
        await CardService.apply_shared_profile(
            session, card, description=profile["description"] or None, aliases=aliases
        )
        card.metadata_json = {**(card.metadata_json or {}), "profile_facts": profile["facts"],
                              "profile_source": profile["source"]}
        await AdminService.log_action(
            session, callback.from_user.id, "edit_card", "card", str(card.id), {"field": "anilist", "card_id": card.id}
        )
        await session.commit()
    await state.update_data(ani_card=None, ani_profile=None)
    await callback.answer("✅ Yangilandi")
    await cb_v2_card_detail(callback, callback_data.model_copy(update={"act": "card_det"}), admin_perms)
