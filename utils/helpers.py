from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardMarkup, InputMediaPhoto, Message, User

DEFAULT_TZ = ZoneInfo("Asia/Kolkata")
UTR_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9\-_]{7,49}$")
USERNAME_PATTERN = re.compile(r"^@?[A-Za-z][A-Za-z0-9_]{3,31}$")

# Telegram message length limits
MAX_TEXT_LEN = 4096
MAX_CAPTION_LEN = 1024


def esc(value: Any) -> str:
    """Safely escape any value for Telegram HTML parse mode."""
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def truncate_text(value: Any, max_len: int = 200) -> str:
    """Truncate raw text BEFORE HTML escaping so entities are never broken."""
    text = "" if value is None else str(value).strip()
    if len(text) <= max_len:
        return text
    if max_len <= 1:
        return text[:max_len]
    return text[: max_len - 1].rstrip() + "…"


def now_ist_str(tz: ZoneInfo = DEFAULT_TZ) -> str:
    """Return current timestamp formatted cleanly in IST."""
    return datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S IST")


def format_ist_display(ts: Optional[str], tz: ZoneInfo = DEFAULT_TZ) -> str:
    """Convert stored timestamp string ('YYYY-MM-DD HH:MM:SS IST') to readable format."""
    if not ts:
        return "—"
    raw = ts.replace(" IST", "").strip()
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
        return dt.strftime("%d %b %Y, %I:%M %p IST")
    except ValueError:
        return esc(ts)


def format_inr(amount: float | int) -> str:
    """Format INR cleanly (no .00 for whole rupees)."""
    val = float(amount)
    if val.is_integer():
        return f"₹{int(val):,}"
    return f"₹{val:,.2f}"


def format_stars(stars: int) -> str:
    return f"{int(stars):,} ⭐"


def parse_positive_inr(raw: str) -> Optional[float]:
    cleaned = raw.strip().replace(",", "").replace("₹", "").strip()
    if not cleaned:
        return None
    try:
        val = round(float(cleaned), 2)
    except ValueError:
        return None
    if val <= 0 or val > 10_000_000:
        return None
    return val


def parse_positive_int(raw: str, *, min_val: int = 1, max_val: int = 10_000_000) -> Optional[int]:
    cleaned = raw.strip().replace(",", "").replace("⭐", "").strip()
    if not cleaned.isdigit():
        return None
    val = int(cleaned)
    if val < min_val or val > max_val:
        return None
    return val


def normalize_utr(raw: str) -> Optional[str]:
    """Strip whitespace, uppercase, and validate UTR / Transaction ID format.

    Accepts 8–50 alphanumeric characters (with optional '-' or '_').
    Most Indian UPI UTRs are 12 digits; bank reference IDs can be alphanumeric.
    """
    if not raw:
        return None
    cleaned = re.sub(r"\s+", "", raw).upper()
    if not UTR_PATTERN.match(cleaned):
        return None
    return cleaned


