"""db.py: Layer koneksi dual-mode (Supabase PostgreSQL + SQLite fallback untuk testing).

Aman untuk Supabase Transaction Pooler (PgBouncer port 6543) dan Vercel Serverless:
- Menggunakan psycopg2-binary (tanpa server-side prepared statements -> nol DuplicatePreparedStatement).
- Memaksa sslmode=require pada koneksi PostgreSQL.
- Setiap konteks `get_connection()` membuka dan menutup koneksi secara bersih.
- Saat `TESTING=True`, `PYTEST_CURRENT_TEST` aktif, atau `db_path` eksplisit diberikan,
  selalu memakai SQLite lokal agar pytest tidak pernah menyentuh data produksi di Supabase.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import current_app

try:
    import psycopg2
    import psycopg2.extras
except ImportError:  # pragma: no cover
    psycopg2 = None  # type: ignore[assignment]

_SCHEMA_READY: set[str] = set()
_SCHEMA_LOCK = threading.Lock()


def is_postgres_url(url: str | None) -> bool:
    if not url:
        return False
    low = str(url).strip().lower()
    return low.startswith("postgres://") or low.startswith("postgresql://")


def normalize_postgres_url(url: str) -> str:
    clean = url.strip()
    if clean.startswith("postgres://"):
        clean = "postgresql://" + clean[len("postgres://") :]
    parts = urlsplit(clean)
    query_pairs = dict(parse_qsl(parts.query, keep_blank_values=True))
    query_pairs.setdefault("sslmode", "require")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_pairs), parts.fragment))


def resolve_db_target(db_path: str | None = None) -> tuple[str, str]:
    """Kembalikan tuple `(dialect, target)` -> `('postgres', dsn)` atau `('sqlite', filepath)`."""
    if db_path:
        if is_postgres_url(db_path):
            return ("postgres", normalize_postgres_url(db_path))
        return ("sqlite", db_path)

    in_testing = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    app_db_path: str | None = None
    app_db_url: str | None = None

    try:
        if current_app:
            if current_app.config.get("TESTING"):
                in_testing = True
            for key in ("DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"):
                val = current_app.config.get(key)
                if val and isinstance(val, str):
                    app_db_path = val
                    break
            url_val = current_app.config.get("DATABASE_URL")
            if url_val and isinstance(url_val, str):
                app_db_url = url_val
    except RuntimeError:
        pass

    if in_testing:
        return ("sqlite", app_db_path or "instance/titiket_test.db")

    candidate_url = app_db_url or os.environ.get("DATABASE_URL") or ""
    if is_postgres_url(candidate_url):
        return ("postgres", normalize_postgres_url(candidate_url))

    return ("sqlite", app_db_path or "instance/titiket.db")


def _adapt_sql(sql: str, dialect: str) -> str:
    if dialect == "postgres":
        return sql.replace("?", "%s")
    return sql


class DBConnection:
    """Wrapper tipis agar query SQLite dan PostgreSQL memakai API seragam."""

    def __init__(self, raw_conn: Any, dialect: str) -> None:
        self.raw = raw_conn
        self.dialect = dialect

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        adapted = _adapt_sql(sql, self.dialect)
        if self.dialect == "postgres":
            cur = self.raw.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(adapted, params)
            return cur
        return self.raw.execute(adapted, params)

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if self.dialect == "postgres":
            cur.close()
        return dict(row) if row is not None else None

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        if self.dialect == "postgres":
            cur.close()
        return [dict(r) for r in rows]

    def insert_returning_id(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        if self.dialect == "postgres":
            sql_pg = sql.rstrip().rstrip(";") + " RETURNING id"
            cur = self.execute(sql_pg, params)
            row = cur.fetchone()
            cur.close()
            return int(row["id"]) if row else 0
        cur = self.execute(sql, params)
        return int(cur.lastrowid or 0)

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()


_PG_SCHEMA_STMTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        npm TEXT,
        is_ui_student BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS password_reset_tokens (
        id SERIAL PRIMARY KEY,
        email TEXT NOT NULL,
        token TEXT UNIQUE NOT NULL,
        expires_at TEXT NOT NULL,
        used BOOLEAN DEFAULT FALSE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS otp_codes (
        id SERIAL PRIMARY KEY,
        email TEXT NOT NULL,
        code TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used BOOLEAN DEFAULT FALSE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_preferences (
        user_id INTEGER PRIMARY KEY,
        age INTEGER,
        city TEXT,
        favorite_genres TEXT,
        liked_movie_ids TEXT,
        onboarding_skipped INTEGER DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        code TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        status TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'ticket',
        buyer_name TEXT,
        buyer_email TEXT,
        method_key TEXT,
        method_label TEXT,
        payment_code TEXT,
        total_amount INTEGER DEFAULT 0,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        expires_ts DOUBLE PRECISION DEFAULT 0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_orders_owner_updated ON orders (owner, updated_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS order_items (
        id SERIAL PRIMARY KEY,
        order_code TEXT NOT NULL,
        event_id TEXT,
        venue_id TEXT,
        seat_id TEXT,
        seat_label TEXT,
        category TEXT,
        price INTEGER DEFAULT 0,
        pov_json TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_order_items_code ON order_items (order_code)
    """,
    """
    CREATE TABLE IF NOT EXISTS booked_seats (
        seat_key TEXT PRIMARY KEY,
        order_code TEXT NOT NULL,
        owner TEXT NOT NULL,
        event_id TEXT,
        venue_id TEXT,
        seat_id TEXT,
        status TEXT NOT NULL,
        expires_ts DOUBLE PRECISION DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_booked_seats_order ON booked_seats (order_code)
    """,
)

