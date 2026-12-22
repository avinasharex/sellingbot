from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from keyboards.callbacks import (
    AdmBcastCB,
    AdmFsCB,
    AdmNavCB,
    AdmOrdCB,
    AdmPlanCB,
    AdmSetCB,
    AdmUsrCB,
    NavCB,
    VerifyCB,
)
from utils.helpers import public_log_mode_label, truncate_text


def admin_dashboard_kb(*, is_owner: bool, pending_count: int = 0) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    pend_label = f"🧾 Orders ({pending_count} pending)" if pending_count > 0 else "🧾 Orders"
    kb.row(
        InlineKeyboardButton(text="📦 Manage Plans", callback_data=AdmNavCB(section="plans").pack()),
        InlineKeyboardButton(text=pend_label, callback_data=AdmNavCB(section="orders").pack()),
    )
    kb.row(
        InlineKeyboardButton(text="⚙️ Bot Settings", callback_data=AdmNavCB(section="settings").pack()),
        InlineKeyboardButton(text="👤 Users / Ban", callback_data=AdmNavCB(section="users").pack()),
    )
    kb.row(
        InlineKeyboardButton(text="📢 Broadcast", callback_data=AdmNavCB(section="bcast").pack()),
        InlineKeyboardButton(text="📥 Export CSV", callback_data=AdmNavCB(section="export").pack()),
    )
    if is_owner:
        kb.row(InlineKeyboardButton(text="🛡 Manage Admins", callback_data=AdmNavCB(section="admins").pack()))
    kb.row(
        InlineKeyboardButton(text="🔄 Refresh", callback_data=AdmNavCB(section="dash").pack()),
        InlineKeyboardButton(text="🏠 User View", callback_data=NavCB(action="home").pack()),
    )
    return kb.as_markup()


def verify_order_kb(order_id: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Approve", callback_data=VerifyCB(action="app", order_id=order_id).pack()),
        InlineKeyboardButton(text="❌ Reject", callback_data=VerifyCB(action="rej", order_id=order_id).pack()),
    )
    kb.row(
        InlineKeyboardButton(
            text="📝 Reject with Reason",
            callback_data=VerifyCB(action="rwr", order_id=order_id).pack(),
        )
    )
    return kb.as_markup()


def retry_delivery_kb(order_id: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text="🔁 Retry Send Link",
            callback_data=VerifyCB(action="rsd", order_id=order_id).pack(),
        )
    )
    return kb.as_markup()


