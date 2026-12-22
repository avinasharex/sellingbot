# Telegram Selling Bot (Manual UPI & Manual Telegram Stars)

A production-ready, modular Telegram Selling Bot built with **Python 3.11+**, **aiogram 3.x**, and **SQLite (`aiosqlite`)** — zero external database required.

## Features

- **Manual UPI Checkout:** Displays saved UPI ID, optional payee name, QR code photo, exact INR price, and step-by-step instructions. Collects screenshot (photo-validated) + UTR / Transaction ID via FSM.
- **Database-Level Duplicate UTR Protection:** Blocks duplicate UTRs already in `PENDING` or `APPROVED` status using a SQLite partial unique index (`idx_orders_active_utr`). Resubmission is allowed if a previous order was `REJECTED`.
- **Manual Telegram Stars Checkout (No `XTR` Bot Invoice):** Guides users to send Stars directly to the admin's personal Telegram account (`@username`, profile/post link, custom instructions), then collects screenshot proof + optional note.
- **Manual Verification & Multi-Admin Sync:** Every admin receives the screenshot verification card with **Approve**, **Reject**, and **Reject with Reason** buttons. Atomic SQLite updates prevent double-approval race conditions, and all admins' cards stay synced when any admin takes action.
- **Automatic Stored Link Delivery:** Approving an order fetches the plan's stored channel link from SQLite and sends it directly to the buyer, tracking `SENT` / `FAILED` delivery status with a one-tap **Retry Send Link** button if delivery fails.
- **Full Audit Trail:** Logs new orders, approvals (with screenshot & delivered link), rejections (with reason), delivery retries, admin actions, and errors to a configurable Telegram Log Channel.
- **Complete Admin Panel (`/admin`):**
  - Dashboard stats (users, plans, pending/approved/rejected counts, INR & Stars revenue)
  - Plans CRUD (add wizard, edit name/desc/photo/INR/Stars/link, toggle active, reorder, delete)
  - Orders browser (filter by Pending/Approved/Rejected/All, search by Order ID/UTR/User ID/`@username`, resend link)
  - Bot Settings (welcome/help messages, support `@username`, UPI ID/name/QR/instructions, Stars `@username`/link/instructions, live Log Channel ID with connection test)
  - User lookup & Ban/Unban with reason
  - Owner-only Admin management (add/remove DB admins)
  - Rate-limited Broadcast (text or photo with preview & confirmation)
  - CSV Order Export (UTF-8 BOM, Excel-friendly)
- **HTML Safety & IST Timezone:** All dynamic inputs pass through `html.escape`, timestamps use `Asia/Kolkata` (`IST`), and `tzdata` is included for cross-platform compatibility (Windows & Linux).

---

## Project Structure

```text
telegram_selling_bot/
├── bot.py                        # Entry point, router wiring, startup/shutdown
├── config.py                     # .env loader & Config dataclass
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
├── database/
│   └── db.py                     # SQLite schema (WAL mode) & async atomic CRUD
├── handlers/
│   ├── common.py                 # /cancel, noop, global error handler, fallback
│   ├── user.py                   # /start, plan browser carousel, my orders, help
│   ├── payment.py                # Manual UPI & Manual Stars FSM flows
│   ├── admin.py                  # /admin dashboard, stats, CSV export, ban, admins, broadcast
│   ├── admin_plans.py            # Plan CRUD wizard & editor
│   ├── admin_orders.py           # Verification actions, order list/search, retry delivery
│   └── admin_settings.py         # Editable messages, UPI/Stars settings, Log Channel
├── keyboards/
│   ├── callbacks.py              # Typed CallbackData factories (<= 64 bytes)
│   ├── user_kb.py                # User inline keyboards
│   └── admin_kb.py               # Admin inline keyboards
├── middlewares/
│   ├── auth.py                   # Context injection & AdminAuthMiddleware
│   ├── ban_check.py              # User upsert & BanCheckMiddleware
│   └── logging_mw.py             # Update latency logging & error capture
└── utils/
    ├── helpers.py                # HTML escaping, IST format, UTR validation, safe edits
    ├── logger.py                 # IST file/console logging & TelegramAuditLogger
    └── states.py                 # All FSM StatesGroups
```

