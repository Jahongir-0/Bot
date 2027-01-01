import asyncio
import hashlib
import logging
import random
import re
from typing import Awaitable, Callable, List, Optional, Tuple

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.base import ensure_utc, utcnow
from models.card import Card
from models.event import Event
from models.market import CardListing, Offer, PendingTransfer
from models.user_card import UserCard
from services.settings_service import SettingsService
from services.user_service import UserService
from utils.card_text import same_character
from utils.constants import get_rarity_meta, is_rankless, rankless_name

logger = logging.getLogger(__name__)


def normalize_name(value: str) -> str:
    """Ortiqcha bo'shliqlarni olib tashlaydi: '  Jujutsu   Kaisen ' -> 'Jujutsu Kaisen'."""
    return re.sub(r"\s+", " ", (value or "").strip())


def _slugify(value: str, prefix: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    if cleaned:
        return f"{prefix}_{cleaned[:40]}"
    # Lotin bo'lmagan nomlar (yapon, kirill) uchun barqaror hash — hammasi bitta 'item' bo'lib qolmasin
    digest = hashlib.sha1(value.casefold().encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def _profile_identity(media_type: str, anime_name: str, character_name: str) -> tuple[str, str, str]:
    return (
        normalize_name(media_type or "Anime").casefold(),
        normalize_name(anime_name).casefold(),
        normalize_name(character_name).casefold(),
    )


class CardService:
    @staticmethod
    async def generate_next_card_code(session: AsyncSession) -> str:
        max_id = (await session.execute(select(func.max(Card.id)))).scalar_one_or_none() or 0
        return f"CRD-{max_id + 1:04d}"

    @staticmethod
    def _valid_popularity(value) -> Optional[int]:
        try:
            num = int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None
        return num if 1 <= num <= 100 else None

    @staticmethod
    async def create_card(
        session: AsyncSession,
        character_name: str,
        anime_name: str,
        image: str,
        rarity: str,
        base_value: int,
        drop_weight: Optional[int] = None,
        rank: int = 100,
        drop_limit: Optional[int] = None,
        media_type: str = "Anime",
        aliases: Optional[List[str]] = None,
        metadata_json: Optional[dict] = None,
        battle_stats: Optional[dict] = None,
        auto_fill_profile: bool = False,
    ) -> Card:
        character_name = normalize_name(character_name)[:128]
        anime_name = normalize_name(anime_name)[:128]
        media_type = normalize_name(media_type or "Anime")[:24]
        if is_rankless(media_type):  # Futbol/Mashina: rank va narx yo'q, guruhga tushmaydi
            media_type = rankless_name(media_type)
            rarity, base_value, drop_weight = media_type, 0, 0
            anime_name = ""  # media nomi yo'q
            metadata_json = dict(metadata_json or {})
            pop = CardService._valid_popularity(metadata_json.get("popularity"))
            if pop is None:
                try:
                    from services.external_lookup import popularity_score

                    pop = await asyncio.wait_for(popularity_score(character_name), timeout=6)
                except Exception:
                    pop = None
            if pop is not None:
                metadata_json["popularity"] = pop
            else:
                metadata_json.pop("popularity", None)
        meta = get_rarity_meta(rarity)
        code = await CardService.generate_next_card_code(session)
        metadata_json = dict(metadata_json or {})
        supplied_description = str(metadata_json.get("description") or "").strip()
        aliases = [
            normalize_name(str(alias))[:64]
            for alias in (aliases or [])
            if normalize_name(str(alias))
        ]
        aliases_by_key: dict[str, str] = {}
        for alias in aliases:
            aliases_by_key.setdefault(alias.casefold(), alias)
        aliases = list(aliases_by_key.values())

        if auto_fill_profile and (not supplied_description or not aliases):
            from services.external_lookup import find_profile_any, supports_remote_profile

            local_profile = await CardService.find_character_profile(
                session, anime_name, character_name, media_type
            )
            if local_profile and not same_character(local_profile.get("character_name"), character_name):
                local_profile = None  # boshqa personajning tavsifi/aliaslari ko'chmasin
            profile = local_profile
            if supports_remote_profile(media_type) and (
                not local_profile
                or not local_profile.get("description")
                or not local_profile.get("aliases")
            ):
                remote_profile = await find_profile_any(media_type, anime_name, character_name)
                if remote_profile:
                    profile = {
                        "character_name": remote_profile["character_name"],
                        "description": local_profile.get("description") if local_profile else "",
                        "aliases": list(local_profile.get("aliases") or []) if local_profile else [],
                    }
                    if remote_profile.get("description") and not profile["description"]:
                        profile["description"] = remote_profile["description"]
                    remote_aliases = remote_profile.get("aliases") or []
                    for alias in remote_aliases:
                        if alias.casefold() not in {value.casefold() for value in profile["aliases"]}:
                            profile["aliases"].append(alias)
                    profile["source"] = remote_profile.get("source")
                    profile["facts"] = remote_profile.get("facts") or []
                    profile["language"] = remote_profile.get("language")
            if profile:
                canonical = str(profile.get("character_name") or "").strip()
                if canonical and not character_name:
                    character_name = canonical[:128]
                if not supplied_description and profile.get("description"):
                    supplied_description = str(profile["description"]).strip()[:1000]
                    metadata_json["description"] = supplied_description
                for alias in profile.get("aliases") or []:
                    if alias.casefold() not in aliases_by_key:
                        aliases_by_key[alias.casefold()] = normalize_name(str(alias))[:64]
                aliases = list(aliases_by_key.values())[:20]
                if profile.get("source") and not metadata_json.get("profile_source"):
                    metadata_json["profile_source"] = str(profile["source"])[:64]
                if profile.get("facts"):
                    metadata_json["profile_facts"] = list(profile["facts"])[:10]
                if profile.get("language"):
                    metadata_json["profile_language"] = str(profile["language"])[:16]

        anime_id = _slugify(anime_name, "anm")
        existing_anime = None if is_rankless(media_type) else (
            await session.execute(
                select(Card.anime_name, Card.anime_id)
                .where(
                    func.lower(func.trim(Card.anime_name)) == anime_name.lower(),
                    func.lower(func.trim(Card.media_type)) == media_type.lower(),
                )
                .order_by(Card.id.asc())
                .limit(1)
            )
        ).first()
        if existing_anime is not None:
            anime_name, anime_id = existing_anime[0], existing_anime[1]
        if is_rankless(media_type):  # har bir futbolchi/mashina o'zi alohida — umumiy «asar»ga birlashtirilmaydi
            anime_id = _slugify(f"{media_type} {character_name}", "anm")

        character_id = _slugify(character_name, "chr")
        existing_char = (
            await session.execute(
                select(Card.character_name, Card.character_id)
                .where(
                    func.lower(func.trim(Card.anime_name)) == anime_name.lower(),
                    func.lower(func.trim(Card.character_name)) == character_name.lower(),
                    func.lower(func.trim(Card.media_type)) == media_type.lower(),
                )
                .order_by(Card.id.asc())
                .limit(1)
            )
        ).first()
        if existing_char is not None:
            character_name, character_id = existing_char[0], existing_char[1]

        card = Card(
            card_code=code,
            character_name=character_name,
            anime_name=anime_name,
            anime_id=anime_id,
            character_id=character_id,
            image=image.strip()[:512],
            rarity=rarity,
            rank=rank,
            base_value=max(0, int(base_value)),
            drop_weight=max(0, int(drop_weight if drop_weight is not None else meta.default_drop_weight)),
            drop_limit=max(1, int(drop_limit if drop_limit is not None else meta.default_drop_limit)),
            dropped_count=0,
            is_available=True,
            is_deleted=False,
            media_type=media_type,
            aliases=aliases,
            card_state="AVAILABLE",
            metadata_json=metadata_json,
            battle_stats=battle_stats or {},
        )
        session.add(card)
        await session.flush()
        supplied_aliases = list(aliases)
        if supplied_aliases:
            sibling_aliases = (
                await session.execute(
                    select(Card.aliases)
                    .where(
                        Card.is_deleted.is_(False),
                        func.lower(func.trim(Card.media_type)) == media_type.lower(),
                        func.lower(func.trim(Card.anime_name)) == anime_name.lower(),
                        func.lower(func.trim(Card.character_name)) == character_name.lower(),
                    )
                    .order_by(Card.id.asc())
                )
            ).scalars().all()
            alias_map: dict[str, str] = {}
            for values in [*sibling_aliases, supplied_aliases]:
                for value in values or []:
                    alias = normalize_name(str(value))[:64]
                    if alias:
                        alias_map.setdefault(alias.casefold(), alias)
            supplied_aliases = list(alias_map.values())[:20]
        await CardService.apply_shared_profile(
            session,
            card,
            description=supplied_description or None,
            aliases=supplied_aliases or None,
        )
        return card

    @staticmethod
    async def restore_card(session: AsyncSession, card_id: int) -> Optional[Card]:
        card = await session.get(Card, card_id)
        if card is None:
            return None
        card.is_deleted = False
        card.is_available = True
        card.archived_note = None
        card.card_state = "EVENT" if card.is_event_card else "AVAILABLE"
        await session.flush()
        return card

    @staticmethod
    async def get_active_event(session: AsyncSession) -> Optional[Event]:
        now = utcnow()
        res = await session.execute(
            select(Event)
            .where(
                Event.is_active.is_(True),
                Event.starts_at <= now,
                Event.ends_at >= now,
            )
            .order_by(Event.id.desc())
            .limit(1)
        )
        return res.scalar_one_or_none()

    @staticmethod
    async def pick_random_card(
        session: AsyncSession,
        consume_priority: bool = True,
    ) -> Optional[Card]:
        if consume_priority:
            priority_id = await SettingsService.get_next_priority_card_id(session)
            if priority_id is not None:
                p_card = await session.get(Card, priority_id)
                await SettingsService.set_next_priority_card_id(session, None)
                if p_card is not None and p_card.is_available and not p_card.is_deleted:
                    return p_card

        res = await session.execute(
            select(Card).where(
                Card.is_available.is_(True),
                Card.is_deleted.is_(False),
                Card.is_event_card.is_(False),
                Card.drop_weight > 0,
                Card.dropped_count < Card.drop_limit,
            )
        )
        cards = list(res.scalars().all())
        from services.card_level_service import CardLevelService

        mults = await CardLevelService.get_drop_mults(session)
        cards = [c for c in cards if CardLevelService.rarity_mult(mults, c.rarity) > 0]
        if not cards:
            return None

        active_event = await CardService.get_active_event(session)
        random.shuffle(cards)

        def _weight(card: Card) -> float:
            w = float(card.drop_weight) * CardLevelService.rarity_mult(mults, card.rarity)
            if (
                active_event is not None
                and active_event.boosted_rarity
                and card.rarity.lower() == active_event.boosted_rarity.lower()
            ):
                w *= max(1.0, active_event.rarity_weight_multiplier)
            return max(0.01, w)

        by_anime = {}
        for card in cards:
            akey = card.anime_id or (card.anime_name or "").strip().casefold()
            by_anime.setdefault(akey, []).append(card)
        anime_groups = list(by_anime.values())
        random.shuffle(anime_groups)
        anime_weights = [
            max(0.01, sum(_weight(c) for c in grp) / len(grp))
            for grp in anime_groups
        ]
        chosen_group = random.choices(anime_groups, weights=anime_weights, k=1)[0]
        random.shuffle(chosen_group)
        return random.choices(chosen_group, weights=[_weight(c) for c in chosen_group], k=1)[0]

    @staticmethod
    async def get_card_stats(session: AsyncSession, card_id: int) -> Tuple[int, int]:
        """Returns (unique_owners_count, total_copies_count)."""
        owners = (
            await session.execute(
                select(func.count(func.distinct(UserCard.user_id))).where(UserCard.card_id == card_id)
            )
        ).scalar_one()
        copies = (
            await session.execute(
                select(func.count(UserCard.id)).where(UserCard.card_id == card_id)
            )
        ).scalar_one()
        return int(owners or 0), int(copies or 0)

    @staticmethod
    async def find_character_profile(
        session: AsyncSession,
        anime_name: str,
        character_name: str,
        media_type: str = "",
    ) -> Optional[dict]:
        """Media turi, asar va personaj bo‘yicha mavjud profilni topadi."""
        anime_l = normalize_name(anime_name).lower()
        name_l = normalize_name(character_name).lower()
        media_l = normalize_name(media_type or "").lower()
        if not anime_l or not name_l:
            return None
        conditions = [
            func.lower(func.trim(Card.anime_name)) == anime_l,
            Card.is_deleted.is_(False),
        ]
        if media_l:
            conditions.append(func.lower(func.trim(Card.media_type)) == media_l)
        rows = (
            await session.execute(
                select(Card.character_name, Card.anime_name, Card.aliases, Card.metadata_json)
                .where(*conditions)
                .order_by(Card.id.desc())
            )
        ).all()
        found = None
        description = ""
        aliases: List[str] = []
        for canonical_name, canonical_anime, card_aliases, metadata in rows:
            normalized_aliases = [
                str(alias).strip()
                for alias in (card_aliases or [])
                if str(alias).strip()
            ]
            matches = (
                normalize_name(canonical_name).lower() == name_l
                or name_l in {alias.lower() for alias in normalized_aliases}
            )
            if not matches:
                continue
            if found is None:
                found = (canonical_name, canonical_anime)
            if not description and isinstance(metadata, dict):
                description = str(metadata.get("description") or "").strip()
            if not aliases:
                aliases = normalized_aliases
            if found and description and aliases:
                break
        if found is None:
            return None
        return {
            "character_name": found[0],
            "anime_name": found[1],
            "has_description": bool(description),
            "description": description,
            "has_aliases": bool(aliases),
            "aliases": aliases,
        }

    @staticmethod
    async def apply_shared_profile(
        session: AsyncSession,
        card: Card,
        *,
        description: Optional[str] = None,
        aliases: Optional[List[str]] = None,
        i18n: Optional[dict] = None,
    ) -> int:
        """Bir xil personajning barcha faol nusxalariga umumiy profilni qo‘llaydi."""
        if description is not None:
            description = str(description).strip()[:1000]
        if aliases is not None:
            alias_map: dict[str, str] = {}
            for alias in aliases:
                value = normalize_name(str(alias))[:64]
                if value:
                    alias_map.setdefault(value.casefold(), value)
            aliases = list(alias_map.values())[:20]

        rows = (
            await session.execute(select(Card).where(Card.is_deleted.is_(False)).order_by(Card.id.desc()))
        ).scalars().all()

        identity = _profile_identity(card.media_type, card.anime_name, card.character_name)
        siblings = [
            sibling
            for sibling in rows
            if _profile_identity(sibling.media_type, sibling.anime_name, sibling.character_name) == identity
        ]
        if card not in siblings:
            siblings = list(siblings) + [card]

        shared_description = description
        if shared_description is None:
            shared_description = ""
            for sibling in siblings:
                metadata = sibling.metadata_json if isinstance(sibling.metadata_json, dict) else {}
                shared_description = str(metadata.get("description") or "").strip()
                if shared_description:
                    break

        shared_aliases: Optional[List[str]] = aliases
        if shared_aliases is None:
            shared_aliases = []
            seen_aliases: set[str] = set()
            for sibling in siblings:
                for alias in sibling.aliases or []:
                    value = normalize_name(str(alias))[:64]
                    key = value.casefold()
                    if value and key not in seen_aliases:
                        seen_aliases.add(key)
                        shared_aliases.append(value)

        for sibling in siblings:
            if description is not None:
                metadata = dict(sibling.metadata_json or {})
                if description:
                    metadata["description"] = description
                else:
                    metadata.pop("description", None)
                sibling.metadata_json = metadata
            elif shared_description:
                metadata = dict(sibling.metadata_json or {})
                if str(metadata.get("description") or "").strip() != shared_description:
                    metadata["description"] = shared_description
                    sibling.metadata_json = metadata
            if aliases is not None:
                sibling.aliases = list(aliases)
            elif shared_aliases and list(sibling.aliases or []) != shared_aliases:
                sibling.aliases = list(shared_aliases)
            if i18n is not None:
                merged_i18n = dict(sibling.i18n or {}) if isinstance(sibling.i18n, dict) else {}
                for lang, values in i18n.items():
                    if not isinstance(values, dict):
                        continue
                    merged_values = dict(merged_i18n.get(lang, {})) if isinstance(merged_i18n.get(lang), dict) else {}
                    for field, value in values.items():
                        text = str(value or "").strip()
                        if text:
                            merged_values[field] = text
                    if merged_values:
                        merged_i18n[lang] = merged_values
                sibling.i18n = merged_i18n
            try:
                from services.card_channel_service import mark_dirty
                mark_dirty(int(sibling.id))
            except Exception:
                pass
        await session.flush()
        return len(siblings)

    @staticmethod
    async def sync_shared_profile(session: AsyncSession, card: Card) -> int:
        """Merge the richest existing profile and propagate description/aliases to every variant."""
        siblings = (
            await session.execute(
                select(Card)
                .where(
                    Card.is_deleted.is_(False),
                    func.lower(func.trim(Card.media_type)) == normalize_name(card.media_type or "Anime").lower(),
                    func.lower(func.trim(Card.anime_name)) == normalize_name(card.anime_name).lower(),
                    func.lower(func.trim(Card.character_name)) == normalize_name(card.character_name).lower(),
                )
                .order_by(Card.id.desc())
            )
        ).scalars().all()
        if card not in siblings:
            siblings = list(siblings) + [card]

        description = ""
        aliases: List[str] = []
        alias_seen: set[str] = set()
        for sibling in siblings:
            metadata = sibling.metadata_json if isinstance(sibling.metadata_json, dict) else {}
            if not description:
                description = str(metadata.get("description") or "").strip()
            for alias in sibling.aliases or []:
                value = normalize_name(str(alias))[:64]
                key = value.casefold()
                if value and key not in alias_seen:
                    alias_seen.add(key)
                    aliases.append(value)

        for sibling in siblings:
            changed = False
            if description:
                metadata = dict(sibling.metadata_json or {})
                if str(metadata.get("description") or "").strip() != description:
                    metadata["description"] = description
                    sibling.metadata_json = metadata
                    changed = True
            if aliases and list(sibling.aliases or []) != aliases:
                sibling.aliases = list(aliases)
                changed = True
            if changed:
                pass
        await session.flush()
        return len(siblings)

    @staticmethod
    async def reconcile_shared_profiles(session: AsyncSession, return_details: bool = False):
        """Fill sibling variants from the newest description, aliases and i18n fields."""
        rows = (
            await session.execute(
                select(Card)
                .where(Card.is_deleted.is_(False))
                .order_by(Card.id.asc())
            )
        ).scalars().all()
        groups: list[list[Card]] = []
        grouped: dict[tuple[str, str, str], list[Card]] = {}
        for card in rows:
            identity = _profile_identity(card.media_type, card.anime_name, card.character_name)
            grouped.setdefault(identity, []).append(card)
        groups = list(grouped.values())

        updated = 0
        profile_cards = 0
        alias_cards = 0
        alias_values: set[str] = set()
        for group in groups:
            if not group:
                continue
            newest_first = sorted(
                group,
                key=lambda item: (ensure_utc(item.updated_at), int(item.id)),
                reverse=True,
            )

            description = ""
            aliases: List[str] = []
            i18n: dict = {}
            for card in newest_first:
                metadata = card.metadata_json if isinstance(card.metadata_json, dict) else {}
                if not description:
                    description = str(metadata.get("description") or "").strip()
                if isinstance(card.i18n, dict):
                    for lang, values in card.i18n.items():
                        if not isinstance(values, dict):
                            continue
                        target = i18n.setdefault(str(lang), {})
                        for field, value in values.items():
                            if str(field) in ("character_name", "anime_name", "description") and str(value or "").strip():
                                target.setdefault(str(field), str(value).strip())

            alias_seen: set[str] = set()
            for card in sorted(group, key=lambda item: int(item.id)):
                for alias in card.aliases or []:
                    value = normalize_name(str(alias))[:64]
                    key_alias = value.casefold()
                    if value and key_alias not in alias_seen:
                        alias_seen.add(key_alias)
                        aliases.append(value)

            if not description and not aliases and not i18n:
                continue
            for card in group:
                md = dict(card.metadata_json or {})
                before_md = str(md.get("description") or "").strip()
                before_aliases = list(card.aliases or [])
                before_i18n = card.i18n if isinstance(card.i18n, dict) else {}
                if description and before_md != description:
                    md["description"] = description
                    card.metadata_json = md
                alias_changed = bool(aliases and before_aliases != aliases)
                if alias_changed:
                    card.aliases = list(aliases)
                    alias_cards += 1
                    alias_values.update(str(alias) for alias in aliases if str(alias).strip())
                if i18n and before_i18n != i18n:
                    card.i18n = dict(i18n)
                if (description and before_md != description) or (aliases and before_aliases != aliases) or (i18n and before_i18n != i18n):
                    updated += 1
                    if (description and before_md != description) or (i18n and before_i18n != i18n):
                        profile_cards += 1
                    try:
                        from services.card_channel_service import mark_dirty
                        mark_dirty(int(card.id))
                    except Exception:
                        pass
        await session.flush()
        if return_details:
            return {
                "updated_cards": updated,
                "profile_cards": profile_cards,
                "alias_cards": alias_cards,
                "alias_count": len(alias_values),
            }
        return updated

    @staticmethod
    async def refresh_shared_profiles_from_api(
        session: AsyncSession,
        progress: Optional[Callable[[int, int, str, str], Awaitable[None]]] = None,
    ) -> dict:
        """Refresh every active Anime/Football/Car profile from its API and propagate it to exact sibling variants."""
        from services.external_lookup import find_profile_any, supports_remote_profile

        await CardService.reconcile_shared_profiles(session)
        rows = (
            await session.execute(
                select(Card)
                .where(Card.is_deleted.is_(False))
                .order_by(Card.id.asc())
            )
        ).scalars().all()
        groups: dict[tuple[str, str, str], list[Card]] = {}
        for card in rows:
            identity = _profile_identity(card.media_type, card.anime_name, card.character_name)
            if supports_remote_profile(identity[0]):
                groups.setdefault(identity, []).append(card)

        total_cards = sum(len(group) for group in groups.values())
        updated_cards = 0
        api_profiles = 0
        failed_profiles = 0
        checked_cards = 0

        for (_, anime_name, _), group in groups.items():
            if not group:
                continue
            seed = group[0]
            locally_complete = all(
                isinstance(card.metadata_json, dict)
                and str(card.metadata_json.get("profile_language") or "") == "uz"
                and str(card.metadata_json.get("description") or "").strip()
                and card.aliases
                for card in group
            )
            if locally_complete:
                for card in group:
                    checked_cards += 1
                    if progress:
                        try:
                            await progress(
                                checked_cards,
                                total_cards,
                                card.character_name,
                                card.anime_name or anime_name,
                            )
                        except Exception:
                            logger.warning(
                                "Profil yangilash progressi xato berdi: %s / %s",
                                checked_cards,
                                total_cards,
                                exc_info=True,
                            )
                continue
            remote = await find_profile_any(seed.media_type, seed.anime_name, seed.character_name)
            if not remote:
                failed_profiles += 1
                for card in group:
                    checked_cards += 1
                    if progress:
                        try:
                            await progress(
                                checked_cards,
                                total_cards,
                                card.character_name,
                                card.anime_name or anime_name,
                            )
                        except Exception:
                            logger.warning(
                                "Profil yangilash progressi xato berdi: %s / %s",
                                checked_cards,
                                total_cards,
                                exc_info=True,
                            )
                continue

            api_profiles += 1
            description = str(remote.get("description") or "").strip()[:1000]
            facts = [
                {
                    "label": normalize_name(str(fact.get("label") or ""))[:48],
                    "value": normalize_name(str(fact.get("value") or ""))[:128],
                }
                for fact in (remote.get("facts") or [])
                if isinstance(fact, dict) and str(fact.get("label") or "").strip()
                and str(fact.get("value") or "").strip()
            ][:10]
            aliases: list[str] = []
            alias_keys: set[str] = set()
            for source in (remote.get("aliases") or []):
                value = normalize_name(str(source))[:64]
                if value and value.casefold() not in alias_keys:
                    alias_keys.add(value.casefold())
                    aliases.append(value)
            # Allaqachon o'zbekcha (masalan admin qo'lda yozgan) matn ustidan yozilmaydi
            from services.anime_profile_service import _looks_uzbek

            if any(
                _looks_uzbek((card.metadata_json or {}).get("description"))
                for card in group
                if isinstance(card.metadata_json, dict)
            ):
                description = ""
            if not description and not aliases:
                checked_cards += len(group)
                continue

            before = {
                card.id: (
                    str(
                        (card.metadata_json or {}).get("description")
                        if isinstance(card.metadata_json, dict)
                        else ""
                    ).strip(),
                    [normalize_name(str(value)) for value in (card.aliases or [])],
                    list(
                        (card.metadata_json or {}).get("profile_facts") or []
                        if isinstance(card.metadata_json, dict)
                        else []
                    ),
                    str(
                        (card.metadata_json or {}).get("profile_language") or ""
                        if isinstance(card.metadata_json, dict)
                        else ""
                    ),
                )
                for card in group
            }
            await CardService.apply_shared_profile(
                session,
                seed,
                description=description or None,
                aliases=aliases or None,
            )
            for card in group:
                before_description, before_aliases, before_facts, before_language = before[card.id]
                changed = (
                    (description and before_description != description)
                    or (aliases and before_aliases != aliases)
                    or (facts and before_facts != facts)
                    or (str(remote.get("language") or "") and before_language != remote.get("language"))
                )
                if changed:
                    updated_cards += 1
                    metadata = dict(card.metadata_json or {})
                    if remote.get("source"):
                        metadata["profile_source"] = str(remote["source"])[:64]
                    if facts:
                        metadata["profile_facts"] = facts
                    elif "profile_facts" not in metadata:
                        metadata["profile_facts"] = []
                    if remote.get("language"):
                        metadata["profile_language"] = str(remote["language"])[:16]
                    card.metadata_json = metadata
                checked_cards += 1
                if progress:
                    try:
                        await progress(
                            checked_cards,
                            total_cards,
                            card.character_name,
                            card.anime_name or anime_name,
                        )
                    except Exception:
                        logger.warning(
                            "Profil yangilash progressi xato berdi: %s / %s",
                            checked_cards,
                            total_cards,
                            exc_info=True,
                        )
        await session.flush()
        return {
            "total_cards": total_cards,
            "checked_cards": checked_cards,
            "updated_cards": updated_cards,
            "api_profiles": api_profiles,
            "failed_profiles": failed_profiles,
        }

    @staticmethod
    async def soft_delete_card(
        session: AsyncSession,
        card_id: int,
        migration_mode: str = "archive",
    ) -> int:
        """
        Safely soft-deletes a card.
        migration_mode:
          - 'archive': disables future drops, keeps existing user copies as legacy archived cards.
          - 'refund': cancels open listings/offers, removes user copies, and compensates owners with base_value coins.
        Returns number of affected user copies.
        """
        card = await session.get(Card, card_id)
        if card is None:
            return 0

        card.is_available = False
        card.is_deleted = True
        card.archived_note = f"Soft-deleted ({migration_mode})"

        if migration_mode != "refund":
            await session.flush()
            return 0

        # Cancel active market listings & refund/expire offers on this card
        uc_res = await session.execute(select(UserCard).where(UserCard.card_id == card_id))
        copies = list(uc_res.scalars().all())
        affected = len(copies)

        await session.execute(
            delete(CardListing).where(CardListing.card_id == card_id, CardListing.status == "active")
        )
        await session.execute(
            delete(PendingTransfer).where(
                PendingTransfer.user_card_id.in_([c.id for c in copies]) if copies else False
            )
        )

        # Refund any pending escrowed offers on this card
        pending_offers = (
            await session.execute(
                select(Offer).where(Offer.card_id == card_id, Offer.status == "pending")
            )
        ).scalars().all()
        for off in pending_offers:
            off.status = "cancelled"
            from services.offer_service import OfferService

            await OfferService.refund_or_unlock_offer(session, off, "offer_refund", f"Card {card.card_code} removed - offer refund")

        owner_ids = set()
        for uc in copies:
            owner_ids.add(uc.user_id)
            if card.base_value > 0:
                await UserService.credit_coins(
                    session=session,
                    user_id=uc.user_id,
                    amount=card.base_value,
                    tx_type="card_migration_refund",
                    description=f"Archived card compensation: {card.character_name}",
                    reference_id=f"card_del:{card.id}:{uc.id}",
                )
            await session.delete(uc)

        await session.flush()
        for uid in owner_ids:
            await UserService.recompute_card_counts(session, uid)

        return affected
