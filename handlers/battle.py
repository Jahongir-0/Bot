"""Foydalanuvchi: ⚔️ JANG — 3 kartali jamoa tuzib, raqib bilan 3 raundlik duel."""
from __future__ import annotations

import logging
import math
from typing import Dict, List

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from datetime import timedelta

from sqlalchemy import func, select

from database.session import get_session
from models.base import ensure_utc, utcnow
from models.duel import BattleDuel
from models.user import User
from services.battle_service import TEAM_SIZE, BattleService
from utils.callback_data import NavCb
from utils.elements import LABELS, element_of
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import NotCommandFilter, edit_or_answer

logger = logging.getLogger(__name__)
router = Router(name="battle")
PER_PAGE = 8

_TEAM: Dict[int, List[int]] = {}  # telegram_id -> tanlangan UserCard.id lar
_OPP: Dict[int, dict] = {}        # telegram_id -> jangdan oldin ko'rsatilgan raqib
_REROLL: Dict[int, int] = {}      # telegram_id -> raqib almashtirishlar soni
MAX_REROLL = 3


class BattleCb(CallbackData, prefix="btl"):
    owner_id: int
    act: str  # home | pick | tog | auto | clear | go | top
    v: int = 0
    p: int = 1


def _cb(owner: int, act: str, v: int = 0, p: int = 1) -> str:
    return BattleCb(owner_id=owner, act=act, v=v, p=p).pack()


# ----------------------------------------------------------------- bosh ekran
async def _home(target, db_user_id: int, owner: int) -> None:
    _OPP.pop(owner, None)
    _REROLL.pop(owner, None)
    async with get_session() as session:
        user = await session.get(User, db_user_id)
        cfg = await BattleService.get_config(session)
        b = BattleService.state(user)
        n_cards = len(await BattleService.user_cards(session, user.id))
    left = max(0, cfg["daily_limit"] - b["fights"])
    if not cfg["enabled"]:
        text = "⚔️ <b>JANG</b>\n\nJanglar hozircha o‘chirilgan."
    else:
        text = (
            "⚔️ <b>KARTA JANGI</b>\n━━━━━━━━━━━━━━━\n"
            "3 ta karta tanlang — raqib bilan 3 raundlik duel bo‘ladi. Raundni karta kuchi, <b>tur ustunligi</b> va tasodif hal qiladi.\n\n"
            f"🏅 Reyting: <b>{b['rating']}</b> · ✅ {b['wins']} · ❌ {b['losses']}\n"
            f"⚔️ Bugungi janglar: <b>{b['fights']}/{cfg['daily_limit']}</b> (qoldi: {left})\n"
            f"🃏 Kartalaringiz: <b>{n_cards}</b> (har karta kuniga {cfg['card_daily_uses']} marta jang qiladi)\n\n"
            "🔥 Olov > 🌍 Yer > 🌊 Suv > 🔥 Olov\n✨ Nur ⇄ 🌑 Qorong‘u"
        )
        hist = b.get("history") or []
        if hist:
            text += "\n\n📜 <b>So‘nggi janglar:</b>\n" + "\n".join(
                f"{'✅' if h.get('won') else '❌'} {esc(str(h.get('opp', '?')))} — {h.get('score', '')}" for h in hist[:3]
            )
    kb = InlineKeyboardBuilder()
    if cfg["enabled"] and n_cards >= TEAM_SIZE:
        kb.row(InlineKeyboardButton(text="⚔️ Jang boshlash", callback_data=_cb(owner, "pick")))
    if cfg["enabled"] and n_cards >= TEAM_SIZE:
        kb.row(InlineKeyboardButton(text="🤝 Duel (do‘st bilan)", callback_data=_cb(owner, "duel")))
    kb.row(InlineKeyboardButton(text="🏆 Jang reytingi", callback_data=_cb(owner, "top")))
    kb.row(InlineKeyboardButton(text="🏠 Bosh Menu", callback_data=NavCb(owner_id=owner, target="home").pack()))
    if n_cards < TEAM_SIZE:
        text += f"\n\n⚠️ Jang uchun kamida {TEAM_SIZE} ta karta kerak."
    await edit_or_answer(target, text, reply_markup=kb.as_markup())


