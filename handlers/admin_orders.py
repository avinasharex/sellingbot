from __future__ import annotations

import logging
import math
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import Database
from keyboards.admin_kb import (
    admin_order_detail_kb,
    admin_orders_menu_kb,
    retry_delivery_kb,
)
from keyboards.callbacks import AdmNavCB, AdmOrdCB, VerifyCB
from keyboards.user_kb import cancel_kb, order_delivered_kb
from utils.helpers import (
    build_verification_caption,
    esc,
    safe_edit_to_text_screen,
    safe_update_admin_card,
    truncate_text,
)
from utils.logger import TelegramAuditLogger
from utils.states import AdminOrderSearchFSM, RejectOrderFSM

log = logging.getLogger("selling_bot.admin_orders")
admin_orders_router = Router(name="admin_orders")

ORDERS_PER_PAGE = 8

FLT_TO_STATUS = {
    "a": None,
    "p": "PENDING",
    "v": "APPROVED",
    "r": "REJECTED",
}

FLT_LABEL = {
    "a": "All Orders",
    "p": "Pending Orders",
    "v": "Approved Orders",
    "r": "Rejected Orders",
}


async def _send_link_to_user(
    bot: Bot,
    order: dict[str, Any],
    channel_link: str,
) -> tuple[bool, str]:
    """Attempt to deliver the stored channel link directly to the buyer."""
    if not channel_link:
        return False, "No channel link stored for this plan."

    text = (
        f"🎉 <b>Payment Verified — Access Unlocked!</b>\n\n"
        f"🧾 <b>Order ID:</b> <code>{esc(order['order_id'])}</code>\n"
        f"📦 <b>Plan:</b> {esc(truncate_text(order['plan_name'], 100))}\n"
        f"💰 <b>Amount:</b> <code>{esc(order['amount_display'])}</code>\n\n"
        f"🔗 <b>Your Channel / Access Link:</b>\n<code>{esc(channel_link)}</code>\n\n"
        f"<i>Thank you for your purchase! Keep this link safe.</i>"
    )
    try:
        await bot.send_message(
            chat_id=int(order["user_id"]),
            text=text,
            reply_markup=order_delivered_kb(channel_link),
            disable_web_page_preview=True,
        )
        return True, "Sent successfully."
    except TelegramForbiddenError:
        return False, "User has blocked the bot or never started a chat."
    except TelegramBadRequest as exc:
        return False, str(exc)
    except Exception as exc:
        log.exception("Unexpected delivery error for %s: %s", order["order_id"], exc)
        return False, str(exc)


async def _sync_all_admin_cards(
    bot: Bot,
    db: Database,
    order: dict[str, Any],
    *,
    allow_retry_button: bool = False,
) -> None:
    caption = build_verification_caption(order)
    kb = retry_delivery_kb(order["order_id"]) if allow_retry_button else None
    stored_msgs = await db.get_order_admin_messages(order["order_id"])
    for m in stored_msgs:
        await safe_update_admin_card(
            bot,
            chat_id=int(m["chat_id"]),
            message_id=int(m["message_id"]),
            has_photo=bool(m["has_photo"]),
            text=caption,
            reply_markup=kb,
        )


async def _execute_approve(
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    order_id: str,
    admin_id: int,
    admin_name: str,
) -> tuple[str, dict[str, Any] | None]:
    """Returns status code: 'approved', 'not_found', or 'already_processed'."""
    updated, order = await db.approve_order_atomic(
        order_id,
        reviewed_by=admin_id,
        reviewed_by_name=admin_name,
    )
    if order is None:
        return "not_found", None
    if not updated:
        await _sync_all_admin_cards(
            bot,
            db,
            order,
            allow_retry_button=(order["status"] == "APPROVED" and order.get("delivery_status") == "FAILED"),
        )
        return "already_processed", order

    channel_link, _from_live = await db.get_delivery_link_for_order(order)
    sent_ok, sent_note = await _send_link_to_user(bot, order, channel_link)
    delivery_status = "SENT" if sent_ok else "FAILED"
    await db.update_delivery_status(order["order_id"], delivery_status)

    order = await db.get_order(order["order_id"])
    assert order is not None

    await _sync_all_admin_cards(
        bot,
        db,
        order,
        allow_retry_button=(not sent_ok),
    )
    await audit_logger.log_order_approved(
        bot,
        db,
        order,
        delivered_link=channel_link if sent_ok else f"FAILED: {sent_note}",
    )
    await audit_logger.log_public_order_approved(bot, db, order)
    return ("approved" if sent_ok else "approved_delivery_failed"), order


