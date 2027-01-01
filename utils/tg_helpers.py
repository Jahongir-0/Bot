import asyncio
import html
import logging
import re
import time
import traceback
from typing import Optional, Union

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, LinkPreviewOptions, Message, User as TgUser

from config.settings import get_settings

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = [
    re.compile(r"\d{7,12}:[A-Za-z0-9_-]{25,}"),
    re.compile(r"(postgres(?:ql)?(?:\+\w+)?://[^:\s]+:)([^@\s]+)(@)"),
    re.compile(r"(redis://[^:\s]*:)([^@\s]+)(@)"),
]


def redact_secrets(text: str) -> str:
    if not text:
        return ""
    settings = get_settings()
    out = str(text)
    for sec in (settings.bot_token, settings.stars_payment_secret):
        if sec and len(sec) >= 6:
            out = out.replace(sec, "***SECRET***")
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 3:
            out = pat.sub(r"\1***\3", out)
        else:
            out = pat.sub("***TOKEN***", out)
    return out


class NotCommandFilter(BaseFilter):
    """FSM holatidagi handlerlar '/buyruq' xabarlarini ushlab olmasligi uchun."""

    async def __call__(self, message: Message) -> bool:
        return not (message.text or "").startswith("/")


def is_private_chat(message: Message) -> bool:
    return message.chat.type == "private"


def is_super_admin(tg_user: Optional[TgUser]) -> bool:
    if tg_user is None:
        return False
    settings = get_settings()
    if tg_user.id in settings.admin_ids:
        return True
    if tg_user.username and tg_user.username.lower() in settings.admin_usernames:
        return True
    return False


def is_super_admin_id(tg_id: Optional[int]) -> bool:
    return tg_id is not None and tg_id in get_settings().admin_ids


def is_admin_user(tg_user: Optional[TgUser]) -> bool:
    return is_super_admin(tg_user)


def _uzbek_error_hint(exc: BaseException) -> str:
    name = type(exc).__name__
    msg = str(exc).lower()
    if "constraint" in msg or "integrity" in msg:
        return "Ma’lumotlar bazasi cheklovi (takroriy yoki noto‘g‘ri bog‘lanish)."
    if "column" in msg and ("does not exist" in msg or "no such" in msg):
        return "Ma’lumotlar bazasida ustun yetishmayapti (migratsiya kerak)."
    if "timeout" in msg or isinstance(exc, TimeoutError):
        return "Tarmoq yoki Telegram API javobi kechikdi."
    if "forbidden" in msg or "blocked" in msg:
        return "Foydalanuvchi yoki guruh botni bloklagan / huquq yo‘q."
    if name in ("KeyError", "AttributeError", "TypeError", "NameError"):
        return f"Kod mantiqida xatolik ({name}) — tekshirish talab etiladi."
    return f"Texnik xatolik ({name})."


_SECTION_NAMES = {
    "dispatcher": "buyruq va tugmalarni qabul qiluvchi asosiy qism",
    "scheduler": "vaqtli ishlar (drop, mavsum, eslatmalar)",
    "drop": "guruhga karta tashlash",
    "event_announcer": "event e'lonlari",
}


