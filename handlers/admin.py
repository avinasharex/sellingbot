from __future__ import annotations

import asyncio
import csv
import io
import logging
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from config import Config
from database.db import Database
from keyboards.admin_kb import (
    admin_dashboard_kb,
    admin_manage_admins_kb,
    admin_remove_admin_confirm_kb,
    admin_user_actions_kb,
    back_to_admin_kb,
    broadcast_confirm_kb,
)
from keyboards.callbacks import AdmBcastCB, AdmNavCB, AdmUsrCB
from keyboards.user_kb import cancel_kb
from utils.helpers import (
    esc,
    format_inr,
    format_ist_display,
    format_stars,
    now_ist_str,
    public_log_mode_label,
    safe_edit_to_text_screen,
    truncate_text,
)
from utils.logger import TelegramAuditLogger
from utils.states import AdminAddAdminFSM, AdminBroadcastFSM, AdminUserLookupFSM

log = logging.getLogger("selling_bot.admin")
admin_router = Router(name="admin")


async def _render_dashboard(message: Message, db: Database, config: Config, *, is_owner: bool, edit: bool = False) -> None:
    stats = await db.get_stats()
    pub_id = (await db.get_setting("public_log_channel_id")).strip()
    pub_mode = (await db.get_setting("public_log_mode", "approved")).strip().lower()
    fs_on = (await db.get_setting("force_sub_enabled", "0")).strip() == "1"
    fs_cnt = len(await db.list_force_sub_channels(active_only=True))
    pub_status = f"ON ({public_log_mode_label(pub_mode)})" if pub_id else "Not set"
    fs_status = f"ON ({fs_cnt} ch.)" if fs_on else "OFF"
    role = "Owner" if is_owner else "Admin"
    text = (
        f"🛠 <b>Admin Panel — {esc(config.bot_name)}</b>\n"
        f"Role: <b>{role}</b> • <i>{now_ist_str(config.timezone)}</i>\n"
        "━━━━━━━━━━━━━━━━\n"
        f"👥 <b>Users:</b> {stats['total_users']} (Banned: {stats['banned_users']})\n"
        f"📦 <b>Plans:</b> {stats['active_plans']} active / {stats['total_plans']} total\n\n"
        f"🟡 <b>Pending Orders:</b> {stats['orders_pending']}\n"
        f"🟢 <b>Approved Orders:</b> {stats['orders_approved']}\n"
        f"🔴 <b>Rejected Orders:</b> {stats['orders_rejected']}\n\n"
        f"💰 <b>Approved Revenue:</b>\n"
        f"   • UPI: <code>{esc(format_inr(stats['revenue_inr']))}</code>\n"
        f"   • Stars: <code>{esc(format_stars(stats['revenue_stars']))}</code>\n\n"
        f"📢 <b>Public Log:</b> {esc(pub_status)}  •  🔐 <b>Force Sub:</b> {esc(fs_status)}"
    )
    kb = admin_dashboard_kb(is_owner=is_owner, pending_count=stats["orders_pending"])
    if edit:
        await safe_edit_to_text_screen(message, text, reply_markup=kb)
    else:
        await message.answer(text, reply_markup=kb)


@admin_router.message(Command("admin"))
async def cmd_admin(
    message: Message,
    state: FSMContext,
    db: Database,
    config: Config,
    is_owner: bool = False,
) -> None:
    await state.clear()
    await _render_dashboard(message, db, config, is_owner=is_owner, edit=False)


@admin_router.callback_query(AdmNavCB.filter(F.section == "dash"))
async def cb_admin_dash(
    call: CallbackQuery,
    state: FSMContext,
    db: Database,
    config: Config,
    is_owner: bool = False,
) -> None:
    await state.clear()
    await call.answer()
    if call.message:
        await _render_dashboard(call.message, db, config, is_owner=is_owner, edit=True)


# ---------------------------------------------------------------------------
# Export Orders CSV
# ---------------------------------------------------------------------------