def normalize_username(raw: str) -> Optional[str]:
    """Normalize Telegram @username. Returns '@handle' or None."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("https://t.me/") or cleaned.startswith("http://t.me/") or cleaned.startswith("t.me/"):
        cleaned = cleaned.rstrip("/").split("/")[-1]
    if not USERNAME_PATTERN.match(cleaned):
        return None
    return cleaned if cleaned.startswith("@") else f"@{cleaned}"


def is_safe_tg_url(url: Optional[str]) -> bool:
    """Return True if url is safe to pass into InlineKeyboardButton(url=...)."""
    if not url:
        return False
    u = url.strip()
    if any(ch.isspace() for ch in u):
        return False
    parsed = urlparse(u)
    return parsed.scheme in {"https", "http", "tg"} and bool(parsed.netloc or parsed.path)


def format_user_display(full_name: Optional[str], username: Optional[str], user_id: int) -> str:
    safe_name = esc(truncate_text(full_name or "User", 50))
    if username:
        uname = username if username.startswith("@") else f"@{username}"
        return f"{safe_name} ({esc(uname)}) • <code>{user_id}</code>"
    return f"{safe_name} • <code>{user_id}</code>"


def user_mention_from_obj(user: User) -> str:
    return format_user_display(user.full_name, user.username, user.id)


def render_template_safely(template_text: str, *, first_name: str = "", full_name: str = "", bot_name: str = "") -> str:
    """Escape admin-configured plain text and safely substitute known placeholders."""
    safe_tpl = esc(template_text)
    replacements = {
        "{first_name}": esc(first_name or "there"),
        "{full_name}": esc(full_name or "there"),
        "{bot_name}": esc(bot_name or "Store"),
    }
    for key, val in replacements.items():
        safe_tpl = safe_tpl.replace(key, val)
    return safe_tpl


def status_badge(status: str) -> str:
    s = (status or "").upper()
    if s == "PENDING":
        return "🟡 PENDING"
    if s == "APPROVED":
        return "🟢 APPROVED"
    if s == "REJECTED":
        return "🔴 REJECTED"
    return esc(s)


def delivery_badge(status: str) -> str:
    s = (status or "").upper()
    if s == "SENT":
        return "📨 Delivered"
    if s == "FAILED":
        return "⚠️ Delivery Failed"
    return "⏳ Pending"


def build_plan_caption(plan: dict[str, Any], index: Optional[int] = None, total: Optional[int] = None) -> str:
    name = esc(truncate_text(plan["name"], 120))
    desc_raw = (plan.get("description") or "").strip()
    lines = [f"📦 <b>{name}</b>"]
    if desc_raw:
        lines.append("")
        lines.append(esc(truncate_text(desc_raw, 550)))
    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━",
        f"🇮🇳 <b>UPI Price:</b> <code>{esc(format_inr(plan['price_inr']))}</code>",
        f"⭐ <b>Telegram Stars:</b> <code>{esc(format_stars(plan['price_stars']))}</code>",
    ])
    if index is not None and total is not None and total > 1:
        lines.append(f"📄 <i>Plan {index + 1} of {total}</i>")
    return "\n".join(lines)


def build_verification_caption(order: dict[str, Any], *, viewer_note: Optional[str] = None) -> str:
    order_id = esc(order["order_id"])
    badge = status_badge(order["status"])
    name = esc(truncate_text(order["user_full_name"], 60))
    uname = f"@{esc(order['username'].lstrip('@'))}" if order.get("username") else "<i>None</i>"
    uid = order["user_id"]
    plan_name = esc(truncate_text(order["plan_name"], 90))
    method_label = "UPI (Manual)" if order["payment_method"] == "UPI" else "Telegram Stars (Manual)"
    amount = esc(order["amount_display"])
    created = format_ist_display(order.get("created_at"))

    lines = [
        f"🧾 <b>ORDER #{order_id}</b>  •  {badge}",
        "━━━━━━━━━━━━━━━━",
        f"👤 <b>User:</b> {name}",
        f"🔗 <b>Username:</b> {uname}",
        f"🆔 <b>User ID:</b> <code>{uid}</code>",
        "",
        f"📦 <b>Plan:</b> {plan_name}",
        f"💳 <b>Method:</b> {method_label}",
        f"💰 <b>Amount:</b> <code>{amount}</code>",
    ]
    if order["payment_method"] == "UPI":
        utr = esc(truncate_text(order.get("utr_raw") or order.get("utr_normalized") or "N/A", 60))
        lines.append(f"🔢 <b>UTR / Txn ID:</b> <code>{utr}</code>")
    else:
        note = truncate_text(order.get("proof_note") or "", 180)
        lines.append(f"📝 <b>Proof Note:</b> {esc(note) if note else '<i>None provided</i>'}")

    lines.append(f"🕒 <b>Submitted:</b> {created}")

    if order["status"] in {"APPROVED", "REJECTED"}:
        reviewer = esc(truncate_text(order.get("reviewed_by_name") or f"ID {order.get('reviewed_by')}", 60))
        reviewed_at = format_ist_display(order.get("reviewed_at"))
        lines.append("")
        lines.append(f"🛡 <b>{order['status']} by:</b> {reviewer}")
        lines.append(f"⏱ <b>Reviewed:</b> {reviewed_at}")
        if order["status"] == "APPROVED":
            lines.append(f"📬 <b>Delivery:</b> {delivery_badge(order.get('delivery_status', 'PENDING'))}")
        elif order.get("reject_reason"):
            lines.append(f"💬 <b>Reason:</b> {esc(truncate_text(order['reject_reason'], 180))}")

    if viewer_note:
        lines.append("")
        lines.append(viewer_note)

    return "\n".join(lines)


async def safe_edit_or_send(
    message: Message,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    *,
    disable_web_page_preview: bool = True,
) -> Message:
    """Safely edit a text or caption message; fall back to sending a new message if needed."""
    try:
        if message.photo or message.document or message.video or message.animation:
            # Switching from media message to pure text panel: delete & send cleanly
            # unless caption fits cleanly and caller expects media preserved.
            if len(text) <= MAX_CAPTION_LEN:
                return await message.edit_caption(caption=text, reply_markup=reply_markup)  # type: ignore[return-value]
            try:
                await message.delete()
            except TelegramBadRequest:
                pass
            return await message.answer(
                text,
                reply_markup=reply_markup,
                disable_web_page_preview=disable_web_page_preview,
            )
        return await message.edit_text(  # type: ignore[return-value]
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )
    except TelegramBadRequest as exc:
        err = str(exc).lower()
        if "message is not modified" in err:
            return message
        # Fallback: replace message
        try:
            await message.delete()
        except TelegramBadRequest:
            pass
        return await message.answer(
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )


async def safe_edit_to_text_screen(
    message: Message,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    *,
    disable_web_page_preview: bool = True,
) -> Message:
    """Show a clean text screen; if current message is a photo, delete it and send text."""
    if message.photo or message.document or message.video or message.animation:
        try:
            await message.delete()
        except TelegramBadRequest:
            pass
        return await message.answer(
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )
    try:
        return await message.edit_text(  # type: ignore[return-value]
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return message
        return await message.answer(
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
        )


async def safe_edit_photo_card(
    message: Message,
    photo_file_id: str,
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Message:
    """Edit current message into a photo card, or replace it cleanly."""
    if message.photo:
        try:
            return await message.edit_media(  # type: ignore[return-value]
                media=InputMediaPhoto(media=photo_file_id, caption=caption),
                reply_markup=reply_markup,
            )
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return message
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    return await message.answer_photo(
        photo=photo_file_id,
        caption=caption,
        reply_markup=reply_markup,
    )


async def safe_update_admin_card(
    bot: Bot,
    chat_id: int,
    message_id: int,
    has_photo: bool,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> bool:
    """Update a stored admin verification message without throwing on deleted/unchanged messages."""
    try:
        if has_photo:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=text,
                reply_markup=reply_markup,
            )
        else:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
        return True
    except (TelegramBadRequest, TelegramForbiddenError):
        return False


def _mask_word(word: str) -> str:
    """Mask a single word/token for privacy-safe public display."""
    w = word.strip()
    if len(w) <= 1:
        return "*"
    if len(w) == 2:
        return w[0] + "*"
    if len(w) <= 4:
        return w[0] + "*" * (len(w) - 1)
    return w[0] + "*" * min(len(w) - 2, 4) + w[-1]


def mask_buyer_name(full_name: Optional[str]) -> str:
    """Mask a buyer's name before posting to a public channel (e.g., 'Rahul Sharma' -> 'R***l S****a')."""
    raw = (full_name or "").strip()
    if not raw:
        return "B***r"
    parts = [p for p in raw.split() if p][:3]
    if not parts:
        return "B***r"
    return " ".join(_mask_word(p) for p in parts)


