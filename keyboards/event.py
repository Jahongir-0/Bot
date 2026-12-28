import math
from typing import List, Optional, Tuple

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from models.card import Card
from models.limited_event import LimitedEvent
from utils.callback_data import AdmV2Cb, AdminCb, EvtCb, NavCb
from utils.constants import get_rarity_meta


def event_buy_kb(event: LimitedEvent) -> InlineKeyboardMarkup:
    """Guruhga yuboriladigan e'londagi ommaviy tugmalar (hamma bosa oladi)."""
    builder = InlineKeyboardBuilder()
    if event.price_coins:
        builder.row(
            InlineKeyboardButton(
                text=f"🪙 {int(event.price_coins):,} coin bilan olish",
                callback_data=EvtCb(action="buy_coins", event_id=event.id).pack(),
            )
        )
    if event.price_stars:
        builder.row(
            InlineKeyboardButton(
                text=f"⭐ {int(event.price_stars):,} Stars bilan olish",
                callback_data=EvtCb(action="buy_stars", event_id=event.id).pack(),
            )
        )
    return builder.as_markup()


def event_list_footer_kb(owner_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🏠 Bosh menu", callback_data=NavCb(owner_id=owner_id, target="home").pack())
    )
    return builder.as_markup()


# ----------------------------- ADMIN -----------------------------
def _back_row(builder: InlineKeyboardBuilder, owner_id: int, back_cb: str) -> None:
    builder.row(
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data=back_cb),
        InlineKeyboardButton(text="🏠 ADMIN", callback_data=AdminCb(owner_id=owner_id, section="home").pack()),
    )


def admin_evt_menu_kb(owner_id: int, events: List[Tuple[LimitedEvent, Card]]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🚀 EVENT BOSHLASH",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="pick", page=1).pack(),
        )
    )
    for ev, card in events:
        icon = {"active": "🟢", "sold_out": "🔥", "ended": "⌛", "cancelled": "⛔"}.get(ev.status, "⚪")
        builder.row(
            InlineKeyboardButton(
                text=f"{icon} #{ev.id} {card.character_name[:22]} · {ev.sold_count}/{ev.total_copies}",
                callback_data=AdminCb(owner_id=owner_id, section="evt", action="detail", target_id=ev.id).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="🧩 Puzzle (karta bo‘laklari)",
            callback_data=AdmV2Cb(owner_id=owner_id, sec="puzzle", act="v").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🏷 Event turlari (nom va qiymat)",
            callback_data=AdmV2Cb(owner_id=owner_id, sec="evtype", act="v").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="⚡ Bonus event (coin/drop ko‘paytirgich)",
            callback_data=AdminCb(owner_id=owner_id, section="events", action="bonus_menu").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="📜 Barcha eventlar (tarix)",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="hist", page=1).pack(),
        )
    )
    _back_row(builder, owner_id, AdmV2Cb(owner_id=owner_id, sec="hub", act="v", ext="drop").pack())
    return builder.as_markup()


def admin_evt_candidates_kb(
    owner_id: int, cards: List[Card], page: int, total: int, page_size: int = 6,
    mode: str = "", cats: Optional[list] = None, show_special: bool = False,
    selected_ids: Optional[set] = None, ranks: Optional[list] = None,
) -> InlineKeyboardMarkup:
    """Event uchun karta tanlash. Rejimlar: oddiy kartalar / event turlari kartalari / maxsus (bosh admin)."""
    builder = InlineKeyboardBuilder()

    def pick_cb(m: str, pg: int = 1) -> str:
        return AdminCb(owner_id=owner_id, section="evt", action="pick", page=pg, extra=m).pack()

    mark = lambda active: "✅ " if active else ""  # noqa: E731
    builder.row(
        InlineKeyboardButton(text=f"{mark(mode == '')}🎴 Oddiy kartalar", callback_data=pick_cb("")),
        InlineKeyboardButton(text=f"{mark(mode == 'ev')}🎯 Event kartalari", callback_data=pick_cb("ev")),
    )
    cat_row = [
        InlineKeyboardButton(text=f"{mark(mode == f'cat{c.id}')}{c.emoji} {c.name}"[:30], callback_data=pick_cb(f"cat{c.id}"))
        for c in (cats or [])
    ]
    for i in range(0, len(cat_row), 2):
        builder.row(*cat_row[i : i + 2])
    if show_special:
        builder.row(InlineKeyboardButton(text=f"{mark(mode == 'sp')}🌌 Maxsus / Eternal (bosh admin)", callback_data=pick_cb("sp")))
    rank_buttons = []
    rank_buttons.append(
        InlineKeyboardButton(
            text=f"{mark(mode == 'rank-event')}🎯 Event",
            callback_data=pick_cb("rank-event"),
        )
    )
    for rank in (ranks or []):
        if str(rank["name"]).lower() == "event":
            continue
        rank_mode = f"rank-{rank['name']}"
        rank_buttons.append(
            InlineKeyboardButton(
                text=f"{mark(mode == rank_mode)}{rank.get('emoji', '')} {rank['name']}"[:30],
                callback_data=pick_cb(rank_mode),
            )
        )
    for i in range(0, len(rank_buttons), 3):
        builder.row(*rank_buttons[i : i + 3])
    selected = selected_ids or set()
    for c in cards:
        meta = get_rarity_meta(c.rarity)
        emoji = "🎯" if getattr(c, "event_category_id", None) else meta.emoji
        checked = c.id in selected
        builder.row(
            InlineKeyboardButton(
                text=f"{'☑️' if checked else '▫️'} {emoji} {c.character_name[:18]} · {c.rarity}"[:60],
                callback_data=AdminCb(owner_id=owner_id, section="evt", action="card", target_id=c.id).pack(),
            )
        )
    if selected:
        builder.row(
            InlineKeyboardButton(
                text=f"✅ Tanlangan {len(selected)} ta kartani sozlash",
                callback_data=AdminCb(owner_id=owner_id, section="evt", action="prepare").pack(),
            )
        )
    pages = max(1, math.ceil(total / page_size))
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=pick_cb(mode, page - 1)))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=pick_cb(mode, page + 1)))
    builder.row(*nav)
    _back_row(builder, owner_id, AdminCb(owner_id=owner_id, section="evt", action="menu").pack())
    return builder.as_markup()


