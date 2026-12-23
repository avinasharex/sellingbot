from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import Database
from keyboards.admin_kb import (
    admin_plan_delete_confirm_kb,
    admin_plan_detail_kb,
    admin_plans_list_kb,
)
from keyboards.callbacks import AdmNavCB, AdmPlanCB
from keyboards.user_kb import cancel_kb, new_plan_broadcast_kb
from utils.helpers import (
    esc,
    format_inr,
    format_stars,
    is_safe_tg_url,
    parse_positive_inr,
    parse_positive_int,
    safe_edit_photo_card,
    safe_edit_to_text_screen,
    truncate_text,
)
from utils.logger import TelegramAuditLogger
from utils.states import AdminAddPlanFSM, AdminEditPlanFSM

log = logging.getLogger("selling_bot.admin_plans")
admin_plans_router = Router(name="admin_plans")

# Keep strong references to background broadcast tasks so GC cannot cancel them mid-send
_bg_tasks: set[asyncio.Task[None]] = set()

EDIT_FIELD_MAP = {
    "en": ("name", "Plan Name"),
    "ed": ("description", "Plan Description (send '-' to clear)"),
    "ep": ("photo_file_id", "Plan Photo (upload a Photo)"),
    "ei": ("price_inr", "Price in INR (e.g. 499 or 499.50)"),
    "es": ("price_stars", "Price in Telegram Stars (whole integer, e.g. 250)"),
    "el": ("channel_link", "Stored Channel / Invite Link (https://t.me/...)"),
}


def _build_new_plan_broadcast_caption(plan: dict[str, Any]) -> str:
    """Build an HTML-safe announcement caption for a newly added plan."""
    name = esc(truncate_text(plan["name"], 120))
    desc_raw = (plan.get("description") or "").strip()
    lines = [
        "🆕 <b>NEW PLAN AVAILABLE!</b>",
        "",
        f"📦 <b>{name}</b>",
    ]
    if desc_raw:
        lines.append("")
        lines.append(esc(truncate_text(desc_raw, 480)))
    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━",
        f"🇮🇳 <b>UPI Price:</b> <code>{esc(format_inr(plan['price_inr']))}</code>",
        f"⭐ <b>Telegram Stars:</b> <code>{esc(format_stars(plan['price_stars']))}</code>",
    ])
    return "\n".join(lines)


async def _broadcast_new_plan(
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    plan: dict[str, Any],
    *,
    notify_chat_id: int,
    admin_id: int,
    admin_name: str,
) -> None:
    """Send a newly created plan to all non-banned users with gentle rate limiting."""
    user_ids = await db.list_all_user_ids(exclude_banned=True)
    if not user_ids:
        try:
            await bot.send_message(
                chat_id=notify_chat_id,
                text="📢 <b>New Plan Broadcast:</b> No active users to notify yet.",
            )
        except Exception:
            pass
        return

    caption = _build_new_plan_broadcast_caption(plan)
    kb = new_plan_broadcast_kb(int(plan["id"]))
    photo_id = str(plan["photo_file_id"])

    sent = 0
    failed = 0
    for uid in user_ids:
        delivered = False
        for attempt in range(2):
            try:
                await bot.send_photo(
                    chat_id=uid,
                    photo=photo_id,
                    caption=caption,
                    reply_markup=kb,
                )
                delivered = True
                break
            except TelegramRetryAfter as e:
                if attempt == 0:
                    await asyncio.sleep(float(e.retry_after) + 0.5)
                    continue
                break
            except TelegramBadRequest as exc:
                # Fallback to text message if photo delivery fails (e.g., caption/media issue)
                log.warning("New-plan photo broadcast failed for %s (%s); trying text.", uid, exc)
                try:
                    await bot.send_message(
                        chat_id=uid,
                        text=caption,
                        reply_markup=kb,
                        disable_web_page_preview=True,
                    )
                    delivered = True
                except Exception:
                    pass
                break
            except TelegramForbiddenError:
                break
            except Exception as exc:
                log.warning("New-plan broadcast error for %s: %s", uid, exc)
                break

        if delivered:
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)  # ~20 msg/sec gentle rate limit

    try:
        await bot.send_message(
            chat_id=notify_chat_id,
            text=(
                f"📢 <b>New Plan Broadcast Complete</b>\n"
                f"📦 <b>Plan:</b> {esc(truncate_text(plan['name'], 80))}\n\n"
                f"• Sent: <b>{sent}</b>\n"
                f"• Failed / Blocked: <b>{failed}</b>\n"
                f"• Total Users: <b>{len(user_ids)}</b>"
            ),
        )
    except Exception as exc:
        log.warning("Could not send broadcast summary to admin %s: %s", notify_chat_id, exc)

    await audit_logger.log_admin_action(
        bot,
        db,
        admin_id,
        admin_name,
        "PLAN_BROADCAST_SENT",
        f"plan_id={plan['id']} name={plan['name']} sent={sent} failed={failed} total={len(user_ids)}",
    )