@router.callback_query(NavCb.filter(F.target == "battle"))
async def cb_battle(callback: CallbackQuery, db_user: User) -> None:
    await _home(callback, db_user.id, callback.from_user.id)


@router.message(Command("battle"))
async def cmd_battle(message: Message, db_user: User) -> None:
    await _home(message, db_user.id, message.from_user.id)


@router.callback_query(BattleCb.filter(F.act == "home"))
async def cb_home(callback: CallbackQuery, db_user: User) -> None:
    await _home(callback, db_user.id, callback.from_user.id)


# ----------------------------------------------------------------- jamoa tanlash
async def _pick(target, db_user_id: int, owner: int, page: int) -> None:
    async with get_session() as session:
        user = await session.get(User, db_user_id)
        cfg = await BattleService.get_config(session)
        b = BattleService.state(user)
        cards = await BattleService.user_cards(session, user.id)
    team = [i for i in _TEAM.get(owner, []) if any(uc.id == i for uc, _c, _p in cards)]
    _TEAM[owner] = team
    if owner not in _OPP:
        async with get_session() as session:
            me = await session.get(User, db_user_id)
            _OPP[owner] = await BattleService.pick_opponent(session, me, cfg)
    opp = _OPP[owner]
    pages = max(1, math.ceil(len(cards) / PER_PAGE))
    page = max(1, min(page, pages))
    chunk = cards[(page - 1) * PER_PAGE : page * PER_PAGE]
    team_power = sum(p for uc, _c, p in cards if uc.id in team)
    opp_power = sum(p for _n, _e, p in opp["team"])
    lines = [
        "⚔️ <b>JAMOA TUZISH</b>\n━━━━━━━━━━━━━━━",
        f"🎯 <b>Raqib:</b> {esc(opp['name'])} · jamoa kuchi <b>{fmt_coins(opp_power)}</b>",
        *[f"   {LABELS[e].split()[0]} {esc(n)} ({fmt_coins(p)})" for n, e, p in opp["team"]],
        "💡 <i>Raqib kartalariga qarshi ustun turdagi kartani tanlang (🔥>🌍>🌊>🔥, ✨⇄🌑).</i>\n",
        f"Tanlandi: <b>{len(team)}/{TEAM_SIZE}</b> · jamoa kuchi: <b>{fmt_coins(team_power)}</b>",
        "<i>Karta ustiga bossangiz tanlanadi/bekor bo‘ladi. 😴 — bugun dam olgan karta.</i>",
    ]
    kb = InlineKeyboardBuilder()
    for uc, c, p in chunk:
        left = BattleService.cards_left(b, c.id, cfg)
        mark = "✅" if uc.id in team else ("😴" if left <= 0 else "▫️")
        kb.row(
            InlineKeyboardButton(
                text=f"{mark} {LABELS[element_of(c)].split()[0]} {c.character_name[:18]} · Lvl {uc.level} · {fmt_coins(p)} ({left}/{cfg['card_daily_uses']})"[:60],
                callback_data=_cb(owner, "tog", uc.id, page),
            )
        )
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=_cb(owner, "pick", 0, page - 1)))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data=_cb(owner, "pick", 0, page)))
    if page < pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=_cb(owner, "pick", 0, page + 1)))
    kb.row(*nav)
    kb.row(
        InlineKeyboardButton(text="🎲 Eng kuchli 3 ta", callback_data=_cb(owner, "auto", 0, page)),
        InlineKeyboardButton(text="🧹 Tozalash", callback_data=_cb(owner, "clear", 0, page)),
    )
    left_rr = MAX_REROLL - _REROLL.get(owner, 0)
    if left_rr > 0:
        kb.row(InlineKeyboardButton(text=f"🔄 Boshqa raqib ({left_rr})", callback_data=_cb(owner, "reroll", 0, page)))
    if len(team) == TEAM_SIZE:
        kb.row(InlineKeyboardButton(text="⚔️ JANGNI BOSHLASH", callback_data=_cb(owner, "go")))
    kb.row(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=_cb(owner, "home")))
    await edit_or_answer(target, "\n".join(lines), reply_markup=kb.as_markup())


