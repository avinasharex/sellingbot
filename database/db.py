from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from zoneinfo import ZoneInfo

import aiosqlite

from utils.helpers import format_inr, format_stars, now_ist_str

if TYPE_CHECKING:
    from config import Config

log = logging.getLogger("selling_bot.db")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT NOT NULL,
    is_banned INTEGER NOT NULL DEFAULT 0,
    ban_reason TEXT,
    joined_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admins (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    added_by INTEGER NOT NULL,
    added_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    photo_file_id TEXT NOT NULL,
    price_inr REAL NOT NULL,
    price_stars INTEGER NOT NULL,
    channel_link TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL,
    user_full_name TEXT NOT NULL,
    username TEXT,
    plan_id INTEGER,
    plan_name TEXT NOT NULL,
    channel_link_snapshot TEXT NOT NULL,
    payment_method TEXT NOT NULL CHECK(payment_method IN ('UPI', 'STARS')),
    amount_display TEXT NOT NULL,
    amount_value REAL NOT NULL,
    screenshot_file_id TEXT NOT NULL,
    utr_raw TEXT,
    utr_normalized TEXT,
    proof_note TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'APPROVED', 'REJECTED')),
    reject_reason TEXT,
    reviewed_by INTEGER,
    reviewed_by_name TEXT,
    reviewed_at TEXT,
    delivery_status TEXT NOT NULL DEFAULT 'PENDING' CHECK(delivery_status IN ('PENDING', 'SENT', 'FAILED')),
    delivered_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES plans(id) ON DELETE SET NULL
);

-- Enforce duplicate UTR blocking at the database level for PENDING and APPROVED orders.
-- REJECTED orders are excluded so users may legitimately resubmit a previously rejected UTR.
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_active_utr
ON orders(utr_normalized)
WHERE utr_normalized IS NOT NULL AND status IN ('PENDING', 'APPROVED');

CREATE INDEX IF NOT EXISTS idx_orders_user_id ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);

