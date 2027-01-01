from typing import Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from utils.card_text import clean_description
from models.base import Base, TimestampMixin


class Card(Base, TimestampMixin):
    __tablename__ = "cards"
    __table_args__ = (
        CheckConstraint("base_value >= 0", name="ck_cards_base_value_non_negative"),
        CheckConstraint("drop_weight >= 0", name="ck_cards_drop_weight_non_negative"),
        Index("ix_cards_character_name", "character_name"),
        Index("ix_cards_anime_name", "anime_name"),
        Index("ix_cards_rarity_avail", "rarity", "is_available", "is_deleted"),
        Index("ix_cards_media_state", "media_type", "card_state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    card_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    character_name: Mapped[str] = mapped_column(String(128), nullable=False)
    anime_name: Mapped[str] = mapped_column(String(128), nullable=False)
    anime_id: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    character_id: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    image: Mapped[str] = mapped_column(String(512), nullable=False)
    rarity: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    base_value: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    drop_weight: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    archived_note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Nusxa limiti: karta jami necha marta guruhlarga tashlanishi mumkin va necha marta tashlangan
    drop_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    dropped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Event kartasi: guruhlarga tashlanmaydi, faqat event orqali olinadi (limited_copies = jami nusxa)
    is_event_card: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    limited_copies: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Telegram file_id keshi: URL bilan har safar qayta yuklamaslik uchun (tezroq yuboriladi)
    image_file_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # V2: Media turi, aliaslar, holat mashinasi, kengaytirilgan metadata va battle arxitekturasi
    media_type: Mapped[str] = mapped_column(String(24), nullable=False, default="Anime", index=True)
    aliases: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Boshqa tillardagi nomlar: {"en": {"character_name": "...", "anime_name": "..."}, "ru": {...}}
    i18n: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    card_state: Mapped[str] = mapped_column(String(24), nullable=False, default="AVAILABLE", index=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    battle_stats: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    season_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    preset_level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Event turi (masalan «New Year»): bo'lsa — bu oddiy rankdagi emas, EVENT kartasi
    event_category_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    # Kartani qo'shgan admin (Telegram ID) — jamoa bo'limi va kanal postida ko'rsatiladi
    added_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, index=True)



def _enforce_eternal_hidden(mapper, connection, target) -> None:
    """Eternal rankdagi karta hech qachon guruhlarga tushmaydi.

    - Bosh admin kartaga `metadata_json["allow_public"]` belgisini qo'ysa, u event/auksionga qo'yilishi mumkin
      (lekin baribir guruh dropiga tushmaydi).
    - Karta Eternal'dan boshqa rankka o'tkazilsa, «Maxsus sovrin» holati AVTOMATIK qaytariladi
      (avval karta abadiy sovrin bo'lib qolib ketardi).
    """
    from sqlalchemy import inspect as _inspect

    is_eternal = str(target.rarity or "").strip().lower() == "eternal"
    md = target.metadata_json if isinstance(target.metadata_json, dict) else {}
    if is_eternal:
        target.drop_weight = 0
        if not md.get("allow_public"):
            target.is_available = False
            target.is_event_card = False
            if (target.card_state or "") in ("", "AVAILABLE", "UNRELEASED"):
                target.card_state = "PRIZE"
        return
    # Eternal → boshqa rank: sovrin holatini bekor qilamiz (agar bosh admin qo'lda sovrin qilmagan bo'lsa)
    try:
        hist = _inspect(target).attrs.rarity.history
    except Exception:
        return
    if hist.has_changes() and hist.deleted:
        was_eternal = any(str(x or "").strip().lower() == "eternal" for x in hist.deleted)
        if was_eternal and (target.card_state or "") == "PRIZE" and not md.get("manual_prize"):
            target.card_state = "AVAILABLE"
            target.is_available = True
            if int(target.drop_weight or 0) <= 0:
                target.drop_weight = 50
            if md.get("allow_public"):
                target.metadata_json = {k: v for k, v in md.items() if k != "allow_public"}


def _enforce_rankless(mapper, connection, target) -> None:
    """Futbol/Mashina: rank o'rniga tur nomi, guruh dropiga hech qachon tushmaydi."""
    from utils.constants import RANKLESS_META, get_runtime_ranks, is_rankless, rankless_name

    if is_rankless(target.media_type):
        target.anime_name = ""
    if getattr(target, "event_category_id", None) is None and is_rankless(target.media_type):
        target.rarity = rankless_name(target.media_type)
        target.drop_weight = 0
    elif str(target.rarity or "").strip().lower() in RANKLESS_META and getattr(target, "event_category_id", None) is None:
        # Futbol/Mashinadan boshqa turga o'tkazilgan karta oddiy (eng quyi) rankka qaytadi
        first = get_runtime_ranks()[0]
        target.rarity = str(first["name"])
        target.drop_weight = int(first.get("drop_probability") or 50)


def _stamp_actor(mapper, connection, target) -> None:
    """Karta kim tomonidan qo'shilganini yozib qo'yadi."""
    if target.added_by is None:
        from utils.actor import get_current_admin

        target.added_by = get_current_admin()


_SYNC_FIELDS = ("character_name", "anime_name", "image", "rarity", "base_value", "is_deleted", "metadata_json",
                "media_type", "event_category_id", "added_by", "drop_limit", "is_event_card")


def _clean_card_text(mapper, connection, target) -> None:
    md = target.metadata_json
    if isinstance(md, dict) and md.get("description"):
        cleaned = clean_description(md["description"])
        if cleaned != str(md["description"]).strip():
            target.metadata_json = {**md, "description": cleaned}


def _queue_channel_sync(target) -> None:
    """Darhol belgilaydi va COMMIT'dan keyin yana belgilaydi (ishchi eski ma'lumotni o'qib qolmasin)."""
    from services.card_channel_service import mark_dirty

    mark_dirty(int(target.id))
    session = object_session(target)
    if session is not None:
        session.info.setdefault("card_dirty", set()).add(int(target.id))


def _mark_dirty_after_commit(session) -> None:
    ids = session.info.pop("card_dirty", None)
    if ids:
        from services.card_channel_service import mark_dirty

        for card_id in ids:
            mark_dirty(card_id)


def _mark_dirty_insert(mapper, connection, target) -> None:
    try:
        _queue_channel_sync(target)
    except Exception:  # pragma: no cover
        pass


_EDIT_FIELDS = ("character_name", "anime_name", "image", "rarity", "base_value", "drop_limit", "media_type", "aliases", "i18n")
MAX_EDITORS = 8


def _stamp_editor(target, attrs) -> None:
    """Kartani qaysi admin tahrirlaganini metadata_json['editors'] ga yozadi (kanal postida ko'rinadi)."""
    from utils.actor import get_current_admin

    admin_id = get_current_admin()
    if not admin_id:
        return
    changed = any(attrs[f].history.has_changes() for f in _EDIT_FIELDS)
    md = target.metadata_json if isinstance(target.metadata_json, dict) else {}
    if not changed and attrs["metadata_json"].history.has_changes():
        old = attrs["metadata_json"].history.deleted
        old_md = old[0] if old and isinstance(old[0], dict) else {}
        changed = str(old_md.get("description") or "") != str(md.get("description") or "")
    if not changed:
        return
    # karta hozirgina shu admin tomonidan yaratilgan bo'lsa (qo'shish jarayonidagi to'ldirishlar) — tahrir hisoblanmaydi
    if admin_id == target.added_by and target.created_at is not None:
        from models.base import ensure_utc, utcnow

        if (utcnow() - ensure_utc(target.created_at)).total_seconds() < 20:
            return
    editors = [int(x) for x in (md.get("editors") or []) if str(x).lstrip("-").isdigit()]
    if admin_id in editors:
        editors.remove(admin_id)
    editors.append(admin_id)                    # oxirgi tahrirlagan oxirida
    target.metadata_json = {**md, "editors": editors[-MAX_EDITORS:]}


def _mark_dirty_update(mapper, connection, target) -> None:
    """Faqat kanal postiga ta'sir qiluvchi maydonlar o'zgarganda (har dropda emas)."""
    try:
        from sqlalchemy import inspect as _inspect

        attrs = _inspect(target).attrs
        try:
            _stamp_editor(target, attrs)
        except Exception:  # pragma: no cover
            pass
        if any(attrs[f].history.has_changes() for f in _SYNC_FIELDS):
            _queue_channel_sync(target)
    except Exception:  # pragma: no cover
        pass


from sqlalchemy import event as _sa_event  # noqa: E402
from sqlalchemy.orm import Session as _OrmSession, object_session  # noqa: E402

_sa_event.listen(_OrmSession, "after_commit", _mark_dirty_after_commit)
_sa_event.listen(Card, "before_insert", _clean_card_text)
_sa_event.listen(Card, "before_update", _clean_card_text)

_sa_event.listen(Card, "before_insert", _enforce_eternal_hidden)
_sa_event.listen(Card, "before_update", _enforce_eternal_hidden)
_sa_event.listen(Card, "before_insert", _enforce_rankless)
_sa_event.listen(Card, "before_update", _enforce_rankless)
_sa_event.listen(Card, "before_insert", _stamp_actor)
_sa_event.listen(Card, "after_insert", _mark_dirty_insert)
_sa_event.listen(Card, "before_update", _mark_dirty_update)


# ---- Event kartalari doim «Event» rankida ko'rinsin ----
# Eski ma'lumotda event turidagi kartalar «Basic» bo'lib saqlangan edi. Bazani kutmasdan, karta xotiraga
# yuklanishi bilan rank «Event» ga to'g'rilanadi (bazaga shu zahoti yozilmaydi), shuning uchun e'lon, ro'yxat,
# kolleksiya, bozor va botga sotishda hamma joyda to'g'ri chiqadi.
def _fix_event_rarity_on_load(target, *_args) -> None:
    try:
        if getattr(target, "event_category_id", None) is not None and str(target.rarity or "").lower() != "event":
            from sqlalchemy.orm.attributes import set_committed_value

            set_committed_value(target, "rarity", "Event")
    except Exception:  # pragma: no cover
        pass


def _force_event_rarity_on_write(mapper, connection, target) -> None:
    if getattr(target, "event_category_id", None) is not None:
        target.rarity = "Event"


_sa_event.listen(Card, "load", _fix_event_rarity_on_load)
_sa_event.listen(Card, "refresh", _fix_event_rarity_on_load)
_sa_event.listen(Card, "before_insert", _force_event_rarity_on_write)
_sa_event.listen(Card, "before_update", _force_event_rarity_on_write)


# ---- Egalar o'zgarsa kanal posti ham yangilansin (ORM orqali o'zgargan holatlar; Core UPDATE'larni fon ishchisi ushlaydi) ----
def _owner_changed(mapper, connection, target) -> None:
    try:
        from services.card_channel_service import mark_dirty

        mark_dirty(int(target.card_id))
    except Exception:  # pragma: no cover
        pass


def _register_owner_listeners() -> None:
    from models.user_card import UserCard

    for ev in ("after_insert", "after_delete", "after_update"):
        _sa_event.listen(UserCard, ev, _owner_changed)


_register_owner_listeners()