async def _show_plans_list(message: Message, db: Database) -> None:
    plans = await db.list_plans(active_only=False)
    text = (
        f"📦 <b>Manage Plans</b> ({len(plans)} total)\n\n"
        "🟢 Active • ⚫ Hidden\n"
        "Tap a plan to edit, toggle, reorder, or delete."
    )
    await safe_edit_to_text_screen(message, text, reply_markup=admin_plans_list_kb(plans))


async def _show_plan_detail(message: Message, db: Database, plan_id: int, *, edit: bool = True) -> None:
    plan = await db.get_plan(plan_id)
    if not plan:
        await _show_plans_list(message, db)
        return
    status_str = "🟢 Active (visible to buyers)" if plan["is_active"] else "⚫ Hidden (inactive)"
    desc = esc(truncate_text(plan["description"], 350)) if plan["description"] else "<i>None</i>"
    caption = (
        f"📦 <b>{esc(truncate_text(plan['name'], 100))}</b> (ID: <code>{plan['id']}</code>)\n"
        "━━━━━━━━━━━━━━━━\n"
        f"<b>Status:</b> {status_str}\n"
        f"<b>Description:</b> {desc}\n"
        f"<b>INR Price:</b> <code>{esc(format_inr(plan['price_inr']))}</code>\n"
        f"<b>Stars Price:</b> <code>{esc(format_stars(plan['price_stars']))}</code>\n"
        f"<b>Stored Link:</b> <code>{esc(truncate_text(plan['channel_link'], 180))}</code>"
    )
    kb = admin_plan_detail_kb(int(plan["id"]), bool(plan["is_active"]))
    if edit:
        await safe_edit_photo_card(message, plan["photo_file_id"], caption, reply_markup=kb)
    else:
        await message.answer_photo(photo=plan["photo_file_id"], caption=caption, reply_markup=kb)