def admin_evt_price_type_kb(owner_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for label, mode in (("🪙 Coin bilan", "coins"), ("⭐ Stars bilan", "stars"), ("🪙 + ⭐ Ikkalasi ham", "both")):
        builder.row(
            InlineKeyboardButton(
                text=label,
                callback_data=AdminCb(owner_id=owner_id, section="evt", action="ptype", extra=mode).pack(),
            )
        )
    _back_row(builder, owner_id, AdminCb(owner_id=owner_id, section="evt", action="menu").pack())
    return builder.as_markup()


def admin_evt_stars_kb(owner_id: int, packages: List[dict]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for p in packages:
        builder.row(
            InlineKeyboardButton(
                text=f"⭐ {p['stars']:,} Stars  (= {p['coins']:,} coin tarifi)",
                callback_data=AdminCb(owner_id=owner_id, section="evt", action="pstars", extra=str(p["id"])).pack(),
            )
        )
    _back_row(builder, owner_id, AdminCb(owner_id=owner_id, section="evt", action="menu").pack())
    return builder.as_markup()


def admin_evt_duration_kb(owner_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⏱ 6 soat",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="dur", extra="6").pack(),
        ),
        InlineKeyboardButton(
            text="⏱ 12 soat",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="dur", extra="12").pack(),
        ),
        InlineKeyboardButton(
            text="⏱ 24 soat",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="dur", extra="24").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="📆 48 soat (2 kun)",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="dur", extra="48").pack(),
        ),
        InlineKeyboardButton(
            text="📆 72 soat (3 kun)",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="dur", extra="72").pack(),
        ),
        InlineKeyboardButton(
            text="📆 7 kun (168 soat)",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="dur", extra="168").pack(),
        ),
    )
    _back_row(builder, owner_id, AdminCb(owner_id=owner_id, section="evt", action="menu").pack())
    return builder.as_markup()


def admin_evt_confirm_kb(owner_id: int, target: str = "all") -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    opts = [
        ("groups", "🏰 Guruhlarga"),
        ("users", "👤 Userlarga"),
        ("all", "🌍 Ikkalasiga"),
        ("channel", "📢 Faqat kanal"),
        ("none", "🔇 E’lonsiz"),
        ("official", "🔒 Faqat rasmiy"),
    ]
    for i in range(0, len(opts), 2):
        builder.row(
            *[
                InlineKeyboardButton(
                    text=("✅ " if target == k else "") + lbl,
                    callback_data=AdminCb(owner_id=owner_id, section="evt", action="etgt", extra=k).pack(),
                )
                for k, lbl in opts[i : i + 2]
            ]
        )
    builder.row(
        InlineKeyboardButton(
            text="✅ EVENTNI BOSHLASH",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="go").pack(),
        ),
        InlineKeyboardButton(
            text="❌ BEKOR",
            callback_data=AdminCb(owner_id=owner_id, section="evt", action="menu").pack(),
        ),
    )
    return builder.as_markup()


def admin_evt_detail_kb(owner_id: int, event: LimitedEvent) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if event.status == "active":
        builder.row(
            InlineKeyboardButton(
                text="⏹ EVENTNI TO‘XTATISH",
                callback_data=AdminCb(owner_id=owner_id, section="evt", action="stop", target_id=event.id).pack(),
            )
        )
    _back_row(builder, owner_id, AdminCb(owner_id=owner_id, section="evt", action="menu").pack())
    return builder.as_markup()