async def _execute_reject(
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    order_id: str,
    admin_id: int,
    admin_name: str,
    reason: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    clean_reason = (reason or "").strip() or "Payment could not be verified."
    updated, order = await db.reject_order_atomic(
        order_id,
        reviewed_by=admin_id,
        reviewed_by_name=admin_name,
        reason=clean_reason,
    )
    if order is None:
        return "not_found", None
    if not updated:
        await _sync_all_admin_cards(bot, db, order, allow_retry_button=False)
        return "already_processed", order

    # Notify buyer politely
    support = (await db.get_setting("support_username")).strip()
    support_line = f"\nNeed help? Contact @{esc(support.lstrip('@'))}" if support else ""
    resub_hint = (
        "\n\n<i>If this was a mistake or typo, you may submit a new order (a rejected UTR can be resubmitted).</i>"
        if order["payment_method"] == "UPI"
        else "\n\n<i>If you already transferred Stars, please contact support with your proof.</i>"
    )
    try:
        await bot.send_message(
            chat_id=int(order["user_id"]),
            text=(
                f"❌ <b>Payment Not Approved</b>\n\n"
                f"🧾 <b>Order ID:</b> <code>{esc(order['order_id'])}</code>\n"
                f"📦 <b>Plan:</b> {esc(truncate_text(order['plan_name'], 100))}\n"
                f"💬 <b>Reason:</b> {esc(truncate_text(clean_reason, 350))}"
                f"{resub_hint}{support_line}"
            ),
        )
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        log.warning("Could not notify rejected user %s for %s: %s", order["user_id"], order["order_id"], exc)

    await _sync_all_admin_cards(bot, db, order, allow_retry_button=False)
    await audit_logger.log_order_rejected(bot, db, order)
    return "rejected", order


# ---------------------------------------------------------------------------
# Verification Button Handlers (from DM cards or Admin Orders view)
# ---------------------------------------------------------------------------

@admin_orders_router.callback_query(VerifyCB.filter(F.action == "app"))
async def cb_approve_order(
    call: CallbackQuery,
    callback_data: VerifyCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    if not call.from_user:
        return
    admin_name = call.from_user.full_name or str(call.from_user.id)
    outcome, order = await _execute_approve(
        bot, db, audit_logger, callback_data.order_id, call.from_user.id, admin_name
    )

    if outcome == "not_found":
        await call.answer("Order not found in database.", show_alert=True)
    elif outcome == "already_processed" and order:
        await call.answer(
            f"Already {order['status']} by {order.get('reviewed_by_name') or 'another admin'}.",
            show_alert=True,
        )
    elif outcome == "approved":
        await call.answer("✅ Approved & access link delivered!", show_alert=False)
    elif outcome == "approved_delivery_failed" and order:
        await call.answer(
            "⚠️ Approved in DB, but failed to message user! They may have blocked the bot.",
            show_alert=True,
        )


@admin_orders_router.callback_query(VerifyCB.filter(F.action == "rej"))
async def cb_reject_order_quick(
    call: CallbackQuery,
    callback_data: VerifyCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    if not call.from_user:
        return
    admin_name = call.from_user.full_name or str(call.from_user.id)
    outcome, order = await _execute_reject(
        bot,
        db,
        audit_logger,
        callback_data.order_id,
        call.from_user.id,
        admin_name,
        reason="Payment could not be verified.",
    )
    if outcome == "not_found":
        await call.answer("Order not found.", show_alert=True)
    elif outcome == "already_processed" and order:
        await call.answer(
            f"Already {order['status']} by {order.get('reviewed_by_name') or 'another admin'}.",
            show_alert=True,
        )
    else:
        await call.answer("❌ Order rejected & user notified.", show_alert=False)


@admin_orders_router.callback_query(VerifyCB.filter(F.action == "rwr"))
async def cb_reject_with_reason_start(
    call: CallbackQuery,
    callback_data: VerifyCB,
    state: FSMContext,
    db: Database,
) -> None:
    order = await db.get_order(callback_data.order_id)
    if not order:
        await call.answer("Order not found.", show_alert=True)
        return
    if order["status"] != "PENDING":
        await call.answer(
            f"Order already {order['status']} by {order.get('reviewed_by_name') or 'another admin'}.",
            show_alert=True,
        )
        return

    await call.answer()
    await state.set_state(RejectOrderFSM.waiting_for_reason)
    await state.update_data(order_id=order["order_id"])
    if call.message:
        await call.message.answer(
            f"📝 Enter the <b>rejection reason</b> for order <code>#{esc(order['order_id'])}</code>\n"
            f"(this will be sent directly to the buyer).\n\n"
            f"<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_orders_router.message(RejectOrderFSM.waiting_for_reason, F.text)
async def msg_reject_with_reason(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    if not message.from_user:
        return
    reason = truncate_text(message.text or "", 400)
    if not reason:
        await message.answer("Please enter a valid text reason, or send /cancel.")
        return

    data = await state.get_data()
    order_id = data.get("order_id")
    await state.clear()
    if not order_id:
        await message.answer("Session expired.")
        return

    outcome, order = await _execute_reject(
        bot,
        db,
        audit_logger,
        str(order_id),
        message.from_user.id,
        message.from_user.full_name or str(message.from_user.id),
        reason=reason,
    )
    if outcome == "not_found":
        await message.answer("Order not found.")
    elif outcome == "already_processed" and order:
        await message.answer(
            f"⚠️ Order <b>#{esc(order['order_id'])}</b> was already <b>{order['status']}</b> "
            f"by {esc(order.get('reviewed_by_name') or 'another admin')}."
        )
    else:
        await message.answer(
            f"❌ Order <b>#{esc(str(order_id))}</b> rejected.\n"
            f"Reason sent: <i>{esc(reason)}</i>"
        )


@admin_orders_router.callback_query(VerifyCB.filter(F.action == "rsd"))
async def cb_retry_delivery(
    call: CallbackQuery,
    callback_data: VerifyCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    order = await db.get_order(callback_data.order_id)
    if not order or order["status"] != "APPROVED":
        await call.answer("Order is not in APPROVED status.", show_alert=True)
        return

    channel_link, _ = await db.get_delivery_link_for_order(order)
    sent_ok, sent_note = await _send_link_to_user(bot, order, channel_link)
    await db.update_delivery_status(order["order_id"], "SENT" if sent_ok else "FAILED")
    order = await db.get_order(order["order_id"])
    assert order is not None

    admin_name = call.from_user.full_name if call.from_user else "Admin"
    await _sync_all_admin_cards(bot, db, order, allow_retry_button=(not sent_ok))
    await audit_logger.log_delivery_retry(bot, db, order, admin_name, sent_ok)

    if sent_ok:
        await call.answer("✅ Access link delivered successfully!", show_alert=True)
    else:
        await call.answer(f"⚠️ Still failed: {sent_note[:140]}", show_alert=True)


# ---------------------------------------------------------------------------
# Admin Orders List, Filter, Detail & Search
# ---------------------------------------------------------------------------

async def show_admin_orders_list(message: Message, db: Database, flt: str = "p", page: int = 0) -> None:
    status = FLT_TO_STATUS.get(flt)
    page = max(0, page)
    orders, total = await db.list_orders(status=status, limit=ORDERS_PER_PAGE, offset=page * ORDERS_PER_PAGE)
    total_pages = max(1, math.ceil(total / ORDERS_PER_PAGE)) if total > 0 else 1
    if page >= total_pages:
        page = total_pages - 1
        orders, total = await db.list_orders(status=status, limit=ORDERS_PER_PAGE, offset=page * ORDERS_PER_PAGE)

    title = FLT_LABEL.get(flt, "Orders")
    if total == 0:
        text = f"🧾 <b>{title}</b>\n\n<i>No orders found in this filter.</i>"
    else:
        text = f"🧾 <b>{title}</b> ({total} total)\nSelect an order to inspect or take action:"
    await safe_edit_to_text_screen(message, text, reply_markup=admin_orders_menu_kb(orders, flt, page, total_pages))


@admin_orders_router.callback_query(AdmNavCB.filter(F.section == "orders"))
async def cb_open_orders_section(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    await call.answer()
    if call.message:
        await show_admin_orders_list(call.message, db, flt="p", page=0)


@admin_orders_router.callback_query(AdmOrdCB.filter(F.action == "list"))
async def cb_admin_orders_list(call: CallbackQuery, callback_data: AdmOrdCB, db: Database) -> None:
    await call.answer()
    if not call.message:
        return
    try:
        page = int(callback_data.ref)
    except ValueError:
        page = 0
    await show_admin_orders_list(call.message, db, flt=callback_data.flt, page=page)


@admin_orders_router.callback_query(AdmOrdCB.filter(F.action == "view"))
async def cb_admin_order_view(call: CallbackQuery, callback_data: AdmOrdCB, db: Database) -> None:
    order = await db.get_order(callback_data.ref)
    if not order:
        await call.answer("Order not found.", show_alert=True)
        return
    await call.answer()
    if not call.message:
        return
    caption = build_verification_caption(order)
    kb = admin_order_detail_kb(order, flt=callback_data.flt)
    try:
        await call.message.answer_photo(
            photo=order["screenshot_file_id"],
            caption=caption,
            reply_markup=kb,
        )
    except TelegramBadRequest:
        await call.message.answer(caption, reply_markup=kb)


@admin_orders_router.callback_query(AdmOrdCB.filter(F.action == "search"))
async def cb_admin_order_search_start(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.set_state(AdminOrderSearchFSM.waiting_for_query)
    if call.message:
        await call.message.answer(
            "🔍 Send an <b>Order ID</b> (e.g. <code>ORD-1001</code>), <b>UTR</b>, "
            "<b>User ID</b>, or <b>@username</b> to search.\n"
            "<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_orders_router.message(AdminOrderSearchFSM.waiting_for_query, F.text)
async def msg_admin_order_search(message: Message, state: FSMContext, db: Database) -> None:
    query = (message.text or "").strip()
    await state.clear()
    matches = await db.search_orders(query)
    if not matches:
        await message.answer(
            f"No orders matched <code>{esc(truncate_text(query, 60))}</code>.",
            reply_markup=admin_orders_menu_kb([], "a", 0, 1),
        )
        return
    await message.answer(
        f"🔍 Found <b>{len(matches)}</b> order(s) matching <code>{esc(truncate_text(query, 60))}</code>:",
        reply_markup=admin_orders_menu_kb(matches, "a", 0, 1),
    )