@admin_plans_router.callback_query(AdmNavCB.filter(F.section == "plans"))
@admin_plans_router.callback_query(AdmPlanCB.filter(F.action == "list"))
async def cb_plans_list(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    await call.answer()
    if call.message:
        await _show_plans_list(call.message, db)


@admin_plans_router.callback_query(AdmPlanCB.filter(F.action == "view"))
async def cb_plan_view(call: CallbackQuery, callback_data: AdmPlanCB, db: Database) -> None:
    await call.answer()
    if call.message:
        await _show_plan_detail(call.message, db, callback_data.plan_id)


@admin_plans_router.callback_query(AdmPlanCB.filter(F.action == "tog"))
async def cb_plan_toggle(
    call: CallbackQuery,
    callback_data: AdmPlanCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    new_state = await db.toggle_plan_active(callback_data.plan_id)
    if new_state is None:
        await call.answer("Plan not found.", show_alert=True)
        return
    await call.answer("Activated!" if new_state else "Hidden!")
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "PLAN_TOGGLED",
            f"plan_id={callback_data.plan_id} active={new_state}",
        )
    if call.message:
        await _show_plan_detail(call.message, db, callback_data.plan_id)


@admin_plans_router.callback_query(AdmPlanCB.filter(F.action.in_({"up", "dn"})))
async def cb_plan_move(call: CallbackQuery, callback_data: AdmPlanCB, db: Database) -> None:
    direction = "up" if callback_data.action == "up" else "down"
    moved = await db.move_plan_order(callback_data.plan_id, direction)
    await call.answer("Reordered!" if moved else "Already at boundary.")
    if moved and call.message:
        await _show_plan_detail(call.message, db, callback_data.plan_id)


@admin_plans_router.callback_query(AdmPlanCB.filter(F.action == "del"))
async def cb_plan_delete_prompt(call: CallbackQuery, callback_data: AdmPlanCB, db: Database) -> None:
    plan = await db.get_plan(callback_data.plan_id)
    if not plan:
        await call.answer("Plan not found.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await safe_edit_to_text_screen(
            call.message,
            f"🗑 <b>Delete Plan?</b>\n\n"
            f"Are you sure you want to delete <b>{esc(plan['name'])}</b>?\n"
            f"<i>Historical orders remain safe in the database.</i>",
            reply_markup=admin_plan_delete_confirm_kb(callback_data.plan_id),
        )


@admin_plans_router.callback_query(AdmPlanCB.filter(F.action == "delok"))
async def cb_plan_delete_confirm(
    call: CallbackQuery,
    callback_data: AdmPlanCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    plan = await db.get_plan(callback_data.plan_id)
    deleted = await db.delete_plan(callback_data.plan_id)
    if not deleted:
        await call.answer("Plan not found.", show_alert=True)
        return
    await call.answer("Plan deleted.")
    if call.from_user and plan:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "PLAN_DELETED",
            f"plan_id={plan['id']} name={plan['name']}",
        )
    if call.message:
        await _show_plans_list(call.message, db)


# ---------------------------------------------------------------------------
# Add Plan Wizard FSM (+ Automatic Broadcast to All Active Users)
# ---------------------------------------------------------------------------

@admin_plans_router.callback_query(AdmPlanCB.filter(F.action == "add"))
async def cb_add_plan_start(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.clear()
    await state.set_state(AdminAddPlanFSM.name)
    if call.message:
        await call.message.answer(
            "➕ <b>Add New Plan (Step 1/6)</b>\n\nEnter the <b>Plan Name</b> (e.g., <code>VIP Monthly Access</code>):\n"
            "<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_plans_router.message(AdminAddPlanFSM.name, F.text)
async def add_plan_name(message: Message, state: FSMContext) -> None:
    name = truncate_text(message.text or "", 100)
    if len(name) < 2:
        await message.answer("Plan name must be at least 2 characters.")
        return
    await state.update_data(name=name)
    await state.set_state(AdminAddPlanFSM.description)
    await message.answer(
        "📝 <b>Step 2/6:</b> Enter the <b>Plan Description</b> (optional).\n"
        "Send <code>-</code> to leave blank.",
        reply_markup=cancel_kb(),
    )


@admin_plans_router.message(AdminAddPlanFSM.description, F.text)
async def add_plan_desc(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    desc = "" if raw == "-" else truncate_text(raw, 650)
    await state.update_data(description=desc)
    await state.set_state(AdminAddPlanFSM.photo)
    await message.answer(
        "🖼 <b>Step 3/6:</b> Upload the <b>Plan Cover Photo</b> (as a Photo, not a file).",
        reply_markup=cancel_kb(),
    )


@admin_plans_router.message(AdminAddPlanFSM.photo, F.photo)
async def add_plan_photo(message: Message, state: FSMContext) -> None:
    await state.update_data(photo_file_id=message.photo[-1].file_id)
    await state.set_state(AdminAddPlanFSM.price_inr)
    await message.answer(
        "🇮🇳 <b>Step 4/6:</b> Enter the <b>Price in INR (₹)</b> (numbers only, e.g. <code>499</code> or <code>299.50</code>):",
        reply_markup=cancel_kb(),
    )


@admin_plans_router.message(AdminAddPlanFSM.photo)
async def add_plan_photo_invalid(message: Message) -> None:
    await message.answer("⚠️ Please send a valid <b>Photo</b> for the plan cover.", reply_markup=cancel_kb())


@admin_plans_router.message(AdminAddPlanFSM.price_inr, F.text)
async def add_plan_inr(message: Message, state: FSMContext) -> None:
    val = parse_positive_inr(message.text or "")
    if val is None:
        await message.answer("⚠️ Enter a valid positive INR amount (e.g. <code>499</code>).")
        return
    await state.update_data(price_inr=val)
    await state.set_state(AdminAddPlanFSM.price_stars)
    await message.answer(
        "⭐ <b>Step 5/6:</b> Enter the <b>Price in Telegram Stars</b> (whole integer, e.g. <code>250</code>):",
        reply_markup=cancel_kb(),
    )


@admin_plans_router.message(AdminAddPlanFSM.price_stars, F.text)
async def add_plan_stars(message: Message, state: FSMContext) -> None:
    val = parse_positive_int(message.text or "", min_val=1, max_val=1_000_000)
    if val is None:
        await message.answer("⚠️ Enter a valid whole number of Stars (e.g. <code>250</code>).")
        return
    await state.update_data(price_stars=val)
    await state.set_state(AdminAddPlanFSM.channel_link)
    await message.answer(
        "🔗 <b>Step 6/6:</b> Enter the <b>Stored Channel / Invite Link</b> that will be sent to users upon approval\n"
        "(e.g. <code>https://t.me/+AbCdEfGhIjKlMnOp</code>):",
        reply_markup=cancel_kb(),
    )


@admin_plans_router.message(AdminAddPlanFSM.channel_link, F.text)
async def add_plan_link(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    link = (message.text or "").strip()
    if not link or len(link) > 500:
        await message.answer("⚠️ Enter a valid non-empty link (up to 500 chars).")
        return
    warn = "" if is_safe_tg_url(link) else "\n⚠️ <i>Note: Link doesn't start with https:// or tg:// — it will be delivered as plain text.</i>"

    data = await state.get_data()
    await state.clear()

    plan_id = await db.create_plan(
        name=data["name"],
        description=data["description"],
        photo_file_id=data["photo_file_id"],
        price_inr=data["price_inr"],
        price_stars=data["price_stars"],
        channel_link=link,
        is_active=True,
    )
    admin_id = message.from_user.id if message.from_user else 0
    admin_name = message.from_user.full_name if message.from_user else "Admin"

    if message.from_user:
        await audit_logger.log_admin_action(
            bot, db, admin_id, admin_name,
            "PLAN_CREATED",
            f"plan_id={plan_id} name={data['name']} inr={data['price_inr']} stars={data['price_stars']}",
        )

    plan = await db.get_plan(plan_id)
    await message.answer(
        f"✅ <b>Plan Created!</b> (ID: <code>{plan_id}</code>){warn}\n"
        f"📢 <i>Auto-broadcast to all active users started in the background…</i>"
    )
    await _show_plan_detail(message, db, plan_id, edit=False)

    if plan is not None:
        task = asyncio.create_task(
            _broadcast_new_plan(
                bot,
                db,
                audit_logger,
                plan,
                notify_chat_id=message.chat.id,
                admin_id=admin_id,
                admin_name=admin_name,
            )
        )
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)


# ---------------------------------------------------------------------------
# Edit Single Plan Field FSM
# ---------------------------------------------------------------------------

@admin_plans_router.callback_query(AdmPlanCB.filter(F.action.in_(set(EDIT_FIELD_MAP.keys()))))
async def cb_edit_plan_field_start(call: CallbackQuery, callback_data: AdmPlanCB, state: FSMContext, db: Database) -> None:
    plan = await db.get_plan(callback_data.plan_id)
    if not plan:
        await call.answer("Plan not found.", show_alert=True)
        return
    field, label = EDIT_FIELD_MAP[callback_data.action]
    await call.answer()
    await state.set_state(AdminEditPlanFSM.waiting_for_value)
    await state.update_data(plan_id=callback_data.plan_id, field=field, label=label)
    if call.message:
        await call.message.answer(
            f"✏️ Editing <b>{esc(label)}</b> for <b>{esc(plan['name'])}</b>.\n\n"
            f"Send the new value below, or /cancel to abort.",
            reply_markup=cancel_kb(),
        )


@admin_plans_router.message(AdminEditPlanFSM.waiting_for_value)
async def msg_edit_plan_field_value(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    data = await state.get_data()
    plan_id = int(data["plan_id"])
    field = str(data["field"])
    label = str(data["label"])

    new_val: object
    if field == "photo_file_id":
        if not message.photo:
            await message.answer("⚠️ Please upload a <b>Photo</b>, or send /cancel.")
            return
        new_val = message.photo[-1].file_id
    else:
        if not message.text:
            await message.answer("⚠️ Please send a text value, or send /cancel.")
            return
        raw = message.text.strip()
        if field == "name":
            val = truncate_text(raw, 100)
            if len(val) < 2:
                await message.answer("Plan name must be at least 2 characters.")
                return
            new_val = val
        elif field == "description":
            new_val = "" if raw == "-" else truncate_text(raw, 650)
        elif field == "price_inr":
            parsed = parse_positive_inr(raw)
            if parsed is None:
                await message.answer("⚠️ Enter a valid positive INR amount.")
                return
            new_val = parsed
        elif field == "price_stars":
            parsed_i = parse_positive_int(raw, min_val=1, max_val=1_000_000)
            if parsed_i is None:
                await message.answer("⚠️ Enter a valid whole integer for Stars.")
                return
            new_val = parsed_i
        elif field == "channel_link":
            if not raw or len(raw) > 500:
                await message.answer("⚠️ Enter a valid non-empty link.")
                return
            new_val = raw
        else:
            await state.clear()
            return

    await db.update_plan_field(plan_id, field, new_val)
    await state.clear()

    if message.from_user:
        await audit_logger.log_admin_action(
            bot, db, message.from_user.id, message.from_user.full_name,
            "PLAN_UPDATED",
            f"plan_id={plan_id} field={field}",
        )
    await message.answer(f"✅ Updated <b>{esc(label)}</b>!")
    await _show_plan_detail(message, db, plan_id, edit=False)