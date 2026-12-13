"""Chiqish matnlarini foydalanuvchi tiliga o'giradi (uz → en/ru).

Bot matnlari o'zbekcha yozilgan. Telegramga yuborishdan oldin (so'rov middleware'ida) matn bo'laklarga ajratiladi va
`locales/en.json`, `locales/ru.json` lug'atlaridagi iboralar bo'yicha almashtiriladi (eng uzun ibora birinchi,
so'z chegarasi hisobga olinadi). HTML teglar, raqamlar, ismlar va dinamik qiymatlar o'zgarmaydi.
Lug'atda yo'q iboralar sanab boriladi — /tarjima buyrug'i (super admin) shuni ko'rsatadi.

Kartalar nomi: `Card.i18n` ({"en": {"character_name":..., "anime_name":...}}) dan olinadi.
"""
from __future__ import annotations

import json
import logging
import os
import re
from contextvars import ContextVar
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SUPPORTED = ("uz", "en", "ru")
_LOCALES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "locales")

_current_lang: ContextVar[str] = ContextVar("current_lang", default="uz")


def set_current_lang(lang: Optional[str]) -> None:
    _current_lang.set(lang if lang in SUPPORTED else "uz")


def current_lang() -> str:
    return _current_lang.get()


# ---------------------------------------------------------------------------------- lug'atlar
_TAG = re.compile(r"(<[^>]+>)")
_WORD_CH = re.compile(r"[0-9A-Za-zА-Яа-яЁёʻ’‘`']")
_UZ_HINT = re.compile(
    r"[ʻ’‘`]|o'|g'|\b(?:va|uchun|bilan|bo'lim|karta\w*|foydalanuvchi|guruh\w*|yo'q|hozir|siz\w*|orqaga|tanlang|yozing|"
    r"xatolik|menyu|sozlama\w*|bonus\w*|jang|bozor|reyting|vazifa\w*|kunlik|haftalik)\b",
    re.IGNORECASE,
)

_DICT: Dict[str, Dict[str, str]] = {"en": {}, "ru": {}}
_INDEX: Dict[str, Dict[str, List[str]]] = {"en": {}, "ru": {}}
_CARD_NAMES: Dict[str, Dict[str, str]] = {"en": {}, "ru": {}}
_CARD_INDEX: Dict[str, Dict[str, List[str]]] = {"en": {}, "ru": {}}
_MISSING: Dict[str, Dict[str, int]] = {"en": {}, "ru": {}}
_TPL: Dict[str, Dict[str, Tuple["re.Pattern", str, int]]] = {"en": {}, "ru": {}}
_TPL_INDEX: Dict[str, Dict[str, List[Tuple[str, str]]]] = {"en": {}, "ru": {}}
_LOADED = False

_PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")
_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁёʻ’‘`]+(?:['ʻ’‘`][0-9A-Za-zА-Яа-яЁё]+)*")


def _normalize_template(text: str) -> str:
    return _PLACEHOLDER.sub("{}", text)


def _fallback_mapping(lang: str) -> Dict[str, str]:
    """Eski utils.i18n.TEXTS lug'atidan boshlang'ich tarjimalarni oladi."""
    try:
        from utils.i18n import TEXTS
    except Exception as exc:  # pragma: no cover
        logger.warning("Eski i18n lug'ati yuklanmadi: %s", exc)
        return {}

    uz = TEXTS.get("uz", {})
    target = TEXTS.get(lang, {})
    mapping: Dict[str, str] = {}
    for key, source in uz.items():
        translated = target.get(key)
        if not isinstance(translated, str) or not translated:
            continue
        mapping[_normalize_template(source)] = _normalize_template(translated)

        source_words = _WORD.findall(source)
        target_words = _WORD.findall(translated)
        matcher = SequenceMatcher(None, source_words, target_words)
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op != "replace":
                continue
            src = " ".join(source_words[i1:i2]).strip()
            dst = " ".join(target_words[j1:j2]).strip()
            if src and dst and src != dst:
                mapping.setdefault(src, dst)
    return mapping


def _build_index(mapping: Dict[str, str]) -> Dict[str, List[str]]:
    idx: Dict[str, List[str]] = {}
    for k in mapping:
        if len(k) >= 2:
            idx.setdefault(k[:2], []).append(k)
    for lst in idx.values():
        lst.sort(key=len, reverse=True)
    return idx


def load_dictionaries(force: bool = False) -> None:
    """locales/*.json fayllarini o'qiydi (+ eski utils/i18n.py dan moslab olingan boshlang'ich tarjimalar)."""
    global _LOADED
    if _LOADED and not force:
        return
    for lang in ("en", "ru"):
        merged = _fallback_mapping(lang)
        path = os.path.join(_LOCALES_DIR, f"{lang}.json")
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                merged.update({str(k): str(v) for k, v in data.items() if k and v})
            except Exception as exc:
                logger.warning("%s o'qilmadi: %s", path, exc)
        plain = {k: v for k, v in merged.items() if "{}" not in k}
        _DICT[lang] = plain
        _INDEX[lang] = _build_index(plain)
        tpl: Dict[str, Tuple["re.Pattern", str, int]] = {}
        tidx: Dict[str, List[Tuple[str, str]]] = {}
        for k, v in merged.items():
            if "{}" not in k:
                continue
            frags = k.split("{}")
            rx = re.compile(r"(?s)^(\s*)" + "(.*?)".join(re.escape(f) for f in frags) + r"(\s*)$")
            static = sum(len(f) for f in frags)
            tpl[k] = (rx, v, static)
            anchor = max(frags, key=len)
            if len(anchor) >= 2:
                tidx.setdefault(anchor[:2], []).append((anchor, k))
        _TPL[lang], _TPL_INDEX[lang] = tpl, tidx
    translate_text.cache_clear()
    _LOADED = True


