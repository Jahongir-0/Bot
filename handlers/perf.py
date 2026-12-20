"""/tezlik — faqat super adminlar uchun: bot tezligi, sekin tugmalar va sekin SQL so'rovlar hisoboti."""
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from admin.filters import is_super_admin
from database import query_monitor
from database.session import engine
from middlewares import perf_monitor
from utils.formatting import esc

router = Router(name="perf")


def _verdict(avg: float, p95: float) -> str:
    if avg < 0.5 and p95 < 1.5:
        return "🟢 <b>Bot tez ishlayapti</b>"
    if avg < 1.2 and p95 < 3.0:
        return "🟡 <b>Bot o‘rtacha ishlayapti</b> — ba’zan sekinlashadi"
    return "🔴 <b>Bot sekin ishlayapti</b> — pastdagi sekin joylarni ko‘ring"


@router.message(Command("tezlik", "perf"))
async def cmd_perf(message: Message) -> None:
    if not is_super_admin(message.from_user):
        return
    s = perf_monitor.summary(900)
    lines = ["⚡ <b>BOT TEZLIGI</b>", "<i>Oxirgi 15 daqiqa bo‘yicha</i>", ""]
    if not s.get("count"):
        lines.append("Hali ma’lumot yo‘q — bot bilan biroz ishlagandan keyin qayta yozing.")
    else:
        lines.append(_verdict(float(s["avg"]), float(s["p95"])))
        lines += [
            "",
            f"📨 Ko‘rilgan so‘rovlar: <b>{s['count']}</b> ta",
            f"⏱ Odatda javob: <b>{s['avg']:.2f}</b> soniyada",
            f"🐌 Eng sekin 5% so‘rov: <b>{s['p95']:.2f}</b> soniyadan ortiq",
            f"🛑 Eng uzun kutilgani: <b>{s['max']:.2f}</b> soniya",
            "",
            "🐢 <b>Eng sekin tugma/buyruqlar:</b>",
        ]
        for lbl, cnt, avg, mx in s["worst"]:
            lines.append(f"• <code>{esc(lbl)}</code> — {cnt} marta, odatda {avg:.2f}s, eng sekini {mx:.2f}s")
    q = query_monitor.top(8)
    if q:
        lines.append("\n🗄 <b>Bazani eng ko‘p band qilgan so‘rovlar:</b>")
        for stmt, cnt, tot, mx in q:
            lines.append(f"• <code>{esc(stmt[:90])}</code> — {cnt} marta, jami {tot}s")
    try:
        lines.append(f"\n🔌 Baza ulanishlari: <code>{esc(engine.pool.status())}</code>")
    except Exception:
        pass
    lines.append("\nℹ️ Umumiy holat uchun: /holat")
    await message.answer("\n".join(lines)[:4000])


@router.message(Command("holat", "status"))
async def cmd_status(message: Message) -> None:
    """/holat — super admin uchun: bot sog'ligi bir qarashda (baza tezligi, o'yinchilar, guruhlar, muammolar)."""
    if not is_super_admin(message.from_user):
        return
    import time

    from sqlalchemy import func, select

    from database.session import get_session
    from models.card import Card
    from models.group import Group
    from models.user import User
    from utils.chat_guard import muted_chat_ids

    t0 = time.perf_counter()
    async with get_session() as session:
        users = int((await session.execute(select(func.count(User.id)))).scalar_one() or 0)
        cards = int((await session.execute(select(func.count(Card.id)).where(Card.is_deleted.is_(False)))).scalar_one() or 0)
        groups = int((await session.execute(select(func.count(Group.id)).where(Group.is_active.is_(True)))).scalar_one() or 0)
        problem = int(
            (await session.execute(select(func.count(Group.id)).where(Group.is_active.is_(True), Group.status_reason.is_not(None)))).scalar_one() or 0
        )
    ms = (time.perf_counter() - t0) * 1000
    db_state = "🟢 tez" if ms < 150 else ("🟡 o‘rtacha" if ms < 500 else "🔴 sekin")
    muted = len(muted_chat_ids())
    lines = [
        "🩺 <b>BOT HOLATI</b>", "",
        f"🗄 Baza javobi: {db_state} ({ms:.0f} ms)",
        f"👥 O‘yinchilar: <b>{users:,}</b>",
        f"🎴 Kartalar: <b>{cards:,}</b>",
        f"🏘 Faol guruhlar: <b>{groups:,}</b>",
        "",
        f"⚠️ Huquqi yo‘q guruhlar: <b>{problem}</b> (hozir jim rejimda: {muted})" if (problem or muted) else "✅ Guruhlarda muammo yo‘q",
        "",
        "Batafsil: /tezlik (tezlik) · /muammo (muammoli guruhlar)",
    ]
    await message.answer("\n".join(lines))


@router.message(Command("tarjima"))
async def cmd_missing_translations(message: Message) -> None:
    """/tarjima en|ru — tarjima qilinmay qolgan iboralar (ko'p uchraganlari birinchi) + to'liq ro'yxat fayli."""
    if not is_super_admin(message.from_user):
        return
    import json

    from aiogram.types import BufferedInputFile

    from utils import translator

    parts = (message.text or "").split()
    lang = parts[1].lower() if len(parts) > 1 and parts[1].lower() in ("en", "ru") else "en"
    top = translator.missing_phrases(lang, 30)
    allm = translator.all_missing(lang)
    lines = [f"🌐 <b>Tarjima qilinmagan iboralar ({lang})</b> — jami {len(allm)} ta (bot ishga tushgandan beri ko‘rilganlar)"]
    lines += [f"• <code>{esc(k[:80])}</code> ×{v}" for k, v in top] or ["Hozircha yo‘q ✅"]
    await message.answer("\n".join(lines)[:4000])
    if allm:
        payload = json.dumps({k: "" for k in sorted(allm, key=lambda x: -allm[x])}, ensure_ascii=False, indent=1).encode("utf-8")
        await message.answer_document(BufferedInputFile(payload, filename=f"missing_{lang}.json"), caption="Ma’nosini to‘ldirib locales/%s.json ga qo‘shing" % lang)