def admin_plans_list_kb(plans: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Add New Plan", callback_data=AdmPlanCB(action="add").pack()))
    for p in plans:
        dot = "🟢" if p["is_active"] else "⚫"
        label = f"{dot} {truncate_text(p['name'], 24)} (₹{int(p['price_inr']) if float(p['price_inr']).is_integer() else p['price_inr']} | {p['price_stars']}⭐)"
        kb.row(
            InlineKeyboardButton(
                text=label,
                callback_data=AdmPlanCB(action="view", plan_id=int(p["id"])).pack(),
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdmNavCB(section="dash").pack()))
    return kb.as_markup()


def admin_plan_detail_kb(plan_id: int, is_active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    tog_label = "⏸ Deactivate" if is_active else "▶️ Activate"
    kb.row(
        InlineKeyboardButton(text="✏️ Name", callback_data=AdmPlanCB(action="en", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="📝 Desc", callback_data=AdmPlanCB(action="ed", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="🖼 Photo", callback_data=AdmPlanCB(action="ep", plan_id=plan_id).pack()),
    )
    kb.row(
        InlineKeyboardButton(text="₹ INR", callback_data=AdmPlanCB(action="ei", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="⭐ Stars", callback_data=AdmPlanCB(action="es", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="🔗 Link", callback_data=AdmPlanCB(action="el", plan_id=plan_id).pack()),
    )
    kb.row(
        InlineKeyboardButton(text="⬆️ Move Up", callback_data=AdmPlanCB(action="up", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="⬇️ Move Down", callback_data=AdmPlanCB(action="dn", plan_id=plan_id).pack()),
    )
    kb.row(
        InlineKeyboardButton(text=tog_label, callback_data=AdmPlanCB(action="tog", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="🗑 Delete", callback_data=AdmPlanCB(action="del", plan_id=plan_id).pack()),
    )
    kb.row(InlineKeyboardButton(text="⬅️ All Plans", callback_data=AdmPlanCB(action="list").pack()))
    return kb.as_markup()


def admin_plan_delete_confirm_kb(plan_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Yes, Delete Plan", callback_data=AdmPlanCB(action="delok", plan_id=plan_id).pack()),
        InlineKeyboardButton(text="❌ Cancel", callback_data=AdmPlanCB(action="view", plan_id=plan_id).pack()),
    )
    return kb.as_markup()


def admin_orders_menu_kb(orders: list[dict[str, Any]], flt: str, page: int, total_pages: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    f_all = "• All" if flt == "a" else "All"
    f_p = "• Pending" if flt == "p" else "Pending"
    f_v = "• Approved" if flt == "v" else "Approved"
    f_r = "• Rejected" if flt == "r" else "Rejected"
    kb.row(
        InlineKeyboardButton(text=f_p, callback_data=AdmOrdCB(action="list", flt="p", ref="0").pack()),
        InlineKeyboardButton(text=f_v, callback_data=AdmOrdCB(action="list", flt="v", ref="0").pack()),
        InlineKeyboardButton(text=f_r, callback_data=AdmOrdCB(action="list", flt="r", ref="0").pack()),
        InlineKeyboardButton(text=f_all, callback_data=AdmOrdCB(action="list", flt="a", ref="0").pack()),
    )
    icon_map = {"PENDING": "🟡", "APPROVED": "🟢", "REJECTED": "🔴"}
    for o in orders:
        icon = icon_map.get(o["status"], "⚪")
        label = f"{icon} {o['order_id']} | {o['payment_method']} | {o['amount_display']}"
        kb.row(
            InlineKeyboardButton(
                text=label,
                callback_data=AdmOrdCB(action="view", flt=flt, ref=o["order_id"]).pack(),
            )
        )
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton(text="⬅️ Prev", callback_data=AdmOrdCB(action="list", flt=flt, ref=str(page - 1)).pack())
            )
        nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data=NavCB(action="noop").pack()))
        if page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton(text="Next ➡️", callback_data=AdmOrdCB(action="list", flt=flt, ref=str(page + 1)).pack())
            )
        kb.row(*nav_row)
    kb.row(
        InlineKeyboardButton(text="🔍 Search Order / UTR / User", callback_data=AdmOrdCB(action="search", flt=flt, ref="0").pack()),
    )
    kb.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdmNavCB(section="dash").pack()))
    return kb.as_markup()


def admin_order_detail_kb(order: dict[str, Any], flt: str = "a") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    oid = order["order_id"]
    if order["status"] == "PENDING":
        kb.row(
            InlineKeyboardButton(text="✅ Approve", callback_data=VerifyCB(action="app", order_id=oid).pack()),
            InlineKeyboardButton(text="❌ Reject", callback_data=VerifyCB(action="rej", order_id=oid).pack()),
        )
        kb.row(
            InlineKeyboardButton(
                text="📝 Reject with Reason",
                callback_data=VerifyCB(action="rwr", order_id=oid).pack(),
            )
        )
    elif order["status"] == "APPROVED":
        kb.row(
            InlineKeyboardButton(
                text="🔁 Resend Access Link",
                callback_data=VerifyCB(action="rsd", order_id=oid).pack(),
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Back to Orders", callback_data=AdmOrdCB(action="list", flt=flt, ref="0").pack()))
    return kb.as_markup()


def admin_settings_kb(
    *,
    has_qr: bool,
    is_owner: bool,
    has_public_log: bool = False,
    public_log_mode: str = "approved",
    force_sub_enabled: bool = False,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="👋 Welcome Msg", callback_data=AdmSetCB(field="wlc").pack()),
        InlineKeyboardButton(text="❓ Help Text", callback_data=AdmSetCB(field="hlp").pack()),
    )
    kb.row(InlineKeyboardButton(text="💬 Support @username", callback_data=AdmSetCB(field="sup").pack()))
    kb.row(
        InlineKeyboardButton(text="🇮🇳 UPI ID", callback_data=AdmSetCB(field="uid").pack()),
        InlineKeyboardButton(text="🏷 UPI Payee Name", callback_data=AdmSetCB(field="unm").pack()),
    )
    if has_qr:
        kb.row(
            InlineKeyboardButton(text="🖼 Update UPI QR", callback_data=AdmSetCB(field="uqr").pack()),
            InlineKeyboardButton(text="🗑 Remove QR", callback_data=AdmSetCB(field="qrdel").pack()),
        )
    else:
        kb.row(InlineKeyboardButton(text="🖼 Upload UPI QR", callback_data=AdmSetCB(field="uqr").pack()))
    kb.row(InlineKeyboardButton(text="📋 UPI Instructions", callback_data=AdmSetCB(field="uin").pack()))
    kb.row(
        InlineKeyboardButton(text="⭐ Stars @username", callback_data=AdmSetCB(field="sun").pack()),
        InlineKeyboardButton(text="🔗 Stars Link/Post", callback_data=AdmSetCB(field="srl").pack()),
    )
    kb.row(InlineKeyboardButton(text="📋 Stars Instructions", callback_data=AdmSetCB(field="sin").pack()))
    if is_owner:
        kb.row(
            InlineKeyboardButton(text="📡 Private Log Ch.", callback_data=AdmSetCB(field="log").pack()),
            InlineKeyboardButton(text="🚫 Clear Priv. Log", callback_data=AdmSetCB(field="logclr").pack()),
        )
        if has_public_log:
            kb.row(
                InlineKeyboardButton(text="📢 Public Log Ch.", callback_data=AdmSetCB(field="plg").pack()),
                InlineKeyboardButton(text="🚫 Clear Pub. Log", callback_data=AdmSetCB(field="plgclr").pack()),
            )
            kb.row(
                InlineKeyboardButton(text="🔗 Pub. Log URL", callback_data=AdmSetCB(field="plgurl").pack()),
                InlineKeyboardButton(
                    text=f"🔁 {public_log_mode_label(public_log_mode)}",
                    callback_data=AdmSetCB(field="plgmod").pack(),
                ),
            )
        else:
            kb.row(InlineKeyboardButton(text="📢 Set Public Log Channel", callback_data=AdmSetCB(field="plg").pack()))
        fs_badge = "ON" if force_sub_enabled else "OFF"
        kb.row(
            InlineKeyboardButton(
                text=f"🔐 Force Subscribe: {fs_badge}",
                callback_data=AdmFsCB(action="list").pack(),
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdmNavCB(section="dash").pack()))
    return kb.as_markup()


def admin_user_actions_kb(user_id: int, is_banned: bool, *, is_owner_target: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if not is_owner_target:
        if is_banned:
            kb.row(InlineKeyboardButton(text="✅ Unban User", callback_data=AdmUsrCB(action="unban", uid=user_id).pack()))
        else:
            kb.row(InlineKeyboardButton(text="⛔ Ban User", callback_data=AdmUsrCB(action="ban", uid=user_id).pack()))
    kb.row(InlineKeyboardButton(text="🔍 Lookup Another", callback_data=AdmUsrCB(action="lookup", uid=0).pack()))
    kb.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdmNavCB(section="dash").pack()))
    return kb.as_markup()


def admin_manage_admins_kb(admins: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="➕ Add Admin by User ID", callback_data=AdmUsrCB(action="addadm", uid=0).pack()))
    for a in admins:
        label = a.get("full_name") or (f"@{a['username']}" if a.get("username") else str(a["user_id"]))
        kb.row(
            InlineKeyboardButton(
                text=f"🗑 Remove {truncate_text(label, 18)} ({a['user_id']})",
                callback_data=AdmUsrCB(action="remadm", uid=int(a["user_id"])).pack(),
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdmNavCB(section="dash").pack()))
    return kb.as_markup()


def admin_remove_admin_confirm_kb(uid: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Yes, Remove", callback_data=AdmUsrCB(action="remadmok", uid=uid).pack()),
        InlineKeyboardButton(text="❌ Cancel", callback_data=AdmNavCB(section="admins").pack()),
    )
    return kb.as_markup()


def broadcast_confirm_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="🚀 Send Broadcast", callback_data=AdmBcastCB(action="confirm").pack()),
        InlineKeyboardButton(text="❌ Cancel", callback_data=AdmBcastCB(action="cancel").pack()),
    )
    return kb.as_markup()


