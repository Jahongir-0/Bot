"""Event e'lonlarini barcha guruhlarga yuborish va event tugaganda xabarlarni yopish."""
import asyncio
import logging
from typing import List

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import select

from config.settings import get_settings
from database.session import get_session
from keyboards.event import event_buy_kb
from models.group import Group
from models.limited_event import EventBroadcast, LimitedEvent
from models.user import User
from services.event_service import EventService
from utils.formatting import format_event_message
from utils.tg_helpers import send_card_message

logger = logging.getLogger(__name__)
_SEND_CONCURRENCY = 8
_BROADCAST_CONCURRENCY = 32
_BROADCAST_INTERVAL = 0.05
_CHAT_INTERVAL = 1.05
_GROUP_INTERVAL = 3.1


class _BroadcastLimiter:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._next_send = 0.0
        self._blocked_until = 0.0

    async def wait(self) -> None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            while (delay := max(self._next_send, self._blocked_until) - loop.time()) > 0:
                await asyncio.sleep(delay)
            self._next_send = loop.time() + _BROADCAST_INTERVAL

    def defer(self, seconds: float) -> None:
        self._blocked_until = max(
            self._blocked_until, asyncio.get_running_loop().time() + seconds + 0.5
        )


async def announce_event(bot: Bot, event_id: int, notify_admin_id: int = 0, target: str = "all") -> int:
    """Tanlangan auditoriyaga (guruhlar/userlar/ikkalasi/none) 'event boshlandi' e'lonini yuboradi."""
    counts, expected = await _announce_events(bot, [event_id], target)
    if notify_admin_id:
        try:
            await bot.send_message(
                notify_admin_id,
                f"📢 <b>Event #{event_id} e'loni:</b> {counts.get(event_id, 0)}/{expected}",
            )
        except Exception:
            logger.exception("Event e'loni hisoboti yuborilmadi")
    return counts.get(event_id, 0)


async def _announce_events(bot: Bot, event_ids: List[int], target: str) -> tuple[dict[int, int], int]:
    target = (target or "all").lower()
    counts = {event_id: 0 for event_id in event_ids}
    if target not in ("all", "groups", "users") or not event_ids:
        return counts, 0
    tz = get_settings().timezone
    async with get_session() as session:
        events = []
        for event_id in event_ids:
            pair = await EventService.get_event_with_card(session, event_id)
            if pair is None:
                logger.warning("Event #%s e'lon uchun topilmadi", event_id)
                continue
            event, card = pair
            events.append((event, card, format_event_message(card, event, tz, "active"), event_buy_kb(event)))
        groups = (
            list(
                (
                    await session.execute(
                        select(Group.telegram_chat_id, Group.id).where(
                            Group.is_active.is_(True), Group.is_banned.is_(False)
                        )
                    )
                ).all()
            )
            if target in ("all", "groups")
            else []
        )
        users = (
            list((await session.execute(select(User.telegram_id).where(User.is_banned.is_(False)))).scalars().all())
            if target in ("all", "users")
            else []
        )

    targets = list(groups)
    seen_chats = {chat_id for chat_id, _ in targets}
    for chat_id in users:
        if chat_id not in seen_chats:
            seen_chats.add(chat_id)
            targets.append((chat_id, None))

    limiter = _BroadcastLimiter()

    async def _send_target(chat_id: int, group_id: int | None) -> tuple[list[EventBroadcast], int | None]:
        sent = []
        for index, (event, card, caption, kb) in enumerate(events):
            if index:
                await asyncio.sleep(_GROUP_INTERVAL if group_id is not None else _CHAT_INTERVAL)
            for attempt in range(3):
                await limiter.wait()
                try:
                    msg = await send_card_message(bot, chat_id, card, caption, kb)
                    sent.append(
                        EventBroadcast(
                            event_id=event.id,
                            telegram_chat_id=chat_id,
                            telegram_message_id=msg.message_id,
                            is_photo=bool(msg.photo),
                        )
                    )
                    break
                except TelegramRetryAfter as exc:
                    limiter.defer(float(exc.retry_after))
                    if attempt == 2:
                        logger.warning("Event #%s uchun Telegram limiti: chat %s", event.id, chat_id)
                except TelegramForbiddenError as exc:
                    if group_id is not None:
                        logger.warning("Event announce failed for group %s: %s", chat_id, exc)
                    return sent, group_id
                except TelegramBadRequest as exc:
                    logger.warning("Event #%s announce failed for %s: %s", event.id, chat_id, exc)
                    break
                except Exception as exc:
                    logger.warning("Event #%s announce error for %s: %s", event.id, chat_id, exc)
                    break
        return sent, None

    queue: asyncio.Queue = asyncio.Queue()
    for chat_id, group_id in targets:
        queue.put_nowait((chat_id, group_id))
    pending: list[tuple[list[EventBroadcast], int | None]] = []
    persist_lock = asyncio.Lock()

    async def _persist() -> None:
        async with get_session() as session:
            for sent, dead_group_id in pending:
                session.add_all(sent)
                if dead_group_id is not None:
                    group = await session.get(Group, dead_group_id)
                    if group is not None:
                        group.is_active = False
            await session.commit()
        for sent, _ in pending:
            for broadcast in sent:
                counts[broadcast.event_id] += 1
        pending.clear()

    async def _worker() -> None:
        while True:
            try:
                chat_id, group_id = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            result = await _send_target(chat_id, group_id)
            async with persist_lock:
                pending.append(result)
                if len(pending) >= _BROADCAST_CONCURRENCY:
                    await _persist()

    async with asyncio.TaskGroup() as workers:
        for _ in range(min(_BROADCAST_CONCURRENCY, len(targets))):
            workers.create_task(_worker())
    if pending:
        await _persist()
    return counts, len(targets)


