import difflib
from dataclasses import dataclass
from typing import List, Optional, Tuple

from sqlalchemy import String, and_, case, cast, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.card import Card
from models.market import CardListing
from models.user import User
from models.user_card import UserCard
from utils.constants import get_rarity_aliases
from utils.search_text import normalize, tokenize


@dataclass
class GlobalCardSearchItem:
    user_card: UserCard
    card: Card
    owner: User
    active_listing: Optional[CardListing]


def _card_id_cond(q: str, include_user_card_id: bool):
    q_clean = q.strip()
    upper_q = q_clean.upper()
    digits = ""
    if q_clean.isdigit():
        digits = q_clean
    elif upper_q.startswith("CRD-"):
        tail = upper_q[4:].strip()
        if tail.isdigit():
            digits = tail

    conds = [func.lower(Card.card_code) == q_clean.lower()]
    if digits:
        num = int(digits)
        conds.append(Card.id == num)
        if include_user_card_id:
            conds.append(UserCard.id == num)
            conds.append(UserCard.serial_number == num)
        for width in (1, 3, 4, 5):
            conds.append(func.lower(Card.card_code) == f"crd-{num:0{width}d}")
        conds.append(func.lower(Card.card_code) == f"crd-{num}")
    return or_(*conds)


def _text_fields(mode: str):
    alias_text = cast(Card.aliases, String)
    i18n_text = cast(Card.i18n, String)  # boshqa tillardagi nomlar ham qidiruvda topiladi
    if mode == "character":
        return [Card.character_name, alias_text, i18n_text]
    if mode == "anime":
        return [Card.anime_name, i18n_text]
    return [Card.character_name, Card.anime_name, alias_text, i18n_text, Card.card_code]


def _tokens_cond(tokens: List[str], mode: str, match_all: bool = True):
    """Har bir so'z (tartibidan qat'i nazar) nomda/animeda/taxallusda/kodda bo'lishi kerak."""
    fields = _text_fields(mode)
    parts = [or_(*[f.ilike(f"%{t}%") for f in fields]) for t in tokens]
    return and_(*parts) if match_all else or_(*parts)


def relevance_order(mode: str, query: str):
    """Aniqroq moslik tepada: to'liq nom → nom boshi → so'z boshi → nom ichida → anime nomi → boshqa."""
    q = query.strip().lower()
    if not q or mode in ("rarity", "card_id", "random", "unowned"):
        return None
    name = func.lower(Card.character_name)
    anime = func.lower(Card.anime_name)
    toks = tokenize(query)
    all_in_name = and_(*[name.like(f"%{t}%") for t in toks]) if toks else None
    whens = [
        (name == q, 0),
        (name.like(f"{q}%"), 1),
        (name.like(f"% {q}%"), 2),
        (name.like(f"%{q}%"), 3),
    ]
    if all_in_name is not None:
        whens.append((all_in_name, 4))
    whens += [(anime == q, 5), (anime.like(f"%{q}%"), 6)]
    return case(*whens, else_=7)


def _apply_card_filters(stmt, count_stmt, mode: str, query: str, include_user_card_id: bool = True):
    q = query.strip()
    if not q:
        return stmt, count_stmt

    rarity_aliases = get_rarity_aliases(q) or [q.lower()]
    tokens = tokenize(q)
    text_cond = _tokens_cond(tokens, mode if mode in ("character", "anime") else "any") if tokens else None
    if mode in ("character", "anime"):
        cond = text_cond if text_cond is not None else Card.character_name.ilike(f"%{q}%")
    elif mode == "rarity":
        cond = func.lower(Card.rarity).in_(rarity_aliases)
    elif mode == "card_id":
        cond = _card_id_cond(q, include_user_card_id=include_user_card_id)
    elif mode == "any":
        parts = [func.lower(Card.rarity).in_(rarity_aliases), _card_id_cond(q, include_user_card_id=include_user_card_id)]
        if text_cond is not None:
            parts.insert(0, text_cond)
        cond = or_(*parts)
    else:
        return stmt, count_stmt

    return stmt.where(cond), count_stmt.where(cond)


