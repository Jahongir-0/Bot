"""⚡ Tez qo'shish: rasm + ism -> AniList -> rank tugmasi. Ketma-ket ko'p rasm yuborish mumkin."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

from admin.filters import IsAdminFilter, has_admin_perm
from database.session import get_session
from models.card import Card
from services.admin_service import AdminService
from services.anilist_search import build_profile, parse_caption, search_characters, suggest_rank_index
from services.auction_wishlist_service import AuctionWishlistService
from services.card_service import CardService
from services.external_lookup import build_external_profile, provider_for_hint, search_external, search_footballers
from services.gameplay_service import GameplayService
from services.settings_service import SettingsService
from utils.callback_data import AdmV2Cb
from utils.constants import get_rarity_meta, is_eternal, is_rankless, rankless_name
from utils.formatting import esc
from utils.tg_helpers import NotCommandFilter, edit_or_answer

logger = logging.getLogger(__name__)
router = Router(name="v2_quick_add")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

QUEUE_LIMIT = 30
_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)  # albom rasmlari bir vaqtda keladi


class QuickAdd(StatesGroup):
    active = State()


def _cb(owner: int, act: str, ext: str = "") -> str:
    return AdmV2Cb(owner_id=owner, sec="cards", act=act, ext=ext).pack()


async def _ranks(session) -> list[dict]:
    """Oddiy ranklar. Eternal (maxfiy sovrin darajasi) tez qo'shishda taklif qilinmaydi."""
    return [r for r in await GameplayService.get_rank_definitions(session) if not is_eternal(r["name"])]


def _done_row(owner: int) -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton(text="✅ Tugatish", callback_data=_cb(owner, "qdone"))]


def _wait_kb(owner: int, has_current: bool = False) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="⏭ Bu rasmni o‘tkazish", callback_data=_cb(owner, "qskip"))]] if has_current else []
    return InlineKeyboardMarkup(inline_keyboard=rows + [_done_row(owner)])


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "quick")))
async def cb_quick_start(callback: CallbackQuery, state: FSMContext, admin_perms: set | None = None) -> None:
    if not has_admin_perm(callback.from_user, admin_perms, "cards"):
        await callback.answer("⛔ Ruxsatingiz yo‘q.", show_alert=True)
        return
    await state.clear()
    await state.set_state(QuickAdd.active)
    await state.update_data(queue=[], current=None, seq=0, added=0)
    await edit_or_answer(
        callback,
        "⚡ <b>TEZ QO‘SHISH</b>\n\n"
        "Rasm yuboring, izohiga personaj ismini yozing:\n"
        "<code>Gojo Satoru</code>\n"
        "yoki aniqroq: <code>Gojo Satoru | Jujutsu Kaisen</code>\n"
        "⚽ Futbolchi: <code>Lionel Messi | futbol</code>\n"
        "🏎 Mashina: <code>Toyota Supra | mashina</code>\n\n"
        "Bir nechta rasmni birdan yuborsangiz, navbat bilan so‘raladi.",
        reply_markup=_wait_kb(callback.from_user.id),
    )


async def _next(message: Message, owner: int, state: FSMContext) -> None:
    """Navbatdagi rasmni ishlashni boshlaydi (joriysi bo'lmasa)."""
    async with _locks[owner]:
        data = await state.get_data()
        if data.get("current") or not data.get("queue"):
            return
        queue = list(data["queue"])
        item = queue.pop(0)
        current = {**item, "seq": int(data.get("seq", 0)) + 1}
        await state.update_data(queue=queue, current=current, seq=current["seq"])
    name, anime, _rank = parse_caption(current.get("caption", ""))
    if not name:
        await message.answer_photo(current["file_id"], caption="✍️ Bu rasmdagi personaj ismini yozing.", reply_markup=_wait_kb(owner, True))
        return
    await _search(message, owner, state, name, anime)


