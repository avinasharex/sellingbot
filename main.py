from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

from config import Config, load_config
from database.db import Database
from handlers.admin import admin_router
from handlers.admin_orders import admin_orders_router
from handlers.admin_plans import admin_plans_router
from handlers.admin_settings import admin_settings_router
from handlers.common import common_router, fallback_router, global_error_handler
from handlers.payment import payment_router
from handlers.user import user_router
from middlewares.auth import AdminAuthMiddleware, ContextMiddleware
from middlewares.ban_check import BanCheckMiddleware
from middlewares.force_sub import ForceSubscribeMiddleware
from middlewares.logging_mw import LoggingMiddleware
from utils.helpers import parse_channel_ref
from utils.logger import TelegramAuditLogger, setup_python_logging

log = logging.getLogger("selling_bot")


async def _register_commands(bot: Bot, owner_id: int) -> None:
    user_cmds = [
        BotCommand(command="start", description="Open main menu"),
        BotCommand(command="plans", description="Browse available plans"),
        BotCommand(command="orders", description="View my orders"),
        BotCommand(command="help", description="Help & support"),
        BotCommand(command="cancel", description="Cancel current step"),
    ]
    admin_cmds = user_cmds + [
        BotCommand(command="admin", description="Open Admin Panel"),
    ]
    try:
        await bot.set_my_commands(user_cmds, scope=BotCommandScopeDefault())
        await bot.set_my_commands(admin_cmds, scope=BotCommandScopeChat(chat_id=owner_id))
    except Exception as exc:
        log.warning("Could not set bot commands: %s", exc)


async def _seed_channels_from_env(
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    config: Config,
) -> None:
    """Optionally auto-discover Public Log URL & Force Sub channel(s) configured in .env."""
    pub_id_raw = (await db.get_setting("public_log_channel_id")).strip()
    pub_url_raw = (await db.get_setting("public_log_channel_url")).strip()
    if pub_id_raw and not pub_url_raw:
        try:
            ok, _note, info = await audit_logger.inspect_channel_for_bot(bot, int(pub_id_raw), require_post=False)
            if ok and info and info.get("link"):
                await db.set_setting("public_log_channel_url", str(info["link"]))
                log.info("Auto-resolved Public Log URL: %s", info["link"])
        except ValueError:
            pass

    if not config.force_sub_channel_ids:
        return
    existing = await db.list_force_sub_channels(active_only=False)
    if existing:
        return

    for raw_ref in config.force_sub_channel_ids:
        ref = parse_channel_ref(raw_ref)
        if ref is None:
            log.warning("Skipping invalid FORCE_SUB_CHANNEL_ID entry: %r", raw_ref)
            continue
        ok, note, info = await audit_logger.inspect_channel_for_bot(bot, ref, require_post=False)
        if not ok or not info:
            log.warning("Could not seed force-sub channel %r: %s", raw_ref, note)
            continue
        link = info.get("link") or (
            config.force_sub_invite_link if len(config.force_sub_channel_ids) == 1 else ""
        )
        if not link:
            log.warning(
                "Force-sub channel %r is private and has no invite link. Set FORCE_SUB_INVITE_LINK or add via /admin.",
                raw_ref,
            )
            continue
        await db.add_or_update_force_sub_channel(
            channel_id=int(info["channel_id"]),
            title=str(info["title"]),
            username=info.get("username"),
            invite_link=link,
            added_by=config.owner_id,
            is_active=True,
        )
        log.info("Seeded force-sub channel: %s (%s)", info["title"], info["channel_id"])


async def main() -> None:
    config = load_config()
    logger = setup_python_logging(config.log_level, config.timezone)
    logger.info("Starting %s (timezone=%s)", config.bot_name, config.timezone_name)

    db = Database(config.database_path, config.timezone, owner_id=config.owner_id)
    await db.connect()
    await db.init_schema()
    await db.seed_defaults(config)

    audit_logger = TelegramAuditLogger(config)

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    ctx_mw = ContextMiddleware(config=config, db=db, audit_logger=audit_logger)
    dp.update.outer_middleware(ctx_mw)
    dp.update.outer_middleware(LoggingMiddleware())

    # 1. BanCheckMiddleware (upserts user, injects is_admin/is_owner, blocks banned users)
    # 2. ForceSubscribeMiddleware (requires non-admin users to join configured channels)
    ban_mw = BanCheckMiddleware()
    fs_mw = ForceSubscribeMiddleware()
    dp.message.middleware(ban_mw)
    dp.callback_query.middleware(ban_mw)
    dp.message.middleware(fs_mw)
    dp.callback_query.middleware(fs_mw)

    admin_auth = AdminAuthMiddleware()
    for r in (admin_router, admin_plans_router, admin_orders_router, admin_settings_router):
        r.message.middleware(admin_auth)
        r.callback_query.middleware(admin_auth)

    dp.error.register(global_error_handler)

    dp.include_routers(
        common_router,
        admin_router,
        admin_plans_router,
        admin_orders_router,
        admin_settings_router,
        payment_router,
        user_router,
        fallback_router,
    )

    try:
        await bot.delete_webhook(drop_pending_updates=False)
        await _register_commands(bot, config.owner_id)
        me = await bot.get_me()
        audit_logger.bot_username = me.username
        await _seed_channels_from_env(bot, db, audit_logger, config)
        logger.info("Bot authenticated as @%s (id=%s). Starting polling…", me.username, me.id)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        logger.info("Shutting down…")
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass