from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ErrorEvent, Message

from config import Config
from database.db import Database
from keyboards.callbacks import ForceSubCB, NavCB, PayCB
from keyboards.user_kb import force_sub_kb, main_menu_kb
from middlewares.force_sub import get_missing_force_sub_channels
from utils.helpers import format_force_sub_prompt, render_template_safely, safe_edit_to_text_screen
from utils.logger import TelegramAuditLogger

log = logging.getLogger("selling_bot.common")

common_router = Router(name="common")
fallback_router = Router(name="fallback")


@common_router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, is_admin: bool = False) -> None:
    current = await state.get_state()
    if current is None:
        await message.answer(
            "Nothing to cancel right now. Use the menu below:",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )
        return
    await state.clear()
    await message.answer(
        "❌ <b>Action cancelled.</b>\nYou can start again anytime from the menu below.",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )


@common_router.callback_query(PayCB.filter(F.action == "cancel"))
async def cb_cancel_flow(call: CallbackQuery, state: FSMContext, is_admin: bool = False) -> None:
    await state.clear()
    await call.answer("Cancelled")
    if call.message:
        await call.message.answer(
            "❌ <b>Action cancelled.</b>\nChoose an option below:",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )


@common_router.callback_query(NavCB.filter(F.action == "noop"))
async def cb_noop(call: CallbackQuery) -> None:
    await call.answer()


@common_router.callback_query(NavCB.filter(F.action == "cancel"))
async def cb_nav_cancel(call: CallbackQuery, state: FSMContext, is_admin: bool = False) -> None:
    await state.clear()
    await call.answer("Cancelled")
    if call.message:
        await call.message.answer(
            "❌ <b>Action cancelled.</b>",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )


@common_router.callback_query(ForceSubCB.filter(F.action == "check"))
async def cb_check_force_sub(
    call: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    db: Database,
    config: Config,
    is_admin: bool = False,
) -> None:
    if not call.from_user or not call.message:
        return

    # Always bypass cache when user clicks "I Have Joined"
    missing = await get_missing_force_sub_channels(bot, db, call.from_user.id, use_cache=False)
    if missing:
        names = ", ".join((c.get("title") or "Channel") for c in missing[:2])
        if len(missing) > 2:
            names += f" (+{len(missing) - 2} more)"
        await call.answer(f"❌ Please join first: {names[:140]}", show_alert=True)
        await safe_edit_to_text_screen(
            call.message,
            format_force_sub_prompt(missing),
            reply_markup=force_sub_kb(missing),
            disable_web_page_preview=True,
        )
        return

    await state.clear()
    await call.answer("✅ Verified! Welcome aboard!", show_alert=False)
    tpl = await db.get_setting("welcome_message")
    public_log_url = (await db.get_setting("public_log_channel_url")).strip() or None
    text = render_template_safely(
        tpl,
        first_name=call.from_user.first_name,
        full_name=call.from_user.full_name,
        bot_name=config.bot_name,
    )
    await safe_edit_to_text_screen(
        call.message,
        text,
        reply_markup=main_menu_kb(is_admin=is_admin, public_log_url=public_log_url),
    )


# Error handler registered on dispatcher in bot.py
async def global_error_handler(
    event: ErrorEvent,
    bot: Bot,
    db: Database | None = None,
    audit_logger: TelegramAuditLogger | None = None,
) -> bool:
    log.exception("Unhandled exception in update %s: %s", event.update.update_id, event.exception)
    try:
        update = event.update
        if update.callback_query:
            try:
                await update.callback_query.answer(
                    "⚠️ Something went wrong. Please try again.",
                    show_alert=True,
                )
            except Exception:
                pass
        elif update.message:
            try:
                await update.message.answer(
                    "⚠️ An unexpected error occurred. Our team has been notified. Please try again."
                )
            except Exception:
                pass
        if audit_logger and db:
            await audit_logger.log_error(
                bot,
                db,
                f"update_id={update.update_id}",
                f"{type(event.exception).__name__}: {event.exception}",
            )
    except Exception:
        log.exception("Failed inside global_error_handler")
    return True


@fallback_router.callback_query()
async def fallback_callback(call: CallbackQuery) -> None:
    await call.answer("This button is outdated. Please use /start to refresh.", show_alert=False)


@fallback_router.message()
async def fallback_message(message: Message, is_admin: bool = False) -> None:
    await message.answer(
        "Use the menu buttons below or send /start to browse plans.",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )