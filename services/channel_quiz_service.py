"""Kanal viktorinasi sessiyalari va to'g'ri javoblarni boshqaradi."""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from types import SimpleNamespace
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from aiogram.types import InlineKeyboardMarkup

from database.session import get_session
from models.user import User
from services.hub_service import HubService
from services.settings_service import SettingsService
from services.user_service import UserService
from utils.formatting import esc, fmt_coins

logger = logging.getLogger(__name__)

SESSION_KEY = "channel_quiz_sessions"
MAX_QUESTIONS = 20
MIN_REWARD = 1
MAX_REWARD = 10_000_000
DEFAULT_TIMEOUT = 600
NEXT_DELAY = 10

HINT_AT = 0.5            # vaqtning yarmi o'tganda maslahat beriladi
STREAK_STEP_PCT = 10     # har ketma-ket g'alaba uchun +10%
STREAK_MAX_PCT = 50

# Xotiradagi tezkor indeks: noto'g'ri javoblar bazaga umuman tegmaydi (har izoh uchun DB so'rovi yo'q)
_OPEN: Dict[str, Dict[str, Any]] = {}     # "chat:msg" -> {"answers", "char", "aliases"}
_CLOSED: "OrderedDict[str, bool]" = OrderedDict()
_LEGACY: Dict[str, Any] = {"t": 0.0, "keys": set()}
_LEGACY_TTL = 30.0

_LOCK = asyncio.Lock()
_TASKS: set[asyncio.Task] = set()
_SCHEDULED: set[str] = set()
_EVENTS: Dict[str, asyncio.Event] = {}


def normalize(text: str) -> str:
    """Javobni taqqoslash uchun tartibga keltiradi."""
    value = (text or "").casefold()
    value = value.translate(str.maketrans("", "", "ʻʼ’‘`'"))
    value = re.sub(r"[^\w\s]|_", " ", value, flags=re.UNICODE)
    value = re.sub(r"\s+", " ", value, flags=re.UNICODE).strip()
    return value


def parse_answers(raw: Any) -> List[str]:
    """Vergul, nuqta-vergul yoki yangi qator bilan ajratilgan javoblarni qaytaradi."""
    values = raw if isinstance(raw, list) else [raw]
    answers: List[str] = []
    seen: set[str] = set()
    for value in values:
        for part in re.split(r"[,\n;]+", str(value or "")):
            answer = normalize(part)
            if answer and answer not in seen:
                seen.add(answer)
                answers.append(answer)
    return answers


def _matches(guess: str, answers: List[str]) -> bool:
    normalized = normalize(guess)
    compact = re.sub(r"\s+", "", normalized)
    for answer in answers:
        candidate = normalize(answer)
        if normalized == candidate or compact == re.sub(r"\s+", "", candidate):
            return True
    return False


def format_ranking(scores: Dict[str, Any], total: int) -> str:
    """Foydalanuvchilar reytingini HTML ko'rinishida formatlaydi."""
    rows = []
    for tg_id, score in (scores or {}).items():
        try:
            correct = int(score.get("correct", 0))
            coins = int(score.get("coins", 0))
        except (AttributeError, TypeError, ValueError):
            continue
        rows.append((correct, coins, str(score.get("name", tg_id)), str(tg_id)))
    rows.sort(key=lambda row: (-row[0], -row[1], row[2]))
    if not rows:
        return "🏆 <b>KANAL VIKTORINASI — REYTING</b>\n\nHech kim to‘g‘ri javob bera olmadi."

    medals = ("🥇", "🥈", "🥉")
    lines = ["🏆 <b>KANAL VIKTORINASI — REYTING</b>", ""]
    for idx, (correct, coins, name, _tg_id) in enumerate(rows):
        medal = medals[idx] if idx < len(medals) else f"{idx + 1}."
        lines.append(
            f"{medal} <b>{esc(name)}</b> — <b>{correct}/{max(1, int(total))}</b> to‘g‘ri · "
            f"<b>{fmt_coins(coins)}</b> 🪙"
        )
    return "\n".join(lines)


