from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import Database
from keyboards.admin_kb import (
    admin_force_sub_delete_confirm_kb,
    admin_force_sub_detail_kb,
    admin_force_sub_kb,
    admin_settings_kb,
)
from keyboards.callbacks import AdmFsCB, AdmNavCB, AdmSetCB
from keyboards.user_kb import cancel_kb
from utils.helpers import (
    esc,
    is_safe_tg_url,
    normalize_username,
    parse_channel_ref,
    public_log_mode_label,
    safe_edit_to_text_screen,
    truncate_text,
)
from utils.logger import TelegramAuditLogger
from utils.states import AdminForceSubFSM, AdminSettingFSM

admin_settings_router = Router(name="admin_settings")

SETTING_PROMPTS = {
    "wlc": ("welcome_message", "Welcome Message", "Placeholders supported: {first_name}, {full_name}, {bot_name}"),
    "hlp": ("help_message", "Help / Support Message", "Placeholders supported: {first_name}, {full_name}, {bot_name}"),
    "sup": ("support_username", "Support @username", "Send e.g. @mysupport (or '-' to clear)"),
    "uid": ("upi_id", "UPI ID", "Send e.g. yourname@okicici (or '-' to disable UPI)"),
    "unm": ("upi_name", "UPI Payee Display Name", "Send payee name shown under UPI ID (or '-' to clear)"),
    "uqr": ("upi_qr_file_id", "UPI QR Code Photo", "Upload a clear QR code Photo"),
    "uin": ("upi_instructions", "UPI Instructions", "Shown to buyers on the UPI payment screen"),
    "sun": ("stars_username", "Stars Personal Account @username", "Send admin's personal @username for manual Stars transfers (or '-' to clear)"),
    "srl": ("stars_profile_url", "Stars Profile / Post Link", "Send https://t.me/... link or post link (or '-' to clear)"),
    "sin": ("stars_instructions", "Stars Instructions", "Shown to buyers on the Telegram Stars payment screen"),
    "log": ("log_channel_id", "Private Admin Log Channel ID", "Numeric channel/group ID (e.g. -1001234567890). Bot must be Admin there!"),
    "plg": (
        "public_log_channel_id",
        "Public Log Channel (Buyer Proofs)",
        "Send numeric ID (-100...), @channelusername, or https://t.me/channel.\n"
        "Bot must be Admin with 'Post Messages' permission. Posts are masked (no screenshot/UTR/links).",
    ),
    "plgurl": (
        "public_log_channel_url",
        "Public Log Channel Link",
        "Send https://t.me/... link shown on the Main Menu 'Live Order Proofs' button (or '-' to hide button).",
    ),
}

OWNER_ONLY_FIELDS = {"log", "logclr", "plg", "plgclr", "plgurl", "plgmod"}
PUBLIC_LOG_MODE_CYCLE = {"approved": "all", "all": "off", "off": "approved"}


async def _show_settings_panel(message: Message, db: Database, *, is_owner: bool) -> None:
    s = await db.get_all_settings()
    has_qr = bool((s.get("upi_qr_file_id") or "").strip())
    pub_id = (s.get("public_log_channel_id") or "").strip()
    pub_url = (s.get("public_log_channel_url") or "").strip()
    pub_mode = (s.get("public_log_mode") or "approved").strip().lower()
    fs_enabled = (s.get("force_sub_enabled") or "0").strip() == "1"
    fs_active_count = len(await db.list_force_sub_channels(active_only=True))

    def show_val(v: str, max_l: int = 40) -> str:
        return f"<code>{esc(truncate_text(v, max_l))}</code>" if v.strip() else "<i>Not set</i>"

    lines = [
        "⚙️ <b>Bot Settings</b>",
        "━━━━━━━━━━━━━━━━",
        f"👋 <b>Welcome:</b> {'Set' if s.get('welcome_message') else 'Not set'}",
        f"❓ <b>Help Text:</b> {'Set' if s.get('help_message') else 'Not set'}",
        f"💬 <b>Support:</b> {show_val(s.get('support_username', ''))}",
        "",
        f"🇮🇳 <b>UPI ID:</b> {show_val(s.get('upi_id', ''))}",
        f"🏷 <b>UPI Name:</b> {show_val(s.get('upi_name', ''))}",
        f"🖼 <b>UPI QR:</b> {'✅ Uploaded' if has_qr else '<i>None</i>'}",
        "",
        f"⭐ <b>Stars @user:</b> {show_val(s.get('stars_username', ''))}",
        f"🔗 <b>Stars Link:</b> {show_val(s.get('stars_profile_url', ''), 48)}",
    ]
    if is_owner:
        lines.extend([
            "",
            f"📡 <b>Private Log Ch.:</b> {show_val(s.get('log_channel_id', ''))}",
            f"📢 <b>Public Log Ch.:</b> {show_val(pub_id)}",
            f"   • Mode: <b>{public_log_mode_label(pub_mode)}</b>"
            + (f"\n   • URL: {show_val(pub_url, 48)}" if pub_url else ""),
            f"🔐 <b>Force Subscribe:</b> {'🟢 ON' if fs_enabled else '⚫ OFF'} ({fs_active_count} active ch.)",
        ])

    lines.append("\nTap any button below to update:")
    await safe_edit_to_text_screen(
        message,
        "\n".join(lines),
        reply_markup=admin_settings_kb(
            has_qr=has_qr,
            is_owner=is_owner,
            has_public_log=bool(pub_id),
            public_log_mode=pub_mode,
            force_sub_enabled=fs_enabled,
        ),
    )


