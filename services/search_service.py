from dataclasses import dataclass
from typing import List, Optional, Tuple

from sqlalchemy import String, and_, case, cast, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.card import Card
from models.market import CardListing
from models.user import User
from models.user_card import UserCard
from utils.constants import LEGACY_RANK_ORDER_ALIASES, MEDIA_GROUPS, RANKLESS_TYPES, get_rarity_aliases, get_runtime_ranks, media_group_types
from utils.search_text import normalize, tokenize


@dataclass
class GlobalCardSearchItem:
    user_card: UserCard
    card: Card
    owner: User
    active_listing: Optional[CardListing]


def _known_rank_words() -> set:
    """Haqiqiy rank nomlari (kichik harf) — «epic», «legend» kabi so'z rank ekanini aniqlash uchun."""
    words = {str(r.get("name") or "").strip().lower() for r in get_runtime_ranks()}
    words |= {str(k).lower() for k in LEGACY_RANK_ORDER_ALIASES}
    words.add("event")
    words.discard("")
    return words


def _split_rank_tokens(tokens: List[str]) -> Tuple[List[str], List[str]]:
    """(rank so'zlari, qolgan so'zlar). «gojo epic» → (['epic'], ['gojo'])."""
    known = _known_rank_words()
    ranks = [t for t in tokens if t in known]
    rest = [t for t in tokens if t not in known]
    return ranks, rest


def _exact_cond(mode: str, q: str):
    """ANIQ moslik: personaj ismi, anime nomi yoki alias AYNAN shu so'z. Bo'lsa — faqat shular ko'rsatiladi."""
    ql = " ".join(q.lower().split())
    if not ql:
        return None
    name, anime = func.lower(Card.character_name), func.lower(Card.anime_name)
    alias_hit = cast(Card.aliases, String).ilike(f'%"{ql}"%')
    if mode == "character":
        return or_(name == ql, alias_hit)
    if mode == "anime":
        return anime == ql
    if mode == "any":
        return or_(name == ql, anime == ql, alias_hit)
    return None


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


def _card_words(mode: str, name, anime, aliases, i18n, code) -> str:
    """Qidiriladigan matn (tozalangan). Tarjimalarning faqat QIYMATLARI olinadi, JSON kalitlari emas."""
    translated: list = []
    for value in (i18n or {}).values() if isinstance(i18n, dict) else []:
        if isinstance(value, dict):
            translated.append((value.get("anime"),) if mode == "anime" else
                              (value.get("name"),) if mode == "character" else (value.get("name"), value.get("anime")))
    parts: list = []
    if mode in ("character", "any"):
        parts += [name, *(aliases or [])]
    if mode in ("anime", "any"):
        parts.append(anime)
    if mode == "any":
        parts.append(code)
    parts += [t for group in translated for t in group]
    return normalize(" ".join(str(p) for p in parts if p))


def text_matches(tokens: List[str], haystack: str) -> bool:
    """Har bir so'z bo'lishi shart. 1-2 harfli so'z faqat so'z boshidan mos keladi («ai» -> «Kaisen» emas)."""
    words = haystack.split()
    return all(
        token in haystack if len(token) >= 3 else any(word.startswith(token) for word in words)
        for token in tokens
    )


async def matching_card_ids(session: AsyncSession, tokens: List[str], mode: str) -> List[int]:
    rows = await session.execute(
        select(Card.id, Card.character_name, Card.anime_name, Card.aliases, Card.i18n, Card.card_code)
    )
    return [row[0] for row in rows.all() if text_matches(tokens, _card_words(mode, *row[1:]))]


async def _tokens_cond(session: AsyncSession, tokens: List[str], mode: str):
    """So'zlar bo'yicha shart: diakritik, apostrof va katta-kichik harf farqi yo'q."""
    return Card.id.in_(await matching_card_ids(session, tokens, mode))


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