_SQLITE_SCHEMA_STMTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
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
    CREATE TABLE IF NOT EXISTS user_preferences (
        user_id INTEGER PRIMARY KEY,
        age INTEGER,
        city TEXT,
        favorite_genres TEXT,
        liked_movie_ids TEXT,
        onboarding_skipped INTEGER DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        code TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        status TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'ticket',
        buyer_name TEXT,
        buyer_email TEXT,
        method_key TEXT,
        method_label TEXT,
        payment_code TEXT,
        total_amount INTEGER DEFAULT 0,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        expires_ts REAL DEFAULT 0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_orders_owner_updated ON orders (owner, updated_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_code TEXT NOT NULL,
        event_id TEXT,
        venue_id TEXT,
        seat_id TEXT,
        seat_label TEXT,
        category TEXT,
        price INTEGER DEFAULT 0,
        pov_json TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_order_items_code ON order_items (order_code)
    """,
    """
    CREATE TABLE IF NOT EXISTS booked_seats (
        seat_key TEXT PRIMARY KEY,
        order_code TEXT NOT NULL,
        owner TEXT NOT NULL,
        event_id TEXT,
        venue_id TEXT,
        seat_id TEXT,
        status TEXT NOT NULL,
        expires_ts REAL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_booked_seats_order ON booked_seats (order_code)
    """,
)


def ensure_schema(conn: DBConnection, cache_key: str) -> None:
    if cache_key in _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if cache_key in _SCHEMA_READY:
            return
        stmts = _PG_SCHEMA_STMTS if conn.dialect == "postgres" else _SQLITE_SCHEMA_STMTS
        for stmt in stmts:
            cur = conn.execute(stmt)
            if conn.dialect == "postgres":
                cur.close()
        conn.commit()
        _SCHEMA_READY.add(cache_key)


def reset_schema_cache() -> None:
    with _SCHEMA_LOCK:
        _SCHEMA_READY.clear()


@contextmanager
def get_connection(db_path: str | None = None, *, init_schema: bool = True):
    """Context manager koneksi DB (PostgreSQL atau SQLite) yang selalu ditutup bersih."""
    dialect, target = resolve_db_target(db_path)
    if dialect == "postgres":
        if psycopg2 is None:
            raise RuntimeError("Driver psycopg2-binary belum terpasang.")
        raw = psycopg2.connect(target, connect_timeout=10)
    else:
        parent = os.path.dirname(target)
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)
        raw = sqlite3.connect(target)
        raw.row_factory = sqlite3.Row

    conn = DBConnection(raw, dialect)
    try:
        if init_schema:
            ensure_schema(conn, f"{dialect}:{target}")
        yield conn
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> tuple[str, str]:
    """Pastikan seluruh tabel tersedia pada target DB aktif."""
    dialect, target = resolve_db_target(db_path)
    with get_connection(db_path, init_schema=True):
        pass
    return (dialect, target)