async def _show_force_sub_panel(message: Message, db: Database) -> None:
    enabled = (await db.get_setting("force_sub_enabled", "0")).strip() == "1"
    channels = await db.list_force_sub_channels(active_only=False)
    active_count = sum(1 for c in channels if c["is_active"])
    pub_id = (await db.get_setting("public_log_channel_id")).strip()
    already_has_pub = False
    if pub_id:
        try:
            already_has_pub = (await db.get_force_sub_channel_by_tg_id(int(pub_id))) is not None
        except ValueError:
            already_has_pub = True

    status_line = "🟢 <b>ENABLED</b>" if enabled else "⚫ <b>DISABLED</b>"
    if enabled and active_count == 0:
        status_line += " <i>(add an active channel to enforce)</i>"

    lines = [
        "🔐 <b>Force Subscribe Manager</b>",
        "━━━━━━━━━━━━━━━━",
        f"Status: {status_line}",
        f"Channels: <b>{active_count} active</b> / {len(channels)} total",
        "",
        "<i>Non-admin buyers must join all active channels below before browsing plans or paying. "
        "Make sure the bot is an Admin in each channel!</i>",
    ]
    if channels:
        lines.append("")
        for c in channels:
            dot = "🟢" if c["is_active"] else "⚫"
            lines.append(f"{dot} <b>{esc(truncate_text(c['title'], 50))}</b> (<code>{c['channel_id']}</code>)")

    await safe_edit_to_text_screen(
        message,
        "\n".join(lines),
        reply_markup=admin_force_sub_kb(
            channels,
            enabled=enabled,
            has_public_log=bool(pub_id) and not already_has_pub,
        ),
    )


async def _show_force_sub_detail(message: Message, db: Database, record_id: int) -> None:
    ch = await db.get_force_sub_channel(record_id)
    if not ch:
        await _show_force_sub_panel(message, db)
        return
    status_str = "🟢 Active (enforced)" if ch["is_active"] else "⚫ Paused"
    uname = f"@{esc(ch['username'])}" if ch.get("username") else "<i>Private channel</i>"
    text = (
        f"📢 <b>{esc(truncate_text(ch['title'], 80))}</b>\n"
        "━━━━━━━━━━━━━━━━\n"
        f"🆔 <b>Channel ID:</b> <code>{ch['channel_id']}</code>\n"
        f"🔗 <b>Username:</b> {uname}\n"
        f"🚪 <b>Invite Link:</b> <code>{esc(truncate_text(ch['invite_link'], 140))}</code>\n"
        f"📊 <b>Status:</b> {status_str}"
    )
    await safe_edit_to_text_screen(
        message,
        text,
        reply_markup=admin_force_sub_detail_kb(int(ch["id"]), bool(ch["is_active"])),
    )


@admin_settings_router.callback_query(AdmNavCB.filter(F.section == "settings"))
async def cb_open_settings(call: CallbackQuery, state: FSMContext, db: Database, is_owner: bool = False) -> None:
    await state.clear()
    await call.answer()
    if call.message:
        await _show_settings_panel(call.message, db, is_owner=is_owner)