async def _apply_card_filters(session, stmt, count_stmt, mode: str, query: str, include_user_card_id: bool = True):
    q = query.strip()
    if not q:
        return stmt, count_stmt

    rarity_aliases = get_rarity_aliases(q) or [q.lower()]
    tokens = tokenize(q)
    text_mode = mode if mode in ("character", "anime") else "any"
    text_cond = await _tokens_cond(session, tokens, text_mode) if tokens else None

    # «epic» yoki «gojo epic» — rank nomi yozilsa, shu rankdagi kartalar (ixtiyoriy ism bilan birga)
    rank_words, rest_words = _split_rank_tokens(tokens) if mode in ("any", "character") else ([], tokens)
    if rank_words:
        rar_in: List[str] = []
        for w in rank_words:
            rar_in.extend(get_rarity_aliases(w) or [w])
        rank_cond = func.lower(Card.rarity).in_(rar_in)
        cond = rank_cond if not rest_words else and_(rank_cond, await _tokens_cond(session, rest_words, text_mode))
        return stmt.where(cond), count_stmt.where(cond)

    if mode in ("character", "anime"):
        cond = text_cond if text_cond is not None else Card.id.in_([])
    elif mode == "rarity":
        cond = func.lower(Card.rarity).in_(rarity_aliases)
    elif mode == "card_id":
        cond = _card_id_cond(q, include_user_card_id=include_user_card_id)
    elif mode == "any":
        parts = [_card_id_cond(q, include_user_card_id=include_user_card_id)]
        if text_cond is not None:
            parts.insert(0, text_cond)
        cond = or_(*parts)
    else:
        return stmt, count_stmt

    return stmt.where(cond), count_stmt.where(cond)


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

        stmt, count_stmt = await SearchService._prefer_exact(session, stmt, count_stmt, mode, query, include_user_card_id=True)

        if mode == "random":
            total = int((await session.execute(count_stmt)).scalar_one() or 0)
            rows = (await session.execute(stmt.order_by(func.random()).limit(page_size))).all()
        else:
            total = int((await session.execute(count_stmt)).scalar_one() or 0)
            offset = (max(1, page) - 1) * page_size
            rel = relevance_order(mode, query)
            order = ([rel] if rel is not None else []) + [Card.base_value.desc(), UserCard.id.desc()]
            rows = (await session.execute(stmt.order_by(*order).offset(offset).limit(page_size))).all()

        # Hamma e'lonlar BITTA so'rov bilan (avval har natija uchun alohida so'rov ketardi — sekin edi)
        listing_by_uc: dict = {}
        uc_ids = [uc.id for uc, _c, _o in rows]
        if uc_ids:
            for lst in (
                await session.execute(
                    select(CardListing).where(CardListing.user_card_id.in_(uc_ids), CardListing.status == "active")
                )
            ).scalars().all():
                listing_by_uc.setdefault(lst.user_card_id, lst)
        results: List[GlobalCardSearchItem] = [
            GlobalCardSearchItem(user_card=uc, card=card, owner=owner, active_listing=listing_by_uc.get(uc.id))
            for uc, card, owner in rows
        ]
        return results, total

    @staticmethod
    async def _prefer_exact(session: AsyncSession, stmt, count_stmt, mode: str, query: str, include_user_card_id: bool):
        """Avval ANIQ moslik (ism/anime/alias aynan shu) tekshiriladi: topilsa faqat shular chiqadi, qo'shimcha "o'xshash" kartalar aralashmaydi."""
        q = query.strip()
        if q and mode in ("character", "anime", "any") and not _split_rank_tokens(tokenize(q))[0]:
            ex = _exact_cond(mode, q)
            if ex is not None:
                n = int((await session.execute(count_stmt.where(ex))).scalar_one() or 0)
                if n > 0:
                    return stmt.where(ex), count_stmt.where(ex)
        return await _apply_card_filters(session, stmt, count_stmt, mode, query, include_user_card_id=include_user_card_id)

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
            # Football/Car: faqat foydalanuvchiga berilgan bo'lsa ko'rinadi
            base_conds.append(
                or_(
                    and_(Card.media_type.not_in(RANKLESS_TYPES), or_(Card.dropped_count > 0, Card.is_event_card.is_(True))),
                    has_owner,
                )
            )
        if media_type and media_type != "all":
            if media_type.lower() in MEDIA_GROUPS:
                base_conds.append(Card.media_type.in_(media_group_types(media_type.lower())))
            else:
                base_conds.append(Card.media_type == media_type)

        stmt = select(Card).where(*base_conds)
        count_stmt = select(func.count(Card.id)).where(*base_conds)

        stmt, count_stmt = await SearchService._prefer_exact(session, stmt, count_stmt, mode, query, include_user_card_id=False)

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
        """SQL hech narsa topmasa: so'zlar bo'yicha YOKI sharti, diakritik/imlo xatosiga chidamli moslik."""
        qn = normalize(query)
        toks = tokenize(query)
        pool = list((await session.execute(select(Card).where(*base_conds).limit(20000))).scalars().all())
        scored: List[Tuple[float, Card]] = []
        for c in pool:
            name_n = normalize(c.character_name)
            anime_n = normalize(c.anime_name)
            alias_n = [normalize(a) for a in (c.aliases or [])]
            fields = [name_n] + alias_n if mode == "character" else ([anime_n] if mode == "anime" else [name_n, anime_n] + alias_n)
            best = 0.0
            for f in fields:
                if not f:
                    continue
                if qn == f:
                    best = max(best, 1.0)
                elif qn in f or (toks and all(t in f for t in toks)):
                    best = max(best, 0.9)
                # Taxminiy ("o'xshash") moslik O'CHIRILDI: so'ralgan narsa bo'lmasa, begona kartalar ko'rsatilmaydi.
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
