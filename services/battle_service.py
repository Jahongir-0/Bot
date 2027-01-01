"""Karta janglari (duel): 3 kartali jamoa, 3 raund, tur ustunligi, tasodif va kunlik cheklovlar.

Ma'lumot `User.stats["battle"]` ichida saqlanadi (jadval/migratsiya shart emas):
  {"day": "YYYY-MM-DD", "fights": n, "uses": {"card_id": n}, "wins": n, "losses": n, "rating": n}
"""
from __future__ import annotations

import logging
import random
from typing import Any, Dict, List, Optional, Tuple

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import utcnow
from models.card import Card
from models.user import User
from models.user_card import UserCard
from services.card_level_service import CardLevelService
from services.settings_service import SettingsService
from services.user_service import UserService
from utils.elements import element_of, type_multiplier

logger = logging.getLogger(__name__)

KEY = "battle_config"
DEFAULT_CFG: Dict[str, Any] = {
    "enabled": True,
    "daily_limit": 5,        # kuniga nechta jang
    "card_daily_uses": 3,    # har karta kuniga necha marta qatnashadi
    "win_reward": 60,        # g'alaba uchun asosiy coin
    "loss_reward": 10,       # mag'lubiyat uchun tasalli coin
    "type_bonus_pct": 30,    # tur ustunligi (%)
    "match_range_pct": 35,   # raqib kuchi farqi (%)
    "defense_reward": 15,    # jamoasi himoya qilib yutgan (offlayn) raqibga coin
    "rating_win": 15,
    "rating_loss": 8,
    "rematch_days": 30,      # bitta raqib bilan qayta jang qilish uchun kutish (kun)
}
TEAM_SIZE = 3


def today_key() -> str:
    """Toshkent kuni: kunlik limit soat 00:00 da yangilanadi (avval 05:00 da yangilanardi)."""
    from datetime import timedelta as _td, timezone as _tz

    return utcnow().astimezone(_tz(_td(hours=5))).date().isoformat()


def rank_fighters(rows) -> list:
    """rows: [(user, jang holati)]. Jang qilganlar: reyting, keyin g'alaba ko'p, mag'lubiyat kam."""
    fought = [
        (int(b.get("rating") or 0), int(b.get("wins") or 0), int(b.get("losses") or 0), user)
        for user, b in rows
        if isinstance(b, dict) and int(b.get("wins") or 0) + int(b.get("losses") or 0) > 0
    ]
    fought.sort(key=lambda x: (-x[0], -x[1], x[2], x[3].id))
    return fought


def week_key() -> str:
    """Toshkent vaqti bo'yicha hafta belgisi (haftalik turnir uchun)."""
    from datetime import timedelta as _td, timezone as _tz

    return utcnow().astimezone(_tz(_td(hours=5))).strftime("%G-W%V")