@admin_settings_router.callback_query(AdmSetCB.filter(F.field == "qrdel"))
async def cb_delete_qr(
    call: CallbackQuery,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    await db.set_setting("upi_qr_file_id", "")
    await call.answer("UPI QR removed.")
    if call.from_user:
        await audit_logger.log_admin_action(bot, db, call.from_user.id, call.from_user.full_name, "SETTING_CLEARED", "upi_qr_file_id")
    if call.message:
        await _show_settings_panel(call.message, db, is_owner=is_owner)


@admin_settings_router.callback_query(AdmSetCB.filter(F.field == "logclr"))
async def cb_clear_log_channel(
    call: CallbackQuery,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await db.set_setting("log_channel_id", "")
    await call.answer("Private Log Channel cleared.")
    if call.from_user:
        await audit_logger.log_admin_action(bot, db, call.from_user.id, call.from_user.full_name, "SETTING_CLEARED", "log_channel_id")
    if call.message:
        await _show_settings_panel(call.message, db, is_owner=is_owner)


@admin_settings_router.callback_query(AdmSetCB.filter(F.field == "plgclr"))
async def cb_clear_public_log_channel(
    call: CallbackQuery,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await db.set_setting("public_log_channel_id", "")
    await db.set_setting("public_log_channel_url", "")
    await call.answer("Public Log Channel cleared.")
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "SETTING_CLEARED", "public_log_channel_id",
        )
    if call.message:
        await _show_settings_panel(call.message, db, is_owner=is_owner)


@admin_settings_router.callback_query(AdmSetCB.filter(F.field == "plgmod"))
async def cb_cycle_public_log_mode(
    call: CallbackQuery,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    current = (await db.get_setting("public_log_mode", "approved")).strip().lower()
    nxt = PUBLIC_LOG_MODE_CYCLE.get(current, "approved")
    await db.set_setting("public_log_mode", nxt)
    await call.answer(f"Public Log Mode: {public_log_mode_label(nxt)}")
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "SETTING_UPDATED", f"public_log_mode={nxt}",
        )
    if call.message:
        await _show_settings_panel(call.message, db, is_owner=is_owner)


@admin_settings_router.callback_query(AdmSetCB.filter())
async def cb_edit_setting_start(
    call: CallbackQuery,
    callback_data: AdmSetCB,
    state: FSMContext,
    is_owner: bool = False,
) -> None:
    field_code = callback_data.field
    if field_code in OWNER_ONLY_FIELDS and not is_owner:
        await call.answer("Owner only setting.", show_alert=True)
        return
    info = SETTING_PROMPTS.get(field_code)
    if not info:
        await call.answer("Unknown setting.", show_alert=True)
        return
    key, label, hint = info
    await call.answer()
    await state.set_state(AdminSettingFSM.waiting_for_value)
    await state.update_data(setting_key=key, setting_label=label, field_code=field_code)
    if call.message:
        await call.message.answer(
            f"⚙️ <b>Update {esc(label)}</b>\n\n"
            f"<i>{esc(hint)}</i>\n\n"
            f"Send the new value below, or /cancel to abort.",
            reply_markup=cancel_kb(),
        )


@admin_settings_router.message(AdminSettingFSM.waiting_for_value)
async def msg_edit_setting_value(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    data = await state.get_data()
    key = str(data["setting_key"])
    label = str(data["setting_label"])

    extra_msg = ""
    if key == "upi_qr_file_id":
        if not message.photo:
            await message.answer("⚠️ Please upload the QR code as a <b>Photo</b>, or send /cancel.")
            return
        value = message.photo[-1].file_id
    else:
        if not message.text:
            await message.answer("⚠️ Please send text, or /cancel.")
            return
        raw = message.text.strip()
        if raw == "-" and key in {
            "support_username", "upi_id", "upi_name", "stars_username",
            "stars_profile_url", "log_channel_id", "public_log_channel_id", "public_log_channel_url",
        }:
            value = ""
        elif key in {"support_username", "stars_username"}:
            norm = normalize_username(raw)
            if not norm:
                await message.answer("⚠️ Enter a valid Telegram username like <code>@yourhandle</code>, or <code>-</code> to clear.")
                return
            value = norm
        elif key in {"stars_profile_url", "public_log_channel_url"}:
            if not is_safe_tg_url(raw):
                await message.answer("⚠️ Enter a valid URL starting with <code>https://</code> or <code>tg://</code>, or <code>-</code> to clear.")
                return
            value = raw
        elif key == "log_channel_id":
            if not is_owner:
                await state.clear()
                await message.answer("Owner only setting.")
                return
            try:
                chan_id = int(raw)
            except ValueError:
                await message.answer("⚠️ Enter a valid numeric channel ID (e.g. <code>-1001234567890</code>).")
                return
            ok, note = await audit_logger.test_channel(bot, chan_id)
            if not ok:
                await message.answer(
                    f"⚠️ Could not post test message to <code>{chan_id}</code>:\n<code>{esc(note)}</code>\n\n"
                    f"Make sure the bot is an Admin in that channel with post permissions, then try again (or /cancel)."
                )
                return
            value = str(chan_id)
        elif key == "public_log_channel_id":
            if not is_owner:
                await state.clear()
                await message.answer("Owner only setting.")
                return
            ref = parse_channel_ref(raw)
            if ref is None:
                await message.answer(
                    "⚠️ Enter a numeric channel ID (<code>-100...</code>), public <code>@username</code>, "
                    "or <code>https://t.me/channel</code> (or <code>-</code> to clear)."
                )
                return
            ok, note, info = await audit_logger.inspect_channel_for_bot(bot, ref, require_post=True)
            if not ok or not info:
                await message.answer(
                    f"⚠️ Could not verify channel <code>{esc(raw)}</code>:\n<code>{esc(note)}</code>\n\n"
                    f"Add the bot as an Admin with 'Post Messages' permission, then try again (or /cancel)."
                )
                return
            value = str(info["channel_id"])
            if info.get("link"):
                await db.set_setting("public_log_channel_url", str(info["link"]))
                extra_msg = f"\n🔗 Auto-detected link: <code>{esc(info['link'])}</code>"
            else:
                extra_msg = "\n<i>Tip: If this channel is private, set 'Pub. Log URL' so buyers get a button on the main menu.</i>"
        else:
            value = raw[:1500]

    await db.set_setting(key, value)
    await state.clear()
    if message.from_user:
        await audit_logger.log_admin_action(
            bot, db, message.from_user.id, message.from_user.full_name,
            "SETTING_UPDATED",
            f"key={key}" + ("" if key == "upi_qr_file_id" else f" value={truncate_text(value, 120)}"),
        )
    await message.answer(f"✅ Updated <b>{esc(label)}</b>!{extra_msg}")
    await _show_settings_panel(message, db, is_owner=is_owner)


# ---------------------------------------------------------------------------
# Force Subscribe Management (Owner Only)
# ---------------------------------------------------------------------------

@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "list"))
async def cb_fs_list(call: CallbackQuery, state: FSMContext, db: Database, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await state.clear()
    await call.answer()
    if call.message:
        await _show_force_sub_panel(call.message, db)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "onoff"))
