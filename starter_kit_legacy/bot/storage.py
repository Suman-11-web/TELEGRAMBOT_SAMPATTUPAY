"""Thread-safe SQLite persistence for Telegram orders, promos, and webhook idempotency."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass


@dataclass
class OrderRecord:
    order_id: str
    chat_id: int
    username: str
    customer_name: str
    product_slug: str
    product_name: str
    amount_paise: int
    promo_code: str
    status: str  # PENDING | UNDER_REVIEW | PAID | EXPIRED | FAILED
    live_intent_token: str
    transaction_ref: str
    upi_deep_link: str
    utr: str
    fulfilled: bool
    created_at: int
    updated_at: int


class OrderStore:
    def __init__(self, db_path: str = "sampattupay_telegram.db") -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    customer_name TEXT NOT NULL DEFAULT '',
                    product_slug TEXT NOT NULL,
                    product_name TEXT NOT NULL,
                    amount_paise INTEGER NOT NULL,
                    promo_code TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    live_intent_token TEXT NOT NULL DEFAULT '',
                    transaction_ref TEXT NOT NULL DEFAULT '',
                    upi_deep_link TEXT NOT NULL DEFAULT '',
                    utr TEXT NOT NULL DEFAULT '',
                    fulfilled INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_promos (
                    chat_id INTEGER PRIMARY KEY,
                    promo_code TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS webhook_events (
                    event_key TEXT PRIMARY KEY,
                    event_name TEXT NOT NULL,
                    order_id TEXT NOT NULL DEFAULT '',
                    received_at INTEGER NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def set_user_promo(self, chat_id: int, promo_code: str) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_promos (chat_id, promo_code, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET promo_code = excluded.promo_code, updated_at = excluded.updated_at
                """,
                (chat_id, promo_code.strip().upper(), now),
            )
            self._conn.commit()

    def get_user_promo(self, chat_id: int) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT promo_code FROM user_promos WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            return str(row["promo_code"]) if row else ""

    def create_order(
        self,
        *,
        order_id: str,
        chat_id: int,
        username: str,
        customer_name: str,
        product_slug: str,
        product_name: str,
        amount_paise: int,
        promo_code: str = "",
        live_intent_token: str = "",
        transaction_ref: str = "",
        upi_deep_link: str = "",
    ) -> OrderRecord:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO orders (
                    order_id, chat_id, username, customer_name, product_slug, product_name,
                    amount_paise, promo_code, status, live_intent_token, transaction_ref,
                    upi_deep_link, utr, fulfilled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, '', 0, ?, ?)
                """,
                (
                    order_id,
                    chat_id,
                    username,
                    customer_name,
                    product_slug,
                    product_name,
                    amount_paise,
                    promo_code,
                    live_intent_token,
                    transaction_ref,
                    upi_deep_link,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_order(order_id)  # type: ignore[return-value]

    def get_order(self, order_id: str) -> OrderRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            return self._row_to_order(row) if row else None

    def get_order_by_ref_or_id(self, order_id: str = "", transaction_ref: str = "") -> OrderRecord | None:
        with self._lock:
            if order_id:
                row = self._conn.execute(
                    "SELECT * FROM orders WHERE order_id = ?", (order_id,)
                ).fetchone()
                if row:
                    return self._row_to_order(row)
            if transaction_ref:
                row = self._conn.execute(
                    "SELECT * FROM orders WHERE transaction_ref = ?", (transaction_ref,)
                ).fetchone()
                if row:
                    return self._row_to_order(row)
            return None

    def list_orders_for_chat(self, chat_id: int, limit: int = 10) -> list[OrderRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM orders WHERE chat_id = ? ORDER BY created_at DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
            return [self._row_to_order(r) for r in rows]

    def mark_order_status(self, order_id: str, status: str, utr: str = "") -> OrderRecord | None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                UPDATE orders
                SET status = ?, utr = CASE WHEN ? != '' THEN ? ELSE utr END, updated_at = ?
                WHERE order_id = ?
                """,
                (status, utr, utr, now, order_id),
            )
            self._conn.commit()
            return self.get_order(order_id)

    def mark_paid_and_claim_fulfillment(
        self, order_id: str, utr: str = "", reference_code: str = ""
    ) -> tuple[OrderRecord | None, bool]:
        """Atomically mark an order PAID and return (order, should_fulfill_now)."""
        now = int(time.time())
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if not row:
                return None, False
            already_fulfilled = bool(row["fulfilled"])
            self._conn.execute(
                """
                UPDATE orders
                SET status = 'PAID',
                    utr = CASE WHEN ? != '' THEN ? ELSE utr END,
                    transaction_ref = CASE WHEN ? != '' THEN ? ELSE transaction_ref END,
                    fulfilled = 1,
                    updated_at = ?
                WHERE order_id = ?
                """,
                (utr, utr, reference_code, reference_code, now, order_id),
            )
            self._conn.commit()
            updated = self.get_order(order_id)
            return updated, (not already_fulfilled)

    def record_webhook_event_once(self, event_key: str, event_name: str, order_id: str = "") -> bool:
        """Returns True if this webhook event has not been processed before."""
        now = int(time.time())
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO webhook_events (event_key, event_name, order_id, received_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (event_key, event_name, order_id, now),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    @staticmethod
    def _row_to_order(row: sqlite3.Row) -> OrderRecord:
        return OrderRecord(
            order_id=str(row["order_id"]),
            chat_id=int(row["chat_id"]),
            username=str(row["username"]),
            customer_name=str(row["customer_name"]),
            product_slug=str(row["product_slug"]),
            product_name=str(row["product_name"]),
            amount_paise=int(row["amount_paise"]),
            promo_code=str(row["promo_code"]),
            status=str(row["status"]),
            live_intent_token=str(row["live_intent_token"]),
            transaction_ref=str(row["transaction_ref"]),
            upi_deep_link=str(row["upi_deep_link"]),
            utr=str(row["utr"]),
            fulfilled=bool(row["fulfilled"]),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
        )
