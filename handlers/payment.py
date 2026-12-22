from __future__ import annotations

import logging
from typing import Any, Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import Database, DuplicateUTRError
from keyboards.admin_kb import verify_order_kb
from keyboards.callbacks import BuyCB, PayCB
from keyboards.user_kb import (
    after_submit_kb,
    cancel_kb,
    stars_note_kb,
    stars_payment_start_kb,
)
from utils.helpers import (
    build_verification_caption,
    esc,
    format_inr,
    format_stars,
    is_safe_tg_url,
    normalize_utr,
    truncate_text,
)
from utils.logger import TelegramAuditLogger
from utils.states import StarsPaymentFSM, UPIPaymentFSM

log = logging.getLogger("selling_bot.payment")
payment_router = Router(name="payment")


async def _notify_admins_new_order(
    bot: Bot,
    db: Database,
    order: dict[str, Any],
) -> None:
    admin_ids = await db.get_all_admin_ids()
    caption = f"🆕 <b>NEW ORDER FOR VERIFICATION</b>\n\n{build_verification_caption(order)}"
    kb = verify_order_kb(order["order_id"])

    for aid in admin_ids:
        try:
            sent = await bot.send_photo(
                chat_id=aid,
                photo=order["screenshot_file_id"],
                caption=caption,
                reply_markup=kb,
            )
            await db.save_order_admin_message(
                order["order_id"],
                chat_id=sent.chat.id,
                message_id=sent.message_id,
                has_photo=True,
            )
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            log.warning("Could not deliver verification photo to admin %s: %s", aid, exc)
            try:
                sent = await bot.send_message(
                    chat_id=aid,
                    text=caption + "\n\n⚠️ <i>(Screenshot could not be attached.)</i>",
                    reply_markup=kb,
                )
                await db.save_order_admin_message(
                    order["order_id"],
                    chat_id=sent.chat.id,
                    message_id=sent.message_id,
                    has_photo=False,
                )
            except Exception as inner_exc:
                log.warning("Could not deliver fallback verification card to admin %s: %s", aid, inner_exc)
        except Exception as exc:
            log.exception("Unexpected error notifying admin %s for %s: %s", aid, order["order_id"], exc)


async def _finalize_order(
    message: Message,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    state: FSMContext,
    *,
    user_id: int,
    full_name: str,
    username: Optional[str],
    plan_id: int,
    method: str,
    screenshot_file_id: str,
    utr_raw: Optional[str] = None,
    utr_normalized: Optional[str] = None,
    proof_note: Optional[str] = None,
) -> bool:
    plan = await db.get_plan(plan_id)
    if not plan or not plan["is_active"]:
        await state.clear()
        await message.answer(
            "⚠️ Sorry, this plan is no longer available. Please browse active plans via /plans."
        )
        return False

    try:
        order = await db.create_order(
            user_id=user_id,
            user_full_name=full_name,
            username=username,
            plan=plan,
            payment_method=method,
            screenshot_file_id=screenshot_file_id,
            utr_raw=utr_raw,
            utr_normalized=utr_normalized,
            proof_note=proof_note,
        )
    except DuplicateUTRError as dup:
        existing = dup.existing_order
        st = existing.get("status", "PENDING")
        oid = esc(existing.get("order_id", ""))
        await message.answer(
            f"🚫 <b>Duplicate UTR Detected</b>\n\n"
            f"This UTR (<code>{esc(utr_normalized)}</code>) is already linked to order "
            f"<b>#{oid}</b> with status <b>{esc(st)}</b>.\n\n"
            f"Please enter a different UTR / Transaction ID, or send /cancel to abort.",
            reply_markup=cancel_kb(),
        )
        return False

    # Clear FSM immediately after DB insert succeeds to avoid double submissions
    await state.clear()

    # Notify admins & Log Channel
    await _notify_admins_new_order(bot, db, order)
    await audit_logger.log_new_order(bot, db, order)
    await audit_logger.log_public_new_order(bot, db, order)

    extra_line = (
        f"🔢 <b>UTR:</b> <code>{esc(order['utr_raw'])}</code>\n"
        if method == "UPI"
        else (f"📝 <b>Note:</b> {esc(truncate_text(proof_note, 200))}\n" if proof_note else "")
    )
    await message.answer(
        f"✅ <b>Order Submitted for Verification!</b>\n\n"
        f"🧾 <b>Order ID:</b> <code>{esc(order['order_id'])}</code>\n"
        f"📦 <b>Plan:</b> {esc(truncate_text(order['plan_name'], 100))}\n"
        f"💳 <b>Method:</b> {'UPI (Manual)' if method == 'UPI' else 'Telegram Stars (Manual)'}\n"
        f"💰 <b>Amount:</b> <code>{esc(order['amount_display'])}</code>\n"
        f"{extra_line}"
        f"📊 <b>Status:</b> 🟡 PENDING REVIEW\n\n"
        f"Our team will manually verify your payment shortly and send your access link right here.",
        reply_markup=after_submit_kb(),
    )
    return True


