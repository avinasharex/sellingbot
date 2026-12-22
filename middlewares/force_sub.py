from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import CallbackQuery, Message, TelegramObject

from database.db import Database
from keyboards.user_kb import force_sub_kb
from utils.helpers import format_force_sub_prompt

log = logging.getLogger("selling_bot.force_sub")

JOINED_STATUSES = {
    ChatMemberStatus.CREATOR,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.MEMBER,
}

# Short TTL cache for VERIFIED members only (reduces API calls during plan browsing).
# Unjoined users are NEVER cached so tapping "I Have Joined" always succeeds immediately.
_JOIN_CACHE_TTL_SEC = 20.0
_join_cache: dict[tuple[int, int], float] = {}


def _is_cached_joined(user_id: int, channel_id: int) -> bool:
    key = (user_id, channel_id)
    exp = _join_cache.get(key)
    if exp is None:
        return False
    if time.monotonic() > exp:
        _join_cache.pop(key, None)
        return False
    return True


def _mark_cached_joined(user_id: int, channel_id: int) -> None:
    if len(_join_cache) > 5000:
        now = time.monotonic()
        expired = [k for k, v in _join_cache.items() if now > v]
        for k in expired:
            _join_cache.pop(k, None)
    _join_cache[(user_id, channel_id)] = time.monotonic() + _JOIN_CACHE_TTL_SEC


async def get_missing_force_sub_channels(
    bot: Bot,
    db: Database,
    user_id: int,
    *,
    use_cache: bool = True,
) -> list[dict[str, Any]]:
    """Return active force-subscribe channels the user has NOT yet joined.

    Fails open on individual misconfigured channels (e.g., bot lost Admin rights)
    so one broken channel never locks every buyer out of the bot.
    """
    enabled = (await db.get_setting("force_sub_enabled", "0")).strip() == "1"
    if not enabled:
        return []

    channels = await db.list_force_sub_channels(active_only=True)
    if not channels:
        return []

    missing: list[dict[str, Any]] = []
    for ch in channels:
        ch_id = int(ch["channel_id"])
        if use_cache and _is_cached_joined(user_id, ch_id):
            continue
        try:
            member = await bot.get_chat_member(chat_id=ch_id, user_id=user_id)
            status = member.status
            if status in JOINED_STATUSES or (
                status == ChatMemberStatus.RESTRICTED and bool(getattr(member, "is_member", False))
            ):
                _mark_cached_joined(user_id, ch_id)
                continue
            missing.append(ch)
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            log.warning(
                "Force-sub check skipped for channel %s (%s) — check bot Admin permissions: %s",
                ch_id,
                ch.get("title"),
                exc,
            )
            continue
        except Exception as exc:
            log.exception("Unexpected error checking force-sub membership for %s in %s: %s", user_id, ch_id, exc)
            continue
    return missing


class ForceSubscribeMiddleware(BaseMiddleware):
    """Require non-admin private-chat users to join configured channel(s) before using the bot."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None or user.is_bot:
            return await handler(event, data)

        # Owner & Admins bypass force-subscribe so they can never lock themselves out
        if data.get("is_admin"):
            return await handler(event, data)

        if isinstance(event, Message):
            if event.chat.type != "private":
                return await handler(event, data)
            if event.text and event.text.strip().split()[0].split("@")[0].lower() == "/cancel":
                return await handler(event, data)
        elif isinstance(event, CallbackQuery):
            if event.message and event.message.chat.type != "private":
                return await handler(event, data)
            if event.data and event.data.startswith("fs:"):
                return await handler(event, data)
        else:
            return await handler(event, data)

        bot: Bot = data["bot"]
        db: Database = data["db"]

        missing = await get_missing_force_sub_channels(bot, db, user.id, use_cache=True)
        if not missing:
            return await handler(event, data)

        prompt = format_force_sub_prompt(missing)
        kb = force_sub_kb(missing)
        if isinstance(event, CallbackQuery):
            await event.answer("📢 Please join our required channel(s) first.", show_alert=True)
            if event.message:
                await event.message.answer(prompt, reply_markup=kb, disable_web_page_preview=True)
        elif isinstance(event, Message):
            await event.answer(prompt, reply_markup=kb, disable_web_page_preview=True)
        return None