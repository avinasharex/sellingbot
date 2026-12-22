from __future__ import annotations

import logging
import time
import traceback
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update


log = logging.getLogger("selling_bot.updates")


def _describe_event(event: TelegramObject) -> str:
    if isinstance(event, Update):
        if event.message:
            event = event.message
        elif event.callback_query:
            event = event.callback_query
    if isinstance(event, Message):
        uid = event.from_user.id if event.from_user else "?"
        if event.text:
            preview = event.text[:50].replace("\n", " ")
            return f"MSG uid={uid} text={preview!r}"
        if event.photo:
            return f"MSG uid={uid} [photo]"
        return f"MSG uid={uid} [type={event.content_type}]"
    if isinstance(event, CallbackQuery):
        uid = event.from_user.id if event.from_user else "?"
        return f"CB  uid={uid} data={event.data!r}"
    return f"UPD {type(event).__name__}"


class LoggingMiddleware(BaseMiddleware):
    """Logs incoming updates with latency and reports unexpected exceptions."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        start = time.perf_counter()
        desc = _describe_event(event)
        try:
            result = await handler(event, data)
            elapsed_ms = (time.perf_counter() - start) * 1000
            log.info("%s | ok | %.1fms", desc, elapsed_ms)
            return result
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000
            tb = traceback.format_exc()
            log.error("%s | ERROR | %.1fms | %s\n%s", desc, elapsed_ms, exc, tb)

            # Note: global_error_handler in handlers/common.py sends the Telegram Log Channel alert
            raise