@router.callback_query(BattleCb.filter(F.act == "pick"))
async def cb_pick(callback: CallbackQuery, callback_data: BattleCb, db_user: User) -> None:
    await _pick(callback, db_user.id, callback.from_user.id, callback_data.p)


@router.callback_query(BattleCb.filter(F.act == "reroll"))
async def cb_reroll(callback: CallbackQuery, callback_data: BattleCb, db_user: User) -> None:
    owner = callback.from_user.id
    if _REROLL.get(owner, 0) >= MAX_REROLL:
        await callback.answer("Raqibni almashtirish limiti tugadi.", show_alert=True)
        return
    _REROLL[owner] = _REROLL.get(owner, 0) + 1
    _OPP.pop(owner, None)
    await _pick(callback, db_user.id, owner, callback_data.p)


@router.callback_query(BattleCb.filter(F.act.in_({"tog", "auto", "clear"})))
async def cb_team_edit(callback: CallbackQuery, callback_data: BattleCb, db_user: User) -> None:
    owner = callback.from_user.id
    team = list(_TEAM.get(owner, []))
    if callback_data.act == "clear":
        team = []
    elif callback_data.act == "tog":
        if callback_data.v in team:
            team.remove(callback_data.v)
        elif len(team) >= TEAM_SIZE:
            await callback.answer(f"Eng ko‘pi bilan {TEAM_SIZE} ta karta.", show_alert=True)
            return
        else:
            team.append(callback_data.v)
    else:  # auto
        async with get_session() as session:
            user = await session.get(User, db_user.id)
            cfg = await BattleService.get_config(session)
            b = BattleService.state(user)
            cards = await BattleService.user_cards(session, user.id)
        team = [uc.id for uc, c, _p in cards if BattleService.cards_left(b, c.id, cfg) > 0][:TEAM_SIZE]
    _TEAM[owner] = team
    await _pick(callback, db_user.id, owner, callback_data.p)


# ----------------------------------------------------------------- jang
def _round_line(i: int, r: dict) -> str:
    ea, eb = LABELS[r["ea"]].split()[0], LABELS[r["eb"]].split()[0]
    res = "✅" if r["a_wins"] else "❌"
    return f"{i}. {ea} {esc(r['a'])} ({fmt_coins(r['pa'])}) ⚔ {eb} {esc(r['b'])} ({fmt_coins(r['pb'])}) → {res} <i>{r['chance']}%</i>"


