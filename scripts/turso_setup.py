"""turso_setup.py — Utilitas CLI untuk inisialisasi, verifikasi, & migrasi data lokal ke Turso.tech.

Contoh penggunaan:
    python scripts/turso_setup.py init
    python scripts/turso_setup.py check
    python scripts/turso_setup.py migrate-local --source instance/titiket.db
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

from app.db import (
    ALL_TABLES,
    DatabaseConfig,
    DbTarget,
    check_db_health,
    coerce_db_config,
    get_connection,
    init_db,
    resolve_db_config,
    transaction,
)

# Urutan tabel yang dimigrasi dari SQLite lokal ke Turso (skip rate_limits yang sementara).
MIGRATABLE_TABLES: tuple[str, ...] = (
    "users",
    "password_reset_tokens",
    "otp_codes",
    "user_addresses",
    "user_preferences",
    "orders",
    "sold_seats",
    "seat_locks",
    "cart_items",
    "addon_cart_items",
    "merch_cart_items",
)


def verify_turso_schema(target: DbTarget) -> dict[str, Any]:
    """Verifikasi koneksi dan pastikan seluruh tabel aplikasi sudah ada di target database."""
    health = check_db_health(target)
    if not health.get("ok"):
        return {**health, "tables_ok": False, "missing_tables": list(ALL_TABLES), "table_counts": {}}

    with get_connection(target) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        present = {str(row["name"]) for row in rows}
        missing = [t for t in ALL_TABLES if t not in present]
        counts: dict[str, int] = {}
        for table in ALL_TABLES:
            if table in present:
                cnt_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                counts[table] = int(cnt_row["cnt"]) if cnt_row is not None else 0

    return {
        **health,
        "tables_ok": len(missing) == 0,
        "missing_tables": missing,
        "table_counts": counts,
    }


def migrate_local_to_turso(source_sqlite_path: str, target: DbTarget) -> dict[str, int]:
    """Salin seluruh data dari SQLite lokal ke Turso secara idempoten (`INSERT OR IGNORE`)."""
    src_path = str(source_sqlite_path or "").strip()
    if not src_path or not os.path.exists(src_path):
        raise FileNotFoundError(f"File SQLite sumber tidak ditemukan: {src_path}")

    dst_cfg: DatabaseConfig = coerce_db_config(target)
    init_db(dst_cfg, force=True)

    src_conn = sqlite3.connect(src_path)
    src_conn.row_factory = sqlite3.Row
    migrated_counts: dict[str, int] = {}
    try:
        src_tables = {
            str(r[0])
            for r in src_conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        with transaction(dst_cfg) as dst_conn:
            for table in MIGRATABLE_TABLES:
                if table not in src_tables:
                    migrated_counts[table] = 0
                    continue
                src_cols = [str(r[1]) for r in src_conn.execute(f"PRAGMA table_info({table})").fetchall()]
                dst_cols = {str(r[1]) for r in dst_conn.execute(f"PRAGMA table_info({table})").fetchall()}
                common_cols = [c for c in src_cols if c in dst_cols]
                if not common_cols:
                    migrated_counts[table] = 0
                    continue

                cols_sql = ", ".join(common_cols)
                rows = src_conn.execute(f"SELECT {cols_sql} FROM {table}").fetchall()
                if not rows:
                    migrated_counts[table] = 0
                    continue

                placeholders = ", ".join(["?"] * len(common_cols))
                insert_sql = f"INSERT OR IGNORE INTO {table} ({cols_sql}) VALUES ({placeholders})"
                payload = [tuple(row[c] for c in common_cols) for row in rows]
                dst_conn.executemany(insert_sql, payload)
                migrated_counts[table] = len(payload)
    finally:
        src_conn.close()

    return migrated_counts


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Setup, verifikasi, dan migrasi database Turso.tech untuk titiket.com.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Inisialisasi / migrasi skema tabel di database aktif (Turso atau SQLite).")
    sub.add_parser("check", help="Cek koneksi, latensi, dan kelengkapan seluruh tabel.")

    mig = sub.add_parser("migrate-local", help="Migrasi data dari SQLite lokal ke database Turso di .env.")
    mig.add_argument(
        "--source",
        default=str(ROOT / "instance" / "titiket.db"),
        help="Path file SQLite sumber (default: instance/titiket.db).",
    )

    args = parser.parse_args(argv)
    cfg = resolve_db_config(None)

    if args.command == "init":
        print(f"Menginisialisasi skema pada backend={cfg.backend} target={cfg.redacted_target} ...")
        init_db(cfg, force=True)
        status = verify_turso_schema(cfg)
        print(f"Selesai! ok={status['ok']} tables_ok={status['tables_ok']} latency={status['latency_ms']}ms")
        return 0 if (status["ok"] and status["tables_ok"]) else 1

    if args.command == "check":
        status = verify_turso_schema(cfg)
        print(f"Backend : {status['backend']}")
        print(f"Target  : {status['target']}")
        print(f"Status  : {'OK' if status['ok'] else 'GAGAL'} ({status['latency_ms']} ms)")
        if status.get("error"):
            print(f"Error   : {status['error']}")
        if status["missing_tables"]:
            print(f"Tabel belum ada: {', '.join(status['missing_tables'])}")
        else:
            print("Tabel   : lengkap (" + ", ".join(f"{k}={v}" for k, v in status["table_counts"].items()) + ")")
        return 0 if (status["ok"] and status["tables_ok"]) else 1

    if args.command == "migrate-local":
        if not cfg.is_turso:
            print(
                "Error: TURSO_DATABASE_URL belum diatur di .env / environment. "
                "Isi TURSO_DATABASE_URL dan TURSO_AUTH_TOKEN terlebih dahulu.",
                file=sys.stderr,
            )
            return 2
        print(f"Memigrasikan {args.source} -> {cfg.backend} ({cfg.redacted_target}) ...")
        counts = migrate_local_to_turso(args.source, cfg)
        for table, cnt in counts.items():
            print(f"  - {table}: {cnt} baris diproses")
        print("Migrasi selesai!")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
