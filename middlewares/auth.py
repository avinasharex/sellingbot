from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import Config
from database.db import Database
from utils.logger import TelegramAuditLogger


class ContextMiddleware(BaseMiddleware):
    """Inject shared services (config, db, audit_logger) into every handler."""

    def __init__(self, config: Config, db: Database, audit_logger: TelegramAuditLogger) -> None:
        self.config = config
        self.db = db
        self.audit_logger = audit_logger

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["config"] = self.config
        data["db"] = self.db
        data["audit_logger"] = self.audit_logger
        return await handler(event, data)


class AdminAuthMiddleware(BaseMiddleware):
    """Protect admin routers so only the Owner and DB-listed Admins can execute them."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        db: Database = data["db"]
        config: Config = data["config"]

        if user is None:
            return None

        is_owner = user.id == config.owner_id
        is_admin = is_owner or await db.is_admin(user.id)

        if not is_admin:
            if isinstance(event, CallbackQuery):
                await event.answer("⛔ Access denied. Admins only.", show_alert=True)
            elif isinstance(event, Message):
                await event.answer("⛔ You are not authorized to access the admin panel.")
            return None

        data["is_owner"] = is_owner
        data["is_admin"] = True
        return await handler(event, data)