def back_to_admin_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="⬅️ Admin Panel", callback_data=AdmNavCB(section="dash").pack()))
    return kb.as_markup()


def admin_force_sub_kb(
    channels: list[dict[str, Any]],
    *,
    enabled: bool,
    has_public_log: bool = False,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    toggle_text = "⏸ Turn Force Sub OFF" if enabled else "▶️ Turn Force Sub ON"
    kb.row(InlineKeyboardButton(text=toggle_text, callback_data=AdmFsCB(action="onoff").pack()))
    kb.row(InlineKeyboardButton(text="➕ Add Channel", callback_data=AdmFsCB(action="add").pack()))
    if has_public_log:
        kb.row(
            InlineKeyboardButton(
                text="➕ Add Public Log Ch. to Force Sub",
                callback_data=AdmFsCB(action="addpub").pack(),
            )
        )
    for ch in channels:
        dot = "🟢" if ch["is_active"] else "⚫"
        title = truncate_text(ch.get("title") or str(ch["channel_id"]), 26)
        kb.row(
            InlineKeyboardButton(
                text=f"{dot} {title}",
                callback_data=AdmFsCB(action="view", ch_id=int(ch["id"])).pack(),
            )
        )
    kb.row(InlineKeyboardButton(text="⬅️ Bot Settings", callback_data=AdmNavCB(section="settings").pack()))
    return kb.as_markup()


def admin_force_sub_detail_kb(record_id: int, is_active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    tog = "⏸ Pause Channel" if is_active else "▶️ Activate Channel"
    kb.row(
        InlineKeyboardButton(text=tog, callback_data=AdmFsCB(action="tog", ch_id=record_id).pack()),
        InlineKeyboardButton(text="🔗 Edit Invite Link", callback_data=AdmFsCB(action="lnk", ch_id=record_id).pack()),
    )
    kb.row(InlineKeyboardButton(text="🗑 Remove Channel", callback_data=AdmFsCB(action="del", ch_id=record_id).pack()))
    kb.row(InlineKeyboardButton(text="⬅️ Force Subscribe", callback_data=AdmFsCB(action="list").pack()))
    return kb.as_markup()


def admin_force_sub_delete_confirm_kb(record_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Yes, Remove", callback_data=AdmFsCB(action="delok", ch_id=record_id).pack()),
        InlineKeyboardButton(text="❌ Cancel", callback_data=AdmFsCB(action="view", ch_id=record_id).pack()),
    )
    return kb.as_markup()