def explain_error(exc: BaseException) -> tuple:
    """Xatoni oddiy o'zbek tilida tushuntiradi: (nima bo'ldi, sababi, nima qilish kerak)."""
    name = type(exc).__name__
    msg = str(exc)
    low = msg.lower()
    if "separator symbol" in low:
        return ("Tugma bosilganda xato chiqdi.",
                "Tugma ichiga yashiriladigan matnda ikki nuqta (:) bor edi (masalan, «Mobile Legends: Bang Bang»), Telegram tugmasi buni qabul qilmaydi.",
                "Bu xato yangi versiyada tuzatilgan. Takrorlansa, shu nomli karta/anime nomini aytib dasturchiga yuboring.")
    if "too long" in low and "callback" in low:
        return ("Tugma yaratilmadi.", "Tugma ichidagi ma’lumot Telegram ruxsat bergan 64 belgidan uzun bo‘lib ketdi.",
                "Qidiruv so‘zi yoki nom juda uzun bo‘lgan. Yangi versiyada avtomatik qisqartiriladi.")
    if "not enough rights to send" in low or "chat_write_forbidden" in low:
        return ("Bot guruhga yozolmadi.", "Guruh adminlari botga yozish huquqini bermagan yoki botni cheklab qo‘ygan.",
                "Guruh adminiga ayting: botni administrator qilsin. Tekshirish uchun guruhda /huquq yozing.")
    if "kicked from" in low or "not a member of the" in low:
        return ("Bot guruhdan chiqarib yuborilgan.", "Guruh adminlari botni chiqarib tashlagan.",
                "Hech narsa qilish shart emas — guruh avtomatik o‘chirilgan deb belgilanadi.")
    if "can't parse entities" in low or "message is too long" in low:
        return ("Xabar yuborilmadi.", "Xabar matnida buzuq belgi bor yoki matn juda uzun (Telegram chegarasi 4096 belgi).",
                "Qaysi harakatda chiqqanini dasturchiga yuboring — xabar matnini tuzatadi.")
    if "constraint" in low or "integrity" in low or "unique" in low:
        return ("Ma’lumot saqlanmadi.", "Bir xil yozuv ikki marta qo‘shilmoqchi bo‘ldi yoki bog‘langan ma’lumot topilmadi.",
                "Odatda ikki kishi bir vaqtda bir tugmani bossa shunday bo‘ladi. Takrorlanayotgan bo‘lsa dasturchiga yuboring.")
    if "column" in low and ("does not exist" in low or "no such" in low):
        return ("Bazada kerakli ustun yo‘q.", "Bot yangilangan, lekin baza hali yangilanmagan.",
                "Botni qayta ishga tushiring (avto-yangilash yoqiq bo‘lsa baza o‘zi yangilanadi).")
    if "timeout" in low or isinstance(exc, TimeoutError) or "too many connections" in low or "connection" in low and "refused" in low:
        return ("Bot kutilganidan sekin javob oldi.", "Baza yoki Telegram juda band bo‘lgan yoki aloqa uzilgan.",
                "Bir necha daqiqa kuting. Tez-tez takrorlansa /tezlik ni tekshiring yoki hostingni qayta ishga tushiring.")
    if "forbidden" in low or "blocked" in low:
        return ("Xabar yetib bormadi.", "Foydalanuvchi botni bloklagan yoki guruhda ruxsat yo‘q.", "Hech narsa qilish shart emas.")
    if name in ("KeyError", "AttributeError", "TypeError", "NameError", "IndexError"):
        return ("Bot ichida kod xatosi chiqdi.", "Dastur kutilmagan ma’lumotga duch keldi (bo‘sh yoki boshqacha shakldagi qiymat).",
                "Dasturchiga shu xabarni to‘liq yuboring — u aniq joyini tuzatadi.")
    if name == "ValueError":
        return ("Noto‘g‘ri qiymat bilan ishlashga urinildi.", "Dastur kutgan shakldagi ma’lumot kelmadi.",
                "Dasturchiga shu xabarni yuboring.")
    return ("Kutilmagan xato chiqdi.", f"Texnik nom: {name}.", "Takrorlansa, shu xabarni dasturchiga yuboring.")


_BENIGN_MARKERS = (
    "bot can't initiate conversation",
    "bot was blocked by the user",
    "user is deactivated",
    "message to be replied not found",
    "message to reply not found",
    "message is not modified",
    "query is too old",
    "message to delete not found",
    "message can't be deleted",
    "have no rights to send a message",
    "chat not found",
    "not enough rights to send",
    "bot was kicked from the",
    "bot is not a member of the",
    "chat_write_forbidden",
)


def is_benign_telegram_error(exc: BaseException) -> bool:
    """Kutiladigan (foydalanuvchi/guruh sababli) Telegram xatolari: adminlarga hisobot yubormaymiz, faqat log."""
    msg = str(exc).lower()
    return any(m in msg for m in _BENIGN_MARKERS)