async def cb_fs_toggle_global(
    call: CallbackQuery,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    cur = (await db.get_setting("force_sub_enabled", "0")).strip() == "1"
    nxt = "0" if cur else "1"
    await db.set_setting("force_sub_enabled", nxt)
    await call.answer("Force Subscribe ENABLED!" if nxt == "1" else "Force Subscribe DISABLED!")
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "FORCE_SUB_TOGGLED", f"enabled={nxt == '1'}",
        )
    if call.message:
        await _show_force_sub_panel(call.message, db)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "addpub"))
async def cb_fs_add_public_log(
    call: CallbackQuery,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    pub_id_raw = (await db.get_setting("public_log_channel_id")).strip()
    if not pub_id_raw:
        await call.answer("No Public Log Channel configured.", show_alert=True)
        return
    try:
        pub_id = int(pub_id_raw)
    except ValueError:
        await call.answer("Invalid Public Log Channel ID.", show_alert=True)
        return

    ok, note, info = await audit_logger.inspect_channel_for_bot(bot, pub_id, require_post=False)
    if not ok or not info:
        await call.answer(f"Cannot verify channel: {note[:140]}", show_alert=True)
        return

    saved_url = (await db.get_setting("public_log_channel_url")).strip()
    invite_link = info.get("link") or saved_url
    if not invite_link or not is_safe_tg_url(invite_link):
        await call.answer("Private channel needs a 'Pub. Log URL' invite link first!", show_alert=True)
        return

    await db.add_or_update_force_sub_channel(
        channel_id=int(info["channel_id"]),
        title=str(info["title"]),
        username=info.get("username"),
        invite_link=str(invite_link),
        added_by=call.from_user.id if call.from_user else 0,
        is_active=True,
    )
    await db.set_setting("force_sub_enabled", "1")
    await call.answer("✅ Added Public Log Ch. & enabled Force Sub!", show_alert=False)
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "FORCE_SUB_ADDED", f"channel_id={info['channel_id']} title={info['title']}",
        )
    if call.message:
        await _show_force_sub_panel(call.message, db)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "add"))
