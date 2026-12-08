"""Admin: 🏆 SEZON KARTALARI — sezon mukofoti (top-10) kartalari, sovrinlar tarixi va kunlik bonus kartalari."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

from admin.filters import IsAdminFilter
from admin.v2.common import _back_home_btn, _deny_if_no_perm
from database.session import get_session
from models.card import Card
from services.gameplay_service import GameplayService
from services.prize_service import CHAMPION_TITLE, PLACES, PrizeService
from utils.callback_data import AdmV2Cb, NavCb
from utils.constants import get_rarity_meta, list_rarities
from utils.formatting import esc, format_card_block
from utils.tg_helpers import edit_or_answer
from utils.timeutils import fmt_tashkent

logger = logging.getLogger(__name__)
router = Router(name="admin_v2_season_prizes")
router.message.filter(IsAdminFilter())
router.callback_query.filter(IsAdminFilter())

SEC = "sprize"
PAGE = 8
_MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _cb(o: int, act: str, **kw) -> str:
    return AdmV2Cb(owner_id=o, sec=SEC, act=act, **kw).pack()


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _pager(b: InlineKeyboardBuilder, o: int, act: str, ext: str, page: int, total: int) -> None:
    pages = max(1, -(-total // PAGE))
    if pages <= 1:
        return
    row = []
    if page > 1:
        row.append(_btn("⬅️", _cb(o, act, ext=ext, p=page - 1)))
    row.append(_btn(f"{page}/{pages}", _cb(o, act, ext=ext, p=page)))
    if page < pages:
        row.append(_btn("➡️", _cb(o, act, ext=ext, p=page + 1)))
    b.row(*row)


def _place_label(p: int) -> str:
    return f"{_MEDALS.get(p, '🏅')} {p}-o‘rin"


@router.callback_query(AdmV2Cb.filter(F.sec == SEC))
async def cb_sprize(callback: CallbackQuery, callback_data: AdmV2Cb, state: FSMContext, admin_perms: set | None = None) -> None:
    if await _deny_if_no_perm(callback, admin_perms, "season"):
        return
    await state.clear()
    o = callback.from_user.id
    act, tid, ext, page = callback_data.act, callback_data.tid, callback_data.ext or "", max(1, callback_data.p)

    # ---------------------------------------------------------------- bosh menyu
    if act == "v":
        async with get_session() as session:
            season = await GameplayService.get_active_season(session)
            have = await PrizeService.pending_places(session)
            _, total_pending = await PrizeService.list_season_cards(session, "pending", 1, 1)
            _, total_awarded = await PrizeService.list_season_cards(session, "awarded", 1, 1)
        missing = [p for p in range(1, PLACES + 1) if p not in have]
        lines = ["🏆 <b>SEZON KARTALARI</b>\n━━━━━━━━━━━━━━━"]
        if season:
            lines.append(f"📅 Joriy sezon: <b>{esc(season.name)}</b> · tugaydi: {fmt_tashkent(season.ends_at)}")
        else:
            lines.append("📅 Faol sezon yo‘q (Mavsum bo‘limidan boshlang).")
        lines.append(f"🎴 Berilmagan sovrin kartalar: <b>{total_pending}</b> · berilgan: <b>{total_awarded}</b>")
        lines.append(
            "⚠️ Karta qo‘shilmagan o‘rinlar: <b>" + (", ".join(map(str, missing)) if missing else "yo‘q ✅") + "</b>"
        )
        lines.append(
            f"\n<i>Sezon tugaganda top-{PLACES} ga o‘z o‘rnidagi kartalardan <b>bittasi tasodifiy</b> beriladi va "
            f"«{CHAMPION_TITLE}» unvoni qo‘shiladi. Bu kartalar boshqa hech qayerda chiqmaydi.</i>"
        )
        b = InlineKeyboardBuilder()
        b.row(_btn("➕ Karta qo‘shish", _cb(o, "pick_rank", ext="s")))
        b.row(_btn("📋 Kartalar ro‘yxati", _cb(o, "list", ext="pending")), _btn("📜 Sovrinlar tarixi", _cb(o, "hist")))
        b.row(_btn("🎁 Kunlik bonus kartasi", _cb(o, "dv")))
        b.row(_back_home_btn(o, "sprize"))
        await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- 1) rank tanlash
    if act == "pick_rank":
        target = ext[:1] or "s"
        b = InlineKeyboardBuilder()
        async with get_session() as session:
            rows = (await session.execute(select(func.lower(Card.rarity), func.count(Card.id)).where(Card.is_deleted.is_(False)).group_by(func.lower(Card.rarity)))).all()
        counts = {r: int(n) for r, n in rows}
        ranks = list_rarities()
        for i in range(0, len(ranks), 2):
            b.row(*[
                _btn(f"{get_rarity_meta(r).emoji} {r} ({counts.get(r.lower(), 0)})", _cb(o, "pick_card", ext=f"{target}.{r}"))
                for r in ranks[i:i + 2]
            ])
        b.row(_btn("⬅️ Orqaga", _cb(o, "v" if target == "s" else "dv")))
        title = "🏆 Sezon mukofotiga" if target == "s" else "🎁 Kunlik bonusga"
        await edit_or_answer(callback, f"{title} qo‘shiladigan karta rankini tanlang:", reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- 2) shu rankdagi kartalar
    if act == "pick_card":
        target, _, rank = ext.partition(".")
        async with get_session() as session:
            conds = [Card.is_deleted.is_(False), func.lower(Card.rarity) == rank.lower()]
            total = int((await session.execute(select(func.count(Card.id)).where(*conds))).scalar_one() or 0)
            cards = (
                await session.execute(select(Card).where(*conds).order_by(Card.id.desc()).offset((page - 1) * PAGE).limit(PAGE))
            ).scalars().all()
        meta = get_rarity_meta(rank)
        b = InlineKeyboardBuilder()
        for c in cards:
            lock = "🔒" if c.card_state == "PRIZE" else "🎴"
            b.row(_btn(f"{lock}{meta.emoji} {c.character_name[:22]} · {c.anime_name[:16]}", _cb(o, "card", tid=c.id, ext=ext, p=page)))
        _pager(b, o, "pick_card", ext, page, total)
        b.row(_btn("⬅️ Orqaga", _cb(o, "pick_rank", ext=target)))
        txt = f"{meta.emoji} <b>{esc(rank)}</b> kartalari — jami {total} ta\n🔒 = allaqachon sovrin ro‘yxatida"
        if not cards:
            txt += "\n\n📭 Bu rankda karta yo‘q."
        await edit_or_answer(callback, txt, reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- 3) karta ichi
    if act == "card":
        target, _, rank = ext.partition(".")
        async with get_session() as session:
            card = await session.get(Card, tid)
        if card is None:
            await callback.answer("Karta topilmadi.", show_alert=True)
            return
        b = InlineKeyboardBuilder()
        if target == "s":
            b.row(_btn("🏆 Sezon mukofotiga qo‘shish", _cb(o, "place", tid=card.id, ext=ext)))
        else:
            b.row(_btn("🎁 Kunlik bonus kartasiga qo‘shish", _cb(o, "dadd", tid=card.id, ext=ext)))
        b.row(_btn("⬅️ Orqaga", _cb(o, "pick_card", ext=ext, p=page)))
        await edit_or_answer(callback, format_card_block(card, show_status=True), reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- 4) o'rin so'rash
    if act == "place":
        b = InlineKeyboardBuilder()
        for i in range(1, PLACES + 1, 5):
            b.row(*[_btn(_place_label(p) if p <= 3 else f"{p}", _cb(o, "padd", tid=tid, ext=str(p))) for p in range(i, min(i + 5, PLACES + 1))])
        b.row(_btn("⬅️ Orqaga", _cb(o, "card", tid=tid, ext=ext)))
        await edit_or_answer(
            callback,
            "🏆 Bu kartani sezon oxirida <b>nechanchi o‘rin</b> uchun beramiz?\n"
            "<i>Bir o‘ringa ko‘p karta qo‘shish mumkin: vaqti kelganda ulardan faqat bittasi tasodifiy beriladi.</i>",
            reply_markup=b.as_markup(),
        )
        return

    if act == "padd":
        async with get_session() as session:
            ok, msg = await PrizeService.add_season_card(session, tid, int(ext or 0))
            if ok:
                await session.commit()
            else:
                await session.rollback()
        await callback.answer(msg[:190], show_alert=True)
        b = InlineKeyboardBuilder()
        b.row(_btn("➕ Yana qo‘shish", _cb(o, "pick_rank", ext="s")), _btn("📋 Ro‘yxat", _cb(o, "list", ext="pending")))
        b.row(_btn("⬅️ Sezon kartalari", _cb(o, "v")))
        await edit_or_answer(callback, msg, reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- ro'yxat: berilmagan / berilgan
    if act == "list":
        status = ext if ext in ("pending", "awarded") else "pending"
        async with get_session() as session:
            rows, total = await PrizeService.list_season_cards(session, status, page, PAGE)
        b = InlineKeyboardBuilder()
        b.row(
            _btn(("✅ " if status == "pending" else "") + "⏳ Berilmaganlar", _cb(o, "list", ext="pending")),
            _btn(("✅ " if status == "awarded" else "") + "✔️ Berilganlar", _cb(o, "list", ext="awarded")),
        )
        for row, card, user in rows:
            meta = get_rarity_meta(card.rarity)
            who = f" → {user.display_name[:12]}" if user is not None else ""
            b.row(_btn(f"{_place_label(row.place)} · {meta.emoji} {card.character_name[:18]}{who}"[:62], _cb(o, "pitem", tid=row.id, ext=status, p=page)))
        _pager(b, o, "list", status, page, total)
        b.row(_btn("➕ Karta qo‘shish", _cb(o, "pick_rank", ext="s")))
        b.row(_btn("⬅️ Orqaga", _cb(o, "v")))
        txt = f"🏆 <b>SEZON KARTALARI — {'BERILMAGANLAR' if status == 'pending' else 'BERILGANLAR'}</b>\nJami: <b>{total}</b> ta"
        if not rows:
            txt += "\n\n📭 Hozircha yo‘q."
        await edit_or_answer(callback, txt, reply_markup=b.as_markup())
        return

    if act == "pitem":
        from models.season_prize import SeasonPrizeCard

        async with get_session() as session:
            row = await session.get(SeasonPrizeCard, tid)
            card = await session.get(Card, row.card_id) if row else None
        if row is None or card is None:
            await callback.answer("Topilmadi.", show_alert=True)
            return
        txt = f"{_place_label(row.place)} uchun sovrin\n\n{format_card_block(card)}"
        if row.status == "awarded":
            txt += f"\n\n✔️ Berilgan: sezon #{row.season_number} · {fmt_tashkent(row.awarded_at) if row.awarded_at else ''}"
        b = InlineKeyboardBuilder()
        if row.status == "pending":
            b.row(_btn("🗑 Ro‘yxatdan olib tashlash", _cb(o, "prm", tid=row.id, ext=ext, p=page)))
        b.row(_btn("⬅️ Orqaga", _cb(o, "list", ext=ext, p=page)))
        await edit_or_answer(callback, txt, reply_markup=b.as_markup())
        return

    if act == "prm":
        async with get_session() as session:
            ok = await PrizeService.remove_season_card(session, tid)
            await session.commit()
        await callback.answer("🗑 Olib tashlandi." if ok else "Topilmadi.", show_alert=False)
        callback_data_next = _cb(o, "list", ext=ext or "pending", p=page)
        from aiogram.types import CallbackQuery as _CQ  # noqa: F401

        async with get_session() as session:
            rows, total = await PrizeService.list_season_cards(session, "pending", 1, PAGE)
        b = InlineKeyboardBuilder()
        b.row(_btn("⬅️ Ro‘yxatga qaytish", callback_data_next))
        await edit_or_answer(callback, "🗑 Karta sovrin ro‘yxatidan olib tashlandi.", reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- tarix
    if act == "hist":
        async with get_session() as session:
            rows, total = await PrizeService.list_season_cards(session, "awarded", page, PAGE)
        lines = ["📜 <b>SOVRINLAR TARIXI</b>\n━━━━━━━━━━━━━━━"]
        if not rows:
            lines.append("📭 Hali sovrin berilmagan.")
        for row, card, user in rows:
            meta = get_rarity_meta(card.rarity)
            when = fmt_tashkent(row.awarded_at) if row.awarded_at else "—"
            who = esc(user.display_name) if user is not None else "—"
            lines.append(f"{_place_label(row.place)} · sezon #{row.season_number}\n   {meta.emoji} <b>{esc(card.character_name)}</b> → 👤 {who}\n   🗓 {when}")
        b = InlineKeyboardBuilder()
        _pager(b, o, "hist", "", page, total)
        b.row(_btn("⬅️ Orqaga", _cb(o, "v")))
        await edit_or_answer(callback, "\n".join(lines)[:4000], reply_markup=b.as_markup())
        return

    # ---------------------------------------------------------------- kunlik bonus kartasi
    if act in ("dv", "dtog", "dn", "dadd", "drm"):
        async with get_session() as session:
            cfg = await PrizeService.get_daily_cfg(session)
            note = ""
            if act == "dtog":
                cfg["enabled"] = not cfg["enabled"]
                await PrizeService.save_daily_cfg(session, cfg)
            elif act == "dn":
                cfg["every"] = max(2, min(60, cfg["every"] + (1 if ext == "+" else -1)))
                await PrizeService.save_daily_cfg(session, cfg)
            elif act == "dadd":
                ok, note = await PrizeService.add_daily_card(session, tid)
                cfg = await PrizeService.get_daily_cfg(session)
            elif act == "drm":
                await PrizeService.remove_daily_card(session, tid)
                cfg = await PrizeService.get_daily_cfg(session)
            await session.commit()
            cards = []
            for cid in cfg["card_ids"]:
                c = await session.get(Card, cid)
                if c is not None:
                    cards.append(c)
        lines = [
            "🎁 <b>KUNLIK BONUS KARTASI</b>\n━━━━━━━━━━━━━━━",
            f"Holati: <b>{'🟢 YOQILGAN' if cfg['enabled'] else '🔴 O‘CHIRILGAN'}</b>",
            f"Necha kun ketma-ket kirsa beriladi: <b>{cfg['every']}</b> kun",
            f"Kartalar soni: <b>{len(cards)}</b> (shulardan bittasi tasodifiy beriladi; avval foydalanuvchida yo‘qlari)",
            "<i>Bu kartalar boshqa hech qayerda chiqmaydi. Yoqilganda kunlik bonus bo‘limida foydalanuvchiga tushuntirish chiqadi, o‘chirilsa — hech qanday gap bo‘lmaydi va karta berilmaydi.</i>",
        ]
        if note:
            lines.insert(1, note)
        b = InlineKeyboardBuilder()
        b.row(_btn("🔴 O‘chirish" if cfg["enabled"] else "🟢 Yoqish", _cb(o, "dtog")))
        b.row(_btn("➖ kun", _cb(o, "dn", ext="-")), _btn(f"{cfg['every']} kun", _cb(o, "dv")), _btn("➕ kun", _cb(o, "dn", ext="+")))
        for c in cards[:15]:
            meta = get_rarity_meta(c.rarity)
            b.row(_btn(f"🗑 {meta.emoji} {c.character_name[:26]}", _cb(o, "drm", tid=c.id)))
        b.row(_btn("➕ Karta qo‘shish", _cb(o, "pick_rank", ext="d")))
        b.row(_btn("⬅️ Orqaga", _cb(o, "v")))
        await edit_or_answer(callback, "\n".join(lines), reply_markup=b.as_markup())
        return

    await callback.answer()