def mask_user_id(user_id: int) -> str:
    """Mask a numeric Telegram User ID keeping only the trailing 4 digits."""
    s = str(int(user_id))
    if len(s) <= 4:
        return "••••"
    return "••••" + s[-4:]


def parse_channel_ref(raw: str) -> Optional[int | str]:
    """Parse a channel identifier from numeric ID ('-100...'), '@handle', or 'https://t.me/handle'.

    Returns int for numeric IDs, '@username' string for public usernames, or None if invalid.
    """
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("-") and text[1:].isdigit():
        return int(text)
    if text.isdigit():
        return int(text)
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.lower().startswith(prefix):
            slug = text[len(prefix):].strip("/").split("/")[0].split("?")[0]
            if not slug or slug.startswith("+") or slug.lower() == "joinchat":
                return None
            return normalize_username(slug)
    return normalize_username(text)


def build_public_order_message(order: dict[str, Any], *, event: str = "APPROVED") -> str:
    """Build a privacy-safe HTML message for the buyer-facing Public Log Channel.

    Intentionally excludes screenshots, UTRs, full @usernames, full user IDs,
    and secret delivery/invite links.
    """
    is_approved = event.upper() == "APPROVED"
    header = "✅ <b>VERIFIED PURCHASE</b>" if is_approved else "🛒 <b>NEW ORDER RECEIVED</b>"
    status_line = "🟢 Verified & Delivered" if is_approved else "🟡 Under Verification"

    order_id = esc(order["order_id"])
    masked_name = esc(mask_buyer_name(order.get("user_full_name")))
    masked_uid = esc(mask_user_id(int(order["user_id"])))
    plan_name = esc(truncate_text(order["plan_name"], 90))
    method_label = "UPI" if order["payment_method"] == "UPI" else "Telegram Stars"
    amount = esc(order["amount_display"])
    ts = format_ist_display(order.get("reviewed_at") if is_approved else order.get("created_at"))

    return "\n".join([
        header,
        "━━━━━━━━━━━━━━━━",
        f"🧾 <b>Order:</b> <code>#{order_id}</code>",
        f"👤 <b>Buyer:</b> {masked_name} (<code>{masked_uid}</code>)",
        f"📦 <b>Plan:</b> {plan_name}",
        f"💳 <b>Method:</b> {method_label}",
        f"💰 <b>Amount:</b> <code>{amount}</code>",
        f"📊 <b>Status:</b> {status_line}",
        f"🕒 <b>Time:</b> {ts}",
    ])


def public_log_mode_label(mode: str) -> str:
    m = (mode or "approved").lower()
    if m == "all":
        return "New + Approved"
    if m == "off":
        return "Paused"
    return "Approved Only"


def format_force_sub_prompt(missing_channels: list[dict[str, Any]]) -> str:
    lines = [
        "📢 <b>Join Required Channel(s) to Continue</b>",
        "",
        "To browse plans and place orders, please join the channel(s) below first:",
        "",
    ]
    for i, ch in enumerate(missing_channels, start=1):
        lines.append(f"{i}. <b>{esc(truncate_text(ch.get('title') or 'Channel', 80))}</b>")
    lines.extend([
        "",
        "After joining, tap <b>✅ I Have Joined</b> below to unlock the bot.",
    ])
    return "\n".join(lines)