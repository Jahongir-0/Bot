import copy
import time
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from models.admin import Setting
from utils.cache_scope import cache_scope
from utils.constants import DEFAULT_DROP_RULES, DEFAULT_SETTINGS, get_rarity_meta, list_rarities


# Sozlamalar juda tez-tez o'qiladi (har drop/claim/profilda): 15 soniyalik xotira keshi DB so'rovlarini keskin kamaytiradi
_CACHE: Dict[Any, Any] = {}
_CACHE_TTL = 15.0

STARS_MAX_PACKAGES = 8
STARS_MIN = 1
STARS_MAX = 100_000
COINS_MAX = 1_000_000_000

GROUP_REWARD_DEFAULTS: Dict[str, Any] = {
    "enabled": True,
    "per_member": True,
    "per_member_coins": 1000,
    "flat_coins": 1000,
    "min_members": 5,
    "give_epic_card": True,
}


class SettingsService:
    @staticmethod
    async def get_value(session: AsyncSession, key: str, default: Any = None) -> Any:
        ck = (cache_scope(session), key)
        hit = _CACHE.get(ck)
        if hit is not None and time.monotonic() - hit[0] < _CACHE_TTL:
            found, val = hit[1], hit[2]
        else:
            row = await session.get(Setting, key)
            found = row is not None
            val = row.value.get("data") if found else None
            _CACHE[ck] = (time.monotonic(), found, val)
        if not found:
            return default if default is not None else DEFAULT_SETTINGS.get(key)
        # Keshdagi obyekt chaqiruvchi tomonidan tasodifan o'zgartirilib ketmasligi uchun nusxa qaytariladi
        return copy.deepcopy(val) if isinstance(val, (dict, list)) else val

    @staticmethod
    def clear_cache() -> None:
        _CACHE.clear()

    @staticmethod
    async def set_value(session: AsyncSession, key: str, value: Any) -> None:
        row = await session.get(Setting, key)
        if row is None:
            row = Setting(key=key, value={"data": value})
            session.add(row)
        else:
            row.value = {"data": value}
        await session.flush()
        _CACHE[(cache_scope(session), key)] = (time.monotonic(), True, copy.deepcopy(value))

    # ------------------------------------------------------------------
    # Rank sozlamalari: har bir rarity uchun karta narxi va tashlash soni
    # ------------------------------------------------------------------
    @staticmethod
    async def get_rarity_config(session: AsyncSession) -> Dict[str, Dict[str, int]]:
        stored = await SettingsService.get_value(session, "rarity_config", None)
        stored = stored if isinstance(stored, dict) else {}
        stored_low = {str(k).lower(): v for k, v in stored.items() if isinstance(v, dict)}
        out: Dict[str, Dict[str, int]] = {}
        for name in list_rarities():
            meta = get_rarity_meta(name)
            s = stored.get(name) if isinstance(stored.get(name), dict) else stored_low.get(name.lower(), {})
            out[name] = {
                "value": int(s.get("value", meta.default_base_value)),
                "drops": int(s.get("drops", meta.default_drop_limit)),
            }
        return out

    @staticmethod
    async def set_rarity_config(
        session: AsyncSession,
        rarity: str,
        value: Optional[int] = None,
        drops: Optional[int] = None,
    ) -> Dict[str, int]:
        live = list_rarities()
        matched = next((r for r in live if r.lower() == (rarity or "").strip().lower()), None)
        if matched is None:
            raise ValueError("Noma’lum rank.")
        cfg = await SettingsService.get_rarity_config(session)
        if value is not None:
            if not (1 <= int(value) <= COINS_MAX):
                raise ValueError(f"Narx 1 dan {COINS_MAX:,} gacha bo‘lishi kerak.")
            cfg[matched]["value"] = int(value)
        if drops is not None:
            if not (1 <= int(drops) <= 1000):
                raise ValueError("Tashlash soni 1 dan 1000 gacha bo‘lishi kerak.")
            cfg[matched]["drops"] = int(drops)
        await SettingsService.set_value(session, "rarity_config", cfg)
        return cfg[matched]

    @staticmethod
    async def get_drop_rules(session: AsyncSession) -> Dict[str, Any]:
        stored = await SettingsService.get_value(session, "drop_rules", None)
        rules = dict(DEFAULT_DROP_RULES)
        rules.setdefault("min_members", 10)  # eski constants.py bilan ham ishlashi uchun
        if isinstance(stored, dict):
            rules.update({k: v for k, v in stored.items() if k in rules})
        return rules

    @staticmethod
    async def get_rarity_rewards(session: AsyncSession) -> Dict[str, int]:
        rewards = await SettingsService.get_value(
            session,
            "rarity_rewards",
            DEFAULT_SETTINGS["rarity_rewards"],
        )
        return {str(k): int(v) for k, v in dict(rewards).items()}

    @staticmethod
    async def set_rarity_reward(session: AsyncSession, rarity: str, coins: int) -> None:
        rewards = await SettingsService.get_rarity_rewards(session)
        rewards[rarity] = max(0, int(coins))
        await SettingsService.set_value(session, "rarity_rewards", rewards)

    @staticmethod
    async def get_daily_config(session: AsyncSession) -> Dict[str, int]:
        cfg = await SettingsService.get_value(
            session,
            "daily_bonus",
            DEFAULT_SETTINGS["daily_bonus"],
        )
        return {
            "base_coins": int(cfg.get("base_coins", 150)),
            "streak_step": int(cfg.get("streak_step", 50)),
            "max_streak_bonus": int(cfg.get("max_streak_bonus", 1000)),
            # Bir martalik kunlik bonusning UMUMIY yuqori chegarasi (asosiy + seriya + VIP ustamasi). 0 = cheklovsiz.
            "max_total_coins": int(cfg.get("max_total_coins", 1000)),
        }

    @staticmethod
    async def get_ranking_mode(session: AsyncSession) -> str:
        mode = await SettingsService.get_value(
            session,
            "ranking_mode",
            DEFAULT_SETTINGS["ranking_mode"],
        )
        return str(mode)

    @staticmethod
    async def set_ranking_mode(session: AsyncSession, mode: str) -> None:
        await SettingsService.set_value(session, "ranking_mode", mode)

    @staticmethod
    async def get_offer_expiry_hours(session: AsyncSession) -> int:
        val = await SettingsService.get_value(
            session,
            "offer_expiry_hours",
            DEFAULT_SETTINGS["offer_expiry_hours"],
        )
        return max(1, int(val))

    @staticmethod
    def build_stars_label(stars: int, coins: int) -> str:
        return f"⭐ {int(stars):,} Stars → {int(coins):,} coins"

    @staticmethod
    async def get_stars_packages(session: AsyncSession) -> List[Dict[str, Any]]:
        raw = await SettingsService.get_value(
            session,
            "stars_packages",
            DEFAULT_SETTINGS["stars_packages"],
        )
        packages: List[Dict[str, Any]] = []
        for p in list(raw or []):
            try:
                stars, coins = int(p["stars"]), int(p["coins"])
                pid = str(p["id"])
            except (KeyError, TypeError, ValueError):
                continue
            # Label har doim raqamlardan qayta quriladi, shuning uchun tahrirdan keyin eskirmaydi
            packages.append(
                {
                    "id": pid,
                    "stars": stars,
                    "coins": coins,
                    "label": SettingsService.build_stars_label(stars, coins),
                }
            )
        return packages

    @staticmethod
    async def save_stars_package(
        session: AsyncSession,
        package_id: Optional[str],
        stars: int,
        coins: int,
    ) -> Dict[str, Any]:
        """Yangi paket qo'shadi (package_id=None) yoki mavjudini yangilaydi. ValueError qaytaradi."""
        stars, coins = int(stars), int(coins)
        if not (STARS_MIN <= stars <= STARS_MAX):
            raise ValueError(f"Stars miqdori {STARS_MIN} dan {STARS_MAX:,} gacha bo‘lishi kerak.")
        if not (1 <= coins <= COINS_MAX):
            raise ValueError(f"Coin miqdori 1 dan {COINS_MAX:,} gacha bo‘lishi kerak.")

        packages = await SettingsService.get_stars_packages(session)
        if package_id:
            target = next((p for p in packages if p["id"] == package_id), None)
            if target is None:
                raise ValueError("Paket topilmadi.")
            target["stars"], target["coins"] = stars, coins
            target["label"] = SettingsService.build_stars_label(stars, coins)
            saved = target
        else:
            if len(packages) >= STARS_MAX_PACKAGES:
                raise ValueError(f"Eng ko‘pi bilan {STARS_MAX_PACKAGES} ta paket bo‘lishi mumkin.")
            existing_ids = {p["id"] for p in packages}
            new_id = f"pk{uuid.uuid4().hex[:8]}"
            while new_id in existing_ids:
                new_id = f"pk{uuid.uuid4().hex[:8]}"
            saved = {
                "id": new_id,
                "stars": stars,
                "coins": coins,
                "label": SettingsService.build_stars_label(stars, coins),
            }
            packages.append(saved)
        await SettingsService.set_value(session, "stars_packages", packages)
        return saved

    @staticmethod
    async def delete_stars_package(session: AsyncSession, package_id: str) -> bool:
        packages = await SettingsService.get_stars_packages(session)
        kept = [p for p in packages if p["id"] != package_id]
        if len(kept) == len(packages):
            return False
        await SettingsService.set_value(session, "stars_packages", kept)
        return True

    @staticmethod
    async def get_next_priority_card_id(session: AsyncSession) -> Optional[int]:
        val = await SettingsService.get_value(session, "next_priority_card_id", None)
        return int(val) if val is not None else None

    @staticmethod
    async def set_next_priority_card_id(session: AsyncSession, card_id: Optional[int]) -> None:
        await SettingsService.set_value(session, "next_priority_card_id", card_id)

    @staticmethod
    async def get_referral_config(session: AsyncSession) -> Dict[str, int]:
        raw = await SettingsService.get_value(
            session,
            "referral_config",
            DEFAULT_SETTINGS["referral_config"],
        )
        cfg = dict(raw) if isinstance(raw, dict) else {}
        return {
            "inviter_coins": max(0, int(cfg.get("inviter_coins", 2000))),
            "invitee_coins": max(0, int(cfg.get("invitee_coins", 2000))),
        }

    @staticmethod
    async def set_referral_config(
        session: AsyncSession,
        inviter_coins: Optional[int] = None,
        invitee_coins: Optional[int] = None,
    ) -> Dict[str, int]:
        cfg = await SettingsService.get_referral_config(session)
        if inviter_coins is not None:
            val = int(inviter_coins)
            if not (0 <= val <= COINS_MAX):
                raise ValueError(f"Taklif qiluvchi mukofoti 0 dan {COINS_MAX:,} gacha bo‘lishi kerak.")
            cfg["inviter_coins"] = val
        if invitee_coins is not None:
            val = int(invitee_coins)
            if not (0 <= val <= COINS_MAX):
                raise ValueError(f"Yangi foydalanuvchi mukofoti 0 dan {COINS_MAX:,} gacha bo‘lishi kerak.")
            cfg["invitee_coins"] = val
        await SettingsService.set_value(session, "referral_config", cfg)
        return cfg

    # ------------------------------------------------------------------
    # Guruhga qo'shgani uchun mukofot sozlamalari (admin paneldan o'zgartiriladi)
    # ------------------------------------------------------------------
    @staticmethod
    async def get_group_reward_config(session: AsyncSession) -> Dict[str, Any]:
        defaults = dict(GROUP_REWARD_DEFAULTS)
        defaults.update(DEFAULT_SETTINGS.get("group_reward_config", {}))  # type: ignore[arg-type]
        stored = await SettingsService.get_value(session, "group_reward_config", None)
        cfg = dict(defaults)
        if isinstance(stored, dict):
            cfg.update({k: v for k, v in stored.items() if k in defaults})
        return {
            "enabled": bool(cfg["enabled"]),
            "per_member": bool(cfg["per_member"]),
            "per_member_coins": max(0, int(cfg["per_member_coins"])),
            "flat_coins": max(0, int(cfg["flat_coins"])),
            "min_members": max(0, int(cfg["min_members"])),
            "give_epic_card": bool(cfg["give_epic_card"]),
        }

    @staticmethod
    async def set_group_reward_field(session: AsyncSession, field: str, value: Any) -> Dict[str, Any]:
        cfg = await SettingsService.get_group_reward_config(session)
        if field not in cfg:
            raise ValueError("Noma’lum sozlama.")
        if field in ("enabled", "per_member", "give_epic_card"):
            cfg[field] = bool(value)
        else:
            val = int(value)
            if not (0 <= val <= COINS_MAX):
                raise ValueError(f"Qiymat 0 dan {COINS_MAX:,} gacha bo‘lishi kerak.")
            cfg[field] = val
        await SettingsService.set_value(session, "group_reward_config", cfg)
        return cfg

    # ------------------------------------------------------------------
    # Kunlik bonusda tasodifiy karta berilsinmi (admin paneldan; standart: berilmaydi)
    # ------------------------------------------------------------------
    @staticmethod
    async def get_daily_card_enabled(session: AsyncSession) -> bool:
        return bool(await SettingsService.get_value(session, "daily_card_enabled", False))

    @staticmethod
    async def set_daily_card_enabled(session: AsyncSession, value: bool) -> None:
        await SettingsService.set_value(session, "daily_card_enabled", bool(value))

    # ------------------------------------------------------------------
    # Komissiya sozlamalari (Market, Taklif, Auksion, Almashish, Sovg'a)
    # ------------------------------------------------------------------
    COMMISSION_KEYS = {
        "market_buy": ("🛒 Market xaridi", False, 5),
        "market_offer": ("💰 Market/Karta taklifi", False, 5),
        "auction": ("🔨 Auksion", False, 5),
        "trade": ("🤝 Almashish", False, 3),
        "card_gift": ("🎁 Karta sovg‘asi", False, 0),
        "coin_gift": ("💸 Coin sovg‘asi", True, 0),
    }

    @staticmethod
    async def get_commission_config(session: AsyncSession) -> Dict[str, Dict[str, Any]]:
        stored = await SettingsService.get_value(session, "commission_config", None)
        stored = stored if isinstance(stored, dict) else {}
        out: Dict[str, Dict[str, Any]] = {}
        for key, (_label, def_on, def_pct) in SettingsService.COMMISSION_KEYS.items():
            entry = stored.get(key) if isinstance(stored.get(key), dict) else {}
            out[key] = {
                "enabled": bool(entry.get("enabled", def_on)),
                "percent": max(0, min(90, int(entry.get("percent", def_pct)))),
            }
        # coin_gift bilan sinxronlash
        cg = await SettingsService.get_value(session, "coin_gift_config", None)
        if isinstance(cg, dict) and "fee_percent" in cg and "coin_gift" not in stored:
            out["coin_gift"]["percent"] = max(0, min(90, int(cg.get("fee_percent", 0))))
        return out

    @staticmethod
    async def set_commission_field(
        session: AsyncSession,
        key: str,
        enabled: Optional[bool] = None,
        percent: Optional[int] = None,
    ) -> Dict[str, Dict[str, Any]]:
        if key not in SettingsService.COMMISSION_KEYS:
            raise ValueError("Noma’lum komissiya turi.")
        cfg = await SettingsService.get_commission_config(session)
        if enabled is not None:
            cfg[key]["enabled"] = bool(enabled)
        if percent is not None:
            val = int(percent)
            if not (0 <= val <= 90):
                raise ValueError("Komissiya foizi 0 dan 90 gacha bo‘lishi kerak.")
            cfg[key]["percent"] = val
        await SettingsService.set_value(session, "commission_config", cfg)
        if key == "coin_gift":
            cg = await SettingsService.get_value(session, "coin_gift_config", None)
            cg = dict(cg) if isinstance(cg, dict) else {"enabled": True, "min_amount": 100, "daily_limit": 0, "fee_percent": 0}
            cg["fee_percent"] = cfg[key]["percent"] if cfg[key]["enabled"] else 0
            await SettingsService.set_value(session, "coin_gift_config", cg)
        return cfg

    @staticmethod
    def compute_commission(base_amount: int, cfg: Dict[str, Dict[str, Any]], key: str) -> tuple[int, int]:
        """(komissiya_coin, foiz) qaytaradi."""
        amt = max(0, int(base_amount or 0))
        entry = (cfg or {}).get(key) or {}
        if not entry.get("enabled") or amt <= 0:
            return 0, 0
        pct = max(0, min(90, int(entry.get("percent", 0))))
        if pct <= 0:
            return 0, 0
        fee = int(round(amt * pct / 100.0))
        return max(0, fee), pct

    # ------------------------------------------------------------------
    # Bot Do'koni sozlamalari (sell discount %, yoqish/o'chirish)
    # ------------------------------------------------------------------
    @staticmethod
    async def get_bot_store_config(session: AsyncSession) -> Dict[str, Any]:
        raw = await SettingsService.get_value(session, "bot_store_config", None)
        raw = raw if isinstance(raw, dict) else {}
        return {
            "enabled": bool(raw.get("enabled", True)),
            "sell_enabled": bool(raw.get("sell_enabled", True)),
            "buy_enabled": bool(raw.get("buy_enabled", True)),
            "sell_discount_pct": max(0, min(80, int(raw.get("sell_discount_pct", 15)))),
        }

    @staticmethod
    async def set_bot_store_field(session: AsyncSession, field: str, value: Any) -> Dict[str, Any]:
        cfg = await SettingsService.get_bot_store_config(session)
        if field not in cfg:
            raise ValueError("Noma’lum sozlama.")
        if field in ("enabled", "sell_enabled", "buy_enabled"):
            cfg[field] = bool(value)
        else:
            val = int(value)
            if not (0 <= val <= 80):
                raise ValueError("Chegirma foizi 0 dan 80 gacha bo‘lishi kerak.")
            cfg[field] = val
        await SettingsService.set_value(session, "bot_store_config", cfg)
        return cfg

