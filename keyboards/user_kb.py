from __future__ import annotations

from typing import Any, Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from keyboards.callbacks import BuyCB, ForceSubCB, MyOrderCB, NavCB, PayCB, PlanOpenCB
from utils.helpers import format_inr, format_stars, is_safe_tg_url, truncate_text


def main_menu_kb(*, is_admin: bool = False, public_log_url: Optional[str] = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🛍 View Plans", callback_data=NavCB(action="plans").pack()))
    kb.row(
        InlineKeyboardButton(text="📦 My Orders", callback_data=MyOrderCB(action="list", ref="0").pack()),
        InlineKeyboardButton(text="❓ Help / Support", callback_data=NavCB(action="help").pack()),
    )
    if public_log_url and is_safe_tg_url(public_log_url):
        kb.row(InlineKeyboardButton(text="📢 Live Order Proofs", url=public_log_url.strip()))
    if is_admin:
        kb.row(InlineKeyboardButton(text="🛠 Admin Panel", callback_data="an:dash"))
    return kb.as_markup()


def force_sub_kb(missing_channels: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for ch in missing_channels:
        url = (ch.get("invite_link") or "").strip()
        title = truncate_text(ch.get("title") or "Channel", 28)
        if is_safe_tg_url(url):
            kb.row(InlineKeyboardButton(text=f"📢 Join {title}", url=url))
    kb.row(InlineKeyboardButton(text="✅ I Have Joined", callback_data=ForceSubCB(action="check").pack()))
    return kb.as_markup()


def plans_list_kb(plans: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    """Vertical inline keyboard showing only each plan's name (one plan per row)."""
    kb = InlineKeyboardBuilder()
    for p in plans:
        kb.row(
            InlineKeyboardButton(
                text=truncate_text(p["name"], 60),
                callback_data=PlanOpenCB(plan_id=int(p["id"])).pack(),
            )
        )
    kb.row(InlineKeyboardButton(text="🏠 Main Menu", callback_data=NavCB(action="home").pack()))
    return kb.as_markup()


def plan_detail_kb(plan: dict[str, Any]) -> InlineKeyboardMarkup:
    """Full plan view keyboard with payment buttons and Back to vertical list."""
    kb = InlineKeyboardBuilder()
    pid = int(plan["id"])
    kb.row(
        InlineKeyboardButton(
            text=f"Pay via UPI ({format_inr(plan['price_inr'])})",
            callback_data=BuyCB(plan_id=pid, method="u").pack(),
        ),
        InlineKeyboardButton(
            text=f"Pay via Stars ({format_stars(plan['price_stars'])})",
            callback_data=BuyCB(plan_id=pid, method="s").pack(),
        ),
    )
    kb.row(
        InlineKeyboardButton(text="⬅️ All Plans", callback_data=NavCB(action="plans").pack()),
        InlineKeyboardButton(text="🏠 Main Menu", callback_data=NavCB(action="home").pack()),
    )
    return kb.as_markup()


def new_plan_broadcast_kb(plan_id: int) -> InlineKeyboardMarkup:
    """Single CTA button attached to auto-broadcast messages for new plans."""
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="📦 View Full Plan",
            callback_data=PlanOpenCB(plan_id=int(plan_id)).pack(),
        )
    )
    return kb.as_markup()


def cancel_kb(text: str = "❌ Cancel") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=text, callback_data=PayCB(action="cancel").pack())
    return kb.as_markup()


def stars_payment_start_kb(profile_url: Optional[str] = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if profile_url and is_safe_tg_url(profile_url):
        kb.row(InlineKeyboardButton(text="⭐ Open Admin Account / Link", url=profile_url.strip()))
    kb.row(InlineKeyboardButton(text="❌ Cancel", callback_data=PayCB(action="cancel").pack()))
    return kb.as_markup()


def stars_note_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="⏭ Skip Note & Submit Order", callback_data=PayCB(action="skip_note").pack()))
    kb.row(InlineKeyboardButton(text="❌ Cancel", callback_data=PayCB(action="cancel").pack()))
    return kb.as_markup()


def my_orders_list_kb(orders: list[dict[str, Any]], page: int, total_pages: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    icon_map = {"PENDING": "🟡", "APPROVED": "🟢", "REJECTED": "🔴"}
    for o in orders:
        icon = icon_map.get(o["status"], "⚪")
        label = f"{icon} {o['order_id']} • {truncate_text(o['plan_name'], 18)} • {o['amount_display']}"
        kb.row(
            InlineKeyboardButton(
                text=label,
                callback_data=MyOrderCB(action="view", ref=o["order_id"]).pack(),
            )
        )
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton(text="⬅️ Prev", callback_data=MyOrderCB(action="list", ref=str(page - 1)).pack())
            )
        nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data=NavCB(action="noop").pack()))
        if page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton(text="Next ➡️", callback_data=MyOrderCB(action="list", ref=str(page + 1)).pack())
            )
        kb.row(*nav_row)
    kb.row(InlineKeyboardButton(text="🏠 Main Menu", callback_data=NavCB(action="home").pack()))
    return kb.as_markup()


def my_order_detail_kb(channel_link: Optional[str] = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if channel_link and is_safe_tg_url(channel_link):
        kb.row(InlineKeyboardButton(text="🔗 Open Access Link", url=channel_link.strip()))
    kb.row(
        InlineKeyboardButton(text="⬅️ Back to Orders", callback_data=MyOrderCB(action="list", ref="0").pack()),
        InlineKeyboardButton(text="🏠 Home", callback_data=NavCB(action="home").pack()),
    )
    return kb.as_markup()


def help_kb(support_username: Optional[str] = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if support_username:
        handle = support_username.strip().lstrip("@")
        url = f"https://t.me/{handle}"
        if is_safe_tg_url(url):
            kb.row(InlineKeyboardButton(text=f"💬 Contact Support (@{handle})", url=url))
    kb.row(
        InlineKeyboardButton(text="🛍 View Plans", callback_data=NavCB(action="plans").pack()),
        InlineKeyboardButton(text="🏠 Main Menu", callback_data=NavCB(action="home").pack()),
    )
    return kb.as_markup()


def order_delivered_kb(channel_link: Optional[str] = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if channel_link and is_safe_tg_url(channel_link):
        kb.row(InlineKeyboardButton(text="🚀 Join / Open Link", url=channel_link.strip()))
    kb.row(InlineKeyboardButton(text="📦 My Orders", callback_data=MyOrderCB(action="list", ref="0").pack()))
    return kb.as_markup()


def after_submit_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="📦 My Orders", callback_data=MyOrderCB(action="list", ref="0").pack()),
        InlineKeyboardButton(text="🏠 Main Menu", callback_data=NavCB(action="home").pack()),
    )
    return kb.as_markup()