@admin_router.callback_query(AdmNavCB.filter(F.section == "export"))
async def cb_export_orders_csv(call: CallbackQuery, db: Database, config: Config) -> None:
    await call.answer("Generating CSV…")
    if not call.message:
        return
    orders = await db.list_all_orders_for_export()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Order ID", "Status", "Delivery Status", "User ID", "Full Name", "Username",
        "Plan Name", "Payment Method", "Amount", "UTR", "Proof Note",
        "Reject Reason", "Reviewed By", "Created At", "Reviewed At", "Delivered At",
    ])
    for o in orders:
        writer.writerow([
            o["order_id"], o["status"], o["delivery_status"], o["user_id"],
            o["user_full_name"], o.get("username") or "", o["plan_name"],
            o["payment_method"], o["amount_display"],
            o.get("utr_raw") or "", o.get("proof_note") or "",
            o.get("reject_reason") or "", o.get("reviewed_by_name") or "",
            o.get("created_at") or "", o.get("reviewed_at") or "", o.get("delivered_at") or "",
        ])
    # UTF-8 BOM for clean Excel compatibility with ₹ / ⭐ symbols
    payload = ("\ufeff" + buf.getvalue()).encode("utf-8")
    doc = BufferedInputFile(payload, filename="orders_export.csv")
    await call.message.answer_document(
        document=doc,
        caption=f"📥 Exported <b>{len(orders)}</b> order(s) • <i>{now_ist_str(config.timezone)}</i>",
    )


# ---------------------------------------------------------------------------
# User Lookup & Ban / Unban
# ---------------------------------------------------------------------------

async def _render_user_card(message: Message, db: Database, config: Config, user_id: int) -> None:
    user = await db.get_user(user_id)
    _, total_orders = await db.get_user_orders(user_id, limit=1, offset=0)
    is_owner_target = user_id == config.owner_id
    is_target_admin = is_owner_target or await db.is_admin(user_id)
    is_banned = bool(user["is_banned"]) if user else False

    if user:
        uname = f"@{esc(user['username'].lstrip('@'))}" if user.get("username") else "<i>None</i>"
        text = (
            f"👤 <b>User Profile</b>\n"
            "━━━━━━━━━━━━━━━━\n"
            f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
            f"👤 <b>Name:</b> {esc(truncate_text(user['full_name'], 60))}\n"
            f"🔗 <b>Username:</b> {uname}\n"
            f"🛡 <b>Role:</b> {'Owner' if is_owner_target else ('Admin' if is_target_admin else 'Customer')}\n"
            f"🚫 <b>Status:</b> {'⛔ BANNED' if is_banned else '✅ Active'}\n"
            f"📦 <b>Total Orders:</b> {total_orders}\n"
            f"📅 <b>Joined:</b> {format_ist_display(user.get('joined_at'))}\n"
            f"🕒 <b>Last Seen:</b> {format_ist_display(user.get('last_seen_at'))}"
        )
        if is_banned and user.get("ban_reason"):
            text += f"\n💬 <b>Ban Reason:</b> {esc(truncate_text(user['ban_reason'], 200))}"
    else:
        text = (
            f"👤 <b>User ID:</b> <code>{user_id}</code>\n"
            f"<i>No activity recorded yet in the database.</i>\n"
            f"Status: {'⛔ BANNED' if is_banned else '✅ Not banned'}"
        )

    await message.answer(
        text,
        reply_markup=admin_user_actions_kb(user_id, is_banned, is_owner_target=is_owner_target or is_target_admin),
    )


@admin_router.callback_query(AdmNavCB.filter(F.section == "users"))
@admin_router.callback_query(AdmUsrCB.filter(F.action == "lookup"))
async def cb_user_lookup_start(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminUserLookupFSM.waiting_for_user_id)
    if call.message:
        await call.message.answer(
            "👤 <b>User Management</b>\n\nSend the numeric <b>Telegram User ID</b> to inspect, ban, or unban.\n"
            "<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_router.message(AdminUserLookupFSM.waiting_for_user_id, F.text)
async def msg_user_lookup(message: Message, state: FSMContext, db: Database, config: Config) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("⚠️ Please send a valid numeric Telegram User ID.")
        return
    uid = int(raw)
    await state.clear()
    await _render_user_card(message, db, config, uid)


@admin_router.callback_query(AdmUsrCB.filter(F.action == "ban"))
async def cb_ban_user_start(call: CallbackQuery, callback_data: AdmUsrCB, state: FSMContext, db: Database, config: Config) -> None:
    uid = callback_data.uid
    if uid == config.owner_id or await db.is_admin(uid):
        await call.answer("Cannot ban Owner or Admins.", show_alert=True)
        return
    await call.answer()
    await state.set_state(AdminUserLookupFSM.waiting_for_ban_reason)
    await state.update_data(target_uid=uid)
    if call.message:
        await call.message.answer(
            f"⛔ Enter a <b>ban reason</b> for user <code>{uid}</code> (send <code>-</code> for no reason, or /cancel):",
            reply_markup=cancel_kb(),
        )


@admin_router.message(AdminUserLookupFSM.waiting_for_ban_reason, F.text)
async def msg_ban_user_reason(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    config: Config,
    audit_logger: TelegramAuditLogger,
) -> None:
    data = await state.get_data()
    uid = int(data["target_uid"])
    raw = (message.text or "").strip()
    reason = None if raw == "-" else truncate_text(raw, 200)
    await state.clear()

    ok = await db.set_user_ban(uid, True, reason)
    if not ok:
        await message.answer("Cannot ban the Owner.")
        return
    if message.from_user:
        await audit_logger.log_admin_action(
            bot, db, message.from_user.id, message.from_user.full_name,
            "USER_BANNED", f"user_id={uid} reason={reason or 'None'}",
        )
    await message.answer(f"⛔ User <code>{uid}</code> has been banned.")
    await _render_user_card(message, db, config, uid)


@admin_router.callback_query(AdmUsrCB.filter(F.action == "unban"))
async def cb_unban_user(
    call: CallbackQuery,
    callback_data: AdmUsrCB,
    bot: Bot,
    db: Database,
    config: Config,
    audit_logger: TelegramAuditLogger,
) -> None:
    uid = callback_data.uid
    await db.set_user_ban(uid, False, None)
    await call.answer("✅ User unbanned!")
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "USER_UNBANNED", f"user_id={uid}",
        )
    if call.message:
        await _render_user_card(call.message, db, config, uid)