@router.callback_query(BattleCb.filter(F.act == "go"))
async def cb_go(callback: CallbackQuery, db_user: User) -> None:
    owner = callback.from_user.id
    team = list(_TEAM.get(owner, []))
    async with get_session() as session:
        user = await session.get(User, db_user.id)
        res = await BattleService.fight(session, user, team, _OPP.get(owner))
        if res["ok"]:
            await session.commit()
        else:
            await session.rollback()
    if not res["ok"]:
        await callback.answer(res["error"], show_alert=True)
        return
    _TEAM.pop(owner, None)
    _OPP.pop(owner, None)
    _REROLL.pop(owner, None)
    head = "🏆 <b>G‘ALABA!</b>" if res["won"] else "💔 <b>MAG‘LUBIYAT</b>"
    lines = [
        f"{head}\n━━━━━━━━━━━━━━━",
        f"👤 Raqib: <b>{esc(res['opp_name'])}</b>",
        f"💪 Kuch: <b>{fmt_coins(res['my_power'])}</b> vs <b>{fmt_coins(res['opp_power'])}</b>\n",
    ]
    lines += [_round_line(i, r) for i, r in enumerate(res["rounds"], 1)]
    lines += [
        f"\n📊 Hisob: <b>{res['wa']} : {res['wb']}</b>",
        f"🪙 Mukofot: <b>+{fmt_coins(res['reward'])}</b>" if res["reward"] else "🪙 Mukofot: —",
        f"🏅 Reyting: <b>{res['rating']}</b> · ⚔️ Bugun yana: <b>{max(0, res['fights_left'])}</b> ta jang",
    ]
    kb = InlineKeyboardBuilder()
    if res["fights_left"] > 0:
        kb.row(InlineKeyboardButton(text="⚔️ Yana jang", callback_data=_cb(owner, "pick")))
    kb.row(InlineKeyboardButton(text="⬅️ Jang menyusi", callback_data=_cb(owner, "home")))
    await edit_or_answer(callback, "\n".join(lines), reply_markup=kb.as_markup())
    # Raqibga (offlayn bo'lsa ham) xabar: jamoasi jangda qatnashdi
    if res.get("opp_tg_id"):
        try:
            if res["won"]:
                txt = f"⚔️ <b>{esc(db_user.display_name)}</b> jamoangiz bilan jang qildi va yutdi. Jamoangizni kuchaytiring!"
            else:
                bonus = f"\n🪙 Himoya mukofoti: <b>+{fmt_coins(res['defender_reward'])}</b>" if res.get("defender_reward") else ""
                txt = f"🛡 <b>{esc(db_user.display_name)}</b> jamoangiz bilan jang qildi — siz <b>himoya qilib yutdingiz!</b>{bonus}"
            await callback.bot.send_message(res["opp_tg_id"], txt)
        except Exception:
            pass


# ----------------------------------------------------------------- reyting
@router.callback_query(BattleCb.filter(F.act == "top"))
async def cb_top(callback: CallbackQuery) -> None:
    async with get_session() as session:
        users = (await session.execute(select(User).where(User.stats.is_not(None), User.is_banned.is_(False)).limit(5000))).scalars().all()
    ranked = []
    for u in users:
        b = (u.stats or {}).get("battle") if isinstance(u.stats, dict) else None
        if isinstance(b, dict) and int(b.get("rating", 0)) > 0:
            ranked.append((int(b["rating"]), int(b.get("wins", 0)), int(b.get("losses", 0)), u))
    ranked.sort(key=lambda x: -x[0])
    lines = ["🏆 <b>JANG REYTINGI</b>\n━━━━━━━━━━━━━━━"]
    medals = ["🥇", "🥈", "🥉"]
    for i, (rt, w, l, u) in enumerate(ranked[:10], 1):
        lines.append(f"{medals[i - 1] if i <= 3 else f'{i}.'} {esc(u.display_name)} — <b>{rt}</b> ({w}✅ {l}❌)")
    if not ranked:
        lines.append("📭 Hali hech kim jang qilmagan. Birinchi bo‘ling!")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Jang menyusi", callback_data=_cb(callback.from_user.id, "home"))]])
    await edit_or_answer(callback, "\n".join(lines), reply_markup=kb)


# =====================================================================================
# 🤝 DUEL: username orqali taklif → rad/qabul → ikkala tomon kartalarini YASHIRIN tanlaydi → 3 raund
# =====================================================================================
DUEL_INVITE_MIN = 15      # taklif amal qilish muddati (daqiqa)
DUEL_PICK_MIN = 30        # qabul qilingandan keyin kartalarni tanlash muddati
DUEL_DAILY_MAX = 10       # bir foydalanuvchi kuniga yuborishi mumkin bo'lgan takliflar


class DuelStates(StatesGroup):
    waiting_username = State()


class DuelCb(CallbackData, prefix="dul"):
    owner_id: int
    act: str  # acc | rej | pick | tog | auto | go
    d: int = 0
    v: int = 0
    p: int = 1


