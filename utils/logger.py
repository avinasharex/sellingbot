from __future__ import annotations

import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from utils.helpers import (
    build_public_order_message,
    build_verification_caption,
    esc,
    is_safe_tg_url,
    now_ist_str,
    truncate_text,
)

if TYPE_CHECKING:
    from config import Config
    from database.db import Database

log = logging.getLogger("selling_bot")


class ISTFormatter(logging.Formatter):
    """Logging formatter emitting timestamps in IST (or configured ZoneInfo)."""

    def __init__(self, fmt: str, tz: ZoneInfo) -> None:
        super().__init__(fmt)
        self.tz = tz

    def formatTime(self, record: logging.LogRecord, datefmt: Optional[str] = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=self.tz)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S IST")


def setup_python_logging(level_name: str, tz: ZoneInfo, log_file: Path = Path("logs/bot.log")) -> logging.Logger:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    level = getattr(logging, level_name.upper(), logging.INFO)

    formatter = ISTFormatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        tz=tz,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    # Prevent duplicate handlers if reloaded
    root_logger.handlers.clear()

    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(formatter)
    root_logger.addHandler(console)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    # Keep noisy libraries calm
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("aiosqlite").setLevel(logging.WARNING)

    return log


class TelegramAuditLogger:
    """Sends rich HTML audit logs to the configured Telegram Log Channel."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.bot_username: Optional[str] = None

    async def _resolve_channel_id(self, db: Database) -> Optional[int]:
        raw = await db.get_setting("log_channel_id")
        if raw and raw.strip():
            try:
                return int(raw.strip())
            except ValueError:
                log.warning("Invalid log_channel_id in settings DB: %r", raw)
                return None
        return self.config.default_log_channel_id

    async def _send_text(self, bot: Bot, db: Database, text: str) -> bool:
        chat_id = await self._resolve_channel_id(db)
        if not chat_id:
            return False
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                disable_web_page_preview=True,
            )
            return True
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError) as exc:
            log.warning("Failed to send audit log text to %s: %s", chat_id, exc)
            return False
        except Exception as exc:
            log.exception("Unexpected error sending audit log text: %s", exc)
            return False

    async def _send_photo(self, bot: Bot, db: Database, photo_file_id: str, caption: str) -> bool:
        chat_id = await self._resolve_channel_id(db)
        if not chat_id:
            return False
        try:
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo_file_id,
                caption=caption,
            )
            return True
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError) as exc:
            log.warning("Failed to send audit photo to %s (%s); falling back to text log.", chat_id, exc)
            return await self._send_text(bot, db, caption)
        except Exception as exc:
            log.exception("Unexpected error sending audit photo: %s", exc)
            return False

    async def test_channel(self, bot: Bot, channel_id: int) -> tuple[bool, str]:
        """Verify the bot can post to a target log channel."""
        try:
            await bot.send_message(
                chat_id=channel_id,
                text=(
                    f"✅ <b>Log Channel Connected</b>\n"
                    f"Store: {esc(self.config.bot_name)}\n"
                    f"Time: {now_ist_str(self.config.timezone)}"
                ),
            )
            return True, "Connected successfully."
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            return False, str(exc)
        except Exception as exc:
            return False, str(exc)

    async def log_new_order(self, bot: Bot, db: Database, order: dict[str, Any]) -> None:
        header = "📥 <b>AUDIT • NEW ORDER SUBMITTED</b>"
        caption = f"{header}\n\n{build_verification_caption(order)}"
        await self._send_photo(bot, db, order["screenshot_file_id"], caption)

    async def log_order_approved(
        self,
        bot: Bot,
        db: Database,
        order: dict[str, Any],
        delivered_link: Optional[str] = None,
    ) -> None:
        extra = None
        if delivered_link:
            extra = f"🔗 <b>Link Sent:</b> <code>{esc(truncate_text(delivered_link, 160))}</code>"
        caption = (
            "✅ <b>AUDIT • ORDER APPROVED</b>\n\n"
            f"{build_verification_caption(order, viewer_note=extra)}"
        )
        await self._send_photo(bot, db, order["screenshot_file_id"], caption)

    async def log_order_rejected(self, bot: Bot, db: Database, order: dict[str, Any]) -> None:
        caption = (
            "❌ <b>AUDIT • ORDER REJECTED</b>\n\n"
            f"{build_verification_caption(order)}"
        )
        await self._send_photo(bot, db, order["screenshot_file_id"], caption)

    async def log_delivery_retry(
        self,
        bot: Bot,
        db: Database,
        order: dict[str, Any],
        admin_name: str,
        success: bool,
    ) -> None:
        status_str = "SUCCESS" if success else "FAILED"
        text = (
            f"🔁 <b>AUDIT • LINK DELIVERY RETRY ({status_str})</b>\n"
            f"Order: <code>#{esc(order['order_id'])}</code>\n"
            f"User: <code>{order['user_id']}</code>\n"
            f"Triggered by: {esc(admin_name)}\n"
            f"Time: {now_ist_str(self.config.timezone)}"
        )
        await self._send_text(bot, db, text)

    async def log_admin_action(
        self,
        bot: Bot,
        db: Database,
        actor_id: int,
        actor_name: str,
        action: str,
        details: str = "",
    ) -> None:
        lines = [
            "🛠 <b>AUDIT • ADMIN ACTION</b>",
            f"<b>Action:</b> {esc(action)}",
            f"<b>By:</b> {esc(truncate_text(actor_name, 60))} (<code>{actor_id}</code>)",
        ]
        if details:
            lines.append(f"<b>Details:</b> {esc(truncate_text(details, 1000))}")
        lines.append(f"<b>Time:</b> {now_ist_str(self.config.timezone)}")
        await self._send_text(bot, db, "\n".join(lines))

    async def log_error(self, bot: Bot, db: Database, context: str, error_text: str) -> None:
        text = (
            "🚨 <b>AUDIT • BOT ERROR</b>\n"
            f"<b>Context:</b> {esc(truncate_text(context, 150))}\n"
            f"<b>Time:</b> {now_ist_str(self.config.timezone)}\n\n"
            f"<pre>{esc(truncate_text(error_text, 2800))}</pre>"
        )
        await self._send_text(bot, db, text)

    # ------------------------------------------------------------------
    # Public Log Channel (Buyer-Facing, Privacy-Safe Proofs)
    # ------------------------------------------------------------------

    async def _resolve_public_channel_id(self, db: Database) -> Optional[int]:
        raw = await db.get_setting("public_log_channel_id")
        if raw and raw.strip():
            try:
                return int(raw.strip())
            except ValueError:
                log.warning("Invalid public_log_channel_id in settings DB: %r", raw)
                return None
        return self.config.default_public_log_channel_id

    def _public_order_cta_kb(self, *, label: str = "🛒 View Plans & Buy") -> Optional[InlineKeyboardMarkup]:
        uname = (self.bot_username or "").strip().lstrip("@")
        if not uname:
            return None
        url = f"https://t.me/{uname}?start=plans"
        if not is_safe_tg_url(url):
            return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, url=url)]])

    async def inspect_channel_for_bot(
        self,
        bot: Bot,
        channel_ref: int | str,
        *,
        require_post: bool = False,
    ) -> tuple[bool, str, Optional[dict[str, Any]]]:
        """Verify chat accessibility & bot admin permissions without spamming buyers.

        Returns (ok, message, info_dict) where info_dict has channel_id, title, username, link.
        """
        try:
            chat = await bot.get_chat(channel_ref)
            me = await bot.get_me()
            member = await bot.get_chat_member(chat.id, me.id)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            return False, str(exc), None
        except Exception as exc:
            return False, str(exc), None

        if member.status not in {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}:
            return False, "Bot is not an Admin in that channel. Add the bot as Admin first.", None

        if require_post and chat.type == "channel":
            can_post = getattr(member, "can_post_messages", None)
            if can_post is False:
                return False, "Bot lacks 'Post Messages' permission in that channel.", None

        link: Optional[str] = None
        if getattr(chat, "username", None):
            link = f"https://t.me/{chat.username}"
        elif getattr(chat, "invite_link", None):
            link = str(chat.invite_link)

        return True, "Verified successfully.", {
            "channel_id": int(chat.id),
            "title": getattr(chat, "title", None) or str(chat.id),
            "username": getattr(chat, "username", None),
            "link": link,
            "type": chat.type,
        }

    async def _send_public_message(self, bot: Bot, db: Database, text: str, *, cta_label: str) -> bool:
        chat_id = await self._resolve_public_channel_id(db)
        if not chat_id:
            return False
        kb = self._public_order_cta_kb(label=cta_label)
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
            return True
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError) as exc:
            log.warning("Failed to post to Public Log Channel %s: %s", chat_id, exc)
            return False
        except Exception as exc:
            log.exception("Unexpected error posting to Public Log Channel: %s", exc)
            return False

    async def log_public_new_order(self, bot: Bot, db: Database, order: dict[str, Any]) -> None:
        mode = (await db.get_setting("public_log_mode", "approved")).strip().lower()
        if mode != "all":
            return
        text = build_public_order_message(order, event="PENDING")
        await self._send_public_message(bot, db, text, cta_label="🛒 View Plans & Buy")

    async def log_public_order_approved(self, bot: Bot, db: Database, order: dict[str, Any]) -> None:
        mode = (await db.get_setting("public_log_mode", "approved")).strip().lower()
        if mode not in {"approved", "all"}:
            return
        text = build_public_order_message(order, event="APPROVED")
        await self._send_public_message(bot, db, text, cta_label="🛒 Buy Now / View Plans")