def _question_text(question: Dict[str, Any], reward: int, number: int = 0, total: int = 0, timeout: int = DEFAULT_TIMEOUT) -> str:
    head = f"<b>KANAL VIKTORINASI</b> · {number}/{total}" if number and total else "<b>KANAL VIKTORINASI!</b>"
    return (
        "🧠━━━━━━━━━━━━━━🧠\n"
        f"{head}\n\n"
        f"{question.get('text', '')}\n\n"
        "💬 Javobni <b>izohda</b> yozing — <b>eng birinchi</b> to‘g‘ri yozgan "
        f"<b>{fmt_coins(reward)}</b> 🪙 yutadi!\n"
        f"⏱ Vaqt: <b>{max(1, timeout // 60)} daqiqa</b> · 💡 yarmida maslahat beriladi\n"
        f"🔥 Ketma-ket yutsangiz bonus: +{STREAK_STEP_PCT}% (eng ko‘pi +{STREAK_MAX_PCT}%)\n"
        "🧠━━━━━━━━━━━━━━🧠"
    )


def question_matches(question: Dict[str, Any], guess: str) -> bool:
    """Javob to'g'rimi? Karta-savollarda personaj ismi qulay (so'z tartibi, alias, kichik xato) tekshiriladi."""
    if question.get("char"):
        from services.drop_service import DropService

        fake = SimpleNamespace(character_name=question["char"], aliases=list(question.get("aliases") or []))
        if DropService.matches_character_guess(fake, guess):
            return True
    return _matches(guess, question.get("answers", []))


def hint_text(question: Dict[str, Any]) -> str:
    """Vaqtning yarmida beriladigan maslahat."""
    custom = str(question.get("hint") or "").strip()
    shown = str(question.get("display") or (question.get("answers") or [""])[0]).strip()
    letters = len(re.sub(r"\s+", "", shown))
    first = shown[:1].upper()
    base = f"{letters} ta harf, birinchisi «{first}»" if shown else ""
    return "💡 <b>Maslahat:</b> " + " · ".join(x for x in (custom, base) if x)


def streak_bonus(base_reward: int, streak: int) -> tuple[int, int]:
    """(yakuniy mukofot, bonus foizi). Ketma-ket g'alaba bonusi."""
    pct = min(STREAK_MAX_PCT, STREAK_STEP_PCT * max(0, streak - 1))
    return base_reward + base_reward * pct // 100, pct