def _fuzzy_match_score(query: str, fields: List[str]) -> float:
    """Aniq, so'zlar bo'yicha yoki imlo xatosiga chidamli moslikni baholaydi."""
    qn = normalize(query)
    toks = tokenize(query)
    if not qn:
        return 0.0
    best = 0.0
    for field in fields:
        f = normalize(field)
        if not f:
            continue
        if qn == f:
            best = max(best, 1.0)
        elif qn in f or (toks and all(t in f for t in toks)):
            best = max(best, 0.9)
        elif len(qn) >= 4:
            ratio = difflib.SequenceMatcher(None, qn, f).ratio()
            if ratio >= 0.75:
                best = max(best, ratio * 0.8)
            words = f.split()
            if len(toks) == 1:
                for word in words:
                    if len(word) >= 3:
                        word_ratio = difflib.SequenceMatcher(None, toks[0], word).ratio()
                        if word_ratio >= 0.82:
                            best = max(best, word_ratio * 0.75)
            elif toks:
                token_scores = []
                for token in toks:
                    token_best = max(
                        (
                            difflib.SequenceMatcher(None, token, word).ratio()
                            for word in words
                            if len(token) >= 3 and len(word) >= 3
                        ),
                        default=0.0,
                    )
                    token_scores.append(token_best)
                if token_scores and min(token_scores) >= 0.82:
                    best = max(best, min(token_scores) * 0.8)
    return best


def _i18n_fields(card: Card, mode: str) -> List[str]:
    raw = card.i18n if isinstance(card.i18n, dict) else {}
    fields: List[str] = []
    for data in raw.values():
        if not isinstance(data, dict):
            continue
        if mode in ("character", "any"):
            value = data.get("character_name")
            if isinstance(value, str) and value:
                fields.append(value)
        if mode in ("anime", "any"):
            value = data.get("anime_name")
            if isinstance(value, str) and value:
                fields.append(value)
    return fields


