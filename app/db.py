"""
db.py — Lapisan persistensi SQLite (WAL mode + transaksi atomik) untuk titiket.com.

Menyediakan koneksi terpusat, inisialisasi skema, transaksi atomik (`BEGIN IMMEDIATE`),
dan `SoldSeatStore` agar data user, sesi keranjang, kunci kursi sementara, kursi terjual,
pesanan, dan buku alamat bertahan lintas restart dan aman untuk konkurensi.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator, Sequence

DEFAULT_DB_REL = os.path.join("instance", "titiket.db")


class SeatAlreadySoldError(RuntimeError):
    """Dilempar saat kursi yang akan dibayar ternyata sudah terjual lebih dulu."""

    def __init__(self, seat_ids: Sequence[str]) -> None:
        self.seat_ids = list(seat_ids)
        joined = ", ".join(self.seat_ids)
        super().__init__(f"Kursi sudah terjual: {joined}")


def resolve_db_path(app=None) -> str:
    """Tentukan path file SQLite utama dari konfigurasi aplikasi atau environment."""
    if app is not None:
        for key in ("DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"):
            val = app.config.get(key)
            if val and isinstance(val, str):
                return val
    env_path = os.environ.get("TIKETPOV_DATABASE_PATH") or os.environ.get("DATABASE_PATH")
    if env_path:
        return env_path
    if app is not None and getattr(app, "instance_path", None):
        return os.path.join(app.instance_path, "titiket.db")
    return DEFAULT_DB_REL


def _ensure_parent_dir(db_path: str) -> None:
    if db_path == ":memory:" or db_path.startswith("file:"):
        return
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def connect_sqlite(db_path: str) -> sqlite3.Connection:
    """Buka koneksi SQLite dengan WAL mode, foreign keys, dan busy_timeout."""
    _ensure_parent_dir(db_path)
    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    if db_path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


@contextmanager
def get_connection(db_path: str) -> Iterator[sqlite3.Connection]:
    """Context manager koneksi baca/tulis standar."""
    conn = connect_sqlite(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(db_path: str) -> Iterator[sqlite3.Connection]:
    """Context manager transaksi tulis atomik (`BEGIN IMMEDIATE`)."""
    conn = connect_sqlite(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]) for row in rows}


_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL DEFAULT '',
        full_name TEXT NOT NULL DEFAULT '',
        npm TEXT,
        is_ui_student BOOLEAN DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS password_reset_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL,
        token TEXT UNIQUE NOT NULL,
        expires_at TIMESTAMP NOT NULL,
        used BOOLEAN DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS otp_codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL,
        code TEXT NOT NULL,
        expires_at TIMESTAMP NOT NULL,
        used BOOLEAN DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS seat_locks (
        lock_key TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        expires_at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_seat_locks_owner ON seat_locks(owner)",
    "CREATE INDEX IF NOT EXISTS idx_seat_locks_expires ON seat_locks(expires_at)",
    """
    CREATE TABLE IF NOT EXISTS sold_seats (
        screening_key TEXT NOT NULL,
        seat_id TEXT NOT NULL,
        venue_id TEXT NOT NULL,
        order_code TEXT NOT NULL,
        owner_key TEXT NOT NULL,
        sold_at TEXT NOT NULL,
        PRIMARY KEY (screening_key, seat_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sold_seats_order ON sold_seats(order_code)",
    "CREATE INDEX IF NOT EXISTS idx_sold_seats_venue ON sold_seats(venue_id, screening_key)",
    """
    CREATE TABLE IF NOT EXISTS orders (
        code TEXT PRIMARY KEY,
        owner_key TEXT NOT NULL,
        status TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'ticket',
        created_at TEXT NOT NULL,
        created_ts REAL NOT NULL,
        expires_ts REAL,
        paid_at TEXT,
        cancelled_at TEXT,
        cancel_reason TEXT,
        buyer_json TEXT NOT NULL,
        attendees_json TEXT NOT NULL,
        method_key TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL DEFAULT '',
        payment_kind TEXT NOT NULL DEFAULT '',
        payment_code TEXT NOT NULL DEFAULT '',
        deeplink TEXT NOT NULL DEFAULT '',
        items_json TEXT NOT NULL,
        addons_json TEXT NOT NULL,
        merch_items_json TEXT NOT NULL,
        shipping_address_json TEXT,
        totals_json TEXT NOT NULL,
        viz_href TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_orders_owner_created ON orders(owner_key, created_ts DESC)",
    "CREATE INDEX IF NOT EXISTS idx_orders_status_expires ON orders(status, expires_ts)",
    """
    CREATE TABLE IF NOT EXISTS cart_items (
        owner_key TEXT NOT NULL,
        item_key TEXT NOT NULL,
        screening_key TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        position INTEGER NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (owner_key, item_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_cart_items_owner_pos ON cart_items(owner_key, position)",
    """
    CREATE TABLE IF NOT EXISTS addon_cart_items (
        owner_key TEXT NOT NULL,
        item_id TEXT NOT NULL,
        qty INTEGER NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (owner_key, item_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS merch_cart_items (
        owner_key TEXT NOT NULL,
        item_id TEXT NOT NULL,
        qty INTEGER NOT NULL,
        PRIMARY KEY (owner_key, item_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_addresses (
        id TEXT PRIMARY KEY,
        owner_key TEXT NOT NULL,
        tag TEXT NOT NULL,
        label TEXT NOT NULL,
        recipient TEXT NOT NULL,
        phone TEXT NOT NULL,
        street TEXT NOT NULL,
        city TEXT NOT NULL,
        coords TEXT NOT NULL,
        is_default INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_user_addresses_owner ON user_addresses(owner_key, created_at)",
    """
    CREATE TABLE IF NOT EXISTS rate_limits (
        bucket_key TEXT PRIMARY KEY,
        count INTEGER NOT NULL,
        reset_at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rate_limits_reset ON rate_limits(reset_at)",
)


def init_db(db_path: str) -> None:
    """Inisialisasi seluruh tabel dan indeks aplikasi secara idempoten."""
    with transaction(db_path) as conn:
        for stmt in _SCHEMA_STATEMENTS:
            conn.execute(stmt)

        # Migrasi ringan bila tabel users dibuat oleh skema lama sebelum ada kolom npm/is_ui_student.
        user_cols = _column_names(conn, "users")
        if "full_name" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT ''")
        if "npm" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN npm TEXT")
        if "is_ui_student" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_ui_student BOOLEAN DEFAULT 0")


def make_screening_key(
    venue_id: str,
    event_id: str | None = None,
    cinema: str | None = None,
    date: str | None = None,
    time_slot: str | None = None,
) -> str:
    """Bangun kunci penayangan kanonik agar ketersediaan kursi terpisah per jadwal & lokasi."""
    parts = [
        (venue_id or "").strip(),
        (event_id or "").strip(),
        (cinema or "").strip(),
        (date or "").strip(),
        (time_slot or "").strip(),
    ]
    return "|".join(parts)


class SoldSeatStore:
    """Penyimpan kursi terjual di SQLite agar pembelian bertahan lintas restart & mencegah double-booking."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        init_db(db_path)

    def is_sold(self, screening_key: str, seat_id: str) -> bool:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT 1 FROM sold_seats WHERE screening_key = ? AND seat_id = ?",
                (screening_key, seat_id),
            ).fetchone()
            return row is not None

    def sold_set(self, screening_key: str) -> set[str]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT seat_id FROM sold_seats WHERE screening_key = ?",
                (screening_key,),
            ).fetchall()
            return {str(row["seat_id"]) for row in rows}

    def mark_sold(
        self,
        screening_key: str,
        venue_id: str,
        seat_ids: Sequence[str],
        order_code: str,
        owner_key: str,
        sold_at: str,
    ) -> list[str]:
        """Tandai sekumpulan kursi sebagai terjual secara atomik dalam satu transaksi."""
        clean_seats = [str(s) for s in seat_ids if str(s)]
        if not clean_seats:
            return []
        with transaction(self.db_path) as conn:
            placeholders = ", ".join(["?"] * len(clean_seats))
            existing = conn.execute(
                f"SELECT seat_id FROM sold_seats WHERE screening_key = ? AND seat_id IN ({placeholders})",
                [screening_key, *clean_seats],
            ).fetchall()
            if existing:
                raise SeatAlreadySoldError([str(row["seat_id"]) for row in existing])
            conn.executemany(
                """
                INSERT INTO sold_seats (screening_key, seat_id, venue_id, order_code, owner_key, sold_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [(screening_key, sid, venue_id, order_code, owner_key, sold_at) for sid in clean_seats],
            )
        return clean_seats

    def _mark_sold_many_with_conn(
        self,
        conn: sqlite3.Connection,
        clean: list[tuple[str, str, str]],
        order_code: str,
        owner_key: str,
        sold_at: str,
    ) -> list[str]:
        conflicts: list[str] = []
        to_insert: list[tuple[str, str, str, str, str, str]] = []
        for sk, vid, sid in clean:
            row = conn.execute(
                "SELECT order_code FROM sold_seats WHERE screening_key = ? AND seat_id = ?",
                (sk, sid),
            ).fetchone()
            if row is not None:
                if str(row["order_code"]) != order_code:
                    conflicts.append(sid)
                continue
            to_insert.append((sk, sid, vid, order_code, owner_key, sold_at))
        if conflicts:
            raise SeatAlreadySoldError(conflicts)
        if to_insert:
            conn.executemany(
                """
                INSERT INTO sold_seats (screening_key, seat_id, venue_id, order_code, owner_key, sold_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                to_insert,
            )
        return [sid for _, _, sid in clean]

    def mark_sold_many(
        self,
        entries: Sequence[tuple[str, str, str]],
        order_code: str,
        owner_key: str,
        sold_at: str,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> list[str]:
        """Tandai banyak kursi lintas screening sebagai terjual secara atomik (idempoten per order_code)."""
        clean = [(str(sk), str(vid), str(sid)) for sk, vid, sid in entries if sk and sid]
        if not clean:
            return []
        if conn is not None:
            return self._mark_sold_many_with_conn(conn, clean, order_code, owner_key, sold_at)
        with transaction(self.db_path) as tx_conn:
            return self._mark_sold_many_with_conn(tx_conn, clean, order_code, owner_key, sold_at)