def _dcb(owner: int, act: str, d: int, v: int = 0, p: int = 1) -> str:
    return DuelCb(owner_id=owner, act=act, d=d, v=v, p=p).pack()


_DSEL: Dict[tuple, List[int]] = {}  # (duel_id, telegram_id) -> tanlangan UserCard.id lar


def _expired(duel: BattleDuel) -> bool:
    return duel.expires_at is not None and ensure_utc(duel.expires_at) < utcnow()


@router.callback_query(BattleCb.filter(F.act == "duel"))
async def cb_duel_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(DuelStates.waiting_username)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor", callback_data=_cb(callback.from_user.id, "home"))]])
    await edit_or_answer(
        callback,
        "🤝 <b>DUEL</b>\n━━━━━━━━━━━━━━━\n"
        "Raqibingizning <b>username</b>ini yozing (masalan: <code>@ali_uz</code>).\n\n"
        "• Unga taklif boradi — xohlasa rad etadi, xohlasa rozi bo‘ladi.\n"
        "• Ikkalangiz ham 3 tadan kartani <b>yashirin</b> tanlaysiz (raqib qaysi karta tanlaganini ko‘rmaydi).\n"
        "• Jang 3 raund. Do‘stona duelda coin berilmaydi va kunlik jang limiti sarflanmaydi.",
        reply_markup=kb,
    )


@router.message(DuelStates.waiting_username, NotCommandFilter())
async def fsm_duel_username(message: Message, state: FSMContext, db_user: User) -> None:
    raw = (message.text or "").strip().lstrip("@").lower()
    if not raw or len(raw) < 3 or " " in raw:
        await message.answer("⚠️ Username to‘g‘ri yozilmadi. Masalan: <code>@ali_uz</code>")
        return
    async with get_session() as session:
        me = await session.get(User, db_user.id)
        opp = (
            await session.execute(select(User).where(func.lower(User.username) == raw, User.is_banned.is_(False)).limit(1))
        ).scalar_one_or_none()
        err = None
        if opp is None:
            err = "❌ Bunday foydalanuvchi botda topilmadi (u botni /start qilgan bo‘lishi kerak)."
        elif opp.id == me.id:
            err = "😅 O‘zingiz bilan duel qila olmaysiz."
        elif int(opp.total_cards or 0) < TEAM_SIZE:
            err = f"⚠️ Raqibda duel uchun kamida {TEAM_SIZE} ta karta yo‘q."
        elif int(me.total_cards or 0) < TEAM_SIZE:
            err = f"⚠️ Duel uchun sizda kamida {TEAM_SIZE} ta karta bo‘lishi kerak."
        if err is None:
            since = utcnow() - timedelta(days=1)
            sent_today = int((await session.execute(select(func.count(BattleDuel.id)).where(BattleDuel.challenger_id == me.id, BattleDuel.created_at >= since))).scalar_one() or 0)
            open_duel = (
                await session.execute(
                    select(BattleDuel).where(
                        BattleDuel.status.in_(["pending", "accepted"]),
                        ((BattleDuel.challenger_id == me.id) & (BattleDuel.opponent_id == opp.id))
                        | ((BattleDuel.challenger_id == opp.id) & (BattleDuel.opponent_id == me.id)),
                    )
                )
            ).scalars().all()
            open_duel = [d for d in open_duel if not _expired(d)]
            if sent_today >= DUEL_DAILY_MAX:
                err = f"⏳ Bugun {DUEL_DAILY_MAX} tadan ko‘p taklif yubora olmaysiz."
            elif open_duel:
                err = "⏳ Siz bilan bu foydalanuvchi o‘rtasida allaqachon ochiq duel bor."
        if err:
            await session.rollback()
            await message.answer(err)
            return
        duel = BattleDuel(challenger_id=me.id, opponent_id=opp.id, status="pending", expires_at=utcnow() + timedelta(minutes=DUEL_INVITE_MIN))
        session.add(duel)
        await session.flush()
        duel_id, opp_tg, opp_name = duel.id, int(opp.telegram_id), opp.display_name
        await session.commit()
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="✅ Qabul qilish", callback_data=_dcb(opp_tg, "acc", duel_id)),
            InlineKeyboardButton(text="❌ Rad etish", callback_data=_dcb(opp_tg, "rej", duel_id)),
        ]]
    )
    try:
        await message.bot.send_message(
            opp_tg,
            f"⚔️ <b>DUEL TAKLIFI</b>\n━━━━━━━━━━━━━━━\n<b>{esc(db_user.display_name)}</b> sizni kartalar duelida jang qilishga chaqirdi!\n"
            f"3 raund, har kim 3 ta kartani yashirin tanlaydi.\n⏳ Taklif {DUEL_INVITE_MIN} daqiqa amal qiladi.",
            reply_markup=kb,
        )
    except Exception:
        async with get_session() as session:
            d = await session.get(BattleDuel, duel_id)
            if d is not None:
                d.status = "expired"
            await session.commit()
        await message.answer("⚠️ Raqibga xabar yuborib bo‘lmadi (u botni to‘xtatgan bo‘lishi mumkin).")
        return
    await message.answer(
        f"📨 Taklif <b>{esc(opp_name)}</b> ga yuborildi. U qabul qilsa, sizga xabar keladi va kartalaringizni tanlaysiz.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Jang menyusi", callback_data=_cb(message.from_user.id, "home"))]]),
    )