_ALERT_WINDOW = 600  # soniya: bir xil xato shu vaqt ichida adminga qayta yuborilmaydi
_ALERT_SEEN: dict = {}  # signature -> [oxirgi yuborilgan vaqt, yashirilgan takrorlar soni]


def _register_alert(exc_name: str, detail: str, chat_id: Optional[int]) -> int:
    """-1 = yuborilmasin (takror), >=0 = yuborilsin (shuncha takror yashirilgan edi)."""
    now = time.monotonic()
    key = (exc_name, detail, chat_id)
    rec = _ALERT_SEEN.get(key)
    if rec is not None and now - rec[0] < _ALERT_WINDOW:
        rec[1] += 1
        return -1
    hidden = rec[1] if rec is not None else 0
    _ALERT_SEEN[key] = [now, 0]
    if len(_ALERT_SEEN) > 500:  # xotira to'lib ketmasin
        for k in [k for k, v in _ALERT_SEEN.items() if now - v[0] > _ALERT_WINDOW]:
            _ALERT_SEEN.pop(k, None)
    return hidden


async def send_error_alert_to_super_admins(
    bot: Bot,
    module_name: str,
    exc: BaseException,
    user_tg_id: Optional[int] = None,
    chat_id: Optional[int] = None,
    action: Optional[str] = None,
) -> None:
    """Super Adminlarga tushunarli o'zbekcha xavfsiz xato hisobotini yuboradi (token/parolsiz)."""
    settings = get_settings()
    if not settings.admin_ids:
        return
    if is_benign_telegram_error(exc):
        logger.info("Kutilgan Telegram xatosi (adminga yuborilmadi) [%s]: %s", module_name, exc)
        return
    low = str(exc).lower()
    if type(exc).__name__ == "TelegramNetworkError" or "cannot connect to host" in low or "connection reset" in low:
        # Vaqtinchalik tarmoq uzilishi: har biri uchun alohida alert yubormaymiz (15 daqiqada 1 ta xulosa)
        from middlewares.net_resilience import register_network_error

        logger.warning("Tarmoq xatosi [%s]: %s", module_name, exc)
        cnt = register_network_error()
        if cnt:
            from services.admin_staff_service import AdminNotifier

            await AdminNotifier.send(
                bot, "network",
                f"📡 <b>Telegram bilan aloqa uzilishlari</b>\nSo‘nggi 15 daqiqada {cnt} ta tarmoq xatosi. "
                "Bot avtomatik qayta urinadi. Tez-tez takrorlansa hosting tarmog‘ini tekshiring.",
            )
        return
    tb = redact_secrets("".join(traceback.format_exception_only(type(exc), exc))).strip()
    short_tb = tb[:320]
    repeats = _register_alert(type(exc).__name__, tb[:120], chat_id)
    if repeats < 0:
        logger.info("Takroriy xato alerti yuborilmadi [%s]: %s", module_name, tb[:120])
        return
    what, why, todo = explain_error(exc)
    section = _SECTION_NAMES.get(module_name, module_name)
    where_chat = "guruh" if (chat_id or 0) < 0 else ("shaxsiy chat" if chat_id else "—")
    lines = [
        "🔴 <b>BOTDA MUAMMO CHIQDI</b>",
        "",
        f"❓ <b>Nima bo‘ldi:</b> {what}",
        f"🔎 <b>Sababi:</b> {why}",
        f"🛠 <b>Nima qilish kerak:</b> {todo}",
        "",
        f"📍 <b>Qayerda:</b> {html.escape(str(section))}",
        f"👤 <b>Kim:</b> <code>{user_tg_id or '—'}</code> · 💬 <b>Chat:</b> <code>{chat_id or '—'}</code> ({where_chat})",
    ]
    if action:
        lines.append(f"⚡ <b>Nima bosgan/yozgan:</b> <code>{html.escape(redact_secrets(action)[:110])}</code>")
    if repeats > 0:
        lines.append(f"🔁 <b>Takrorlandi:</b> oxirgi {_ALERT_WINDOW // 60} daqiqada yana {repeats} marta")
    lines.append(f"\n<blockquote expandable>🧾 Dasturchi uchun: {html.escape(short_tb)}</blockquote>")
    msg_text = "\n".join(lines)
    from services.admin_staff_service import AdminNotifier

    await AdminNotifier.send(bot, "errors", msg_text)


