from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import Config
from database.db import Database
from utils.helpers import esc


class BanCheckMiddleware(BaseMiddleware):
    """Record user presence and block banned non-admin users cleanly."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None or user.is_bot:
            return await handler(event, data)

        db: Database = data["db"]
        config: Config = data["config"]

        # Keep user profile fresh in SQLite
        await db.upsert_user(user.id, user.full_name, user.username)

        # Populate convenient flags for user handlers (e.g., showing Admin Panel button)
        is_owner = user.id == config.owner_id
        is_admin = is_owner or await db.is_admin(user.id)
        data["is_owner"] = is_owner
        data["is_admin"] = is_admin

        # Admins / Owner cannot be locked out by ban flag
        if is_admin:
            return await handler(event, data)

        banned, reason = await db.is_user_banned(user.id)
        if banned:
            support = (await db.get_setting("support_username")).strip()
            support_line = f"\nSupport: @{esc(support.lstrip('@'))}" if support else ""
            reason_line = f"\nReason: {esc(reason)}" if reason else ""
            if isinstance(event, CallbackQuery):
                plain = "⛔ Your account is suspended."
                if reason:
                    plain += f" Reason: {reason[:120]}"
                await event.answer(plain, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(
                    f"⛔ <b>Your account has been suspended.</b>{reason_line}{support_line}"
                )
            return None

        return await handler(event, data)