async def _search(message: Message, owner: int, state: FSMContext, name: str, anime: str) -> None:
    current = (await state.get_data()).get("current")
    if not current:
        return
    provider = provider_for_hint(anime)
    if provider:
        found = await search_external(provider, name)
    else:
        found = await search_characters(name, anime)
        if not found and not anime:
            found = await search_footballers(name)  # AniList'da yo'q ism futbolchi bo'lishi mumkin
    # Kutish paytida rasm o'tkazib yuborilgan yoki rejim yopilgan bo'lishi mumkin
    data = await state.get_data()
    if (data.get("current") or {}).get("seq") != current["seq"]:
        return
    current = {**current, "name": name, "anime": anime, "found": found, "profile": None}
    await state.update_data(current=current)
    if not found:
        await message.answer(
            f"🔍 <b>{esc(name)}</b> topilmadi. Ismni boshqacha yozing: <code>Ism | Anime</code>\n"
            "Futbolchi: <code>Ism | futbol</code>, mashina: <code>Toyota Supra | mashina</code>.\n"
            "Topilmasa, «Qo‘lda qo‘shish»dan foydalaning.",
            reply_markup=_wait_kb(owner, True),
        )
        return
    await _show_candidates(message, owner, current)


async def _show_candidates(message: Message, owner: int, current: dict) -> None:
    b = InlineKeyboardBuilder()
    for index, item in enumerate(current["found"]):
        title = item["titles"][0]
        b.row(InlineKeyboardButton(
            text=f"{item['name']} · {title}"[:60],
            callback_data=_cb(owner, "qpick", f"{current['seq']}_{index}"),
        ))
    b.row(InlineKeyboardButton(text="⏭ Rasmni o‘tkazish", callback_data=_cb(owner, "qskip")), *_done_row(owner))
    await message.answer_photo(current["file_id"], caption="👇 Qaysi personaj? (yoki ismni qayta yozing)", reply_markup=b.as_markup())


@router.message(QuickAdd.active, F.photo)
async def msg_quick_photo(message: Message, state: FSMContext) -> None:
    owner = message.from_user.id
    async with _locks[owner]:
        data = await state.get_data()
        queue = list(data.get("queue") or [])
        if len(queue) >= QUEUE_LIMIT:
            await message.answer(f"⚠️ Navbatda {QUEUE_LIMIT} ta rasm bor. Avval ularni yakunlang.")
            return
        queue.append({"file_id": message.photo[-1].file_id, "caption": message.caption or ""})
        await state.update_data(queue=queue)
    await _next(message, owner, state)


@router.message(QuickAdd.active, F.document)
async def msg_quick_document(message: Message) -> None:
    await message.answer("⚠️ Rasmni <b>fayl</b> emas, oddiy <b>foto</b> sifatida yuboring.")


@router.message(QuickAdd.active, F.text, NotCommandFilter())
async def msg_quick_text(message: Message, state: FSMContext) -> None:
    owner = message.from_user.id
    if not (await state.get_data()).get("current"):
        await message.answer("📷 Avval rasm yuboring.", reply_markup=_wait_kb(owner))
        return
    current = (await state.get_data()).get("current") or {}
    if current.get("awaiting_desc") and current.get("profile"):
        text = " ".join(message.text.split())[:1000]
        profile = {**current["profile"], "description": text, "language": "uz"}
        await state.update_data(current={**current, "profile": profile, "awaiting_desc": False})
        await message.answer("✅ Tavsif saqlandi. Endi rankni tanlang.")
        return
    name, anime, _rank = parse_caption(message.text)
    if name:
        await _search(message, owner, state, name, anime)


def _current_for(data: dict, ext: str) -> tuple[dict | None, int]:
    """Eski xabardagi tugma yangi rasmga qo'llanib ketmasin."""
    seq, _, index = str(ext).partition("_")
    current = data.get("current")
    if not current or not seq.isdigit() or not index.isdigit() or current.get("seq") != int(seq):
        return None, 0
    return current, int(index)