# Telegram guruhda ~20 xabar/daqiqa limit qo'yadi (flood control). Chat bo'yicha "dam olish" vaqtini eslab qolamiz.
_FLOOD_UNTIL: dict = {}


def note_flood(chat_id: Optional[int], seconds: float) -> None:
    if chat_id is not None:
        _FLOOD_UNTIL[chat_id] = time.monotonic() + max(1.0, float(seconds))


def flood_wait_left(chat_id: Optional[int]) -> int:
    """Shu chatda yana necha soniya kutish kerak (0 = erkin)."""
    until = _FLOOD_UNTIL.get(chat_id, 0.0) if chat_id is not None else 0.0
    left = until - time.monotonic()
    return int(left) + 1 if left > 0 else 0


async def edit_or_answer(
    target: Union[Message, CallbackQuery],
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    disable_web_page_preview: bool = False,
    answer: bool = True,
) -> None:
    """answer=False — callback allaqachon javoblangan (ortiqcha API so'rovi yuborilmaydi)."""
    lpo = LinkPreviewOptions(is_disabled=True) if disable_web_page_preview else None
    if isinstance(target, Message):
        await target.answer(text, reply_markup=reply_markup, link_preview_options=lpo)
        return

    msg = target.message
    if msg is None:
        await target.answer()
        return

    # Eski (48 soatdan oshgan) xabarlar Telegramdan "InaccessibleMessage" bo'lib keladi:
    # unda photo/edit_text/delete/answer yo'q. Bunday holda yangi xabar yuboramiz.
    if not isinstance(msg, Message):
        try:
            await target.bot.send_message(
                msg.chat.id, text, reply_markup=reply_markup, link_preview_options=lpo
            )
        except TelegramRetryAfter as exc:
            note_flood(msg.chat.id, exc.retry_after)
        try:
            await target.answer()
        except Exception:
            pass
        return

    # Chat limitga tushgan bo'lsa, so'rov yubormay, foydalanuvchiga tushunarli xabar beramiz
    left = flood_wait_left(msg.chat.id)
    if left:
        try:
            await target.answer(f"⏳ Guruh juda band. {left} soniyadan keyin qayta bosing.", show_alert=False)
        except Exception:
            pass
        return

    try:
        if getattr(msg, "photo", None) or getattr(msg, "video", None) or getattr(msg, "animation", None):
            try:
                await msg.delete()
            except Exception:
                pass
            await msg.answer(text, reply_markup=reply_markup, link_preview_options=lpo)
        else:
            await msg.edit_text(text, reply_markup=reply_markup, link_preview_options=lpo)
    except TelegramRetryAfter as exc:
        note_flood(msg.chat.id, exc.retry_after)
        try:
            await target.answer(f"⏳ Guruh juda band. {int(exc.retry_after)} soniyadan keyin qayta bosing.", show_alert=True)
        except Exception:
            pass
        return
    except TelegramBadRequest as exc:
        low = str(exc).lower()
        if "message is not modified" in low:
            pass
        else:
            if "there is no text in the message" in low or "message can't be edited" in low:
                try:
                    await msg.delete()
                except Exception:
                    pass
            try:
                await msg.answer(text, reply_markup=reply_markup, link_preview_options=lpo)
            except TelegramRetryAfter as exc2:
                note_flood(msg.chat.id, exc2.retry_after)
                return
    if not answer:
        return
    try:
        await target.answer()
    except TelegramBadRequest:
        pass  # callback allaqachon javoblangan bo'lishi mumkin


def accessible_message(target) -> Optional[Message]:
    """CallbackQuery.message haqiqiy Message bo'lsa qaytaradi, InaccessibleMessage/None bo'lsa None."""
    msg = target.message if isinstance(target, CallbackQuery) else target
    return msg if isinstance(msg, Message) else None