CREATE TABLE IF NOT EXISTS order_admin_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    has_photo INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_order_admin_msgs_order_id ON order_admin_messages(order_id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS force_sub_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER UNIQUE NOT NULL,
    title TEXT NOT NULL,
    username TEXT,
    invite_link TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    added_by INTEGER NOT NULL,
    added_at TEXT NOT NULL
);
"""


class DuplicateUTRError(Exception):
    """Raised when attempting to submit a UTR already in PENDING or APPROVED status."""

    def __init__(self, existing_order: dict[str, Any]) -> None:
        self.existing_order = existing_order
        super().__init__(f"Duplicate active UTR linked to {existing_order.get('order_id')}")


def _row_to_dict(row: Optional[aiosqlite.Row]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    return dict(row)


class Database:
    """Async SQLite repository with WAL mode and atomic order transitions."""

    def __init__(self, db_path: Path | str, timezone: ZoneInfo, owner_id: int) -> None:
        self.db_path = Path(db_path)
        self.tz = timezone
        self.owner_id = owner_id
        self._conn: Optional[aiosqlite.Connection] = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected. Call await db.connect() first.")
        return self._conn

    def _now(self) -> str:
        return now_ist_str(self.tz)

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.execute("PRAGMA busy_timeout=5000;")
        await self._conn.commit()
        log.info("Connected to SQLite database at %s", self.db_path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            log.info("Database connection closed.")

    async def init_schema(self) -> None:
        await self.conn.executescript(SCHEMA_SQL)
        await self.conn.commit()

    async def seed_defaults(self, config: Config) -> None:
        now = self._now()
        defaults = {
            "welcome_message": (
                "👋 Welcome, {first_name}!\n\n"
                "Welcome to {bot_name}.\n"
                "Browse our available plans below, pay via UPI or Telegram Stars, "
                "and receive your access link once verified."
            ),
            "help_message": (
                "❓ Need Help?\n\n"
                "• Select a plan and pay using UPI or manual Telegram Stars.\n"
                "• After uploading your proof, our team verifies orders manually.\n"
                "• Check your order status anytime inside My Orders.\n"
                "• For urgent assistance, message our support team below."
            ),
            "support_username": "",
            "upi_id": "",
            "upi_name": "",
            "upi_qr_file_id": "",
            "upi_instructions": (
                "1. Scan the QR code or copy the UPI ID above.\n"
                "2. Pay the exact INR amount shown.\n"
                "3. Take a clear screenshot showing the payment status & UTR / Ref No.\n"
                "4. Upload the screenshot here, then enter the UTR number."
            ),
            "stars_username": "",
            "stars_profile_url": "",
            "stars_instructions": (
                "1. Open the admin's personal Telegram account / link shown above.\n"
                "2. Send the exact number of Telegram Stars manually (do NOT use bot checkout).\n"
                "3. Take a clear screenshot showing the completed Stars transfer.\n"
                "4. Upload the screenshot here and add an optional note or sender @username."
            ),
            "log_channel_id": str(config.default_log_channel_id) if config.default_log_channel_id else "",
            "public_log_channel_id": (
                str(config.default_public_log_channel_id) if config.default_public_log_channel_id else ""
            ),
            "public_log_channel_url": config.default_public_log_url,
            "public_log_mode": "approved",  # approved | all | off
            "force_sub_enabled": "1" if config.force_sub_channel_ids else "0",
        }
        for key, value in defaults.items():
            await self.conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    async def get_setting(self, key: str, default: str = "") -> str:
        async with self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
            return str(row["value"]) if row is not None else default

    async def get_all_settings(self) -> dict[str, str]:
        async with self.conn.execute("SELECT key, value FROM settings") as cur:
            rows = await cur.fetchall()
            return {str(r["key"]): str(r["value"]) for r in rows}

    async def set_setting(self, key: str, value: str) -> None:
        now = self._now()
        await self.conn.execute(
            """
            INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, now),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Users & Bans
    # ------------------------------------------------------------------

    async def upsert_user(self, user_id: int, full_name: str, username: Optional[str]) -> None:
        now = self._now()
        await self.conn.execute(
            """
            INSERT INTO users (user_id, username, full_name, joined_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                last_seen_at = excluded.last_seen_at
            """,
            (user_id, username, full_name or "User", now, now),
        )
        await self.conn.commit()

    async def get_user(self, user_id: int) -> Optional[dict[str, Any]]:
        async with self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def is_user_banned(self, user_id: int) -> tuple[bool, Optional[str]]:
        if user_id == self.owner_id:
            return False, None
        async with self.conn.execute(
            "SELECT is_banned, ban_reason FROM users WHERE user_id = ?",
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
            if row and row["is_banned"]:
                return True, row["ban_reason"]
            return False, None

    async def set_user_ban(self, user_id: int, banned: bool, reason: Optional[str] = None) -> bool:
        if user_id == self.owner_id:
            return False
        now = self._now()
        await self.conn.execute(
            """
            INSERT INTO users (user_id, username, full_name, is_banned, ban_reason, joined_at, last_seen_at)
            VALUES (?, NULL, 'Unknown User', ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                is_banned = excluded.is_banned,
                ban_reason = excluded.ban_reason
            """,
            (user_id, 1 if banned else 0, reason if banned else None, now, now),
        )
        await self.conn.commit()
        return True

    async def list_all_user_ids(self, *, exclude_banned: bool = True) -> list[int]:
        if exclude_banned:
            sql = "SELECT user_id FROM users WHERE is_banned = 0 ORDER BY user_id"
        else:
            sql = "SELECT user_id FROM users ORDER BY user_id"
        async with self.conn.execute(sql) as cur:
            rows = await cur.fetchall()
            return [int(r["user_id"]) for r in rows]

    # ------------------------------------------------------------------
    # Admins
    # ------------------------------------------------------------------

    async def is_admin(self, user_id: int) -> bool:
        if user_id == self.owner_id:
            return True
        async with self.conn.execute("SELECT 1 FROM admins WHERE user_id = ?", (user_id,)) as cur:
            return (await cur.fetchone()) is not None

    async def get_all_admin_ids(self) -> list[int]:
        ids = {self.owner_id}
        async with self.conn.execute("SELECT user_id FROM admins") as cur:
            for r in await cur.fetchall():
                ids.add(int(r["user_id"]))
        return sorted(ids)

    async def list_admins(self) -> list[dict[str, Any]]:
        async with self.conn.execute("SELECT * FROM admins ORDER BY added_at DESC") as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def add_admin(
        self,
        user_id: int,
        added_by: int,
        username: Optional[str] = None,
        full_name: Optional[str] = None,
    ) -> None:
        now = self._now()
        await self.conn.execute(
            """
            INSERT INTO admins (user_id, username, full_name, added_by, added_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = COALESCE(excluded.username, admins.username),
                full_name = COALESCE(excluded.full_name, admins.full_name)
            """,
            (user_id, username, full_name, added_by, now),
        )
        await self.conn.commit()

    async def remove_admin(self, user_id: int) -> bool:
        if user_id == self.owner_id:
            return False
        cur = await self.conn.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Plans CRUD
    # ------------------------------------------------------------------

    async def create_plan(
        self,
        *,
        name: str,
        description: str,
        photo_file_id: str,
        price_inr: float,
        price_stars: int,
        channel_link: str,
        is_active: bool = True,
    ) -> int:
        now = self._now()
        async with self.conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_sort FROM plans") as cur:
            row = await cur.fetchone()
            next_sort = int(row["next_sort"]) if row else 1

        cur = await self.conn.execute(
            """
            INSERT INTO plans (
                name, description, photo_file_id, price_inr, price_stars,
                channel_link, is_active, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name.strip(),
                description.strip(),
                photo_file_id,
                float(price_inr),
                int(price_stars),
                channel_link.strip(),
                1 if is_active else 0,
                next_sort,
                now,
                now,
            ),
        )
        await self.conn.commit()
        return int(cur.lastrowid)

    async def get_plan(self, plan_id: int) -> Optional[dict[str, Any]]:
        async with self.conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def list_plans(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM plans"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY sort_order ASC, id ASC"
        async with self.conn.execute(sql) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def update_plan_field(self, plan_id: int, field: str, value: Any) -> bool:
        allowed = {"name", "description", "photo_file_id", "price_inr", "price_stars", "channel_link", "is_active"}
        if field not in allowed:
            raise ValueError(f"Unsupported plan field: {field}")
        now = self._now()
        cur = await self.conn.execute(
            f"UPDATE plans SET {field} = ?, updated_at = ? WHERE id = ?",
            (value, now, plan_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def toggle_plan_active(self, plan_id: int) -> Optional[bool]:
        plan = await self.get_plan(plan_id)
        if not plan:
            return None
        new_state = 0 if plan["is_active"] else 1
        await self.update_plan_field(plan_id, "is_active", new_state)
        return bool(new_state)

    async def move_plan_order(self, plan_id: int, direction: str) -> bool:
        """Move plan 'up' or 'down' among all plans by swapping sort_order values."""
        plans = await self.list_plans(active_only=False)
        idx = next((i for i, p in enumerate(plans) if p["id"] == plan_id), None)
        if idx is None:
            return False
        target_idx = idx - 1 if direction == "up" else idx + 1
        if target_idx < 0 or target_idx >= len(plans):
            return False

        # Normalize sort orders cleanly to avoid ties
        plans[idx], plans[target_idx] = plans[target_idx], plans[idx]
        now = self._now()
        for pos, p in enumerate(plans, start=1):
            await self.conn.execute(
                "UPDATE plans SET sort_order = ?, updated_at = ? WHERE id = ?",
                (pos, now, p["id"]),
            )
        await self.conn.commit()
        return True

    async def delete_plan(self, plan_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Orders & Duplicate UTR Protection
    # ------------------------------------------------------------------

    async def find_active_order_by_utr(self, utr_normalized: str) -> Optional[dict[str, Any]]:
        """Check if a UTR already exists in PENDING or APPROVED status."""
        async with self.conn.execute(
            """
            SELECT * FROM orders
            WHERE utr_normalized = ? AND status IN ('PENDING', 'APPROVED')
            LIMIT 1
            """,
            (utr_normalized,),
        ) as cur:
            return _row_to_dict(await cur.fetchone())

    async def create_order(
        self,
        *,
        user_id: int,
        user_full_name: str,
        username: Optional[str],
        plan: dict[str, Any],
        payment_method: str,
        screenshot_file_id: str,
        utr_raw: Optional[str] = None,
        utr_normalized: Optional[str] = None,
        proof_note: Optional[str] = None,
    ) -> dict[str, Any]:
        """Atomically insert a new PENDING order with unique sequential ID (ORD-1001+)."""
        method = payment_method.upper()
        if method == "UPI":
            amount_value = float(plan["price_inr"])
            amount_display = format_inr(amount_value)
        elif method == "STARS":
            amount_value = float(plan["price_stars"])
            amount_display = format_stars(int(plan["price_stars"]))
        else:
            raise ValueError(f"Invalid payment method: {payment_method}")

        if method == "UPI" and utr_normalized:
            existing = await self.find_active_order_by_utr(utr_normalized)
            if existing:
                raise DuplicateUTRError(existing)

        now = self._now()
        temp_id = f"TMP-{uuid.uuid4().hex}"

        try:
            cur = await self.conn.execute(
                """
                INSERT INTO orders (
                    order_id, user_id, user_full_name, username,
                    plan_id, plan_name, channel_link_snapshot,
                    payment_method, amount_display, amount_value,
                    screenshot_file_id, utr_raw, utr_normalized, proof_note,
                    status, delivery_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 'PENDING', ?, ?)
                """,
                (
                    temp_id,
                    user_id,
                    user_full_name or "User",
                    username,
                    plan["id"],
                    plan["name"],
                    plan["channel_link"],
                    method,
                    amount_display,
                    amount_value,
                    screenshot_file_id,
                    utr_raw,
                    utr_normalized,
                    proof_note,
                    now,
                    now,
                ),
            )
            row_id = int(cur.lastrowid)
            order_id = f"ORD-{1000 + row_id}"
            await self.conn.execute(
                "UPDATE orders SET order_id = ? WHERE id = ?",
                (order_id, row_id),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError as exc:
            await self.conn.rollback()
            if method == "UPI" and utr_normalized:
                existing = await self.find_active_order_by_utr(utr_normalized)
                if existing:
                    raise DuplicateUTRError(existing) from exc
            raise

        order = await self.get_order(order_id)
        assert order is not None
        return order

    async def get_order(self, order_id: str) -> Optional[dict[str, Any]]:
        oid = order_id.strip().upper().lstrip("#")
        async with self.conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def get_user_orders(self, user_id: int, *, limit: int = 10, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        async with self.conn.execute("SELECT COUNT(*) AS cnt FROM orders WHERE user_id = ?", (user_id,)) as cur:
            total = int((await cur.fetchone())["cnt"])
        async with self.conn.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]
        return rows, total

    async def list_orders(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 10,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        if status and status in {"PENDING", "APPROVED", "REJECTED"}:
            count_sql, count_args = "SELECT COUNT(*) AS cnt FROM orders WHERE status = ?", (status,)
            sql, args = "SELECT * FROM orders WHERE status = ? ORDER BY id DESC LIMIT ? OFFSET ?", (status, limit, offset)
        else:
            count_sql, count_args = "SELECT COUNT(*) AS cnt FROM orders", ()
            sql, args = "SELECT * FROM orders ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)

        async with self.conn.execute(count_sql, count_args) as cur:
            total = int((await cur.fetchone())["cnt"])
        async with self.conn.execute(sql, args) as cur:
            rows = [dict(r) for r in await cur.fetchall()]
        return rows, total

    async def list_all_orders_for_export(self) -> list[dict[str, Any]]:
        async with self.conn.execute("SELECT * FROM orders ORDER BY id DESC") as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def search_orders(self, query: str, *, limit: int = 15) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []
        q_norm = q.upper().lstrip("#")
        like_q = f"%{q_norm}%"
        params: list[Any] = [q_norm, like_q, like_q]
        sql = """
            SELECT * FROM orders
            WHERE UPPER(order_id) = ?
               OR UPPER(COALESCE(utr_normalized, '')) LIKE ?
               OR UPPER(COALESCE(username, '')) LIKE ?
        """
        if q.isdigit():
            sql += " OR user_id = ?"
            params.append(int(q))
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        async with self.conn.execute(sql, tuple(params)) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def approve_order_atomic(
        self,
        order_id: str,
        *,
        reviewed_by: int,
        reviewed_by_name: str,
    ) -> tuple[bool, Optional[dict[str, Any]]]:
        """Atomically transition PENDING -> APPROVED to prevent race conditions / double clicks."""
        oid = order_id.strip().upper().lstrip("#")
        now = self._now()
        cur = await self.conn.execute(
            """
            UPDATE orders
            SET status = 'APPROVED',
                reviewed_by = ?,
                reviewed_by_name = ?,
                reviewed_at = ?,
                updated_at = ?
            WHERE order_id = ? AND status = 'PENDING'
            """,
            (reviewed_by, reviewed_by_name, now, now, oid),
        )
        await self.conn.commit()
        updated = cur.rowcount == 1
        order = await self.get_order(oid)
        return updated, order

    async def reject_order_atomic(
        self,
        order_id: str,
        *,
        reviewed_by: int,
        reviewed_by_name: str,
        reason: Optional[str] = None,
    ) -> tuple[bool, Optional[dict[str, Any]]]:
        """Atomically transition PENDING -> REJECTED."""
        oid = order_id.strip().upper().lstrip("#")
        now = self._now()
        clean_reason = (reason or "").strip() or "Payment could not be verified."
        cur = await self.conn.execute(
            """
            UPDATE orders
            SET status = 'REJECTED',
                reject_reason = ?,
                reviewed_by = ?,
                reviewed_by_name = ?,
                reviewed_at = ?,
                updated_at = ?
            WHERE order_id = ? AND status = 'PENDING'
            """,
            (clean_reason, reviewed_by, reviewed_by_name, now, now, oid),
        )
        await self.conn.commit()
        updated = cur.rowcount == 1
        order = await self.get_order(oid)
        return updated, order

    async def update_delivery_status(self, order_id: str, status: str) -> None:
        if status not in {"PENDING", "SENT", "FAILED"}:
            raise ValueError(f"Invalid delivery status: {status}")
        now = self._now()
        delivered_at = now if status == "SENT" else None
        await self.conn.execute(
            """
            UPDATE orders
            SET delivery_status = ?,
                delivered_at = COALESCE(?, delivered_at),
                updated_at = ?
            WHERE order_id = ?
            """,
            (status, delivered_at, now, order_id),
        )
        await self.conn.commit()

    async def get_delivery_link_for_order(self, order: dict[str, Any]) -> tuple[str, bool]:
        """Fetch live stored channel link from plans table; fall back to snapshot if plan deleted.

        Returns (channel_link, from_live_plan).
        """
        plan_id = order.get("plan_id")
        if plan_id is not None:
            plan = await self.get_plan(int(plan_id))
            if plan and (plan.get("channel_link") or "").strip():
                return str(plan["channel_link"]).strip(), True
        return str(order.get("channel_link_snapshot") or "").strip(), False

    # ------------------------------------------------------------------
    # Stored Admin Notification Messages (to keep cards in sync)
    # ------------------------------------------------------------------

    async def save_order_admin_message(
        self,
        order_id: str,
        chat_id: int,
        message_id: int,
        *,
        has_photo: bool = True,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO order_admin_messages (order_id, chat_id, message_id, has_photo)
            VALUES (?, ?, ?, ?)
            """,
            (order_id, chat_id, message_id, 1 if has_photo else 0),
        )
        await self.conn.commit()

    async def get_order_admin_messages(self, order_id: str) -> list[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT chat_id, message_id, has_photo FROM order_admin_messages WHERE order_id = ?",
            (order_id,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    # ------------------------------------------------------------------
    # Force Subscribe Channels
    # ------------------------------------------------------------------

    async def add_or_update_force_sub_channel(
        self,
        *,
        channel_id: int,
        title: str,
        invite_link: str,
        added_by: int,
        username: Optional[str] = None,
        is_active: bool = True,
    ) -> int:
        now = self._now()
        clean_title = (title or str(channel_id)).strip()[:100]
        clean_username = username.lstrip("@").strip() if username else None
        await self.conn.execute(
            """
            INSERT INTO force_sub_channels (
                channel_id, title, username, invite_link, is_active, added_by, added_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                title = excluded.title,
                username = excluded.username,
                invite_link = excluded.invite_link,
                is_active = excluded.is_active
            """,
            (
                int(channel_id),
                clean_title,
                clean_username,
                invite_link.strip(),
                1 if is_active else 0,
                int(added_by),
                now,
            ),
        )
        await self.conn.commit()
        row = await self.get_force_sub_channel_by_tg_id(int(channel_id))
        assert row is not None
        return int(row["id"])

    async def list_force_sub_channels(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM force_sub_channels"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY id ASC"
        async with self.conn.execute(sql) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def get_force_sub_channel(self, record_id: int) -> Optional[dict[str, Any]]:
        async with self.conn.execute("SELECT * FROM force_sub_channels WHERE id = ?", (int(record_id),)) as cur:
            return _row_to_dict(await cur.fetchone())

    async def get_force_sub_channel_by_tg_id(self, channel_id: int) -> Optional[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT * FROM force_sub_channels WHERE channel_id = ?",
            (int(channel_id),),
        ) as cur:
            return _row_to_dict(await cur.fetchone())

    async def toggle_force_sub_channel(self, record_id: int) -> Optional[bool]:
        row = await self.get_force_sub_channel(record_id)
        if not row:
            return None
        new_state = 0 if row["is_active"] else 1
        await self.conn.execute(
            "UPDATE force_sub_channels SET is_active = ? WHERE id = ?",
            (new_state, int(record_id)),
        )
        await self.conn.commit()
        return bool(new_state)

    async def update_force_sub_invite_link(self, record_id: int, invite_link: str) -> bool:
        cur = await self.conn.execute(
            "UPDATE force_sub_channels SET invite_link = ? WHERE id = ?",
            (invite_link.strip(), int(record_id)),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def delete_force_sub_channel(self, record_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM force_sub_channels WHERE id = ?", (int(record_id),))
        await self.conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Dashboard Analytics
    # ------------------------------------------------------------------

    async def get_stats(self) -> dict[str, Any]:
        stats: dict[str, Any] = {}
        async with self.conn.execute("SELECT COUNT(*) AS cnt FROM users") as cur:
            stats["total_users"] = int((await cur.fetchone())["cnt"])
        async with self.conn.execute("SELECT COUNT(*) AS cnt FROM users WHERE is_banned = 1") as cur:
            stats["banned_users"] = int((await cur.fetchone())["cnt"])
        async with self.conn.execute("SELECT COUNT(*) AS cnt FROM plans") as cur:
            stats["total_plans"] = int((await cur.fetchone())["cnt"])
        async with self.conn.execute("SELECT COUNT(*) AS cnt FROM plans WHERE is_active = 1") as cur:
            stats["active_plans"] = int((await cur.fetchone())["cnt"])

        for s_key in ("PENDING", "APPROVED", "REJECTED"):
            async with self.conn.execute("SELECT COUNT(*) AS cnt FROM orders WHERE status = ?", (s_key,)) as cur:
                stats[f"orders_{s_key.lower()}"] = int((await cur.fetchone())["cnt"])

        async with self.conn.execute(
            "SELECT COALESCE(SUM(amount_value), 0) AS total FROM orders WHERE status = 'APPROVED' AND payment_method = 'UPI'"
        ) as cur:
            stats["revenue_inr"] = float((await cur.fetchone())["total"])

        async with self.conn.execute(
            "SELECT COALESCE(SUM(amount_value), 0) AS total FROM orders WHERE status = 'APPROVED' AND payment_method = 'STARS'"
        ) as cur:
            stats["revenue_stars"] = int((await cur.fetchone())["total"])

        return stats