# ---------------------------------------------------------------------------
# Entry Points: Pay via UPI / Pay via Telegram Stars
# ---------------------------------------------------------------------------

@payment_router.callback_query(BuyCB.filter())
async def cb_start_payment(
    call: CallbackQuery,
    callback_data: BuyCB,
    state: FSMContext,
    db: Database,
) -> None:
    if not call.message:
        return

    plan = await db.get_plan(callback_data.plan_id)
    if not plan or not plan["is_active"]:
        await call.answer("This plan is no longer available.", show_alert=True)
        return

    settings = await db.get_all_settings()

    if callback_data.method == "u":
        upi_id = (settings.get("upi_id") or "").strip()
        if not upi_id:
            await call.answer("UPI payments are temporarily unavailable. Try Telegram Stars or contact support.", show_alert=True)
            return

        await call.answer()
        await state.clear()
        await state.set_state(UPIPaymentFSM.waiting_for_screenshot)
        await state.update_data(plan_id=int(plan["id"]), method="UPI")

        upi_name = (settings.get("upi_name") or "").strip()
        qr_file_id = (settings.get("upi_qr_file_id") or "").strip()
        instructions = (settings.get("upi_instructions") or "").strip()

        lines = [
            f"🇮🇳 <b>UPI Payment — {esc(truncate_text(plan['name'], 80))}</b>",
            "━━━━━━━━━━━━━━━━",
            f"💰 <b>Exact Amount:</b> <code>{esc(format_inr(plan['price_inr']))}</code>",
            f"🏦 <b>UPI ID:</b> <code>{esc(truncate_text(upi_id, 100))}</code>",
        ]
        if upi_name:
            lines.append(f"🏷 <b>Payee Name:</b> {esc(truncate_text(upi_name, 80))}")
        if instructions:
            lines.extend(["", "<b>Instructions:</b>", esc(truncate_text(instructions, 380))])
        lines.extend([
            "",
            "📸 <b>Step 1 of 2:</b> Please upload your <b>payment screenshot as a Photo</b>.",
            "<i>Send /cancel anytime to abort.</i>",
        ])
        text = "\n".join(lines)

        if qr_file_id:
            try:
                await call.message.answer_photo(
                    photo=qr_file_id,
                    caption=text,
                    reply_markup=cancel_kb(),
                )
                return
            except TelegramBadRequest as exc:
                log.warning("Invalid UPI QR file_id in settings (%s); falling back to text.", exc)

        await call.message.answer(text, reply_markup=cancel_kb())
        return

    if callback_data.method == "s":
        stars_username = (settings.get("stars_username") or "").strip()
        stars_url = (settings.get("stars_profile_url") or "").strip()
        if not stars_username and not stars_url:
            await call.answer(
                "Telegram Stars payments are currently unavailable. Try UPI or contact support.",
                show_alert=True,
            )
            return

        await call.answer()
        await state.clear()
        await state.set_state(StarsPaymentFSM.waiting_for_screenshot)
        await state.update_data(plan_id=int(plan["id"]), method="STARS")

        instructions = (settings.get("stars_instructions") or "").strip()
        target_url = stars_url if is_safe_tg_url(stars_url) else (
            f"https://t.me/{stars_username.lstrip('@')}" if stars_username else None
        )

        lines = [
            f"⭐ <b>Telegram Stars Payment — {esc(truncate_text(plan['name'], 80))}</b>",
            "━━━━━━━━━━━━━━━━",
            f"💰 <b>Exact Stars Required:</b> <code>{esc(format_stars(plan['price_stars']))}</code>",
        ]
        if stars_username:
            lines.append(f"👤 <b>Send Stars to:</b> {esc('@' + stars_username.lstrip('@'))}")
        if stars_url:
            lines.append(f"🔗 <b>Link / Post:</b> <code>{esc(truncate_text(stars_url, 180))}</code>")
        lines.append("")
        lines.append("⚠️ <i>Send Stars directly to the admin's personal Telegram account above (manual transfer).</i>")
        if instructions:
            lines.extend(["", "<b>Instructions:</b>", esc(truncate_text(instructions, 380))])
        lines.extend([
            "",
            "📸 <b>Step 1 of 2:</b> After sending Stars, upload your <b>screenshot proof as a Photo</b>.",
            "<i>Send /cancel anytime to abort.</i>",
        ])

        await call.message.answer(
            "\n".join(lines),
            reply_markup=stars_payment_start_kb(target_url),
            disable_web_page_preview=True,
        )
        return

    await call.answer("Unsupported payment method.", show_alert=True)