class BattleService:
    @staticmethod
    async def get_config(session: AsyncSession) -> Dict[str, Any]:
        cfg = dict(DEFAULT_CFG)
        stored = await SettingsService.get_value(session, KEY, None)
        if isinstance(stored, dict):
            for k in DEFAULT_CFG:
                if k in stored:
                    cfg[k] = stored[k]
        try:
            for k in ("daily_limit", "card_daily_uses", "win_reward", "loss_reward", "defense_reward", "type_bonus_pct", "match_range_pct", "rating_win", "rating_loss", "rematch_days"):
                cfg[k] = max(0, int(cfg[k]))
        except (TypeError, ValueError):
            return dict(DEFAULT_CFG)
        cfg["enabled"] = bool(cfg["enabled"])
        return cfg

    @staticmethod
    async def set_config(session: AsyncSession, **fields) -> Dict[str, Any]:
        cfg = await BattleService.get_config(session)
        cfg.update(fields)
        await SettingsService.set_value(session, KEY, cfg)
        return cfg

    # ------------------------------------------------------------------ holat
    @staticmethod
    def state(user: User) -> Dict[str, Any]:
        st = user.stats if isinstance(user.stats, dict) else {}
        b = dict(st.get("battle") or {})
        today = today_key()
        if b.get("day") != today:
            b = {**b, "day": today, "fights": 0, "uses": {}}
        if b.get("week") != week_key():  # yangi hafta: haftalik g'alabalar nolga tushadi
            b["week"] = week_key()
            b["week_wins"] = 0
        b.setdefault("week_wins", 0)
        b.setdefault("wins", 0)
        b.setdefault("losses", 0)
        b.setdefault("rating", 0)
        b.setdefault("fights", 0)
        b.setdefault("uses", {})
        return b

    @staticmethod
    def save_state(user: User, b: Dict[str, Any]) -> None:
        st = dict(user.stats) if isinstance(user.stats, dict) else {}
        st["battle"] = b
        user.stats = st

    @staticmethod
    async def leaderboard(session: AsyncSession) -> list:
        """Bot va WebApp uchun bitta reyting: [(reyting, g'alaba, mag'lubiyat, User)]."""
        from services.admin_service import AdminService

        conds = [User.is_banned.is_(False), User.stats.is_not(None)]
        excluded = await AdminService.get_excluded_admin_user_ids(session)
        if excluded:
            conds.append(User.id.not_in(excluded))
        users = (await session.execute(select(User).where(*conds))).scalars().all()
        return rank_fighters((u, u.stats.get("battle")) for u in users if isinstance(u.stats, dict))

    # ------------------------------------------------------------------ kartalar
    @staticmethod
    async def user_cards(session: AsyncSession, user_id: int) -> List[Tuple[UserCard, Card, int]]:
        """[(UserCard, Card, kuch)] kuch kamayish tartibida."""
        lvl_cfg = await CardLevelService.get_config(session)
        rows = (
            await session.execute(
                select(UserCard, Card).join(Card, Card.id == UserCard.card_id).where(UserCard.user_id == user_id, Card.is_deleted.is_(False))
            )
        ).all()
        items = [(uc, c, CardLevelService.power(c, uc.level, lvl_cfg)) for uc, c in rows]
        items.sort(key=lambda x: -x[2])
        return items

    @staticmethod
    def cards_left(b: Dict[str, Any], card_id: int, cfg: Dict[str, Any]) -> int:
        return max(0, cfg["card_daily_uses"] - int(b["uses"].get(str(card_id), 0)))

    # ------------------------------------------------------------------ raqib
    @staticmethod
    def recent_opponents(b: Dict[str, Any], cfg: Dict[str, Any]) -> set:
        """Yaqinda jang qilingan raqiblar: ular qayta tushmaydi (1 odam bilan faqat 1 marta)."""
        days = max(1, int(cfg.get("rematch_days", 30)))
        limit = (utcnow() - timedelta(days=days)).isoformat()
        out = set()
        for k, v in (b.get("opps") or {}).items():
            if str(v) >= limit and str(k).isdigit():
                out.add(int(k))
        return out

    @staticmethod
    async def find_opponent(session: AsyncSession, me: User, my_power: int, cfg: Dict[str, Any]):
        """Kuchi eng MOS (online-offlinega qaramasdan) va yaqinda jang qilinmagan raqib. Topilmasa None.

        Barcha jamoasi bor foydalanuvchilar orasidan tasodifiy nomzodlar olinadi, kuchi bo'yicha
        eng yaqinlari ichidan biri tanlanadi; diapazon bosqichma-bosqich kengayadi.
        """
        recent = BattleService.recent_opponents(BattleService.state(me), cfg)
        cand_ids = [
            uid
            for (uid,) in (
                await session.execute(
                    select(User.id)
                    .where(User.id != me.id, User.is_banned.is_(False), User.total_cards >= TEAM_SIZE)
                    .order_by(func.random())
                    .limit(90)
                )
            ).all()
            if uid not in recent
        ]
        scored = []
        for uid in cand_ids[:45]:
            cards = (await BattleService.user_cards(session, uid))[:TEAM_SIZE]
            if len(cards) < TEAM_SIZE:
                continue
            scored.append((abs(sum(p for _uc, _c, p in cards) - my_power), uid, cards))
        for rng in (cfg["match_range_pct"], int(cfg["match_range_pct"] * 1.6), 100):
            ok = [s for s in scored if s[0] <= my_power * rng / 100]
            if ok:
                ok.sort(key=lambda s: s[0])
                _d, uid, cards = random.choice(ok[:3])
                return await session.get(User, uid), cards
        return None

    @staticmethod
    async def pick_opponent(session: AsyncSession, me: User, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """Jangdan OLDIN ko'rsatiladigan raqib: {user_id, name, team:[(ism, element, kuch)], bot, scale}."""
        mine = (await BattleService.user_cards(session, me.id))[:TEAM_SIZE]
        my_power = sum(p for _uc, _c, p in mine) or 1
        found = await BattleService.find_opponent(session, me, my_power, cfg)
        if found:
            opp, opp_cards = found
            return {
                "user_id": opp.id, "name": opp.display_name, "bot": False, "scale": 1.0,
                "team": [(c.character_name, element_of(c), p) for _uc, c, p in opp_cards],
            }
        scale = random.uniform(0.85, 1.1)
        team = []
        for i, (_uc, c, p) in enumerate(mine or [(None, None, 100)] * TEAM_SIZE):
            team.append((f"Bot-{i + 1}", random.choice(["fire", "earth", "water", "light", "dark"]), max(1, int(p * scale))))
        return {"user_id": 0, "name": "🤖 Bot jangchisi", "bot": True, "scale": scale, "team": team}

    # ------------------------------------------------------------------ jang
    @staticmethod
    def resolve(team_a: List[Tuple[str, str, int]], team_b: List[Tuple[str, str, int]], bonus_pct: int) -> Tuple[List[dict], int, int]:
        """team: [(ism, element, kuch)]. Raund g'olibi kuch nisbatiga qarab tasodif bilan aniqlanadi."""
        rounds: List[dict] = []
        wa = wb = 0
        for (na, ea, pa), (nb, eb, pb) in zip(team_a, team_b):
            ea_pow = pa * type_multiplier(ea, eb, bonus_pct)
            eb_pow = pb * type_multiplier(eb, ea, bonus_pct)
            total = max(ea_pow + eb_pow, 1)
            p_a = min(0.9, max(0.1, ea_pow / total))  # eng kuchlisi ham 90% dan yuqori yutmaydi
            a_wins = random.random() < p_a
            if a_wins:
                wa += 1
            else:
                wb += 1
            rounds.append({"a": na, "b": nb, "ea": ea, "eb": eb, "pa": pa, "pb": pb, "chance": round(p_a * 100), "a_wins": a_wins})
        return rounds, wa, wb

    @staticmethod
    async def fight(session: AsyncSession, me: User, selected_uc_ids: List[int], opponent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        cfg = await BattleService.get_config(session)
        if not cfg["enabled"]:
            return {"ok": False, "error": "Janglar hozircha o‘chirilgan."}
        if len(selected_uc_ids) != TEAM_SIZE:
            return {"ok": False, "error": f"{TEAM_SIZE} ta karta tanlang."}
        # Parallel janglar (bot + WebApp) kunlik limitdan oshmasin: holat qulf ostida qayta o'qiladi
        me = await UserService.lock_user(session, me.id)
        b = BattleService.state(me)
        if b["fights"] >= cfg["daily_limit"]:
            return {"ok": False, "error": f"Bugungi jang limiti tugadi ({cfg['daily_limit']} ta). Ertaga qaytib keling."}
        mine = {uc.id: (uc, c, p) for uc, c, p in await BattleService.user_cards(session, me.id)}
        team = []
        for uid_ in selected_uc_ids:
            if uid_ not in mine:
                return {"ok": False, "error": "Tanlangan karta topilmadi."}
            uc, c, p = mine[uid_]
            if BattleService.cards_left(b, c.id, cfg) <= 0:
                return {"ok": False, "error": f"«{c.character_name}» bugun dam oldi (kuniga {cfg['card_daily_uses']} marta)."}
            team.append((uc, c, p))
        my_power = sum(p for _uc, _c, p in team)
        opp = None
        if opponent and not opponent.get("bot") and opponent.get("user_id"):
            opp = await session.get(User, int(opponent["user_id"]))
            if opp is not None:
                fresh = (await BattleService.user_cards(session, opp.id))[:TEAM_SIZE]
                opp_team = [(c.character_name, element_of(c), p) for _uc, c, p in fresh]
                opp_name = opp.display_name
                opp_is_bot = False
        if opp is None:
            if opponent and opponent.get("bot"):
                opp_name, opp_is_bot, opp_team = "🤖 Bot jangchisi", True, [tuple(x) for x in opponent["team"]]
            else:
                found = await BattleService.find_opponent(session, me, my_power, cfg)
                if found:
                    opp, opp_cards = found
                    opp_name, opp_is_bot = opp.display_name, False
                    opp_team = [(c.character_name, element_of(c), p) for _uc, c, p in opp_cards]
                else:
                    opp_name, opp_is_bot = "🤖 Bot jangchisi", True
                    scale = random.uniform(0.85, 1.1)
                    opp_team = [(f"Bot-{i + 1}", random.choice(["fire", "earth", "water", "light", "dark"]), max(1, int(p * scale))) for i, (_uc, _c, p) in enumerate(team)]
        opp_power = sum(p for _n, _e, p in opp_team)
        my_team = [(c.character_name, element_of(c), p) for _uc, c, p in team]
        rounds, wa, wb = BattleService.resolve(my_team, opp_team, cfg["type_bonus_pct"])
        won = wa > wb
        ratio = min(2.0, max(0.5, opp_power / max(my_power, 1)))
        reward = int(cfg["win_reward"] * ratio) if won else cfg["loss_reward"]
        if reward > 0:
            await UserService.credit_coins(
                session, me.id, reward, "battle_reward", "Jang mukofoti" + (" (g‘alaba)" if won else ""), meta={"won": won, "opp": opp_name}
            )
        defender_reward = 0
        if opp is not None and not won and cfg["defense_reward"] > 0:
            defender_reward = int(cfg["defense_reward"])
            await UserService.credit_coins(
                session, opp.id, defender_reward, "battle_reward", "Jang himoyasi (g‘alaba)", meta={"defense": True, "attacker": me.display_name}
            )
        b["fights"] += 1
        if opp is not None:  # shu raqib bilan keyingi kunlarda qayta jang qilinmaydi
            opps = dict(b.get("opps") or {})
            opps[str(opp.id)] = utcnow().isoformat()
            keep = (utcnow() - timedelta(days=max(1, int(cfg.get("rematch_days", 30))))).isoformat()
            b["opps"] = {k: v for k, v in opps.items() if str(v) >= keep}
        for uc, c, _p in team:
            b["uses"][str(c.id)] = int(b["uses"].get(str(c.id), 0)) + 1
        if won:
            b["week_wins"] = int(b.get("week_wins", 0)) + 1
            b["wins"] += 1
            b["rating"] += cfg["rating_win"]
        else:
            b["losses"] += 1
            b["rating"] = max(0, b["rating"] - cfg["rating_loss"])
        hist = list(b.get("history") or [])
        hist.insert(0, {"opp": opp_name, "won": won, "score": f"{wa}:{wb}", "reward": reward, "at": utcnow().isoformat()})
        b["history"] = hist[:10]
        BattleService.save_state(me, b)
        return {
            "ok": True, "won": won, "rounds": rounds, "wa": wa, "wb": wb, "reward": reward,
            "opp_name": opp_name, "opp_is_bot": opp_is_bot, "opp_tg_id": (opp.telegram_id if opp is not None else None),
            "defender_reward": defender_reward, "my_power": my_power, "opp_power": opp_power,
            "fights_left": cfg["daily_limit"] - b["fights"], "rating": b["rating"],
        }