async def replace_with_photo(
    target: CallbackQuery,
    image: str,
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> bool:
    """Eski xabarni o'chirib, o'rniga rasmli xabar yuboradi (InaccessibleMessage xavfsiz). Muvaffaqiyatli bo'lsa True."""
    msg = target.message
    if msg is None or not image:
        return False
    if not (image.startswith("http") or len(image) > 20):
        return False
    try:
        if isinstance(msg, Message):
            try:
                await msg.delete()
            except Exception:
                pass
        await target.bot.send_photo(msg.chat.id, photo=image, caption=caption[:1024], reply_markup=reply_markup)
        try:
            await target.answer()
        except Exception:
            pass
        return True
    except TelegramRetryAfter as exc:
        note_flood(msg.chat.id, exc.retry_after)
        return False
    except Exception as exc:
        logger.debug("replace_with_photo bo'lmadi: %s", exc)
        return False


def _resolve_local_upload(image: str):
    """If image starts with 'local:', safely resolve inside webapp/uploads/ or return None."""
    if not image or not image.startswith("local:"):
        return None
    from pathlib import Path

    rel = image[6:].strip()
    if not rel or "/" in rel or "\\" in rel or ".." in rel:
        return None
    base = (Path(__file__).resolve().parent.parent / "webapp" / "uploads").resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target if target.is_file() else None


async def send_card_visual(
    bot: Bot,
    chat_id: int,
    image: str,
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Message:
    local_path = _resolve_local_upload(image)
    if local_path is not None:
        try:
            from aiogram.types import FSInputFile

            return await bot.send_photo(
                chat_id=chat_id,
                photo=FSInputFile(str(local_path)),
                caption=caption,
                reply_markup=reply_markup,
            )
        except TelegramRetryAfter:
            raise
        except Exception as exc:
            logger.warning("Failed to send local photo (%s), falling back to text card: %s", local_path.name, exc)
    elif image and (image.startswith("http://") or image.startswith("https://") or (not image.startswith("local:") and len(image) > 20)):
        try:
            return await bot.send_photo(
                chat_id=chat_id,
                photo=image,
                caption=caption,
                reply_markup=reply_markup,
            )
        except TelegramRetryAfter:
            raise
        except Exception as exc:
            logger.warning("Failed to send photo (%s), falling back to text card: %s", image[:40], exc)

    return await bot.send_message(
        chat_id=chat_id,
        text=caption,
        reply_markup=reply_markup,
    )


def card_image_ref(card) -> str:
    return (getattr(card, "image_file_id", None) or card.image or "").strip()


async def send_card_photo_only(bot: Bot, chat_id: int, card, caption: str, reply_markup=None) -> Optional[Message]:
    """Rasm bilan yuboradi: avval file_id, bo'lmasa asl rasm (local/URL). Rasm yuborilmasa None (matnga o'tmaydi)."""
    from aiogram.types import FSInputFile

    candidates = []
    fid = (getattr(card, "image_file_id", None) or "").strip()
    raw = (card.image or "").strip()
    if fid:
        candidates.append(fid)
    if raw and raw != fid:
        candidates.append(raw)
    for ref in candidates:
        local = _resolve_local_upload(ref)
        if ref.startswith("local:") and local is None:
            continue
        photo = FSInputFile(str(local)) if local is not None else ref
        try:
            msg = await bot.send_photo(chat_id=chat_id, photo=photo, caption=caption, reply_markup=reply_markup)
        except TelegramRetryAfter:
            raise
        except Exception as exc:
            logger.warning("Karta %s rasmi yuborilmadi (%s): %s", getattr(card, "id", "?"), ref[:30], exc)
            continue
        try:
            if msg.photo and ref != fid:
                from database.session import get_session
                from models.card import Card as _Card

                async with get_session() as s:
                    row = await s.get(_Card, card.id)
                    if row is not None:
                        row.image_file_id = msg.photo[-1].file_id
                        await s.commit()
        except Exception as exc:
            logger.debug("file_id cache failed: %s", exc)
        return msg
    return None


async def send_card_message(bot: Bot, chat_id: int, card, caption: str, reply_markup=None) -> Message:
    msg = await send_card_photo_only(bot, chat_id, card, caption, reply_markup)
    if msg is not None:
        return msg
    msg = await send_card_visual(bot, chat_id, "", caption, reply_markup)
    try:
        if msg.photo and not getattr(card, "image_file_id", None):
            from database.session import get_session
            from models.card import Card as _Card

            file_id = msg.photo[-1].file_id
            async with get_session() as s:
                row = await s.get(_Card, card.id)
                if row is not None and not row.image_file_id:
                    row.image_file_id = file_id
                    await s.commit()
            card.image_file_id = file_id
    except Exception as exc:
        logger.debug("file_id cache failed: %s", exc)
    return msg


_BG_TASKS: set = set()


async def safe_delete(bot: Bot, chat_id: int, message_id: Optional[int]) -> bool:
    """Xabarni o'chiradi. Ruxsat yo'q yoki xabar allaqachon yo'q bo'lsa False qaytaradi (xato bermaydi)."""
    if not message_id:
        return False
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        return True
    except Exception as exc:
        logger.debug("delete_message(%s,%s) bo'lmadi: %s", chat_id, message_id, exc)
        return False


def schedule_delete(bot: Bot, chat_id: int, message_ids, delay: float = 6.0) -> None:
    """Bir necha xabarni `delay` soniyadan keyin o'chiradi (guruh toza turishi uchun)."""
    ids = [m for m in message_ids if m]
    if not ids:
        return

    async def _job() -> None:
        await asyncio.sleep(delay)
        for mid in ids:
            await safe_delete(bot, chat_id, mid)

    task = asyncio.create_task(_job())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)


_BOT_USERNAMES: dict[int, str] = {}


async def get_bot_username(bot: Optional[Bot]) -> Optional[str]:
    if bot is None:
        return None
    cached = _BOT_USERNAMES.get(bot.id)
    if cached:
        return cached
    try:
        me = await bot.get_me()
        if me and me.username:
            _BOT_USERNAMES[bot.id] = me.username
            return me.username
    except Exception:
        pass
    return None


async def append_private_ad(text: str, bot: Optional[Bot], db_user=None) -> str:
    """User panel xabarining eng pastiga faol 'private'/'all' reklamani bezarar qo'shadi."""
    try:
        from database.session import get_session
        from services.community_service import CommunityService

        bot_username = await get_bot_username(bot)
        async with get_session() as session:
            footer = await CommunityService.get_rendered_ad(
                session, bot_username=bot_username, user=db_user, placement="private"
            )
            if footer:
                await session.commit()
                return f"{text}\n\n━━━━━━━━━━━━━━━\n{footer}"
    except Exception as exc:
        logger.debug("append_private_ad skipped: %s", exc)
    return text


async def show_card_with_prompt(target, card, prompt: str, reply_markup=None, title: str = "") -> Optional[Message]:
    """Admin oqimlarida karta tanlangach: AVVAL karta rasmi va ma'lumotlari, KEYIN so'rov matni.

    Eski (ro'yxat) xabari o'chiriladi, o'rniga karta rasmi + to'liq ma'lumot + so'rov (caption) yuboriladi.
    Rasm bo'lmasa oddiy matn bo'lib chiqadi.
    """
    from utils.formatting import format_card_block

    msg = target.message if isinstance(target, CallbackQuery) else target
    bot = msg.bot
    chat_id = msg.chat.id
    block = format_card_block(card, show_status=True)
    caption = (f"{title}\n\n" if title else "") + f"{block}\n\n━━━━━━━━━━━━━━━\n{prompt}"
    if len(caption) > 1020:
        caption = caption[:1017] + "..."
    try:
        await msg.delete()
    except Exception:
        pass
    try:
        return await send_card_message(bot, chat_id, card, caption, reply_markup)
    except Exception as exc:
        logger.debug("show_card_with_prompt rasm yuborilmadi: %s", exc)
        return await bot.send_message(chat_id, caption, reply_markup=reply_markup)
