from __future__ import annotations

import math
from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import Config
from database.db import Database
from keyboards.callbacks import MyOrderCB, NavCB, PlanOpenCB
from keyboards.user_kb import (
    help_kb,
    main_menu_kb,
    my_order_detail_kb,
    my_orders_list_kb,
    plan_detail_kb,
    plans_list_kb,
)
from utils.helpers import (
    build_plan_caption,
    delivery_badge,
    esc,
    format_ist_display,
    render_template_safely,
    safe_edit_photo_card,
    safe_edit_to_text_screen,
    status_badge,
    truncate_text,
)

user_router = Router(name="user")

ORDERS_PER_PAGE = 6


async def _send_home(
    target: Message,
    db: Database,
    config: Config,
    first_name: str,
    full_name: str,
    *,
    is_admin: bool,
    edit: bool = False,
) -> None:
    tpl = await db.get_setting("welcome_message")
    text = render_template_safely(
        tpl,
        first_name=first_name,
        full_name=full_name,
        bot_name=config.bot_name,
    )
    public_log_url = (await db.get_setting("public_log_channel_url")).strip() or None
    kb = main_menu_kb(is_admin=is_admin, public_log_url=public_log_url)
    if edit:
        await safe_edit_to_text_screen(target, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


async def _show_plans_list(
    message: Message,
    db: Database,
    *,
    edit: bool = False,
) -> None:
    plans = await db.list_plans(active_only=True)
    if not plans:
        txt = (
            "📭 <b>No Plans Available Right Now</b>\n\n"
            "Please check back soon or contact support for assistance."
        )
        kb = help_kb(await db.get_setting("support_username"))
        if edit:
            await safe_edit_to_text_screen(message, txt, reply_markup=kb)
        else:
            await message.answer(txt, reply_markup=kb)
        return

    text = (
        "📋 <b>Available Plans</b>\n\n"
        "Tap any plan below to view full details:"
    )
    kb = plans_list_kb(plans)
    if edit:
        await safe_edit_to_text_screen(message, text, reply_markup=kb)
    else:
        await message.answer(text, reply_markup=kb)


async def _show_plan_detail(
    message: Message,
    db: Database,
    plan_id: int,
    *,
    edit: bool = False,
) -> bool:
    plan = await db.get_plan(plan_id)
    if not plan or not plan["is_active"]:
        return False

    caption = build_plan_caption(plan)
    kb = plan_detail_kb(plan)
    if edit:
        await safe_edit_photo_card(message, plan["photo_file_id"], caption, reply_markup=kb)
    else:
        await message.answer_photo(photo=plan["photo_file_id"], caption=caption, reply_markup=kb)
    return True


async def _show_my_orders_page(
    message: Message,
    db: Database,
    user_id: int,
    page: int,
    *,
    edit: bool = False,
) -> None:
    page = max(0, page)
    orders, total = await db.get_user_orders(user_id, limit=ORDERS_PER_PAGE, offset=page * ORDERS_PER_PAGE)
    if total == 0:
        text = (
            "📦 <b>My Orders</b>\n\n"
            "You haven't placed any orders yet.\n"
            "Tap <b>View Plans</b> to get started!"
        )
        kb = help_kb(await db.get_setting("support_username"))
        if edit:
            await safe_edit_to_text_screen(message, text, reply_markup=kb)
        else:
            await message.answer(text, reply_markup=kb)
        return

    total_pages = max(1, math.ceil(total / ORDERS_PER_PAGE))
    if page >= total_pages:
        page = total_pages - 1
        orders, total = await db.get_user_orders(user_id, limit=ORDERS_PER_PAGE, offset=page * ORDERS_PER_PAGE)

    text = (
        f"📦 <b>My Orders</b> ({total} total)\n"
        "Tap any order below to view details and access status:"
    )
    kb = my_orders_list_kb(orders, page, total_pages)
    if edit:
        await safe_edit_to_text_screen(message, text, reply_markup=kb)
    else:
        await message.answer(text, reply_markup=kb)


@user_router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    db: Database,
    config: Config,
    is_admin: bool = False,
) -> None:
    await state.clear()
    if command.args:
        arg = command.args.strip().lower()
        if arg in {"plans", "buy", "shop"}:
            await _show_plans_list(message, db, edit=False)
            return
        if arg.startswith("plan_") and arg[5:].isdigit():
            opened = await _show_plan_detail(message, db, int(arg[5:]), edit=False)
            if opened:
                return
            await _show_plans_list(message, db, edit=False)
            return

    user = message.from_user
    first_name = user.first_name if user else "there"
    full_name = user.full_name if user else "there"
    await _send_home(message, db, config, first_name, full_name, is_admin=is_admin, edit=False)


