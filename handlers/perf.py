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


@router.message(Command("tezlik", "perf"))
async def cmd_perf(message: Message) -> None:
    if not is_super_admin(message.from_user):
        return
    s = perf_monitor.summary(900)
    lines = ["⚡ <b>BOT TEZLIGI</b> (oxirgi 15 daqiqa)"]
    if not s.get("count"):
        lines.append("Hali ma’lumot yo‘q.")
    else:
        lines.append(f"📨 Yangilanishlar: <b>{s['count']}</b> · o‘rtacha <b>{s['avg']:.2f}s</b> · p95 <b>{s['p95']:.2f}s</b> · eng uzun <b>{s['max']:.2f}s</b>")
        lines.append("\n🐢 <b>Eng sekin tugma/buyruqlar</b> (soni · o‘rtacha · eng uzun):")
        for lbl, cnt, avg, mx in s["worst"]:
            lines.append(f"• <code>{esc(lbl)}</code> — {cnt} · {avg:.2f}s · {mx:.2f}s")
    q = query_monitor.top(8)
    if q:
        lines.append("\n🗄 <b>Eng ko‘p vaqt olgan SQL</b> (soni · jami · eng uzun):")
        for stmt, cnt, tot, mx in q:
            lines.append(f"• <code>{esc(stmt[:90])}</code> — {cnt} · {tot}s · {mx}s")
    try:
        lines.append(f"\n🔌 Baza ulanishlari: <code>{esc(engine.pool.status())}</code>")
    except Exception:
        pass
    await message.answer("\n".join(lines)[:4000])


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
