"""Rasmiy kanal a'zolari orasida coin sovg'asi: a'zolikni tekshirish, g'olib tanlash va matnlar."""
from __future__ import annotations

import asyncio
import html
import logging
import secrets
from typing import Any, Awaitable, Callable, Optional, Sequence

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter

logger = logging.getLogger(__name__)

_LIST_LIMIT = 30
_MEMBER_STATUSES = ("member", "administrator", "creator")


async def check_member(bot: Bot, chat_id: int, tg_id: int) -> bool:
    for _attempt in range(3):
        try:
            member = await bot.get_chat_member(chat_id, tg_id)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 0.5)
            continue
        except Exception:
            return False
        return member.status in _MEMBER_STATUSES or (
            member.status == "restricted" and bool(getattr(member, "is_member", False))
        )
    return False


async def find_members(
    bot: Bot,
    chat_id: int,
    people: Sequence[dict[str, Any]],
    progress: Optional[Callable[[int, int], Awaitable[None]]] = None,
) -> list[dict[str, Any]]:
    """people: [{"id", "tg", "name"}] ichidan hozir kanalga a'zo bo'lganlari."""
    found = []
    for index, person in enumerate(people, start=1):
        if await check_member(bot, chat_id, person["tg"]):
            found.append(person)
        if progress is not None and index % 200 == 0:
            await progress(index, len(people))
        await asyncio.sleep(0.04)  # Telegram limiti
    return found


def draw(members: Sequence[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    """count=0 -> hammasi; aks holda adolatli tasodifiy tanlov."""
    if count <= 0 or count >= len(members):
        return list(members)
    return secrets.SystemRandom().sample(list(members), count)


def mention(person: dict[str, Any]) -> str:
    if person.get("username"):
        return f"@{html.escape(person['username'])}"
    return f'<a href="tg://user?id={person["tg"]}">{html.escape(person.get("name") or "O‘yinchi")}</a>'


def _winner_lines(winners: Sequence[dict[str, Any]]) -> str:
    lines = [f"🏆 {mention(w)}" for w in winners[:_LIST_LIMIT]]
    if len(winners) > _LIST_LIMIT:
        lines.append(f"… va yana {len(winners) - _LIST_LIMIT} kishi")
    return "\n".join(lines)


def channel_post(admin: str, reason: str, amount: int, total: int, winners: Sequence[dict[str, Any]], everyone: bool) -> str:
    head = (
        "🎁✨ <b>SOVG‘A VAQTI!</b> ✨🎁\n\n"
        f"💝 Saxiy adminimiz {admin} hammaga quvonch ulashdi!\n"
        f"📌 <b>Sabab:</b> {html.escape(reason)}\n\n"
    )
    if everyone:
        body = (
            f"👥 Rasmiy kanalimizning <b>{len(winners)}</b> nafar a’zosining <b>hammasiga</b> "
            f"<b>{amount:,} 🪙</b> dan sovg‘a berildi!"
        )
    elif len(winners) == 1:
        body = (
            f"🎲 <b>{total}</b> nafar kanal a’zosi ichidan omad bitta insonga kulib boqdi:\n\n"
            f"{_winner_lines(winners)}\n\n💰 Yutuq: <b>{amount:,} 🪙</b>"
        )
    else:
        body = (
            f"🎯 <b>{total}</b> nafar kanal a’zosi ichidan <b>{len(winners)}</b> g‘olib aniqlandi:\n\n"
            f"{_winner_lines(winners)}\n\n💰 Har biriga: <b>{amount:,} 🪙</b>"
        )
    return (
        f"{head}{body}\n\n💜 Rasmiy kanalimizga a’zo bo‘lganingiz juda yaxshi bo‘libdi! "
        "Keyingi sovg‘alar ham sizni kutmoqda."
    )


def winner_message(admin: str, reason: str, amount: int, total: int, count: int, everyone: bool) -> str:
    if everyone:
        line = f"🎁 Rasmiy kanal a’zolarining hammasiga sovg‘a berildi — siz ham oldingiz!"
    else:
        line = f"🎉 <b>Tabriklaymiz!</b> {total} kishi ichidan siz yutdingiz!" + (
            f" (g‘oliblar: {count})" if count > 1 else ""
        )
    return (
        f"{line}\n\n💰 <b>+{amount:,} 🪙</b>\n📌 Sabab: {html.escape(reason)}\n"
        f"💝 Saxiy admin: {admin}\n\n💜 Rasmiy kanalimizga a’zo bo‘lganingiz yaxshi bo‘ldi!"
    )


def others_message(admin: str, reason: str, amount: int, total: int, winners: Sequence[dict[str, Any]]) -> str:
    return (
        f"🎲 <b>{total}</b> nafar kanal a’zosi ichidan sovg‘a o‘ynaldi.\n\n"
        f"{_winner_lines(winners)}\n💰 {amount:,} 🪙\n\n📌 Sabab: {html.escape(reason)}\n"
        f"💝 Saxiy admin: {admin}\n\n💜 Kanalimizda qoling — keyingi safar omad sizga kulishi mumkin!"
    )