# ---------------------------------------------------------------------------
# Manage Admins (Owner Only)
# ---------------------------------------------------------------------------

async def _show_admins_panel(message: Message, db: Database, config: Config) -> None:
    admins = await db.list_admins()
    lines = [
        "🛡 <b>Manage Admins</b>",
        "━━━━━━━━━━━━━━━━",
        f"👑 <b>Owner:</b> <code>{config.owner_id}</code> (permanent)",
        "",
        f"<b>Additional Admins ({len(admins)}):</b>",
    ]
    if not admins:
        lines.append("<i>None added yet.</i>")
    else:
        for a in admins:
            uname = f" (@{esc(a['username'].lstrip('@'))})" if a.get("username") else ""
            lines.append(f"• <code>{a['user_id']}</code> {esc(a.get('full_name') or '')}{uname}")
    await safe_edit_to_text_screen(message, "\n".join(lines), reply_markup=admin_manage_admins_kb(admins))


@admin_router.callback_query(AdmNavCB.filter(F.section == "admins"))
async def cb_open_admins(call: CallbackQuery, state: FSMContext, db: Database, config: Config, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await state.clear()
    await call.answer()
    if call.message:
        await _show_admins_panel(call.message, db, config)


@admin_router.callback_query(AdmUsrCB.filter(F.action == "addadm"))
async def cb_add_admin_start(call: CallbackQuery, state: FSMContext, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await call.answer()
    await state.set_state(AdminAddAdminFSM.waiting_for_user_id)
    if call.message:
        await call.message.answer(
            "➕ Send the numeric <b>Telegram User ID</b> to promote as Admin\n"
            "(they must have started the bot at least once to receive order alerts).\n\n"
            "<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_router.message(AdminAddAdminFSM.waiting_for_user_id, F.text)
async def msg_add_admin(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    config: Config,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await state.clear()
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("⚠️ Enter a valid numeric User ID.")
        return
    uid = int(raw)
    await state.clear()
    if uid == config.owner_id:
        await message.answer("That user is already the Owner.")
        return
    u = await db.get_user(uid)
    await db.add_admin(
        user_id=uid,
        added_by=config.owner_id,
        username=u.get("username") if u else None,
        full_name=u.get("full_name") if u else None,
    )
    await audit_logger.log_admin_action(
        bot, db, config.owner_id, message.from_user.full_name if message.from_user else "Owner",
        "ADMIN_ADDED", f"new_admin_id={uid}",
    )
    await message.answer(f"✅ User <code>{uid}</code> is now an Admin.")
    await _show_admins_panel(message, db, config)


@admin_router.callback_query(AdmUsrCB.filter(F.action == "remadm"))
async def cb_remove_admin_prompt(call: CallbackQuery, callback_data: AdmUsrCB, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await safe_edit_to_text_screen(
            call.message,
            f"Remove Admin <code>{callback_data.uid}</code>?",
            reply_markup=admin_remove_admin_confirm_kb(callback_data.uid),
        )


@admin_router.callback_query(AdmUsrCB.filter(F.action == "remadmok"))
async def cb_remove_admin_confirm(
    call: CallbackQuery,
    callback_data: AdmUsrCB,
    bot: Bot,
    db: Database,
    config: Config,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await db.remove_admin(callback_data.uid)
    await call.answer("Admin removed.")
    await audit_logger.log_admin_action(
        bot, db, config.owner_id, call.from_user.full_name if call.from_user else "Owner",
        "ADMIN_REMOVED", f"removed_admin_id={callback_data.uid}",
    )
    if call.message:
        await _show_admins_panel(call.message, db, config)


# ---------------------------------------------------------------------------
# Broadcast (Rate-limited with Preview & Confirmation)
# ---------------------------------------------------------------------------

@admin_router.callback_query(AdmNavCB.filter(F.section == "bcast"))
async def cb_broadcast_start(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await call.answer()
    user_ids = await db.list_all_user_ids(exclude_banned=True)
    await state.set_state(AdminBroadcastFSM.waiting_for_content)
    if call.message:
        await call.message.answer(
            f"📢 <b>Broadcast Message</b>\n\n"
            f"Target audience: <b>{len(user_ids)}</b> active user(s).\n"
            f"Send the <b>text</b> or <b>photo with caption</b> you want to broadcast.\n\n"
            f"<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_router.message(AdminBroadcastFSM.waiting_for_content)
async def msg_broadcast_preview(message: Message, state: FSMContext, db: Database) -> None:
    user_ids = await db.list_all_user_ids(exclude_banned=True)
    if not user_ids:
        await state.clear()
        await message.answer("No active users to broadcast to.", reply_markup=back_to_admin_kb())
        return

    payload: dict[str, Any]
    if message.photo:
        payload = {
            "kind": "photo",
            "photo_file_id": message.photo[-1].file_id,
            "caption": message.caption or "",
        }
    elif message.text:
        payload = {"kind": "text", "text": message.text}
    else:
        await message.answer("⚠️ Please send a <b>text message</b> or a <b>photo with optional caption</b>.")
        return

    await state.update_data(broadcast_payload=payload)
    await state.set_state(AdminBroadcastFSM.confirming)

    if payload["kind"] == "photo":
        await message.answer_photo(
            photo=payload["photo_file_id"],
            caption=esc(truncate_text(payload["caption"], 900)) or None,
        )
    else:
        await message.answer(esc(truncate_text(payload["text"], 3600)))

    await message.answer(
        f"👆 Preview above.\nSend this to <b>{len(user_ids)}</b> non-banned user(s)?",
        reply_markup=broadcast_confirm_kb(),
    )


@admin_router.callback_query(AdminBroadcastFSM.confirming, AdmBcastCB.filter(F.action == "cancel"))
async def cb_broadcast_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("Broadcast cancelled.")
    if call.message:
        await safe_edit_to_text_screen(call.message, "❌ Broadcast cancelled.", reply_markup=back_to_admin_kb())


@admin_router.callback_query(AdminBroadcastFSM.confirming, AdmBcastCB.filter(F.action == "confirm"))
async def cb_broadcast_send(
    call: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    data = await state.get_data()
    payload = data.get("broadcast_payload")
    await state.clear()
    if not payload or not call.message:
        await call.answer("Broadcast expired.", show_alert=True)
        return

    await call.answer("Sending broadcast…")
    user_ids = await db.list_all_user_ids(exclude_banned=True)
    status_msg = await call.message.answer(f"⏳ Sending broadcast to {len(user_ids)} user(s)…")

    sent = 0
    failed = 0
    for uid in user_ids:
        for attempt in range(2):
            try:
                if payload["kind"] == "photo":
                    await bot.send_photo(
                        chat_id=uid,
                        photo=payload["photo_file_id"],
                        caption=esc(truncate_text(payload["caption"], 900)) or None,
                    )
                else:
                    await bot.send_message(
                        chat_id=uid,
                        text=esc(truncate_text(payload["text"], 3600)),
                        disable_web_page_preview=True,
                    )
                sent += 1
                break
            except TelegramRetryAfter as e:
                if attempt == 0:
                    await asyncio.sleep(float(e.retry_after) + 0.5)
                    continue
                failed += 1
            except (TelegramForbiddenError, TelegramBadRequest):
                failed += 1
                break
            except Exception:
                failed += 1
                break
        await asyncio.sleep(0.05)  # ~20 msg/sec gentle rate limit

    await safe_edit_to_text_screen(
        status_msg,
        f"✅ <b>Broadcast Complete</b>\n\n"
        f"• Sent: <b>{sent}</b>\n"
        f"• Failed / Blocked: <b>{failed}</b>\n"
        f"• Total Targeted: <b>{len(user_ids)}</b>",
        reply_markup=back_to_admin_kb(),
    )
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "BROADCAST_SENT",
            f"sent={sent} failed={failed} total={len(user_ids)}",
        )