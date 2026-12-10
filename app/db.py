"""
db.py — Lapisan persistensi terpadu: SQLite WAL lokal & Turso (libSQL / Hrana HTTP v2 / Embedded Replica).

Menyediakan koneksi terpusat, resolusi konfigurasi (SQLite lokal vs Turso Cloud), inisialisasi
skema + migrasi ringan, transaksi atomik (`BEGIN IMMEDIATE`), health check, dan `SoldSeatStore`
agar data user, sesi keranjang, kunci kursi sementara, kursi terjual, pesanan, rate limit, dan
buku alamat bertahan lintas restart dan aman untuk konkurensi.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator, Sequence, Union

from engines.turso_client import (
    DatabaseConfig,
    DatabaseError,
    DbRow,
    HranaHttpConnection,
    IntegrityError,
    LibsqlReplicaConnection,
    TursoConfigError,
    build_turso_config,
    connect_turso_replica,
    is_turso_url,
)

DEFAULT_DB_REL = os.path.join("instance", "titiket.db")
DbTarget = Union[str, DatabaseConfig]

_INIT_CACHE_LOCK = threading.Lock()
_INIT_CACHE: dict[str, tuple[int, int] | None] = {}


class SeatAlreadySoldError(RuntimeError):
    """Dilempar saat kursi yang akan dibayar ternyata sudah terjual lebih dulu."""

    def __init__(self, seat_ids: Sequence[str]) -> None:
        self.seat_ids = list(seat_ids)
        joined = ", ".join(self.seat_ids)
        super().__init__(f"Kursi sudah terjual: {joined}")


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _parse_optional_float(value: Any) -> float | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = float(raw)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def is_serverless_env() -> bool:
    """True saat berjalan di Vercel Serverless atau AWS Lambda (filesystem aplikasi read-only)."""
    return bool(
        str(os.environ.get("VERCEL") or "").strip()
        or str(os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or "").strip()
    )


def _resolve_local_db_path(app=None) -> str:
    if app is not None:
        for key in ("DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"):
            val = app.config.get(key)
            if val and isinstance(val, str) and not is_turso_url(val):
                return val
    env_path = os.environ.get("TIKETPOV_DATABASE_PATH") or os.environ.get("DATABASE_PATH")
    if env_path and not is_turso_url(env_path):
        return env_path
    if is_serverless_env():
        return os.path.join(tempfile.gettempdir(), "titiket.db")
    if app is not None and getattr(app, "instance_path", None):
        return os.path.join(app.instance_path, "titiket.db")
    return DEFAULT_DB_REL


def resolve_db_config(app=None) -> DatabaseConfig:
    """Tentukan target database aktif (Turso Cloud HTTP, Turso Embedded Replica, atau SQLite lokal).

    Aturan isolasi pengujian:
    - Saat `app.config['TESTING']` bernilai True, `TURSO_DATABASE_URL` dari environment diabaikan
      kecuali secara eksplisit diberikan di `app.config['TURSO_DATABASE_URL']`. Ini menjamin test
      suite tidak pernah menyentuh database Turso produksi secara tidak sengaja.
    """
    if app is not None:
        cached = app.config.get("DATABASE_CONFIG")
        if isinstance(cached, DatabaseConfig):
            return cached

    testing = bool(app.config.get("TESTING", False)) if app is not None else False
    cfg_turso_url = str(app.config.get("TURSO_DATABASE_URL") or "").strip() if app is not None else ""
    env_turso_url = "" if testing else str(os.environ.get("TURSO_DATABASE_URL") or "").strip()

    turso_url = cfg_turso_url or env_turso_url
    if not turso_url and app is not None:
        for key in ("DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"):
            val = app.config.get(key)
            if isinstance(val, str) and is_turso_url(val):
                turso_url = val.strip()
                break
    if not turso_url and not testing:
        for env_key in ("TIKETPOV_DATABASE_PATH", "DATABASE_PATH"):
            val = str(os.environ.get(env_key) or "").strip()
            if is_turso_url(val):
                turso_url = val
                break

    if turso_url:
        cfg_token = str(app.config.get("TURSO_AUTH_TOKEN") or "").strip() if app is not None else ""
        env_token = "" if (testing and cfg_turso_url and "TURSO_AUTH_TOKEN" in (app.config if app else {})) else (
            "" if testing else str(os.environ.get("TURSO_AUTH_TOKEN") or "").strip()
        )
        auth_token = cfg_token or env_token

        if app is not None and "TURSO_EMBEDDED_REPLICA" in app.config:
            embedded = _parse_bool(app.config.get("TURSO_EMBEDDED_REPLICA"))
        else:
            embedded = False if (testing or is_serverless_env()) else _parse_bool(os.environ.get("TURSO_EMBEDDED_REPLICA"))

        if app is not None and "TURSO_SYNC_INTERVAL" in app.config:
            sync_interval = _parse_optional_float(app.config.get("TURSO_SYNC_INTERVAL"))
        else:
            sync_interval = None if testing else _parse_optional_float(os.environ.get("TURSO_SYNC_INTERVAL"))

        local_replica_path = ""
        if embedded:
            local_replica_path = (
                str(app.config.get("TURSO_REPLICA_PATH") or "").strip() if app is not None else ""
            ) or ("" if testing else str(os.environ.get("TURSO_REPLICA_PATH") or "").strip())
            if not local_replica_path:
                local_replica_path = _resolve_local_db_path(app)

        return build_turso_config(
            turso_url,
            auth_token,
            embedded_replica=embedded,
            local_path=local_replica_path,
            sync_interval=sync_interval,
        )

    return DatabaseConfig(backend="sqlite", local_path=_resolve_local_db_path(app))


def resolve_db_path(app=None) -> DbTarget:
    """Kembalikan path SQLite lokal (`str`) atau `DatabaseConfig` bila backend Turso aktif."""
    cfg = resolve_db_config(app)
    return cfg if cfg.is_turso else cfg.local_path


def coerce_db_config(target: DbTarget) -> DatabaseConfig:
    """Ubah string path/URL atau `DatabaseConfig` menjadi `DatabaseConfig` kanonik."""
    if isinstance(target, DatabaseConfig):
        return target
    raw = str(target or "").strip()
    if is_turso_url(raw):
        return build_turso_config(raw, os.environ.get("TURSO_AUTH_TOKEN", ""))
    return DatabaseConfig(backend="sqlite", local_path=raw or DEFAULT_DB_REL)


def _ensure_parent_dir(db_path: str) -> None:
    if not db_path or db_path == ":memory:" or db_path.startswith("file:"):
        return
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def connect_sqlite(db_path: DbTarget) -> Any:
    """Buka koneksi database sesuai target (SQLite WAL lokal, Turso Hrana HTTP, atau Turso Replica)."""
    cfg = coerce_db_config(db_path)
    if cfg.backend == "turso-http":
        return HranaHttpConnection(cfg)
    if cfg.backend == "turso-replica":
        return connect_turso_replica(cfg)

    _ensure_parent_dir(cfg.local_path)
    conn = sqlite3.connect(cfg.local_path, timeout=30.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    if cfg.local_path != ":memory:":
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        except sqlite3.OperationalError:
            pass
    return conn


connect_db = connect_sqlite


@contextmanager
def get_connection(db_path: DbTarget) -> Iterator[Any]:
    """Context manager koneksi baca/tulis standar (lokal SQLite atau Turso)."""
    conn = connect_db(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(db_path: DbTarget) -> Iterator[Any]:
    """Context manager transaksi tulis atomik (`BEGIN IMMEDIATE`) di SQLite maupun Turso."""
    conn = connect_db(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except (sqlite3.Error, DatabaseError):
            pass
        raise
    finally:
        conn.close()


def _column_names(conn: Any, table: str) -> set[str]:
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
        google_sub TEXT,
        has_local_password BOOLEAN DEFAULT 1,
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
    CREATE TABLE IF NOT EXISTS rate_limits (
        bucket_key TEXT PRIMARY KEY,
        count INTEGER NOT NULL,
        reset_at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rate_limits_reset ON rate_limits(reset_at)",
)

ALL_TABLES: tuple[str, ...] = (
    "users",
    "password_reset_tokens",
    "otp_codes",
    "seat_locks",
    "sold_seats",
    "orders",
    "cart_items",
    "addon_cart_items",
    "merch_cart_items",
    "user_addresses",
    "user_preferences",
    "rate_limits",
)


def _file_identity(path: str) -> tuple[int, int] | None:
    if not path or path == ":memory:" or path.startswith("file:"):
        return None
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def reset_init_cache() -> None:
    """Bersihkan cache inisialisasi skema (berguna untuk pengujian & CLI migrasi)."""
    with _INIT_CACHE_LOCK:
        _INIT_CACHE.clear()


def init_db(db_path: DbTarget, *, force: bool = False) -> None:
    """Inisialisasi seluruh tabel dan indeks aplikasi secara idempoten (SQLite lokal & Turso)."""
    cfg = coerce_db_config(db_path)
    cache_key = cfg.cache_key

    if not force and cfg.local_path != ":memory:":
        with _INIT_CACHE_LOCK:
            if cache_key in _INIT_CACHE:
                if cfg.is_remote_http:
                    return
                if _INIT_CACHE[cache_key] is not None and _INIT_CACHE[cache_key] == _file_identity(cfg.local_path):
                    return

    with transaction(cfg) as conn:
        if isinstance(conn, HranaHttpConnection):
            conn.execute_batch(_SCHEMA_STATEMENTS)
        else:
            for stmt in _SCHEMA_STATEMENTS:
                conn.execute(stmt)

        # Migrasi ringan bila tabel users dibuat oleh skema lama sebelum ada kolom OAuth/SSO terbaru.
        user_cols = _column_names(conn, "users")
        if "full_name" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT ''")
        if "npm" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN npm TEXT")
        if "is_ui_student" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_ui_student BOOLEAN DEFAULT 0")
        if "google_sub" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
        if "has_local_password" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN has_local_password BOOLEAN DEFAULT 1")
            conn.execute(
                "UPDATE users SET has_local_password = 0 "
                "WHERE is_ui_student = 1 OR LOWER(email) LIKE '%@google.auth'"
            )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub "
            "ON users(google_sub) WHERE google_sub IS NOT NULL"
        )

    if cfg.local_path != ":memory:":
        with _INIT_CACHE_LOCK:
            _INIT_CACHE[cache_key] = None if cfg.is_remote_http else _file_identity(cfg.local_path)


def check_db_health(db_path: DbTarget) -> dict[str, Any]:
    """Jalankan probe ringan `SELECT 1` untuk endpoint `/healthz` dan CLI `turso_setup.py`."""
    cfg = coerce_db_config(db_path)
    started = time.perf_counter()
    try:
        with get_connection(cfg) as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            ok = bool(row is not None and int(row[0]) == 1)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "ok": ok,
            "backend": cfg.backend,
            "target": cfg.redacted_target,
            "latency_ms": latency_ms,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "ok": False,
            "backend": cfg.backend,
            "target": cfg.redacted_target,
            "latency_ms": latency_ms,
            "error": str(exc),
        }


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
    """Penyimpan kursi terjual di SQLite/Turso agar pembelian bertahan lintas restart & mencegah double-booking."""

    def __init__(self, db_path: DbTarget, *, defer_init: bool = False) -> None:
        self.db_path = db_path
        if not defer_init:
            init_db(db_path)

    def is_sold(self, screening_key: str, seat_id: str) -> bool:
        init_db(self.db_path)
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT 1 FROM sold_seats WHERE screening_key = ? AND seat_id = ?",
                (screening_key, seat_id),
            ).fetchone()
            return row is not None

    def sold_set(self, screening_key: str) -> set[str]:
        init_db(self.db_path)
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
        conn: Any,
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
        conn: Any | None = None,
    ) -> list[str]:
        """Tandai banyak kursi lintas screening sebagai terjual secara atomik (idempoten per order_code)."""
        clean = [(str(sk), str(vid), str(sid)) for sk, vid, sid in entries if sk and sid]
        if not clean:
            return []
        if conn is not None:
            return self._mark_sold_many_with_conn(conn, clean, order_code, owner_key, sold_at)
        with transaction(self.db_path) as tx_conn:
            return self._mark_sold_many_with_conn(tx_conn, clean, order_code, owner_key, sold_at)


__all__ = (
    "ALL_TABLES",
    "DEFAULT_DB_REL",
    "DatabaseConfig",
    "DatabaseError",
    "DbRow",
    "DbTarget",
    "IntegrityError",
    "SeatAlreadySoldError",
    "SoldSeatStore",
    "TursoConfigError",
    "check_db_health",
    "coerce_db_config",
    "connect_db",
    "connect_sqlite",
    "get_connection",
    "init_db",
    "make_screening_key",
    "reset_init_cache",
    "resolve_db_config",
    "resolve_db_path",
    "transaction",
)