@router.callback_query(DuelCb.filter(F.act == "rej"))
async def cb_duel_reject(callback: CallbackQuery, callback_data: DuelCb, db_user: User) -> None:
    async with get_session() as session:
        duel = await session.get(BattleDuel, callback_data.d)
        if duel is None or duel.opponent_id != db_user.id or duel.status != "pending":
            await callback.answer("Taklif eskirgan.", show_alert=True)
            return
        duel.status = "declined"
        ch = await session.get(User, duel.challenger_id)
        ch_tg = int(ch.telegram_id) if ch else 0
        await session.commit()
    await edit_or_answer(callback, "❌ Duel taklifini rad etdingiz.")
    if ch_tg:
        try:
            await callback.bot.send_message(ch_tg, f"❌ <b>{esc(db_user.display_name)}</b> duel taklifingizni rad etdi.")
        except Exception:
            pass


@router.callback_query(DuelCb.filter(F.act == "acc"))
async def cb_duel_accept(callback: CallbackQuery, callback_data: DuelCb, db_user: User) -> None:
    async with get_session() as session:
        duel = await session.get(BattleDuel, callback_data.d)
        if duel is None or duel.opponent_id != db_user.id or duel.status != "pending":
            await callback.answer("Taklif eskirgan.", show_alert=True)
            return
        if _expired(duel):
            duel.status = "expired"
            await session.commit()
            await callback.answer("⌛ Taklif muddati tugagan.", show_alert=True)
            return
        duel.status = "accepted"
        duel.expires_at = utcnow() + timedelta(minutes=DUEL_PICK_MIN)
        ch = await session.get(User, duel.challenger_id)
        ch_tg = int(ch.telegram_id) if ch else 0
        await session.commit()
    if ch_tg:
        try:
            await callback.bot.send_message(
                ch_tg,
                f"✅ <b>{esc(db_user.display_name)}</b> duelni qabul qildi! Kartalaringizni tanlang (raqib ko‘rmaydi).",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🃏 Kartalarni tanlash", callback_data=_dcb(ch_tg, "pick", callback_data.d))]]),
            )
        except Exception:
            pass
    await _duel_pick(callback, db_user.id, callback.from_user.id, callback_data.d, 1)