async def dispatch_event_announcements(
    bot: Bot,
    event_ids: List[int],
    target: str = "all",
    notify_admin_id: int = 0,
) -> int:
    """Asosiy kanal va tanlangan auditoriyaga eventlarni e'lon qiladi."""
    target = (target or "all").lower()
    if target == "none":
        if notify_admin_id:
            try:
                await bot.send_message(
                    notify_admin_id,
                    f"🔇 <b>{len(event_ids)} ta event e’lonsiz boshlandi.</b>",
                )
            except Exception:
                pass
        return 0

    from services.hub_service import HubService

    async def _channels() -> int:
        failures = 0
        for event_id in event_ids:
            try:
                if target == "official":
                    await HubService.mark_new("event", event_id, official=True)
                else:
                    await HubService.announce_event(event_id)
            except Exception:
                failures += 1
                logger.exception("Event #%s kanal e'loni yuborilmadi", event_id)
        return failures

    audience_result, channel_result = await asyncio.gather(
        _announce_events(bot, event_ids, target), _channels(), return_exceptions=True
    )
    if isinstance(audience_result, BaseException):
        logger.error("Event e'lonlarini yuborishda xato", exc_info=audience_result)
        counts, expected = {}, 0
    else:
        counts, expected = audience_result
    sent = sum(counts.values())
    if isinstance(channel_result, BaseException):
        logger.error("Event kanal e'lonlarida xato", exc_info=channel_result)
        channel_failures = len(event_ids)
    else:
        channel_failures = channel_result

    if notify_admin_id:
        labels = {
            "groups": "asosiy kanal + guruhlar",
            "users": "asosiy kanal + foydalanuvchilar",
            "all": "asosiy kanal + guruhlar + foydalanuvchilar",
            "channel": "faqat asosiy kanalga",
            "official": "rasmiy kanal va guruhga",
        }
        try:
            await bot.send_message(
                notify_admin_id,
                f"📢 <b>{len(event_ids)} ta event boshlandi.</b>\n"
                f"Manzil: <b>{labels.get(target, target)}</b>"
                + (
                    "\n" + "\n".join(
                        f"Event #{event_id}: <b>{counts.get(event_id, 0)}/{expected}</b>"
                        for event_id in event_ids
                    )
                    if target in ("groups", "users", "all") else ""
                )
                + ("\n⚠️ Auditoriyaga yuborishda xato yuz berdi." if isinstance(audience_result, BaseException) else "")
                + (f"\n⚠️ Kanal e'lonlarida xato: {channel_failures} ta." if channel_failures else ""),
            )
        except Exception:
            logger.exception("Event e'loni hisoboti yuborilmadi")
    return sent


async def refresh_event_message(message, card, event) -> None:
    """Sotib olishdan keyin bosilgan e'londagi 'qoldi' sonini yangilaydi."""
    state = "active"
    if event.sold_count >= event.total_copies:
        state = "sold_out"
    text = format_event_message(card, event, get_settings().timezone, state)
    kb = event_buy_kb(event) if state == "active" else None
    try:
        if message.photo:
            await message.edit_caption(caption=text, reply_markup=kb)
        else:
            await message.edit_text(text=text, reply_markup=kb)
    except TelegramBadRequest:
        pass


async def finalize_ended_events(bot: Bot) -> int:
    """Tugagan/sotilib bo'lgan eventlarning e'lonlarini yopadi (tugma o'chadi, holat yoziladi)."""
    tz = get_settings().timezone
    async with get_session() as session:
        await EventService.close_expired(session)
        await session.commit()
        events = await EventService.get_unfinalized(session)

    done = 0
    for ev in events:
        async with get_session() as session:
            pair = await EventService.get_event_with_card(session, ev.id)
            if pair is None:
                continue
            event, card = pair
            broadcasts = list(
                (await session.execute(select(EventBroadcast).where(EventBroadcast.event_id == ev.id))).scalars().all()
            )
        state = "sold_out" if event.status == "sold_out" else "ended"
        text = format_event_message(card, event, tz, state)
        sem = asyncio.Semaphore(_SEND_CONCURRENCY)

        async def _edit(b: EventBroadcast) -> None:
            async with sem:
                try:
                    if b.is_photo:
                        await bot.edit_message_caption(
                            chat_id=b.telegram_chat_id, message_id=b.telegram_message_id, caption=text, reply_markup=None
                        )
                    else:
                        await bot.edit_message_text(
                            chat_id=b.telegram_chat_id, message_id=b.telegram_message_id, text=text, reply_markup=None
                        )
                except Exception:
                    pass
                await asyncio.sleep(0.04)

        await asyncio.gather(*[_edit(b) for b in broadcasts])
        async with get_session() as session:
            row = await session.get(LimitedEvent, ev.id)
            if row is not None:
                row.finalized = True
                await session.commit()
        done += 1
    return done