class SearchService:
    @staticmethod
    async def search_global_cards(
        session: AsyncSession,
        mode: str,
        query: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[GlobalCardSearchItem], int]:
        from services.admin_service import AdminService

        excluded_ids = await AdminService.get_excluded_admin_user_ids(session)
        base_where = [User.is_banned.is_(False), Card.is_deleted.is_(False)]
        if excluded_ids:
            base_where.append(User.id.not_in(excluded_ids))

        stmt = (
            select(UserCard, Card, User)
            .join(Card, Card.id == UserCard.card_id)
            .join(User, User.id == UserCard.user_id)
            .where(*base_where)
        )
        count_stmt = (
            select(func.count(UserCard.id))
            .join(Card, Card.id == UserCard.card_id)
            .join(User, User.id == UserCard.user_id)
            .where(*base_where)
        )

        stmt, count_stmt = _apply_card_filters(stmt, count_stmt, mode, query, include_user_card_id=True)

        if mode == "random":
            total = int((await session.execute(count_stmt)).scalar_one() or 0)
            rows = (await session.execute(stmt.order_by(func.random()).limit(page_size))).all()
        else:
            total = int((await session.execute(count_stmt)).scalar_one() or 0)
            offset = (max(1, page) - 1) * page_size
            rel = relevance_order(mode, query)
            order = ([rel] if rel is not None else []) + [Card.base_value.desc(), UserCard.id.desc()]
            rows = (await session.execute(stmt.order_by(*order).offset(offset).limit(page_size))).all()

        results: List[GlobalCardSearchItem] = []
        for uc, card, owner in rows:
            listing = (
                await session.execute(
                    select(CardListing)
                    .where(
                        CardListing.user_card_id == uc.id,
                        CardListing.status == "active",
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            results.append(
                GlobalCardSearchItem(
                    user_card=uc,
                    card=card,
                    owner=owner,
                    active_listing=listing,
                )
            )
        return results, total

    @staticmethod
    async def search_catalog_cards(
        session: AsyncSession,
        mode: str,
        query: str = "",
        page: int = 1,
        page_size: int = 20,
        media_type: Optional[str] = None,
        sort_by: str = "value_desc",
        include_unreleased: bool = False,
        only_unowned: bool = False,
    ) -> Tuple[List[Card], int]:
        """Foydalanuvchilar uchun katalog qidiruvi (unreleased kartalarni yashiradi, typo va aliaslarni qo'llab-quvvatlaydi)."""
        from services.admin_service import AdminService

        excluded_ids = await AdminService.get_excluded_admin_user_ids(session)
        owner_conds = [UserCard.card_id == Card.id]
        if excluded_ids:
            owner_conds.append(UserCard.user_id.not_in(excluded_ids))
        has_owner = exists().where(*owner_conds)
        base_conds = [Card.is_deleted.is_(False)]
        if only_unowned or mode == "unowned":
            any_owner = exists().where(UserCard.card_id == Card.id)
            base_conds.extend([Card.is_available.is_(True), ~any_owner])
        elif not include_unreleased:
            base_conds.append((Card.dropped_count > 0) | Card.is_event_card.is_(True) | has_owner)
        if media_type and media_type != "all":
            if media_type == "Manga":
                base_conds.append(Card.media_type.in_(["Manga", "Manhwa", "Manhua"]))
            else:
                base_conds.append(Card.media_type == media_type)

        stmt = select(Card).where(*base_conds)
        count_stmt = select(func.count(Card.id)).where(*base_conds)

        stmt, count_stmt = _apply_card_filters(stmt, count_stmt, mode, query, include_user_card_id=False)

        total = int((await session.execute(count_stmt)).scalar_one() or 0)
        q_clean = query.strip()
        if total == 0 and q_clean and mode in ("character", "anime", "any"):
            matched = await SearchService._fuzzy_catalog(session, base_conds, q_clean, mode)
            total = len(matched)
            offset = (max(1, page) - 1) * page_size
            return matched[offset : offset + page_size], total

        if mode == "random":
            cards = list((await session.execute(stmt.order_by(func.random()).limit(page_size))).scalars().all())
        else:
            rel = relevance_order(mode, query) if q_clean else None
            order_cols = []
            if rel is not None:
                order_cols.append(rel)  # qidiruvda eng mos natija birinchi
            order_cols.append(
                Card.character_name.asc()
                if sort_by == "alpha"
                else (Card.id.desc() if sort_by == "newest" else Card.base_value.desc())
            )
            order_cols.append(Card.id.asc())
            offset = (max(1, page) - 1) * page_size
            cards = list((await session.execute(stmt.order_by(*order_cols).offset(offset).limit(page_size))).scalars().all())
        return cards, total

    @staticmethod
    async def _fuzzy_catalog(session: AsyncSession, base_conds: list, query: str, mode: str) -> List[Card]:
        """SQL hech narsa topmasa: barcha so'zlar va imlo xatosiga chidamli moslik."""
        pool = list((await session.execute(select(Card).where(*base_conds).limit(20000))).scalars().all())
        scored: List[Tuple[float, Card]] = []
        for c in pool:
            fields = (
                [c.character_name] + list(c.aliases or [])
                if mode == "character"
                else ([c.anime_name] if mode == "anime" else [c.character_name, c.anime_name] + list(c.aliases or []))
            )
            fields.extend(_i18n_fields(c, mode))
            best = _fuzzy_match_score(query, fields)
            if best > 0:
                scored.append((best, c))
        scored.sort(key=lambda x: (-x[0], -int(x[1].base_value or 0), x[1].id))
        return [c for _s, c in scored[:200]]

    @staticmethod
    async def get_card_owners_map(
        session: AsyncSession,
        card_ids: List[int],
    ) -> "dict[int, List[Tuple[str, int]]]":
        """Har bir karta uchun barcha egalar: {card_id: [(@username, level), ...]}.

        Bloklangan va hisobotdan chiqarilgan adminlar ko'rsatilmaydi.
        Eng yuqori daraja birinchi turadi.
        """
        from services.admin_service import AdminService

        out: "dict[int, List[Tuple[str, int]]]" = {int(c): [] for c in card_ids}
        if not card_ids:
            return out
        excluded_ids = await AdminService.get_excluded_admin_user_ids(session)
        conds = [UserCard.card_id.in_(list(out.keys())), User.is_banned.is_(False)]
        if excluded_ids:
            conds.append(User.id.not_in(excluded_ids))
        rows = (
            await session.execute(
                select(UserCard.card_id, UserCard.level, User)
                .join(User, User.id == UserCard.user_id)
                .where(*conds)
                .order_by(UserCard.level.desc(), UserCard.id.asc())
            )
        ).all()
        for card_id, level, user in rows:
            out[int(card_id)].append((user.display_name, int(level or 1)))
        return out

    @staticmethod
    async def inspect_user_card(
        session: AsyncSession,
        user_card_id: int,
    ) -> Optional[GlobalCardSearchItem]:
        from services.admin_service import AdminService

        excluded_ids = await AdminService.get_excluded_admin_user_ids(session)
        conds = [UserCard.id == user_card_id, User.is_banned.is_(False)]
        if excluded_ids:
            conds.append(User.id.not_in(excluded_ids))
        row = (
            await session.execute(
                select(UserCard, Card, User)
                .join(Card, Card.id == UserCard.card_id)
                .join(User, User.id == UserCard.user_id)
                .where(*conds)
            )
        ).first()
        if row is None:
            return None
        uc, card, owner = row
        listing = (
            await session.execute(
                select(CardListing)
                .where(CardListing.user_card_id == uc.id, CardListing.status == "active")
                .limit(1)
            )
        ).scalar_one_or_none()
        return GlobalCardSearchItem(
            user_card=uc,
            card=card,
            owner=owner,
            active_listing=listing,
        )

    @staticmethod
    async def inspect_catalog_card(session: AsyncSession, card_id: int) -> Optional[Card]:
        card = await session.get(Card, card_id)
        if card is None or card.is_deleted:
            return None
        return card