@user_router.message(Command("plans"))
async def cmd_plans(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    await _show_plans_list(message, db, edit=False)


@user_router.message(Command("orders"))
async def cmd_orders(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    if message.from_user:
        await _show_my_orders_page(message, db, message.from_user.id, 0, edit=False)


@user_router.message(Command("help"))
async def cmd_help(message: Message, state: FSMContext, db: Database, config: Config) -> None:
    await state.clear()
    tpl = await db.get_setting("help_message")
    support = (await db.get_setting("support_username")).strip()
    first = message.from_user.first_name if message.from_user else "there"
    full = message.from_user.full_name if message.from_user else "there"
    text = render_template_safely(tpl, first_name=first, full_name=full, bot_name=config.bot_name)
    if support:
        text += f"\n\n💬 <b>Support:</b> @{esc(support.lstrip('@'))}"
    await message.answer(text, reply_markup=help_kb(support))


@user_router.callback_query(NavCB.filter(F.action == "home"))
async def cb_home(
    call: CallbackQuery,
    state: FSMContext,
    db: Database,
    config: Config,
    is_admin: bool = False,
) -> None:
    await state.clear()
    await call.answer()
    if call.message and call.from_user:
        await _send_home(
            call.message,
            db,
            config,
            call.from_user.first_name,
            call.from_user.full_name,
            is_admin=is_admin,
            edit=True,
        )


@user_router.callback_query(NavCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    await call.answer()
    if call.message:
        await _show_plans_list(call.message, db, edit=True)


@user_router.callback_query(PlanOpenCB.filter())
async def cb_plan_open(call: CallbackQuery, callback_data: PlanOpenCB, db: Database) -> None:
    if not call.message:
        return
    # If tapped from the vertical text menu, replace it in place (edit=True).
    # If tapped from a broadcast photo message, open a new card so the broadcast stays intact.
    is_from_photo = bool(call.message.photo)
    opened = await _show_plan_detail(
        call.message,
        db,
        callback_data.plan_id,
        edit=not is_from_photo,
    )
    if not opened:
        await call.answer("This plan is no longer available.", show_alert=True)
        if not is_from_photo:
            await _show_plans_list(call.message, db, edit=True)
        return
    await call.answer()


@user_router.callback_query(NavCB.filter(F.action == "help"))
async def cb_help(call: CallbackQuery, db: Database, config: Config) -> None:
    await call.answer()
    if not call.message or not call.from_user:
        return
    tpl = await db.get_setting("help_message")
    support = (await db.get_setting("support_username")).strip()
    text = render_template_safely(
        tpl,
        first_name=call.from_user.first_name,
        full_name=call.from_user.full_name,
        bot_name=config.bot_name,
    )
    if support:
        text += f"\n\n💬 <b>Support:</b> @{esc(support.lstrip('@'))}"
    await safe_edit_to_text_screen(call.message, text, reply_markup=help_kb(support))


@user_router.callback_query(MyOrderCB.filter(F.action == "list"))
async def cb_my_orders_list(call: CallbackQuery, callback_data: MyOrderCB, db: Database) -> None:
    await call.answer()
    if not call.message or not call.from_user:
        return
    try:
        page = int(callback_data.ref)
    except ValueError:
        page = 0
    await _show_my_orders_page(call.message, db, call.from_user.id, page, edit=True)


@user_router.callback_query(MyOrderCB.filter(F.action == "view"))
async def cb_my_order_detail(call: CallbackQuery, callback_data: MyOrderCB, db: Database) -> None:
    if not call.message or not call.from_user:
        return
    order = await db.get_order(callback_data.ref)
    if not order or int(order["user_id"]) != call.from_user.id:
        await call.answer("Order not found.", show_alert=True)
        return
    await call.answer()

    channel_link: Optional[str] = None
    lines = [
        f"🧾 <b>Order #{esc(order['order_id'])}</b>",
        "━━━━━━━━━━━━━━━━",
        f"📦 <b>Plan:</b> {esc(truncate_text(order['plan_name'], 100))}",
        f"💳 <b>Method:</b> {'UPI (Manual)' if order['payment_method'] == 'UPI' else 'Telegram Stars (Manual)'}",
        f"💰 <b>Amount:</b> <code>{esc(order['amount_display'])}</code>",
        f"📊 <b>Status:</b> {status_badge(order['status'])}",
    ]
    if order["payment_method"] == "UPI":
        lines.append(f"🔢 <b>UTR:</b> <code>{esc(order.get('utr_raw') or order.get('utr_normalized') or 'N/A')}</code>")
    elif order.get("proof_note"):
        lines.append(f"📝 <b>Note:</b> {esc(truncate_text(order['proof_note'], 220))}")

    lines.append(f"🕒 <b>Submitted:</b> {format_ist_display(order.get('created_at'))}")

    if order["status"] == "APPROVED":
        channel_link, _ = await db.get_delivery_link_for_order(order)
        lines.append(f"⏱ <b>Approved:</b> {format_ist_display(order.get('reviewed_at'))}")
        lines.append(f"📬 <b>Delivery:</b> {delivery_badge(order.get('delivery_status', 'PENDING'))}")
        if channel_link:
            lines.append("")
            lines.append(f"🔗 <b>Access Link:</b>\n<code>{esc(channel_link)}</code>")
    elif order["status"] == "REJECTED":
        lines.append(f"⏱ <b>Reviewed:</b> {format_ist_display(order.get('reviewed_at'))}")
        if order.get("reject_reason"):
            lines.append(f"💬 <b>Reason:</b> {esc(truncate_text(order['reject_reason'], 300))}")
        if order["payment_method"] == "UPI":
            lines.append("\n<i>Note: You may submit a fresh order if you need to re-upload proof or correct your UTR.</i>")
    else:
        lines.append("\n⏳ <i>Your payment is currently under manual review. You'll receive a message here once verified.</i>")

    await safe_edit_to_text_screen(
        call.message,
        "\n".join(lines),
        reply_markup=my_order_detail_kb(channel_link),
    )