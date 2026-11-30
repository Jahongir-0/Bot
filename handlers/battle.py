"""Foydalanuvchi: ⚔️ JANG — 3 kartali jamoa tuzib, raqib bilan 3 raundlik duel."""
from __future__ import annotations

import logging
import math
from typing import Dict, List

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select

from database.session import get_session
from models.user import User
from services.battle_service import TEAM_SIZE, BattleService
from utils.callback_data import NavCb
from utils.elements import LABELS, element_of
from utils.formatting import esc, fmt_coins
from utils.tg_helpers import edit_or_answer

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