async def cb_fs_add_start(call: CallbackQuery, state: FSMContext, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await call.answer()
    await state.set_state(AdminForceSubFSM.waiting_for_channel)
    if call.message:
        await call.message.answer(
            "➕ <b>Add Force Subscribe Channel</b>\n\n"
            "Send ANY of the following:\n"
            "• Channel ID (e.g. <code>-1001234567890</code>)\n"
            "• Public username (e.g. <code>@yourchannel</code>)\n"
            "• Public link (e.g. <code>https://t.me/yourchannel</code>)\n"
            "• Or <b>forward any post</b> from that channel\n\n"
            "⚠️ <i>Make sure this bot is already an Admin in the channel.</i>\n"
            "<i>Send /cancel to abort.</i>",
            reply_markup=cancel_kb(),
        )


@admin_settings_router.message(AdminForceSubFSM.waiting_for_channel)
async def msg_fs_receive_channel(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await state.clear()
        return

    ref: int | str | None = None
    fwd_chat = getattr(message, "forward_from_chat", None)
    if fwd_chat and fwd_chat.type in {"channel", "supergroup"}:
        ref = int(fwd_chat.id)
    elif message.forward_origin and getattr(message.forward_origin, "chat", None):
        origin_chat = message.forward_origin.chat
        if origin_chat.type in {"channel", "supergroup"}:
            ref = int(origin_chat.id)
    elif message.text:
        ref = parse_channel_ref(message.text)

    if ref is None:
        await message.answer(
            "⚠️ Could not recognize that channel. Send a numeric ID (<code>-100...</code>), "
            "<code>@username</code>, public <code>https://t.me/...</code> link, or forward a channel post.",
            reply_markup=cancel_kb(),
        )
        return

    ok, note, info = await audit_logger.inspect_channel_for_bot(bot, ref, require_post=False)
    if not ok or not info:
        await message.answer(
            f"⚠️ Could not verify channel:\n<code>{esc(note)}</code>\n\n"
            f"Make sure the bot is added as an Admin in that channel, then try again (or /cancel).",
            reply_markup=cancel_kb(),
        )
        return

    if not info.get("link"):
        await state.update_data(
            fs_channel_id=int(info["channel_id"]),
            fs_title=str(info["title"]),
            fs_username=info.get("username"),
        )
        await state.set_state(AdminForceSubFSM.waiting_for_invite_link)
        await message.answer(
            f"✅ Found private channel: <b>{esc(info['title'])}</b> (<code>{info['channel_id']}</code>)\n\n"
            f"🔗 Now send its <b>Invite Link</b> (e.g. <code>https://t.me/+AbCdEfGhIjKl</code>) "
            f"so buyers get a working Join button:",
            reply_markup=cancel_kb(),
        )
        return

    await db.add_or_update_force_sub_channel(
        channel_id=int(info["channel_id"]),
        title=str(info["title"]),
        username=info.get("username"),
        invite_link=str(info["link"]),
        added_by=message.from_user.id if message.from_user else 0,
        is_active=True,
    )
    await db.set_setting("force_sub_enabled", "1")
    await state.clear()
    if message.from_user:
        await audit_logger.log_admin_action(
            bot, db, message.from_user.id, message.from_user.full_name,
            "FORCE_SUB_ADDED", f"channel_id={info['channel_id']} title={info['title']}",
        )
    await message.answer(
        f"✅ Added <b>{esc(info['title'])}</b> and turned <b>Force Subscribe ON</b>!"
    )
    await _show_force_sub_panel(message, db)


@admin_settings_router.message(AdminForceSubFSM.waiting_for_invite_link, F.text)
async def msg_fs_receive_invite_link(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await state.clear()
        return
    link = (message.text or "").strip()
    if not is_safe_tg_url(link):
        await message.answer("⚠️ Send a valid invite link starting with <code>https://t.me/</code> or <code>tg://</code>.")
        return
    data = await state.get_data()
    await state.clear()
    await db.add_or_update_force_sub_channel(
        channel_id=int(data["fs_channel_id"]),
        title=str(data["fs_title"]),
        username=data.get("fs_username"),
        invite_link=link,
        added_by=message.from_user.id if message.from_user else 0,
        is_active=True,
    )
    await db.set_setting("force_sub_enabled", "1")
    if message.from_user:
        await audit_logger.log_admin_action(
            bot, db, message.from_user.id, message.from_user.full_name,
            "FORCE_SUB_ADDED", f"channel_id={data['fs_channel_id']} title={data['fs_title']}",
        )
    await message.answer(
        f"✅ Added <b>{esc(data['fs_title'])}</b> and turned <b>Force Subscribe ON</b>!"
    )
    await _show_force_sub_panel(message, db)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "view"))
async def cb_fs_view(call: CallbackQuery, callback_data: AdmFsCB, db: Database, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await _show_force_sub_detail(call.message, db, callback_data.ch_id)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "tog"))
async def cb_fs_toggle_channel(
    call: CallbackQuery,
    callback_data: AdmFsCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    new_state = await db.toggle_force_sub_channel(callback_data.ch_id)
    if new_state is None:
        await call.answer("Channel not found.", show_alert=True)
        return
    await call.answer("Activated!" if new_state else "Paused!")
    if call.from_user:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "FORCE_SUB_CHANNEL_TOGGLED", f"record_id={callback_data.ch_id} active={new_state}",
        )
    if call.message:
        await _show_force_sub_detail(call.message, db, callback_data.ch_id)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "lnk"))
