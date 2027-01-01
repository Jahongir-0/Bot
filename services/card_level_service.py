"""Karta darajasi (level), unvon, kuch (power) va drop qoidalari.

- Rank o'zgarmaydi, faqat foydalanuvchining shu kartasi darajasi ko'tariladi.
- Daraja ko'tarish: coin bilan yoki shu kartani yana bir marta olish (dublikat) bilan.
- Drop ehtimoli rank tartib raqamiga (order) bog'langan: yuqori ranklar tasodifiy dropdan chiqariladi.
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
import math
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.card import Card
from models.user_card import UserCard
from services.settings_service import SettingsService
from services.user_service import InsufficientCoinsError, UserService
from utils.constants import get_rank_name_by_order, get_rarity_aliases, get_rarity_meta, is_rankless

logger = logging.getLogger(__name__)
_POWER_CACHE: Dict[str, Any] = {"ts": 0.0, "rows": []}

CFG_KEY = "card_level_config"
MULT_KEY = "rank_drop_mult"

# Unvonlar: hamma personajga (o'g'il/qiz/jonzot) mos, jinsga bog'liq bo'lmagan otlar.
LEVEL_TITLES = [
    ("🌱", "Uyg‘onish"),
    ("🌿", "Intilish"),
    ("🔥", "Jasorat"),
    ("⚡", "Mahorat"),
    ("⭐", "Yuksalish"),
    ("🌟", "Jilo"),
    ("💫", "Shuhrat"),
    ("🌠", "Buyuklik"),
    ("✨", "Ulug‘vorlik"),
    ("👑", "Afsona"),
]

DEFAULT_LEVEL_CONFIG: Dict[str, Any] = {
    "max_level": 10,
    "coin_cost_factor": 0.3,   # narx = karta qiymati x omil x joriy daraja (osonroq: avval 0.5)
    "power_step": 0.15,        # har bir daraja kuchni +15% oshiradi
    "power_max": 10000,        # kuch bundan oshmaydi (silliq cheklash); 0 = cheklovsiz
    "power_event_pct": 35,     # Event / auksion kartalari kuchi oddiy formulaning shuncha foizi (ular qimmat bo'lgani uchun)
    "power_per_1000": 10,      # KUCH = karta qiymati (coin) ning shuncha/1000 qismi (10 → qiymatning 1%): qimmat karta kuchliroq
    "dup_refund_percent": 50,  # maksimal darajada dublikat tushsa, qiymatning necha foizi coin bo'lib qaytadi
    "stars_per_level": 15,     # Stars narxi = shu son x joriy daraja
    "stars_max_level": 5,      # Stars bilan faqat shu darajagacha ko'tariladi
    "bot_sell_level_bonus_pct": 10,  # Botga sotishda har bir qo'shimcha daraja uchun +foiz (o'rtacha 10%)
    "merge_enabled": True,     # Birlashtirish yoqilgan/o'chiq
    "merge_count": 3,          # Birlashtirish uchun kerakli kartalar soni (standart 3)
    "merge_daily_limit": 5,    # Kuniga necha marta birlashtirish mumkin (standart 5, 0 = cheklovsiz)
    "merge_pairs": {"1": True, "2": True, "3": True, "4": True, "5": True},  # from_order -> from_order+1
    "merge_cost_1": 3,
    "merge_cost_2": 3,
    "merge_cost_3": 3,
    "merge_cost_4": 3,
    "merge_cost_5": 3,
    "base_power": {"1": 10, "2": 25, "3": 60, "4": 150, "5": 400, "6": 1000},
}

# rank tartib raqami -> tasodifiy dropdagi ko'paytiruvchi (0 = umuman tushmaydi)
DEFAULT_RANK_DROP_MULT: Dict[int, float] = {1: 1.0, 2: 1.0, 3: 1.0, 4: 0.15}
DROP_MULT_PRESETS = [0.0, 0.05, 0.15, 0.5, 1.0]


@dataclass
class UpgradeResult:
    success: bool
    message: str
    new_level: int = 0
    cost: int = 0


@dataclass
class DupResult:
    user_card_id: int
    level_before: int
    level_after: int
    maxed: bool
    refund: int


class CardLevelService:
    # ---------------------------------------------------------------- config
    @staticmethod
    async def get_config(session: AsyncSession) -> Dict[str, Any]:
        stored = await SettingsService.get_value(session, CFG_KEY, None)
        cfg = dict(DEFAULT_LEVEL_CONFIG)
        cfg["base_power"] = dict(DEFAULT_LEVEL_CONFIG["base_power"])
        cfg["merge_pairs"] = dict(DEFAULT_LEVEL_CONFIG["merge_pairs"])
        if isinstance(stored, dict):
            for k, v in stored.items():
                if k == "base_power" and isinstance(v, dict):
                    cfg["base_power"].update({str(a): int(b) for a, b in v.items()})
                elif k == "merge_pairs" and isinstance(v, dict):
                    cfg["merge_pairs"].update({str(a): bool(b) for a, b in v.items()})
                elif k.startswith("merge_cost_") and k.removeprefix("merge_cost_").isdigit():
                    cfg[k] = max(0, int(v))
                elif k in cfg:
                    cfg[k] = v
        cfg["max_level"] = max(2, min(50, int(cfg["max_level"])))
        cfg["merge_count"] = max(2, min(20, int(cfg.get("merge_count", 3))))
        cfg["merge_daily_limit"] = max(0, min(50, int(cfg.get("merge_daily_limit", 1))))
        cfg["merge_enabled"] = bool(cfg.get("merge_enabled", True))
        cfg["power_per_1000"] = max(1, min(1000, int(cfg.get("power_per_1000", 10) or 10)))
        cfg["power_max"] = max(0, min(1_000_000_000, int(cfg.get("power_max", 10000) or 0)))
        cfg["power_event_pct"] = max(1, min(300, int(cfg.get("power_event_pct", 35) or 35)))
        cfg["_power_over"] = await CardLevelService.get_power_overrides(session)
        try:  # kuch hisoblash uchun rank qiymatlari (bazaga yozilmaydi)
            cfg["_rcfg"] = await SettingsService.get_rarity_config(session)
        except Exception:  # pragma: no cover
            cfg["_rcfg"] = {}
        return cfg

    @staticmethod
    async def get_power_overrides(session: AsyncSession) -> Dict[str, int]:
        """Admin qo'lda belgilagan kartalar kuchi: {card_id: 1-darajadagi kuch}."""
        raw = await SettingsService.get_value(session, "card_power_overrides", {})
        out: Dict[str, int] = {}
        if isinstance(raw, dict):
            for key, val in raw.items():
                try:
                    if int(val) > 0:
                        out[str(int(key))] = int(val)
                except (TypeError, ValueError):
                    continue
        return out

    @staticmethod
    async def set_card_power(session: AsyncSession, card_id: int, value: Optional[int]) -> None:
        """value=None bo'lsa karta yana umumiy formula bo'yicha hisoblanadi."""
        data = await CardLevelService.get_power_overrides(session)
        if value is None:
            data.pop(str(int(card_id)), None)
        else:
            if not (1 <= int(value) <= 1_000_000_000):
                raise ValueError("Kuch 1 dan 1 000 000 000 gacha bo‘lishi kerak")
            data[str(int(card_id))] = int(value)
        await SettingsService.set_value(session, "card_power_overrides", data)
        _POWER_CACHE["ts"] = 0.0  # reyting keshini yangilaymiz

    @staticmethod
    async def set_config_value(session: AsyncSession, key: str, value: Any) -> None:
        cfg = await CardLevelService.get_config(session)
        is_merge_cost = key.startswith("merge_cost_") and key.removeprefix("merge_cost_").isdigit()
        if (key not in cfg and not is_merge_cost) or key == "base_power" or key.startswith("_"):
            raise ValueError("Noma’lum sozlama")
        if key == "merge_enabled":
            value = bool(value)
        elif key == "merge_count":
            value = max(2, min(20, int(value)))
        elif is_merge_cost:
            value = max(0, min(20, int(value)))
        elif key == "merge_daily_limit":
            value = max(0, min(50, int(value)))
        cfg[key] = value
        await SettingsService.set_value(session, CFG_KEY, {k: v for k, v in cfg.items() if not k.startswith("_")})

    @staticmethod
    async def get_drop_mults(session: AsyncSession) -> Dict[int, float]:
        stored = await SettingsService.get_value(session, MULT_KEY, None)
        out: Dict[int, float] = {}
        if isinstance(stored, dict):
            for k, v in stored.items():
                try:
                    out[int(k)] = max(0.0, float(v))
                except (TypeError, ValueError):
                    continue
        return out

    @staticmethod
    def mult_for(mults: Dict[int, float], order: int) -> float:
        if order in mults:
            return mults[order]
        return DEFAULT_RANK_DROP_MULT.get(order, 0.0)

    @staticmethod
    async def set_drop_mult(session: AsyncSession, order: int, mult: float) -> None:
        mults = await CardLevelService.get_drop_mults(session)
        mults[int(order)] = max(0.0, float(mult))
        await SettingsService.set_value(session, MULT_KEY, {str(k): v for k, v in mults.items()})

    @staticmethod
    def rarity_mult(mults: Dict[int, float], rarity: str) -> float:
        return CardLevelService.mult_for(mults, get_rarity_meta(rarity).order)

    # ---------------------------------------------------------------- hisob-kitob
    @staticmethod
    def title(level: int) -> Tuple[str, str]:
        idx = max(1, min(len(LEVEL_TITLES), int(level))) - 1
        return LEVEL_TITLES[idx]

    @staticmethod
    def title_text(level: int) -> str:
        emoji, name = CardLevelService.title(level)
        return f"{emoji} {name}"

    @staticmethod
    def level_frame_and_perk(level: int, max_level: int = 10) -> Tuple[str, str]:
        """Yuqori darajalardagi progressiv vizual ramka va afzallik matni."""
        lv = max(1, int(level or 1))
        if lv >= max_level:
            return "👑 Oltin Afsona Ramkasi", "✨ Maksimal kuch, elita bezak va yuqori savdo nufuzi"
        if lv >= 7:
            return "💠 Kristal Ramka", "⚡ Kuchli jang bonusi va vitrina nufuzi"
        if lv >= 4:
            return "🔥 Olovli Ramka", "💪 Yuqori kuch va auksionda yuqori joziba"
        if lv >= 2:
            return "🌿 Yashil Ramka", "📈 Kuch +15% har darajada oshib boradi"
        return "▫️ Oddiy Ramka", "🌱 Boshlang‘ich daraja — kuchaytirishga tayyor"

    @staticmethod
    def power(card_or_rarity, level: int, cfg: Dict[str, Any]) -> int:
        """KUCH = karta QIYMATI asosida (muvozanatli): qimmat karta kuchliroq, daraja kuchni oshiradi.

        - Oddiy karta: rank qiymati → kuch (masalan Mythic 40k, Divine 80k bo'lsa, Divine kuchliroq).
        - Event / admin auksioni kartasi: qo'yilgan (yakuniy) narxi qiymat bo'ladi → kuch ham shunga mos
          (Mythic event 90k bo'lsa, Divine (80k) dan ham kuchli).
        - Har bir daraja: +power_step (standart +15%).
        Eski formulaning 2 baravar o'sib ketishi (Event kartada 17 kvadrillion kuch) butunlay yo'qotildi.
        """
        per_1000 = max(1, int(cfg.get("power_per_1000", 10) or 10))
        rcfg = cfg.get("_rcfg") or {}
        if isinstance(card_or_rarity, str):
            value = 0
            for k, entry in rcfg.items():
                if str(k).strip().lower() == card_or_rarity.strip().lower() and isinstance(entry, dict):
                    value = int(entry.get("value", 0) or 0)
            if value <= 0:
                value = int(get_rarity_meta(card_or_rarity).default_base_value)
        else:
            value = CardLevelService.rank_value_for_card(card_or_rarity, rcfg)
        base = max(1, int(round(int(value) * per_1000 / 1000.0)))
        step = float(cfg.get("power_step", 0.15))
        grow = 1 + step * (max(1, int(level)) - 1)
        limit = int(cfg.get("power_max", 10000) or 0)
        if not isinstance(card_or_rarity, str):
            override = (cfg.get("_power_over") or {}).get(str(getattr(card_or_rarity, "id", "")))
            if override:  # admin qo'lda bergan kuch: faqat qattiq chegara qo'llanadi
                raw = int(round(int(override) * grow))
                return min(raw, limit) if limit else raw
            if is_rankless(getattr(card_or_rarity, "media_type", None)):  # Futbol/Mashina: mashhurlikka qarab
                base = CardLevelService.popularity_power(card_or_rarity, cfg)
            elif CardLevelService.is_event_like(card_or_rarity):  # Event/auksion kartalari qimmat: kuchi kamaytiriladi
                base = max(1, int(round(base * int(cfg.get("power_event_pct", 35)) / 100.0)))
        raw = base * grow
        if limit:  # silliq cheklash: kuch limitga yaqinlashadi, lekin hech qachon oshmaydi va tartib saqlanadi
            raw = limit * math.tanh(raw / limit)
        return max(1, int(round(raw)))

    @staticmethod
    def popularity_power(card: Card, cfg: Optional[Dict[str, Any]] = None) -> int:
        """Futbol/Mashina kuchi: oddiy ranklar kuchiga nisbatan (ikkinchi eng kuchli rankning 30%..100% i).

        Mashhurlik (1..100) chiziqli tarzda shu oraliqqa tushadi; ma'lumot bo'lmasa ism bo'yicha barqaror o'rtacha qiymat.
        """
        cfg = cfg or {}
        md = card.metadata_json if isinstance(getattr(card, "metadata_json", None), dict) else {}
        try:
            pop = int(float(md.get("popularity")))
        except (TypeError, ValueError):
            pop = 0
        digest = int(hashlib.sha1(str(card.character_name or "").casefold().encode("utf-8")).hexdigest()[:8], 16)
        if not 1 <= pop <= 100:
            pop = 30 + digest % 31
        values = set()
        for k, entry in (cfg.get("_rcfg") or {}).items():
            if not isinstance(entry, dict) or str(k).strip().lower() in ("event", "football", "car"):
                continue
            v = int(entry.get("value", 0) or 0)
            if v > 0:
                values.add(v)
        ordered = sorted(values)
        ref_value = ordered[-2] if len(ordered) > 1 else (ordered[0] if ordered else 10000)
        per_1000 = max(1, int(cfg.get("power_per_1000", 10) or 10))
        ref = max(10, ref_value * per_1000 / 1000.0)
        jitter = 1 + ((digest % 7) - 3) / 100.0
        return max(1, int(round(ref * (0.3 + 0.7 * pop / 100.0) * jitter)))

    @staticmethod
    def is_event_like(card: Card) -> bool:
        md = card.metadata_json if isinstance(getattr(card, "metadata_json", None), dict) else {}
        try:
            sold_at_price = int(md.get("sale_value") or 0) > 0
        except (TypeError, ValueError):
            sold_at_price = False
        return bool(
            sold_at_price
            or getattr(card, "is_event_card", False)
            or getattr(card, "event_category_id", None) is not None
            or str(getattr(card, "rarity", "") or "").strip().lower() == "event"
        )

    @staticmethod
    def upgrade_cost(base_value: int, level: int, cfg: Dict[str, Any]) -> int:
        factor = float(cfg.get("coin_cost_factor", 0.5))
        return max(100, int(round(int(base_value) * factor * max(1, int(level)))))

    @staticmethod
    def bot_sell_price(rank_base_value: int, level: int, cfg: Dict[str, Any]) -> Tuple[int, int, int]:
        """Botga sotish narxi: (jami, rank_narxi, daraja_bonusi).

        Lvl 1 -> rank_narxi. Har +1 lvl uchun bot_sell_level_bonus_pct% (standart +10%) qo'shiladi.
        """
        base = max(1, int(rank_base_value or 0))
        lv = max(1, int(level or 1))
        pct = max(0, int(cfg.get("bot_sell_level_bonus_pct", 10)))
        bonus = int(round(base * (pct / 100.0) * (lv - 1))) if lv > 1 and pct > 0 else 0
        return base + bonus, base, bonus

    @staticmethod
    def rank_value_for_card(card: Card, rcfg: Dict[str, Dict[str, int]]) -> int:
        """Kartaning joriy coin qiymati.

        Tartib: 1) event/auksion boshlanganda berilgan qiymat (`sale_value`), 2) Event kartasi — o'z qiymati,
        3) oddiy karta — rankning qiymati.
        """
        md = card.metadata_json if isinstance(getattr(card, "metadata_json", None), dict) else {}
        try:
            sale = int(md.get("sale_value") or 0)
        except (TypeError, ValueError):
            sale = 0
        if sale > 0:
            return sale
        rarity_low = (card.rarity or "").strip().lower()
        if rarity_low == "event" or getattr(card, "event_category_id", None) is not None:
            if int(card.base_value or 0) > 0:
                return int(card.base_value)
        for k, entry in (rcfg or {}).items():
            if str(k).strip().lower() == rarity_low and isinstance(entry, dict):
                val = int(entry.get("value", 0) or 0)
                if val > 0:
                    return val
        if int(card.base_value or 0) > 0:
            return int(card.base_value)
        return max(1, int(get_rarity_meta(card.rarity).default_base_value))

    @staticmethod
    def stars_to_coins(stars: int, packages) -> int:
        """Stars narxini Stars tarifidagi coin qiymatiga aylantiradi.

        Aniq tarif bo'lsa — o'sha (50 Stars = 100k coin bo'lsa 100k). Aniq tarif yo'q bo'lsa — undan BIR PAST tarif
        (tarifda 5 va 10 bor, kartani 7 Stars ga olgan bo'lsa — 5 Stars narxi). Eng kichik tarifdan ham kam bo'lsa —
        eng kichik tarifga mutanosib.
        """
        stars = int(stars or 0)
        pk = sorted(
            [(int(p["stars"]), int(p["coins"])) for p in (packages or []) if int(p.get("stars", 0)) > 0],
            key=lambda x: x[0],
        )
        if stars <= 0 or not pk:
            return 0
        lower = [p for p in pk if p[0] <= stars]
        if lower:
            return int(lower[-1][1])
        return max(1, int(round(pk[0][1] * stars / pk[0][0])))

    @staticmethod
    def value_for_user_card(uc, card: Card, rcfg, packages) -> int:
        """Botga sotish uchun shu nusxaning qiymati. Event kartasini Stars bilan olgan bo'lsa — Stars tarifidagi coin qiymati."""
        if (
            getattr(uc, "acquired_via", "") == "event"
            and int(getattr(uc, "acquired_price_coins", 0) or 0) == 0
            and int(getattr(uc, "acquired_price_stars", 0) or 0) > 0
        ):
            val = CardLevelService.stars_to_coins(int(uc.acquired_price_stars), packages)
            if val > 0:
                return val
        return CardLevelService.rank_value_for_card(card, rcfg)

    # ---------------------------------------------------------------- amallar
    @staticmethod
    async def upgrade_with_coins(session: AsyncSession, user_id: int, user_card_id: int) -> UpgradeResult:
        await UserService.lock_user(session, user_id)
        uc = await session.get(UserCard, user_card_id, populate_existing=True)
        if uc is None or uc.user_id != user_id:
            return UpgradeResult(False, "Karta topilmadi.")
        card = await session.get(Card, uc.card_id)
        if card is None:
            return UpgradeResult(False, "Karta topilmadi.")
        cfg = await CardLevelService.get_config(session)
        rcfg = await SettingsService.get_rarity_config(session)
        level = int(uc.level or 1)
        if level >= cfg["max_level"]:
            return UpgradeResult(False, "👑 Bu karta allaqachon eng yuqori darajada.", level)
        card_val = CardLevelService.rank_value_for_card(card, rcfg)
        cost = CardLevelService.upgrade_cost(card_val, level, cfg)
        try:
            await UserService.debit_coins(
                session, user_id, cost, "card_level_up", f"Level up: {card.character_name} {level}->{level + 1}"
            )
        except InsufficientCoinsError:
            return UpgradeResult(False, f"🪙 Coin yetarli emas. Kerak: {cost:,} 🪙", level, cost)
        uc.level = level + 1
        await session.flush()
        return UpgradeResult(True, "ok", uc.level, cost)

    @staticmethod
    async def apply_duplicate(session: AsyncSession, user_id: int, card: Card) -> Optional[DupResult]:
        """Foydalanuvchida bor kartadan yana tushsa: +1 daraja (maksimalda: coin qaytariladi)."""
        uc = (
            await session.execute(
                select(UserCard).where(UserCard.user_id == user_id, UserCard.card_id == card.id).limit(1)
            )
        ).scalar_one_or_none()
        if uc is None:
            return None
        cfg = await CardLevelService.get_config(session)
        before = int(uc.level or 1)
        if before >= cfg["max_level"]:
            refund = int(int(card.base_value) * int(cfg.get("dup_refund_percent", 50)) / 100)
            if refund > 0:
                await UserService.credit_coins(
                    session, user_id, refund, "card_duplicate_refund", f"Dublikat (max daraja): {card.character_name}"
                )
            return DupResult(uc.id, before, before, True, refund)
        uc.level = before + 1
        await session.flush()
        return DupResult(uc.id, before, uc.level, False, 0)

    @staticmethod
    async def total_power(session: AsyncSession, user_id: int) -> int:
        cfg = await CardLevelService.get_config(session)
        rows = (
            await session.execute(
                select(UserCard.level, Card)
                .join(Card, Card.id == UserCard.card_id)
                .where(UserCard.user_id == user_id)
            )
        ).all()
        return sum(CardLevelService.power(c, int(lv or 1), cfg) for lv, c in rows)

    @staticmethod
    async def top_power(session: AsyncSession, limit: int = 10):
        """Eng kuchli kolleksiya egalari: [(User, umumiy_kuch)] — 60 soniya keshlanadi."""
        from models.user import User

        now = time.monotonic()
        if now - _POWER_CACHE["ts"] < 60 and _POWER_CACHE["rows"]:
            ranked = _POWER_CACHE["rows"]
        else:
            cfg = await CardLevelService.get_config(session)
            rows = (
                await session.execute(
                    select(UserCard.user_id, UserCard.level, Card).join(Card, Card.id == UserCard.card_id)
                )
            ).all()
            totals: Dict[int, int] = {}
            for uid, lv, rarity in rows:
                totals[uid] = totals.get(uid, 0) + CardLevelService.power(rarity, int(lv or 1), cfg)  # rarity = Card obyekti
            ranked = sorted(totals.items(), key=lambda x: -x[1])[:50]
            _POWER_CACHE["ts"], _POWER_CACHE["rows"] = now, ranked
        out = []
        from services.admin_service import AdminService

        excluded = set(await AdminService.get_excluded_admin_user_ids(session))
        for uid, val in ranked:
            if uid in excluded:
                continue
            u = await session.get(User, uid)
            if u is not None:
                out.append((u, val))
            if len(out) >= limit:
                break
        return out

    # ---------------------------------------------------------------- Stars bilan ko'tarish
    @staticmethod
    def stars_price(level: int, cfg: Dict[str, Any]) -> int:
        return max(1, int(cfg.get("stars_per_level", 20)) * max(1, int(level)))

    @staticmethod
    async def validate_stars_upgrade(
        session: AsyncSession, user_id: int, user_card_id: int, target_level: int, total_amount: int
    ) -> Tuple[bool, str]:
        uc = await session.get(UserCard, user_card_id)
        if uc is None or uc.user_id != user_id:
            return False, "Karta topilmadi."
        cfg = await CardLevelService.get_config(session)
        level = int(uc.level or 1)
        if target_level != level + 1:
            return False, "Karta darajasi o‘zgargan. Qaytadan urinib ko‘ring."
        if target_level > min(int(cfg["stars_max_level"]), int(cfg["max_level"])):
            return False, "Bu darajaga Stars bilan ko‘tarib bo‘lmaydi."
        if int(total_amount) != CardLevelService.stars_price(level, cfg):
            return False, "Narx o‘zgargan. Qaytadan urinib ko‘ring."
        return True, "ok"

    @staticmethod
    async def apply_stars_upgrade(session: AsyncSession, user_id: int, user_card_id: int, target_level: int) -> Optional[int]:
        """To'lov tasdiqlangach darajani ko'taradi. Takroriy xabar bo'lsa (daraja allaqachon ko'tarilgan) None."""
        uc = await session.get(UserCard, user_card_id)
        if uc is None or uc.user_id != user_id:
            return None
        if int(uc.level or 1) != target_level - 1:
            return None
        uc.level = target_level
        await session.flush()
        return target_level


    # ---------------------------------------------------------------- Birlashtirish (Bot 2.5)
    @staticmethod
    def merge_options(cfg: Dict[str, Any]):
        """[(manba rank tartibi, kerakli kartalar soni)] — faqat yoqilgan juftliklar."""
        if not bool(cfg.get("merge_enabled", True)):
            return []
        from utils.constants import get_runtime_ranks

        ranks = sorted(get_runtime_ranks(), key=lambda r: int(r.get("order", 99)))
        orders = [
            int(r.get("order", 0))
            for r in ranks
            if int(r.get("order", 0)) > 0
            and str(r.get("name", "")).strip().lower() != "eternal"
        ]
        if not orders:
            orders = [1, 2, 3, 4, 5, 6]
        max_ord = max(orders)
        pairs = cfg.get("merge_pairs") if isinstance(cfg.get("merge_pairs"), dict) else {}
        out = []
        for order in orders:
            if order >= max_ord:
                continue
            raw_cost = int(cfg.get(f"merge_cost_{order}", cfg.get("merge_count", 3)))
            if pairs.get(str(order), True) and raw_cost > 0:
                cost = max(2, raw_cost)
                out.append((order, cost))
        return out

    @staticmethod
    async def merge_used_today(session: AsyncSession, user_id: int) -> int:
        from datetime import datetime, time as dt_time, timezone
        from sqlalchemy import func
        from models.base import utcnow
        from models.v2_features import CardHistory

        now = utcnow()
        start_dt = datetime.combine(now.date(), dt_time.min, tzinfo=timezone.utc)
        cnt = (
            await session.execute(
                select(func.count(CardHistory.id)).where(
                    CardHistory.event_type == "merge",
                    CardHistory.to_user_id == user_id,
                    CardHistory.created_at >= start_dt,
                )
            )
        ).scalar_one()
        return int(cnt or 0)

    @staticmethod
    async def _spare_cards(session: AsyncSession, user_id: int, order: int):
        """Birlashtirish uchun yaroqli kartalar:
        - is_locked = False (market/auksion/trade/transferda emas)
        - is_showcased = False (vitrinada emas)
        - is_favorite = False (sevimlida emas)
        - level == 1 (lvl ko'tarilgan kartalar ASLO tanlanmaydi!)
        """
        names = get_rarity_aliases(get_rank_name_by_order(order))
        if not names:
            return []
        from sqlalchemy import func

        rows = (
            await session.execute(
                select(UserCard)
                .join(Card, Card.id == UserCard.card_id)
                .where(
                    UserCard.user_id == user_id,
                    UserCard.is_locked.is_(False),
                    UserCard.is_showcased.is_(False),
                    UserCard.is_favorite.is_(False),
                    UserCard.level == 1,
                    func.lower(Card.rarity).in_(names),
                )
                .order_by(UserCard.id.asc())
            )
        ).scalars().all()
        return list(rows)

    @staticmethod
    async def count_spare(session: AsyncSession, user_id: int, order: int) -> int:
        return len(await CardLevelService._spare_cards(session, user_id, order))

    @staticmethod
    async def merge(session: AsyncSession, user_id: int, order: int) -> Tuple[bool, str, Optional[Card]]:
        """`cost` ta tasodifiy mos kartani topshirib, keyingi rankdan bitta yangi karta olish."""
        import random
        from sqlalchemy import func
        from models.v2_features import CardHistory
        from services.user_service import UserService

        cfg = await CardLevelService.get_config(session)
        if not bool(cfg.get("merge_enabled", True)):
            return False, "🔮 Birlashtirish tizimi hozircha vaqtincha o‘chirilgan.", None

        daily_limit = max(0, int(cfg.get("merge_daily_limit", 1)))
        if daily_limit > 0:
            used_today = await CardLevelService.merge_used_today(session, user_id)
            if used_today >= daily_limit:
                return (
                    False,
                    f"⏳ Bugungi birlashtirish limiti tugadi ({used_today}/{daily_limit}). Ertaga qayta urinib ko‘ring.",
                    None,
                )

        cost = dict(CardLevelService.merge_options(cfg)).get(order)
        if not cost:
            return False, "Bu rank juftligida birlashtirish o‘chirilgan.", None

        spare = await CardLevelService._spare_cards(session, user_id, order)
        if len(spare) < cost:
            return (
                False,
                f"⚠️ Yetarli yaroqli karta yo‘q: kerak <b>{cost} ta</b>, yaroqli <b>{len(spare)} ta</b>.\n"
                "<i>(Sevimli ❤️, Vitrina 🖼, darajasi 1 dan katta ⬆️ yoki savdoda band kartalar olinmaydi.)</i>",
                None,
            )

        next_name = get_rank_name_by_order(order + 1)
        next_names = get_rarity_aliases(next_name)
        owned_ids = select(UserCard.card_id).where(UserCard.user_id == user_id)
        pool = (
            await session.execute(
                select(Card).where(
                    Card.is_available.is_(True),
                    Card.is_deleted.is_(False),
                    Card.is_event_card.is_(False),
                    Card.dropped_count < Card.drop_limit,
                    func.lower(Card.rarity).in_(next_names),
                    Card.id.not_in(owned_ids),
                )
            )
        ).scalars().all()
        if not pool:
            return False, f"Hozircha {next_name} kartalari mavjud emas (hammasi tarqatilgan yoki sizda bor).", None

        chosen_to_burn = random.sample(spare, cost)
        reward = random.choice(list(pool))
        burned_card_ids = [uc.card_id for uc in chosen_to_burn]
        for uc in chosen_to_burn:
            await session.delete(uc)
        await session.flush()
        from services.card_cycle_service import CardCycleService

        for _cid in burned_card_ids:
            await CardCycleService.release_copy(session, _cid)  # sarflangan nusxalar bot hisobiga ketdi

        rcfg = await SettingsService.get_rarity_config(session)
        reward_val = CardLevelService.rank_value_for_card(reward, rcfg)
        reward.dropped_count = int(reward.dropped_count or 0) + 1
        new_uc = UserCard(
            user_id=user_id,
            card_id=reward.id,
            acquired_via="merge",
            card_state="OWNED",
            acquired_price_coins=reward_val,
        )
        session.add(new_uc)
        await session.flush()
        new_uc.serial_number = 10000 + new_uc.id
        session.add(
            CardHistory(
                card_id=reward.id,
                user_card_id=new_uc.id,
                event_type="merge",
                to_user_id=user_id,
                price=reward_val,
                details={"from_order": order, "consumed": cost},
            )
        )
        await UserService.recompute_card_counts(session, user_id, add_xp=50)
        return True, "ok", reward