def set_card_names(lang: str, names: Dict[str, str]) -> None:
    if lang not in _CARD_NAMES:
        return
    _CARD_NAMES[lang] = names
    _CARD_INDEX[lang] = _build_index(names)
    translate_text.cache_clear()


def _is_boundary(text: str, pos: int) -> bool:
    return pos <= 0 or pos >= len(text) or not _WORD_CH.match(text[pos])


def _replace_segment(seg: str, lang: str) -> str:
    """Bitta (tegsiz) matn bo'lagida lug'at iboralarini eng uzunidan boshlab almashtiradi."""
    if not seg.strip():
        return seg
    out: List[str] = []
    i, n = 0, len(seg)
    d, idx = _DICT[lang], _INDEX[lang]
    cd, cidx = _CARD_NAMES[lang], _CARD_INDEX[lang]
    while i < n:
        matched = None
        # so'z boshida gina moslik qidiramiz (so'z o'rtasidan emas)
        if (i == 0 or not _WORD_CH.match(seg[i - 1]) or not _WORD_CH.match(seg[i])):
            key2 = seg[i : i + 2]
            for table, index in ((cd, cidx), (d, idx)):
                for key in index.get(key2, ()):
                    if seg.startswith(key, i) and (not _WORD_CH.match(key[-1]) or _is_boundary(seg, i + len(key))):
                        matched = (key, table[key])
                        break
                if matched:
                    break
        if matched:
            out.append(matched[1])
            i += len(matched[0])
        else:
            out.append(seg[i])
            i += 1
    return "".join(out)


@lru_cache(maxsize=8192)
def translate_text(text: str, lang: str) -> str:
    """HTML tegidan tashqaridagi matnni tilga o'giradi. Tarjima topilmasa asl matn qaytadi."""
    if lang == "uz" or lang not in _DICT or not text:
        return text
    if not _LOADED:
        load_dictionaries()
    out = "\n".join(_translate_line(line, lang) for line in text.split("\n"))
    _note_missing(text, out, lang)
    return out


_SLOT = re.compile(r"\{(\d*)\}")


def _render(template: str, caps: List[str]) -> str:
    seq = iter(range(len(caps)))

    def rep(m):
        idx = int(m.group(1)) if m.group(1) else next(seq, 0)
        return caps[idx] if idx < len(caps) else ""

    return _SLOT.sub(rep, template)


def _segments(line: str, lang: str) -> str:
    return "".join(p if (p.startswith("<") and p.endswith(">")) else _replace_segment(p, lang) for p in _TAG.split(line))


_WRAP = re.compile(r"^(\s*(?:<[^>]+>\s*)*)(.*?)((?:\s*</?[^>]+>)*\s*)$", re.S)


def _translate_line(line: str, lang: str) -> str:
    if not line.strip():
        return line
    res = _translate_core(line, lang)
    if res is not None:
        return res
    # tashqi teglar (masalan <b>...</b>) ichidagi matnni ham shablon bo'yicha o'giramiz
    m = _WRAP.match(line)
    if m and (m.group(1) or m.group(3)) and m.group(2).strip():
        inner = _translate_core(m.group(2), lang)
        if inner is not None:
            return m.group(1) + inner + m.group(3)
    return _segments(line, lang)


def _translate_core(line: str, lang: str):
    """To'liq qator / shablon bo'yicha tarjima; topilmasa None."""
    # 1) to'liq qator = ibora
    stripped = line.strip()
    full = _DICT[lang].get(stripped)
    if full is not None:
        lead = line[: len(line) - len(line.lstrip())]
        trail = line[len(line.rstrip()) :]
        return lead + full + trail
    # 2) o'zgaruvchili shablon
    best = None
    tpl, idx = _TPL[lang], _TPL_INDEX[lang]
    if tpl:
        seen = set()
        for i in range(len(line) - 1):
            for anchor, key in idx.get(line[i : i + 2], ()):
                if key in seen or not line.startswith(anchor, i):
                    continue
                seen.add(key)
                rx, target, static = tpl[key]
                m = rx.match(line)
                if m and (best is None or static > best[0]):
                    best = (static, m, target)
        # boshida o'zgaruvchi turgan shablonlar ham tekshiriladi (anchor bo'yicha topilgan)
    if best is not None:
        _s, m, target = best
        caps = [_segments(g, lang) for g in m.groups()[1:-1]]
        return m.group(1) + _render(target, caps) + m.group(m.lastindex or 0)
    return None


def _note_missing(src: str, out: str, lang: str) -> None:
    """Tarjima qilinmay qolgan o'zbekcha bo'laklarni sanaydi (lug'atni to'ldirish uchun)."""
    try:
        if len(_MISSING[lang]) > 4000:
            return
        for part in _TAG.split(out):
            if part.startswith("<"):
                continue
            for line in part.split("\n"):
                seg = re.sub(r"\d+", "#", line).strip(" \t•·—-–:;,.()[]|/\\")
                if len(seg) >= 3 and _UZ_HINT.search(seg):
                    _MISSING[lang][seg] = _MISSING[lang].get(seg, 0) + 1
    except Exception:
        pass


def missing_phrases(lang: str, limit: int = 50) -> List[Tuple[str, int]]:
    items = sorted(_MISSING.get(lang, {}).items(), key=lambda kv: -kv[1])
    return items[:limit]


def all_missing(lang: str) -> Dict[str, int]:
    return dict(_MISSING.get(lang, {}))


def tr(text: str, lang: Optional[str] = None) -> str:
    return translate_text(text, lang or current_lang())