async def cb_fs_edit_link_start(
    call: CallbackQuery,
    callback_data: AdmFsCB,
    state: FSMContext,
    db: Database,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    ch = await db.get_force_sub_channel(callback_data.ch_id)
    if not ch:
        await call.answer("Channel not found.", show_alert=True)
        return
    await call.answer()
    await state.set_state(AdminForceSubFSM.waiting_for_updated_link)
    await state.update_data(fs_record_id=int(ch["id"]))
    if call.message:
        await call.message.answer(
            f"🔗 Send the new invite link for <b>{esc(ch['title'])}</b> (or /cancel):",
            reply_markup=cancel_kb(),
        )


@admin_settings_router.message(AdminForceSubFSM.waiting_for_updated_link, F.text)
async def msg_fs_edit_link_save(
    message: Message,
    state: FSMContext,
    db: Database,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await state.clear()
        return
    link = (message.text or "").strip()
    if not is_safe_tg_url(link):
        await message.answer("⚠️ Enter a valid URL starting with <code>https://</code> or <code>tg://</code>.")
        return
    data = await state.get_data()
    rec_id = int(data["fs_record_id"])
    await state.clear()
    await db.update_force_sub_invite_link(rec_id, link)
    await message.answer("✅ Invite link updated!")
    await _show_force_sub_detail(message, db, rec_id)


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "del"))
async def cb_fs_delete_prompt(call: CallbackQuery, callback_data: AdmFsCB, db: Database, is_owner: bool = False) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    ch = await db.get_force_sub_channel(callback_data.ch_id)
    if not ch:
        await call.answer("Channel not found.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await safe_edit_to_text_screen(
            call.message,
            f"🗑 Remove <b>{esc(ch['title'])}</b> from Force Subscribe?",
            reply_markup=admin_force_sub_delete_confirm_kb(callback_data.ch_id),
        )


@admin_settings_router.callback_query(AdmFsCB.filter(F.action == "delok"))
async def cb_fs_delete_confirm(
    call: CallbackQuery,
    callback_data: AdmFsCB,
    bot: Bot,
    db: Database,
    audit_logger: TelegramAuditLogger,
    is_owner: bool = False,
) -> None:
    if not is_owner:
        await call.answer("Owner only.", show_alert=True)
        return
    ch = await db.get_force_sub_channel(callback_data.ch_id)
    deleted = await db.delete_force_sub_channel(callback_data.ch_id)
    if not deleted:
        await call.answer("Channel not found.", show_alert=True)
        return
    await call.answer("Channel removed.")
    if call.from_user and ch:
        await audit_logger.log_admin_action(
            bot, db, call.from_user.id, call.from_user.full_name,
            "FORCE_SUB_REMOVED", f"channel_id={ch['channel_id']} title={ch['title']}",
        )
    if call.message:
        await _show_force_sub_panel(call.message, db)