---

## 1. Local Setup (Windows / macOS / Linux)

1. **Create a Bot** via [@BotFather](https://t.me/BotFather) and copy the `BOT_TOKEN`.
2. **Get your `OWNER_ID`** from [@userinfobot](https://t.me/userinfobot).
3. *(Optional)* Create a private **Log Channel**, add your bot as an **Admin** (with Post Messages permission), and copy its `-100...` ID (using `@userinfobot` or forwarding a post to `@getidsbot`).
4. **Install dependencies** (Python 3.11+):
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # Linux/macOS:
   source .venv/bin/activate

   pip install -r requirements.txt
   ```
5. **Configure `.env`:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and fill in `BOT_TOKEN`, `OWNER_ID`, and optionally `DEFAULT_LOG_CHANNEL_ID`.
6. **Run the bot:**
   ```bash
   python bot.py
   ```
   SQLite database (`data/bot.db`) and logs (`logs/bot.log`) are created automatically on first run.
7. **First-time Configuration Inside Telegram:**
   - Open your bot and send `/admin`.
   - Go to **Bot Settings** → set your **UPI ID** (and optional QR photo) and/or **Stars `@username` / Link**.
   - Go to **Manage Plans** → **Add New Plan** (name, description, cover photo, INR price, Stars price, and stored channel invite link).

---

## 2. VPS Deployment (Ubuntu + `systemd`)

1. Copy/extract the project to `/opt/telegram_selling_bot`.
2. Create venv & install packages:
   ```bash
   cd /opt/telegram_selling_bot
   python3.11 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   cp .env.example .env
   nano .env
   ```
3. Create `/etc/systemd/system/selling-bot.service`:
   ```ini
   [Unit]
   Description=Telegram Selling Bot
   After=network.target

   [Service]
   Type=simple
   User=ubuntu
   WorkingDirectory=/opt/telegram_selling_bot
   ExecStart=/opt/telegram_selling_bot/.venv/bin/python bot.py
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```
4. Enable & start:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now selling-bot
   sudo journalctl -u selling-bot -f
   ```

---

## 3. Railway Deployment

1. Push the project folder to a **private GitHub repository** (ensure `.env` and `data/` remain gitignored).
2. In [Railway](https://railway.app/), create a **New Project → Deploy from GitHub repo**.
3. Under **Variables**, add:
   - `BOT_TOKEN`
   - `OWNER_ID`
   - `DEFAULT_LOG_CHANNEL_ID` (optional)
   - `DATABASE_PATH=/app/data/bot.db`
   - `TIMEZONE=Asia/Kolkata`
4. **Important (Persistent SQLite Storage):** Add a Railway **Volume** mounted at `/app/data` so your SQLite database (`bot.db`) persists across redeploys!
5. Set the **Start Command** under Settings → Deploy to:
   ```bash
   python bot.py
   ```
   *(Because this bot uses long polling, no public domain/webhook port is required.)*

---

## Notes & Production Details

- **Admin notifications:** Additional admins added via *Manage Admins* must send `/start` to the bot once so Telegram allows the bot to DM them verification cards.
- **Restart safety:** Pending Telegram updates are preserved (`drop_pending_updates=False`), though in-progress FSM drafts use `MemoryStorage` and reset on process restart (users simply re-tap the payment button).
- **Special characters:** All dynamic values and admin plain-text templates are passed through `html.escape()` before sending with `ParseMode.HTML`.
- **Backup:** Regularly back up `data/bot.db` (if copying while running, SQLite WAL mode also maintains `bot.db-wal` / `bot.db-shm` or use `sqlite3 data/bot.db ".backup backup.db"`).
