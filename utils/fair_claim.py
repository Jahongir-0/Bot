"""Adolatli karta berish: "kim birinchi yozgan bo'lsa — o'sha oladi".

Muammo: ikki kishi deyarli bir vaqtda to'g'ri ism yozsa, ularning xabarlari botga bir xil tartibda
yetib kelsa ham, ishlov berish tezligi (baza, tarmoq) tufayli ikkinchi yozgan odamning ishlovchisi
oldinroq tugab, kartani olib ketishi mumkin edi.

Yechim: birinchi to'g'ri javob kelgach qisqa "oyna" (WINDOW soniya) ochiladi. Shu oyna ichida kelgan
barcha to'g'ri javoblar yig'iladi va Telegram xabar ID si (guruhda server bo'yicha qat'iy ketma-ket)
eng kichigi — ya'ni haqiqatda eng birinchi yozgan — g'olib bo'ladi.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Hashable, List, Optional, Tuple

WINDOW = 0.4  # soniya: ishlov tezligidagi farqni yutish uchun yetarli, foydalanuvchi deyarli sezmaydi


class FairClaimWindow:
    def __init__(self, window: float = WINDOW) -> None:
        self.window = window
        self._pending: Dict[Hashable, List[Tuple[int, Any]]] = {}

    async def join(self, key: Hashable, order: int, payload: Any) -> Optional[List[Tuple[int, Any]]]:
        """Nomzodni qo'shadi.

        Oynani ochgan birinchi chaqiruvchi (lider) kutadi va BARCHA nomzodlarni `order` bo'yicha
        saralab qaytaradi. Qolganlar darhol None qaytaradi (ularni lider hal qiladi).
        """
        bucket = self._pending.get(key)
        if bucket is not None:
            bucket.append((order, payload))
            return None
        bucket = self._pending[key] = [(order, payload)]
        try:
            await asyncio.sleep(self.window)
        finally:
            self._pending.pop(key, None)  # shundan keyin kelganlar yangi oyna ochadi
        return sorted(bucket, key=lambda item: item[0])


claim_window = FairClaimWindow()