def _parse_time(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class ChannelQuizService:
    @staticmethod
    async def _load(session) -> Dict[str, Dict[str, Any]]:
        raw = await SettingsService.get_value(session, SESSION_KEY, {})
        return dict(raw) if isinstance(raw, dict) else {}

    @staticmethod
    async def _save(session, sessions: Dict[str, Dict[str, Any]]) -> None:
        await SettingsService.set_value(session, SESSION_KEY, sessions)

    @staticmethod
    def _event(session_id: str) -> asyncio.Event:
        event = _EVENTS.get(session_id)
        if event is None:
            event = asyncio.Event()
            _EVENTS[session_id] = event
        return event

    @staticmethod
    def _schedule(session_id: str) -> None:
        if session_id in _SCHEDULED:
            return
        _SCHEDULED.add(session_id)
        task = asyncio.create_task(ChannelQuizService._run_session(session_id))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)

    @staticmethod
    def _keys_of(question: Dict[str, Any]) -> List[str]:
        return [f"{p['chat']}:{p['msg']}" for p in question.get("posts", [])]

    @staticmethod
    def _index_open(question: Dict[str, Any]) -> None:
        for key in ChannelQuizService._keys_of(question):
            _OPEN[key] = {"answers": question.get("answers", []), "char": question.get("char"),
                          "aliases": question.get("aliases") or []}
            _CLOSED.pop(key, None)

    @staticmethod
    def _index_close(question: Dict[str, Any]) -> None:
        for key in ChannelQuizService._keys_of(question):
            _OPEN.pop(key, None)
            _CLOSED[key] = True
            while len(_CLOSED) > 2000:
                _CLOSED.popitem(last=False)

    @staticmethod
    def quick_state(key: str) -> Optional[str]:
        """'open' | 'closed' | None — faqat xotiradan (bazasiz, bir zumda)."""
        if key in _OPEN:
            return "open"
        if key in _CLOSED:
            return "closed"
        return None

    @staticmethod
    def quick_match(key: str, guess: str) -> bool:
        q = _OPEN.get(key)
        return bool(q) and question_matches(q, guess)

    @staticmethod
    async def is_legacy_key(key: str) -> bool:
        """Eski (bitta savollik) viktorina postimi? 30 soniya keshlanadi — har izohda bazaga bormaymiz."""
        now = time.monotonic()
        if now - float(_LEGACY["t"]) > _LEGACY_TTL:
            try:
                async with get_session() as session:
                    cfg = await HubService.get_config(session)
                _LEGACY["keys"] = {k for k, v in (cfg.get("quizzes") or {}).items() if v.get("status") == "open"}
            except Exception as exc:  # pragma: no cover
                logger.debug("legacy viktorina keshi: %s", exc)
            _LEGACY["t"] = now
        return key in _LEGACY["keys"]

    @staticmethod
    async def build_card_questions(count: int) -> List[Dict[str, Any]]:
        """Katalogdan tasodifiy personajlarni tanlab «Bu qaysi personaj?» savollarini yaratadi (rasm bilan)."""
        from sqlalchemy import func, select

        from models.card import Card
        from utils.tg_helpers import card_image_ref

        async with get_session() as session:
            cards = (
                await session.execute(
                    select(Card).where(Card.is_deleted.is_(False), Card.image.is_not(None))
                    .order_by(func.random()).limit(max(count * 6, 30))
                )
            ).scalars().all()
        out: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for c in cards:
            name = (c.character_name or "").strip()
            ref = card_image_ref(c)
            key = normalize(name)
            if len(key) < 3 or not ref or key in seen:
                continue
            seen.add(key)
            aliases = [str(a) for a in (c.aliases or []) if str(a).strip()][:6]
            out.append({
                "text": "🖼 <b>Rasmdagi personaj kim?</b>\n<i>Ismini (yoki familiyasini) yozing.</i>",
                "photo": ref,
                "answers": parse_answers([name] + aliases),
                "char": name,
                "aliases": aliases,
                "display": name,
                "hint": f"📺 Anime: <b>{esc(c.anime_name or '—')}</b>",
            })
            if len(out) >= count:
                break
        return out

    @staticmethod
    async def get_running() -> Optional[Dict[str, Any]]:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
        return next((value for value in sessions.values() if value.get("status") == "running"), None)

    @staticmethod
    async def start(owner: int, reward: int, questions: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        reward = int(reward)
        if not (MIN_REWARD <= reward <= MAX_REWARD):
            raise ValueError("Mukofot 1 dan 10_000_000 gacha bo'lishi kerak.")
        if not questions or len(questions) > MAX_QUESTIONS:
            raise ValueError("1 dan 20 gacha savol kerak.")

        normalized_questions = []
        for item in questions:
            text = str(item.get("text") or "").strip()
            answers = parse_answers(item.get("answers"))
            if not text or not answers:
                raise ValueError("Savol matni va javoblar to'liq bo'lishi kerak.")
            normalized_questions.append(
                {
                    "text": text,
                    "photo": item.get("photo"),
                    "answers": answers,
                    "char": item.get("char"),
                    "aliases": list(item.get("aliases") or []),
                    "hint": item.get("hint"),
                    "display": item.get("display"),
                    "shown": False,
                    "status": "pending",
                    "winner": None,
                    "posts": [],
                    "post_text": "",
                    "opened_at": None,
                }
            )

        session_id = uuid.uuid4().hex[:12]
        new_session = {
            "id": session_id,
            "owner": int(owner),
            "status": "running",
            "reward": reward,
            "timeout": DEFAULT_TIMEOUT,
            "idx": 0,
            "questions": normalized_questions,
            "posts": {},
            "scores": {},
        }

        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                if any(value.get("status") == "running" for value in sessions.values()):
                    return None
                # Eski tugagan sessiyalarni tozalaymiz (hamma sessiya bitta sozlamada saqlanadi — o'sib ketmasin)
                old = [k for k, v in sessions.items() if v.get("status") != "running"]
                for k in old[:-3]:
                    sessions.pop(k, None)
                sessions[session_id] = new_session
                await ChannelQuizService._save(session, sessions)
                await session.commit()

        ChannelQuizService._schedule(session_id)
        return new_session

    @staticmethod
    async def stop() -> bool:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                running = next((value for value in sessions.values() if value.get("status") == "running"), None)
                if running is None:
                    return False
                running["status"] = "stopped"
                for q in running.get("questions", []):
                    if q.get("status") == "open":
                        ChannelQuizService._index_close(q)
                await ChannelQuizService._save(session, sessions)
                await session.commit()
                ChannelQuizService._event(str(running["id"])).set()
        return True

    @staticmethod
    async def resume_all() -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
        for session_id, value in sessions.items():
            if value.get("status") == "running":
                for q in value.get("questions", []):
                    if q.get("status") == "open":
                        ChannelQuizService._index_open(q)
                    elif q.get("status") == "closed":
                        ChannelQuizService._index_close(q)
                ChannelQuizService._schedule(str(session_id))

    @staticmethod
    async def handle_comment(key: str, guess: str, db_user: User) -> Optional[Dict[str, Any]]:
        """Yangi sessiyadagi javobni qayta ishlaydi. Mapping yo'q bo'lsa None qaytaradi."""
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                found: Optional[tuple[str, Dict[str, Any], Dict[str, Any]]] = None
                for session_id, quiz_session in sessions.items():
                    idx = quiz_session.get("posts", {}).get(key)
                    if idx is not None:
                        found = (str(session_id), quiz_session, quiz_session["questions"][int(idx)])
                        break
                if found is None:
                    return None

                session_id, quiz_session, question = found
                if quiz_session.get("status") != "running" or question.get("status") != "open":
                    return {"handled": True, "correct": False}
                if not question_matches(question, guess):
                    return {"handled": True, "correct": False}

                question["status"] = "closed"
                question["winner"] = int(db_user.telegram_id)
                tg_id = str(db_user.telegram_id)
                # Ketma-ket g'alaba bonusi (🔥)
                streak = int(quiz_session.get("streak", 0)) + 1 if quiz_session.get("last_winner") == tg_id else 1
                quiz_session["last_winner"], quiz_session["streak"] = tg_id, streak
                reward, bonus_pct = streak_bonus(int(quiz_session["reward"]), streak)
                scores = quiz_session.setdefault("scores", {})
                score = scores.setdefault(tg_id, {"name": db_user.display_name, "correct": 0, "coins": 0})
                score["name"] = db_user.display_name
                score["correct"] = int(score.get("correct", 0)) + 1
                score["coins"] = int(score.get("coins", 0)) + reward

                await UserService.credit_coins(
                    session,
                    db_user.id,
                    reward,
                    "quest_reward",
                    "Kanal viktorinasi g‘alabasi",
                    meta={"channel_quiz": session_id, "question": int(quiz_session["idx"])},
                )
                await ChannelQuizService._save(session, sessions)
                await session.commit()

        ChannelQuizService._index_close(question)
        ChannelQuizService._event(session_id).set()
        return {
            "handled": True,
            "correct": True,
            "reward": reward,
            "streak": streak,
            "bonus_pct": bonus_pct,
            "answer": question.get("display") or question["answers"][0],
            "post_text": question["post_text"],
            "photo": question.get("photo"),
            "posts": list(question.get("posts", [])),
        }

    @staticmethod
    async def _run_session(session_id: str) -> None:
        try:
            while True:
                async with _LOCK:
                    async with get_session() as session:
                        sessions = await ChannelQuizService._load(session)
                        quiz_session = sessions.get(session_id)
                        if quiz_session is None or quiz_session.get("status") != "running":
                            return
                        idx = int(quiz_session.get("idx", 0))
                        if idx >= len(quiz_session.get("questions", [])):
                            final = True
                        else:
                            final = False
                            question = quiz_session["questions"][idx]
                            status = question.get("status", "pending")
                            opened_at = _parse_time(question.get("opened_at"))
                            timeout = int(quiz_session.get("timeout", DEFAULT_TIMEOUT))

                if final:
                    await ChannelQuizService._finish(session_id)
                    return

                if status == "pending":
                    post_text = _question_text(
                        question, int(quiz_session["reward"]), idx + 1, len(quiz_session.get("questions", [])),
                        int(quiz_session.get("timeout", DEFAULT_TIMEOUT)),
                    )
                    markup = InlineKeyboardMarkup(
                        inline_keyboard=[await HubService.button_row("🎴 Botda o‘ynash", "ch_quiz")]
                    )
                    event = ChannelQuizService._event(session_id)
                    event.clear()
                    posts = await HubService.post_to_channels(
                        post_text,
                        question.get("photo"),
                        markup,
                    )
                    if not posts:
                        await ChannelQuizService._fail(session_id, "Kanalga viktorina posti yuborilmadi.")
                        return

                    async with _LOCK:
                        async with get_session() as session:
                            sessions = await ChannelQuizService._load(session)
                            quiz_session = sessions.get(session_id)
                            if quiz_session is None or quiz_session.get("status") != "running":
                                return
                            question = quiz_session["questions"][idx]
                            question.update(
                                {
                                    "shown": True,
                                    "status": "open",
                                    "post_text": post_text,
                                    "opened_at": datetime.now(timezone.utc).isoformat(),
                                    "posts": [{"chat": int(chat), "msg": int(msg)} for chat, msg in posts],
                                }
                            )
                            for chat, msg in posts:
                                quiz_session.setdefault("posts", {})[f"{chat}:{msg}"] = idx
                            await ChannelQuizService._save(session, sessions)
                            await session.commit()
                    ChannelQuizService._index_open(question)
                    opened_at = _parse_time(question["opened_at"])
                    remaining = max(0.0, timeout - (datetime.now(timezone.utc) - opened_at).total_seconds())
                elif status == "open":
                    event = ChannelQuizService._event(session_id)
                    event.clear()
                    elapsed = (
                        datetime.now(timezone.utc) - opened_at
                        if opened_at is not None
                        else timeout
                    ).total_seconds()
                    remaining = max(0.0, timeout - elapsed)
                else:
                    await ChannelQuizService._advance(session_id)
                    await asyncio.sleep(NEXT_DELAY)
                    continue

                # Vaqtning yarmida maslahat, so'ng qolgan vaqtni kutamiz
                first_wait = min(remaining, max(1.0, timeout * HINT_AT))
                try:
                    await asyncio.wait_for(event.wait(), timeout=first_wait)
                except asyncio.TimeoutError:
                    if remaining > first_wait + 1:
                        await ChannelQuizService._send_hint(session_id, idx)
                        try:
                            await asyncio.wait_for(event.wait(), timeout=remaining - first_wait)
                        except asyncio.TimeoutError:
                            await ChannelQuizService._close_timeout(session_id, idx)
                        else:
                            await ChannelQuizService._close_winner(session_id, idx)
                    else:
                        await ChannelQuizService._close_timeout(session_id, idx)
                else:
                    await ChannelQuizService._close_winner(session_id, idx)

                await asyncio.sleep(NEXT_DELAY)
                await ChannelQuizService._advance(session_id)
        except Exception as exc:
            logger.exception("Kanal viktorinasi sessiyasi xatosi (%s)", session_id)
            await ChannelQuizService._fail(session_id, f"Kanal viktorinasi xatosi: {exc}")
        finally:
            _SCHEDULED.discard(session_id)

    @staticmethod
    async def _send_hint(session_id: str, idx: int) -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                quiz_session = sessions.get(session_id)
                if quiz_session is None or quiz_session.get("status") != "running":
                    return
                question = quiz_session["questions"][idx]
                if question.get("status") != "open":
                    return
        await ChannelQuizService._edit_posts(question, f"{question['post_text']}\n\n{hint_text(question)}")

    @staticmethod
    async def _advance(session_id: str) -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                quiz_session = sessions.get(session_id)
                if quiz_session is None or quiz_session.get("status") != "running":
                    return
                quiz_session["idx"] = int(quiz_session.get("idx", 0)) + 1
                await ChannelQuizService._save(session, sessions)
                await session.commit()

    @staticmethod
    async def _close_timeout(session_id: str, idx: int) -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                quiz_session = sessions.get(session_id)
                if quiz_session is None or quiz_session.get("status") != "running":
                    return
                question = quiz_session["questions"][idx]
                if question.get("status") != "open":
                    return
                question["status"] = "closed"
                question["winner"] = None
                await ChannelQuizService._save(session, sessions)
                await session.commit()
        ChannelQuizService._index_close(question)
        answer = question.get("display") or question["answers"][0]
        await ChannelQuizService._edit_posts(
            question,
            f"{question['post_text']}\n\n⏱ <b>Vaqt tugadi.</b> To‘g‘ri javob: <b>{esc(answer)}</b>",
        )

    @staticmethod
    async def _close_winner(session_id: str, idx: int) -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                quiz_session = sessions.get(session_id)
                if quiz_session is None or quiz_session.get("status") != "running":
                    return
                question = quiz_session["questions"][idx]
                if question.get("status") != "closed":
                    return
                winner = question.get("winner")
                score = quiz_session.get("scores", {}).get(str(winner), {})
        await ChannelQuizService._edit_posts(
            question,
            f"{question['post_text']}\n\n✅ <b>Yakunlandi!</b> "
            f"G‘olib: <b>{esc(score.get('name', '—'))}</b> · "
            f"javob: <b>{esc(question.get('display') or question['answers'][0])}</b>",
        )

    @staticmethod
    async def _edit_posts(question: Dict[str, Any], text: str) -> None:
        bot = HubService.get_bot()
        if bot is None:
            return
        for post in question.get("posts", []):
            try:
                if question.get("photo"):
                    await bot.edit_message_caption(
                        chat_id=int(post["chat"]),
                        message_id=int(post["msg"]),
                        caption=text[:1020],
                    )
                else:
                    await bot.edit_message_text(
                        chat_id=int(post["chat"]),
                        message_id=int(post["msg"]),
                        text=text[:4000],
                    )
            except Exception as exc:
                logger.warning("Viktorina posti yangilanmadi: %s", exc)

    @staticmethod
    async def _finish(session_id: str) -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                quiz_session = sessions.get(session_id)
                if quiz_session is None or quiz_session.get("status") != "running":
                    return
                quiz_session["status"] = "done"
                await ChannelQuizService._save(session, sessions)
                await session.commit()
        ranking = format_ranking(quiz_session.get("scores", {}), len(quiz_session.get("questions", [])))
        sent = await HubService.post_to_channels(ranking)
        bot = HubService.get_bot()
        if bot is not None:
            try:
                await bot.send_message(int(quiz_session["owner"]), ranking)
            except Exception as exc:
                logger.warning("Reyting adminga yuborilmadi: %s", exc)
        if not sent:
            await ChannelQuizService._fail(
                str(quiz_session["id"]),
                "Reyting kanalga yuborilmadi.",
            )

    @staticmethod
    async def _fail(session_id: str, reason: str) -> None:
        async with _LOCK:
            async with get_session() as session:
                sessions = await ChannelQuizService._load(session)
                quiz_session = sessions.get(session_id)
                if quiz_session is None:
                    return
                quiz_session["status"] = "failed"
                await ChannelQuizService._save(session, sessions)
                await session.commit()
                owner = int(quiz_session["owner"])
        bot = HubService.get_bot()
        if bot is not None:
            try:
                await bot.send_message(owner, f"⛔ <b>Kanal viktorinasi xatosi</b>\n{esc(reason)}")
            except Exception as exc:
                logger.warning("Viktorina xatosi adminga yuborilmadi: %s", exc)
