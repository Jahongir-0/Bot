"""Qidiruv matnini tozalash: katta-kichik harf, diakritik (ō→o), apostrof va tinish belgilari farqi yo'qoladi."""
from __future__ import annotations

import re
import unicodedata
from typing import List

_APOS = re.compile(r"[’ʻʼ`´'‘]")
_NON_ALNUM = re.compile(r"[^0-9a-zа-яёўқғҳ]+", re.IGNORECASE)


def normalize(text: object) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = _APOS.sub("", s.casefold())
    return _NON_ALNUM.sub(" ", s).strip()


def tokenize(text: object) -> List[str]:
    """So'zlarga ajratadi; bir harfli bo'laklar (masalan «Monkey D. Luffy» dagi D) boshqa so'z bo'lsa tashlanadi."""
    toks = [t for t in normalize(text).split() if t]
    long = [t for t in toks if len(t) >= 2]
    return long or toks