@router.callback_query(QuickAdd.active, AdmV2Cb.filter((F.sec == "cards") & (F.act == "qpick")))
async def cb_quick_pick(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext) -> None:
    current, index = _current_for(await state.get_data(), callback_data.ext)
    if current is None or index >= len(current.get("found") or []):
        await callback.answer("Bu tugma eskirgan.", show_alert=True)
        return
    await callback.answer("⏳ Ma’lumot olinmoqda...")
    item = current["found"][index]
    if item.get("provider"):
        profile = await build_external_profile(item)
    else:
        profile = await build_profile(item["node"], item["name"])
    async with get_session() as session:
        ranks = await _ranks(session)
        anime = "" if is_rankless(item["media_type"]) else item["titles"][0]  # Futbol/Mashinada media nomi yo'q
        for title in ([] if not anime else item["titles"]):  # bazadagi mavjud asar nomi ustun
            row = (await session.execute(
                select(Card.anime_name).where(func.lower(Card.anime_name) == title.lower()).limit(1)
            )).first()
            if row:
                anime = row[0]
                break
        have = (await session.execute(
            select(Card.rarity).where(
                func.lower(Card.character_name) == profile["character_name"].lower(),
                func.lower(Card.anime_name) == anime.lower(),
                Card.is_deleted.is_(False),
            )
        )).scalars().all()
    if ((await state.get_data()).get("current") or {}).get("seq") != current["seq"]:
        return
    current = {**current, "profile": profile, "anime_name": anime, "media_type": item["media_type"],
               "awaiting_desc": not profile["description"]}
    await state.update_data(current=current)

    rankless = is_rankless(item["media_type"])  # Futbol/Mashina: rank ham narx ham yo'q
    best = suggest_rank_index(item["favourites"], len(ranks))
    b = InlineKeyboardBuilder()
    if rankless:
        meta = get_rarity_meta(item["media_type"])
        b.add(InlineKeyboardButton(
            text=f"✅ Saqlash ({meta.emoji} {meta.name})",
            callback_data=_cb(callback.from_user.id, "qrank", f"{current['seq']}_0"),
        ))
    else:
        for i, rank in enumerate(ranks):
            mark = " 👈" if i == best else ""
            b.add(InlineKeyboardButton(
                text=f"{rank.get('emoji', '⭐')} {rank['name']}{mark}",
                callback_data=_cb(callback.from_user.id, "qrank", f"{current['seq']}_{i}"),
            ))
    b.adjust(1 if rankless else 2)
    b.row(
        InlineKeyboardButton(text="🔁 Boshqa personaj", callback_data=_cb(callback.from_user.id, "qback")),
        InlineKeyboardButton(text="⏭ O‘tkazish", callback_data=_cb(callback.from_user.id, "qskip")),
    )
    b.row(*_done_row(callback.from_user.id))
    desc = profile["description"] or (
        "⚠️ Ma’lumot topilmadi yoki tarjima bo‘lmadi.\n"
        "✍️ Personaj haqida qisqacha tavsifni matn bilan yuboring (yoki rankni tanlab, tavsifsiz saqlang)."
    )
    text = (
        f"🎴 <b>{esc(profile['character_name'])}</b>\n"
        f"🎬 {esc(item['media_type']) if not anime else esc(anime) + ' · ' + esc(item['media_type'])}\n"
        + (f"🌐 {esc(profile['source'])}" if item.get("provider") else f"❤️ AniList: {item['favourites']:,}")
        + f" · aliaslar: {len(profile['aliases'])}\n\n"
        f"{esc(desc[:550])}\n"
    )
    if have:
        text += f"\nℹ️ Bazada bor: {esc(', '.join(sorted(set(have))))}"
    if rankless:
        text += "\n<i>Rank va narx yo‘q: guruhga tushmaydi. Narx berish, event, auksion yoki bozorga qo‘yishda so‘raladi.</i>"
    else:
        text += "\n<b>Rankni tanlang:</b>"
    await callback.message.edit_caption(caption=text, reply_markup=b.as_markup())


@router.callback_query(QuickAdd.active, AdmV2Cb.filter((F.sec == "cards") & (F.act == "qback")))
async def cb_quick_back(callback: CallbackQuery, state: FSMContext) -> None:
    current = (await state.get_data()).get("current")
    await callback.answer()
    if current and current.get("found"):
        await _show_candidates(callback.message, callback.from_user.id, current)