# ---------------------------------------------------------------------------
# Manual UPI FSM Steps
# ---------------------------------------------------------------------------

@payment_router.message(UPIPaymentFSM.waiting_for_screenshot, F.photo)
async def upi_receive_screenshot(message: Message, state: FSMContext) -> None:
    photo_file_id = message.photo[-1].file_id  # highest resolution
    await state.update_data(screenshot_file_id=photo_file_id)
    await state.set_state(UPIPaymentFSM.waiting_for_utr)
    await message.answer(
        "✅ Screenshot received!\n\n"
        "🔢 <b>Step 2 of 2:</b> Please enter your <b>UTR / Transaction ID</b> "
        "(e.g., 12-digit UPI Ref No. shown in your payment app).\n"
        "<i>Send /cancel to abort.</i>",
        reply_markup=cancel_kb(),
    )


@payment_router.message(UPIPaymentFSM.waiting_for_screenshot)
async def upi_invalid_screenshot(message: Message) -> None:
    await message.answer(
        "⚠️ Please send your UPI payment screenshot as a <b>Photo</b> "
        "(compressed image, not a file/document/video/text).\n"
        "Or send /cancel to abort.",
        reply_markup=cancel_kb(),
    )


@payment_router.message(UPIPaymentFSM.waiting_for_utr, F.text)
async def upi_receive_utr(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    raw = (message.text or "").strip()
    utr_norm = normalize_utr(raw)
    if not utr_norm:
        await message.answer(
            "⚠️ <b>Invalid UTR / Transaction ID format.</b>\n"
            "Please enter 8–50 letters/digits (e.g., <code>435612345678</code>), "
            "or send /cancel to abort.",
            reply_markup=cancel_kb(),
        )
        return

    existing = await db.find_active_order_by_utr(utr_norm)
    if existing:
        st = existing["status"]
        oid = esc(existing["order_id"])
        status_note = (
            "is currently <b>under review</b>"
            if st == "PENDING"
            else "has already been <b>approved</b>"
        )
        await message.answer(
            f"🚫 <b>Duplicate UTR Blocked</b>\n\n"
            f"UTR <code>{esc(utr_norm)}</code> is already linked to order <b>#{oid}</b> "
            f"which {status_note}.\n\n"
            f"Please enter a different UTR, or contact support if you believe this is a mistake.",
            reply_markup=cancel_kb(),
        )
        return

    data = await state.get_data()
    plan_id = data.get("plan_id")
    screenshot_file_id = data.get("screenshot_file_id")
    if not plan_id or not screenshot_file_id or not message.from_user:
        await state.clear()
        await message.answer("Session expired. Please start again from /plans.")
        return

    await _finalize_order(
        message,
        bot,
        db,
        audit_logger,
        state,
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
        plan_id=int(plan_id),
        method="UPI",
        screenshot_file_id=str(screenshot_file_id),
        utr_raw=raw.strip(),
        utr_normalized=utr_norm,
    )


@payment_router.message(UPIPaymentFSM.waiting_for_utr)
async def upi_invalid_utr_type(message: Message) -> None:
    await message.answer(
        "⚠️ Please type your <b>UTR / Transaction ID</b> as a text message (or send /cancel).",
        reply_markup=cancel_kb(),
    )


# ---------------------------------------------------------------------------
# Manual Telegram Stars FSM Steps
# ---------------------------------------------------------------------------

@payment_router.message(StarsPaymentFSM.waiting_for_screenshot, F.photo)
async def stars_receive_screenshot(message: Message, state: FSMContext) -> None:
    photo_file_id = message.photo[-1].file_id
    await state.update_data(screenshot_file_id=photo_file_id)
    await state.set_state(StarsPaymentFSM.waiting_for_note)
    await message.answer(
        "✅ Stars screenshot received!\n\n"
        "📝 <b>Step 2 of 2 (Optional):</b> Send a short note or the sender <code>@username</code> "
        "(helpful if you sent Stars from a different account).\n\n"
        "Or tap <b>Skip Note &amp; Submit Order</b> below.",
        reply_markup=stars_note_kb(),
    )


@payment_router.message(StarsPaymentFSM.waiting_for_screenshot)
async def stars_invalid_screenshot(message: Message) -> None:
    await message.answer(
        "⚠️ Please upload your Stars transfer proof as a <b>Photo</b> "
        "(not a document/video/text), or send /cancel to abort.",
        reply_markup=cancel_kb(),
    )


@payment_router.callback_query(StarsPaymentFSM.waiting_for_note, PayCB.filter(F.action == "skip_note"))
async def stars_skip_note(
    call: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    await call.answer()
    if not call.message or not call.from_user:
        return
    data = await state.get_data()
    plan_id = data.get("plan_id")
    screenshot_file_id = data.get("screenshot_file_id")
    if not plan_id or not screenshot_file_id:
        await state.clear()
        await call.message.answer("Session expired or already submitted. Check /orders.")
        return

    await _finalize_order(
        call.message,
        bot,
        db,
        audit_logger,
        state,
        user_id=call.from_user.id,
        full_name=call.from_user.full_name,
        username=call.from_user.username,
        plan_id=int(plan_id),
        method="STARS",
        screenshot_file_id=str(screenshot_file_id),
        proof_note=None,
    )


@payment_router.message(StarsPaymentFSM.waiting_for_note, F.text)
async def stars_receive_note(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
) -> None:
    note = truncate_text(message.text or "", 300)
    data = await state.get_data()
    plan_id = data.get("plan_id")
    screenshot_file_id = data.get("screenshot_file_id")
    if not plan_id or not screenshot_file_id or not message.from_user:
        await state.clear()
        await message.answer("Session expired. Please start again from /plans.")
        return

    await _finalize_order(
        message,
        bot,
        db,
        audit_logger,
        state,
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
        plan_id=int(plan_id),
        method="STARS",
        screenshot_file_id=str(screenshot_file_id),
        proof_note=note,
    )


@payment_router.message(StarsPaymentFSM.waiting_for_note)
async def stars_invalid_note(message: Message) -> None:
    await message.answer(
        "⚠️ Please send a short <b>text note</b>, tap <b>Skip Note &amp; Submit Order</b>, or send /cancel.",
        reply_markup=stars_note_kb(),
    )