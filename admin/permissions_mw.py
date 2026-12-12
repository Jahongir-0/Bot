"""Admin tugmalari uchun markaziy FUNKSIYA darajasidagi huquq tekshiruvi (adm: va av2: callbacklar)."""
from __future__ import annotations

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery

from admin.filters import has_admin_perm
from admin.permissions import SUB_LABELS, required_perm


class AdminFunctionPermMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if isinstance(event, CallbackQuery) and event.data and event.data[:4] in ("adm:", "av2:", "bst:"):
            req = required_perm(event.data)
            if req and not has_admin_perm(event.from_user, data.get("admin_perms"), req):
                label = SUB_LABELS.get(req, req)
                await event.answer(f"⛔ Sizda bu funksiya uchun ruxsat yo‘q: {label}", show_alert=True)
                return None
        return await handler(event, data)