@router.callback_query(QuickAdd.active, AdmV2Cb.filter((F.sec == "cards") & (F.act == "qrank")))
async def cb_quick_rank(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext) -> None:
    owner = callback.from_user.id
    async with _locks[owner]:  # ikki marta bosish ikkita karta yaratmasin
        data = await state.get_data()
        current, index = _current_for(data, callback_data.ext)
        if current is None or not current.get("profile"):
            await callback.answer("Bu tugma eskirgan.", show_alert=True)
            return
        await state.update_data(current=None)
    profile = current["profile"]
    try:
        async with get_session() as session:
            ranks = await _ranks(session)
            if is_rankless(current["media_type"]):
                rank = {"name": rankless_name(current["media_type"]), "base_value": 0, "drop_limit": 1}
                config = {"value": 0, "drops": 1}
            else:
                if index >= len(ranks):
                    raise ValueError("rank topilmadi")
                rank = ranks[index]
                config = (await SettingsService.get_rarity_config(session)).get(str(rank["name"]), {})
            if (await session.execute(
                select(Card.id).where(Card.image_file_id == current["file_id"], Card.is_deleted.is_(False)).limit(1)
            )).first():
                await callback.answer("♻️ Bu rasm bilan karta bor.", show_alert=True)
                await _next(callback.message, owner, state)
                return
            metadata = {"profile_facts": profile["facts"], "profile_source": profile["source"],
                        "profile_language": profile["language"]}
            if profile["description"]:
                metadata["description"] = profile["description"][:1000]
            card = await CardService.create_card(
                session=session,
                character_name=profile["character_name"],
                anime_name=current["anime_name"],
                image=current["file_id"],
                rarity=str(rank["name"]),
                base_value=int(config.get("value", rank.get("base_value", 1000))),
                drop_limit=int(config.get("drops", rank.get("drop_limit", 1))),
                media_type=current["media_type"],
                aliases=profile["aliases"],
                metadata_json=metadata,
                auto_fill_profile=not profile["aliases"],
            )
            card.image_file_id = current["file_id"]
            await AuctionWishlistService.record_history(session, card.id, "created", details={"admin_tg_id": owner})
            await AdminService.log_action(
                session, owner, "create_card", "card", str(card.id),
                {"code": card.card_code, "character": card.character_name, "rarity": card.rarity,
                 "media_type": card.media_type, "card_id": card.id},
            )
            await session.commit()
    except Exception:
        logger.exception("Tez qo'shishda karta yaratilmadi")
        await state.update_data(current=current)  # qayta urinish mumkin
        await callback.answer("❌ Saqlab bo‘lmadi. Qayta bosing.", show_alert=True)
        return

    added = int((await state.get_data()).get("added", 0)) + 1
    await state.update_data(added=added)
    await callback.answer("✅ Qo‘shildi")
    left = len((await state.get_data()).get("queue") or [])
    await callback.message.edit_caption(
        caption=(
            f"✅ <b>{esc(card.character_name)}</b> · {esc(card.rarity)} · <code>{card.card_code}</code>\n"
            f"Qo‘shildi: {added} · navbatda: {left}"
            + ("" if left else "\n\n📷 Keyingi rasmni yuboring.")
        ),
        reply_markup=None if left else _wait_kb(owner),
    )
    await _next(callback.message, owner, state)


@router.callback_query(QuickAdd.active, AdmV2Cb.filter((F.sec == "cards") & (F.act == "qskip")))
async def cb_quick_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(current=None)
    await callback.answer("O‘tkazildi")
    if not (await state.get_data()).get("queue"):
        await callback.message.answer("📷 Keyingi rasmni yuboring.", reply_markup=_wait_kb(callback.from_user.id))
        return
    await _next(callback.message, callback.from_user.id, state)


@router.callback_query(AdmV2Cb.filter((F.sec == "cards") & (F.act == "qdone")))
async def cb_quick_done(callback: CallbackQuery, state: FSMContext) -> None:
    added = int((await state.get_data()).get("added", 0))
    await state.clear()
    _locks.pop(callback.from_user.id, None)
    await callback.answer()
    await callback.message.answer(
        f"✅ Tez qo‘shish yakunlandi. Qo‘shilgan kartalar: <b>{added}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎴 Kartalar bo‘limi", callback_data=AdmV2Cb(owner_id=callback.from_user.id, sec="hub", act="v", ext="card_master").pack())
        ]]),
    )