async def _duel_pick(target, db_user_id: int, owner: int, duel_id: int, page: int) -> None:
    async with get_session() as session:
        duel = await session.get(BattleDuel, duel_id)
        if duel is None or duel.status != "accepted" or db_user_id not in (duel.challenger_id, duel.opponent_id):
            await edit_or_answer(target, "⌛ Bu duel tugagan yoki bekor qilingan.")
            return
        if _expired(duel):
            duel.status = "expired"
            await session.commit()
            await edit_or_answer(target, "⌛ Duel muddati tugadi.")
            return
        mine_team = duel.team_a if db_user_id == duel.challenger_id else duel.team_b
        cards = await BattleService.user_cards(session, db_user_id)
    if mine_team:
        await edit_or_answer(target, "✅ Kartalaringiz tanlangan. Raqib tanlashini kutyapmiz...")
        return
    team = [i for i in _DSEL.get((duel_id, owner), []) if any(uc.id == i for uc, _c, _p in cards)]
    _DSEL[(duel_id, owner)] = team
    pages = max(1, math.ceil(len(cards) / PER_PAGE))
    page = max(1, min(page, pages))
    chunk = cards[(page - 1) * PER_PAGE : page * PER_PAGE]
    power = sum(p for uc, _c, p in cards if uc.id in team)
    kb = InlineKeyboardBuilder()
    for uc, c, p in chunk:
        mark = "✅" if uc.id in team else "▫️"
        kb.row(
            InlineKeyboardButton(
                text=f"{mark} {LABELS[element_of(c)].split()[0]} {c.character_name[:18]} · Lvl {uc.level} · {fmt_coins(p)}"[:60],
                callback_data=_dcb(owner, "tog", duel_id, uc.id, page),
            )
        )
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=_dcb(owner, "pick", duel_id, 0, page - 1)))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data=_dcb(owner, "pick", duel_id, 0, page)))
    if page < pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=_dcb(owner, "pick", duel_id, 0, page + 1)))
    kb.row(*nav)
    kb.row(InlineKeyboardButton(text="🎲 Eng kuchli 3 ta", callback_data=_dcb(owner, "auto", duel_id, 0, page)))
    if len(team) == TEAM_SIZE:
        kb.row(InlineKeyboardButton(text="⚔️ TASDIQLASH (yashirin)", callback_data=_dcb(owner, "go", duel_id)))
    await edit_or_answer(
        target,
        "🤝 <b>DUEL — KARTALARNI TANLANG</b>\n━━━━━━━━━━━━━━━\n"
        f"Tanlandi: <b>{len(team)}/{TEAM_SIZE}</b> · jamoa kuchi: <b>{fmt_coins(power)}</b>\n"
        "🔒 Raqib sizning kartalaringizni jang boshlanguncha ko‘rmaydi.\n"
        "<i>Tartib muhim: 1-karta raqibning 1-kartasi bilan, 2-si 2-si bilan... jang qiladi.</i>",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(DuelCb.filter(F.act == "pick"))
async def cb_duel_pick(callback: CallbackQuery, callback_data: DuelCb, db_user: User) -> None:
    await _duel_pick(callback, db_user.id, callback.from_user.id, callback_data.d, callback_data.p)


@router.callback_query(DuelCb.filter(F.act.in_({"tog", "auto"})))
async def cb_duel_team_edit(callback: CallbackQuery, callback_data: DuelCb, db_user: User) -> None:
    owner = callback.from_user.id
    key = (callback_data.d, owner)
    team = list(_DSEL.get(key, []))
    if callback_data.act == "tog":
        if callback_data.v in team:
            team.remove(callback_data.v)
        elif len(team) >= TEAM_SIZE:
            await callback.answer(f"Eng ko‘pi bilan {TEAM_SIZE} ta karta.", show_alert=True)
            return
        else:
            team.append(callback_data.v)
    else:
        async with get_session() as session:
            cards = await BattleService.user_cards(session, db_user.id)
        team = [uc.id for uc, _c, _p in cards][:TEAM_SIZE]
    _DSEL[key] = team
    await _duel_pick(callback, db_user.id, owner, callback_data.d, callback_data.p)


@router.callback_query(DuelCb.filter(F.act == "go"))
async def cb_duel_go(callback: CallbackQuery, callback_data: DuelCb, db_user: User) -> None:
    owner = callback.from_user.id
    team = list(_DSEL.get((callback_data.d, owner), []))
    if len(team) != TEAM_SIZE:
        await callback.answer(f"{TEAM_SIZE} ta karta tanlang.", show_alert=True)
        return
    result = None
    async with get_session() as session:
        duel = await session.get(BattleDuel, callback_data.d)
        if duel is None or duel.status != "accepted" or db_user.id not in (duel.challenger_id, duel.opponent_id):
            await callback.answer("Duel tugagan.", show_alert=True)
            return
        if _expired(duel):
            duel.status = "expired"
            await session.commit()
            await callback.answer("⌛ Duel muddati tugadi.", show_alert=True)
            return
        owned = {uc.id for uc, _c, _p in await BattleService.user_cards(session, db_user.id)}
        if not set(team) <= owned:
            await callback.answer("Tanlangan karta topilmadi.", show_alert=True)
            return
        if db_user.id == duel.challenger_id:
            duel.team_a = team
        else:
            duel.team_b = team
        if duel.team_a and duel.team_b:
            result = await _resolve_duel(session, duel)
        await session.commit()
    _DSEL.pop((callback_data.d, owner), None)
    if result is None:
        await edit_or_answer(callback, "✅ Kartalaringiz yashirin saqlandi.\n⏳ Raqib kartalarini tanlashini kutyapmiz — natija ikkalangizga yuboriladi.")
        return
    await edit_or_answer(callback, "⚔️ Duel yakunlandi — natija quyida.")
    for tg_id, text in result:
        try:
            await callback.bot.send_message(tg_id, text)
        except Exception:
            pass


async def _resolve_duel(session, duel: BattleDuel):
    """Ikkala jamoa tayyor: jangni o'tkazadi, har tomonga o'z nuqtai nazaridan matn qaytaradi [(tg_id, text)]."""
    cfg = await BattleService.get_config(session)
    ua = await session.get(User, duel.challenger_id)
    ub = await session.get(User, duel.opponent_id)

    async def build(uid: int, ids: list):
        cards = {uc.id: (uc, c, p) for uc, c, p in await BattleService.user_cards(session, uid)}
        return [(cards[i][1].character_name, element_of(cards[i][1]), cards[i][2]) for i in ids if i in cards]

    ta, tb = await build(ua.id, duel.team_a), await build(ub.id, duel.team_b)
    if len(ta) != TEAM_SIZE or len(tb) != TEAM_SIZE:
        duel.status = "expired"
        msg = "⚠️ Duel bekor qilindi: kartalardan biri endi mavjud emas."
        return [(int(ua.telegram_id), msg), (int(ub.telegram_id), msg)]
    rounds, wa, wb = BattleService.resolve(ta, tb, cfg["type_bonus_pct"])
    duel.status = "done"
    duel.winner_id = ua.id if wa > wb else (ub.id if wb > wa else None)

    def render(me_is_a: bool) -> str:
        my_w, op_w = (wa, wb) if me_is_a else (wb, wa)
        opp = ub if me_is_a else ua
        head = "🏆 <b>DUEL: G‘ALABA!</b>" if my_w > op_w else "💔 <b>DUEL: MAG‘LUBIYAT</b>"
        lines = [f"{head}\n━━━━━━━━━━━━━━━", f"👤 Raqib: <b>{esc(opp.display_name)}</b>\n"]
        for i, r in enumerate(rounds, 1):
            if not me_is_a:
                r = {"a": r["b"], "b": r["a"], "ea": r["eb"], "eb": r["ea"], "pa": r["pb"], "pb": r["pa"], "chance": 100 - r["chance"], "a_wins": not r["a_wins"]}
            lines.append(_round_line(i, r))
        lines.append(f"\n📊 Hisob: <b>{my_w} : {op_w}</b> · 🤝 do‘stona duel (coin yo‘q)")
        return "\n".join(lines)

    return [(int(ua.telegram_id), render(True)), (int(ub.telegram_id), render(False))]
