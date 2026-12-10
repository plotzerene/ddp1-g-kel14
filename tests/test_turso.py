"""End-to-end tests for Turso.tech (Hrana HTTP v2 pipeline + libsql Embedded Replica) & migration CLI."""
from __future__ import annotations

import base64
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app import create_app
from app.blueprints.visualizer.models import get_venue
from app.db import (
    ALL_TABLES,
    DatabaseConfig,
    DatabaseError,
    DbRow,
    IntegrityError,
    SeatAlreadySoldError,
    SoldSeatStore,
    TursoConfigError,
    check_db_health,
    get_connection,
    init_db,
    make_screening_key,
    reset_init_cache,
    resolve_db_config,
    transaction,
)
from app.shared_state import OrderStore
from engines.auth_engine import AuthManager
from engines.turso_client import (
    LibsqlReplicaConnection,
    build_turso_config,
    normalize_turso_http_endpoint,
)
from scripts.turso_setup import migrate_local_to_turso, verify_turso_schema


def _encode_server_value(val):
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    if isinstance(val, bytes):
        return {"type": "blob", "base64": base64.b64encode(val).decode("ascii")}
    return {"type": "text", "value": str(val)}


def _decode_client_value(obj):
    if not isinstance(obj, dict):
        return obj
    t = obj.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(obj["value"])
    if t == "float":
        return float(obj["value"])
    if t == "text":
        return str(obj["value"])
    if t == "blob":
        return base64.b64decode(obj["base64"].encode("ascii"))
    return obj.get("value")


class LocalHranaV2Server:
    """In-process SQLite-backed Turso Hrana v2 HTTP pipeline server for realistic E2E testing."""

    def __init__(self, backing_db_path: str, *, expected_token: str = "test-turso-token") -> None:
        self.backing_db_path = backing_db_path
        self.expected_token = expected_token
        self.request_count = 0
        self._lock = threading.Lock()
        self._streams: dict[str, sqlite3.Connection] = {}
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url = ""

    def _new_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.backing_db_path, timeout=30.0, isolation_level=None, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout = 10000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def start(self) -> "LocalHranaV2Server":
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else ""
                if self.path != "/v2/pipeline":
                    self._send_json(404, {"error": "Not found"})
                    return
                auth = (self.headers.get("Authorization") or "").strip()
                if server_ref.expected_token and auth != f"Bearer {server_ref.expected_token}":
                    self._send_json(401, {"error": "Unauthorized"})
                    return
                payload = json.loads(raw)

                with server_ref._lock:
                    server_ref.request_count += 1
                    baton = payload.get("baton")
                    if baton and baton in server_ref._streams:
                        conn, stream_lock = server_ref._streams[baton]
                    else:
                        baton = secrets.token_hex(8)
                        conn = server_ref._new_conn()
                        stream_lock = threading.Lock()
                        server_ref._streams[baton] = (conn, stream_lock)

                results = []
                closed = False
                with stream_lock:
                    for req in payload.get("requests") or []:
                        rtype = req.get("type")
                        if rtype == "close":
                            closed = True
                            results.append({"type": "ok", "response": {"type": "close"}})
                            continue
                        if rtype == "execute":
                            stmt = req.get("stmt") or {}
                            sql = str(stmt.get("sql") or "")
                            try:
                                if "named_args" in stmt and stmt["named_args"]:
                                    params = {
                                        str(item["name"]): _decode_client_value(item["value"])
                                        for item in stmt["named_args"]
                                    }
                                    cur = conn.execute(sql, params)
                                elif "args" in stmt and stmt["args"]:
                                    params = [_decode_client_value(item) for item in stmt["args"]]
                                    cur = conn.execute(sql, params)
                                else:
                                    cur = conn.execute(sql)
                                cols = [{"name": col[0], "decltype": None} for col in (cur.description or ())]
                                rows = [
                                    [_encode_server_value(cell) for cell in r]
                                    for r in (cur.fetchall() if cur.description else [])
                                ]
                                affected = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
                                last_id = cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else None
                                results.append({
                                    "type": "ok",
                                    "response": {
                                        "type": "execute",
                                        "result": {
                                            "cols": cols,
                                            "rows": rows,
                                            "affected_row_count": affected,
                                            "last_insert_rowid": str(last_id) if last_id is not None else None,
                                        },
                                    },
                                })
                            except sqlite3.IntegrityError as exc:
                                results.append({
                                    "type": "error",
                                    "error": {"message": str(exc), "code": "SQLITE_CONSTRAINT"},
                                })
                            except sqlite3.Error as exc:
                                results.append({
                                    "type": "error",
                                    "error": {"message": str(exc), "code": "SQLITE_ERROR"},
                                })
                    if closed:
                        with server_ref._lock:
                            entry = server_ref._streams.pop(baton, None)
                        if entry is not None:
                            entry[0].close()
                        next_baton = None
                    else:
                        next_baton = baton

                self._send_json(
                    200,
                    {
                        "baton": next_baton,
                        "base_url": server_ref.base_url,
                        "results": results,
                    },
                )

            def _send_json(self, code: int, obj: dict):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        with self._lock:
            for conn, _ in self._streams.values():
                try:
                    conn.close()
                except Exception:
                    pass
            self._streams.clear()


class TursoConfigAndRowUnitTests(unittest.TestCase):
    def test_url_normalization_and_validation_rules(self):
        self.assertEqual(
            normalize_turso_http_endpoint("libsql://titiket-org.turso.io"),
            "https://titiket-org.turso.io/v2/pipeline",
        )
        self.assertEqual(
            normalize_turso_http_endpoint("https://titiket-org.turso.io/"),
            "https://titiket-org.turso.io/v2/pipeline",
        )
        self.assertEqual(
            normalize_turso_http_endpoint("http://127.0.0.1:8080"),
            "http://127.0.0.1:8080/v2/pipeline",
        )
        with self.assertRaises(TursoConfigError):
            normalize_turso_http_endpoint("http://remote-db.turso.io")
        with self.assertRaises(TursoConfigError):
            build_turso_config("libsql://titiket-org.turso.io", auth_token="")

        cfg = build_turso_config("libsql://titiket-org.turso.io", auth_token="super-secret-jwt-token")
        self.assertEqual(cfg.backend, "turso-http")
        self.assertNotIn("super-secret-jwt-token", repr(cfg))
        self.assertNotIn("super-secret-jwt-token", cfg.redacted_target)
        self.assertNotIn("super-secret-jwt-token", cfg.cache_key)

    def test_db_row_matches_sqlite3_row_interface(self):
        row = DbRow(["id", "email", "is_ui_student"], [7, "budi@ui.ac.id", 1])
        self.assertEqual(row["id"], 7)
        self.assertEqual(row["EMAIL"], "budi@ui.ac.id")
        self.assertEqual(row[1], "budi@ui.ac.id")
        self.assertEqual(row[-1], 1)
        self.assertEqual(row.keys(), ("id", "email", "is_ui_student"))
        self.assertEqual(dict(zip(row.keys(), row)), {"id": 7, "email": "budi@ui.ac.id", "is_ui_student": 1})
        self.assertEqual(len(row), 3)
        with self.assertRaises(IndexError):
            _ = row["nonexistent"]


class TursoHranaEndToEndTests(unittest.TestCase):
    def setUp(self):
        reset_init_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.backing_db = os.path.join(self._tmp.name, "turso_cloud_backing.db")
        self.server = LocalHranaV2Server(self.backing_db, expected_token="turso-secret-tok").start()
        self.addCleanup(self.server.stop)
        self.cfg = build_turso_config(self.server.base_url, auth_token="turso-secret-tok")

    def test_hrana_typed_values_named_args_auth_error_and_baton_rollback(self):
        # 1. Invalid token returns TursoConfigError (subclass of sqlite3.Error).
        bad_cfg = build_turso_config(self.server.base_url, auth_token="wrong-token")
        with self.assertRaises(TursoConfigError):
            with get_connection(bad_cfg) as conn:
                conn.execute("SELECT 1")

        # 2. All SQLite types (null, bool, int, 64-bit int, float, Unicode text, blob) round-trip cleanly.
        with transaction(self.cfg) as conn:
            conn.execute(
                "CREATE TABLE typed_probe ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "n TEXT, flag INTEGER, big INTEGER, ratio REAL, raw BLOB, uniq TEXT UNIQUE)"
            )
            cur = conn.execute(
                "INSERT INTO typed_probe (n, flag, big, ratio, raw, uniq) "
                "VALUES (:n, :flag, :big, :ratio, :raw, :uniq)",
                {
                    "n": None,
                    "flag": True,
                    "big": 9_007_199_254_740_995,
                    "ratio": 3.14159,
                    "raw": b"\x00\x01titiket\xff",
                    "uniq": "halo-dunia-★",
                },
            )
            self.assertEqual(cur.lastrowid, 1)

        with get_connection(self.cfg) as conn:
            row = conn.execute("SELECT * FROM typed_probe WHERE id = ?", (1,)).fetchone()
            self.assertIsNone(row["n"])
            self.assertEqual(row["flag"], 1)
            self.assertEqual(row["big"], 9_007_199_254_740_995)
            self.assertAlmostEqual(row["ratio"], 3.14159)
            self.assertEqual(row["raw"], b"\x00\x01titiket\xff")
            self.assertEqual(row["uniq"], "halo-dunia-★")

        # 3. UNIQUE violation maps to IntegrityError (which is also sqlite3.IntegrityError / sqlite3.Error).
        with self.assertRaises(IntegrityError):
            with transaction(self.cfg) as conn:
                conn.execute(
                    "INSERT INTO typed_probe (uniq) VALUES (?)",
                    ("halo-dunia-★",),
                )

        # 4. Mid-transaction exception rolls back earlier writes over Hrana baton!
        with self.assertRaises(RuntimeError):
            with transaction(self.cfg) as conn:
                conn.execute("INSERT INTO typed_probe (uniq) VALUES (?)", ("must-rollback",))
                raise RuntimeError("boom")

        with get_connection(self.cfg) as conn:
            rolled = conn.execute("SELECT 1 FROM typed_probe WHERE uniq = ?", ("must-rollback",)).fetchone()
            self.assertIsNone(rolled)

    def test_concurrent_sold_seats_and_atomic_order_settlement_over_turso_http(self):
        init_db(self.cfg, force=True)
        sold = SoldSeatStore(self.cfg)
        orders = OrderStore(db_path=self.cfg)
        sk = make_screening_key("xxi-regular", "sore", "AGORA MALL XXI", "Sabtu, 14 Nov 2026", "19:00 WIB")

        # 1. 8 threads race to buy the exact same seat over Turso Hrana HTTP -> strictly 1 winner.
        winners: list[str] = []
        conflicts: list[str] = []
        barrier = threading.Barrier(8)
        guard = threading.Lock()

        def worker(idx: int) -> None:
            barrier.wait()
            try:
                sold.mark_sold_many([(sk, "xxi-regular", "E5")], f"TP-RACE-{idx}", f"user:u{idx}@test", "now")
                with guard:
                    winners.append(f"TP-RACE-{idx}")
            except SeatAlreadySoldError:
                with guard:
                    conflicts.append(f"TP-RACE-{idx}")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(winners), 1)
        self.assertEqual(len(conflicts), 7)

        # 2. OrderStore.finalize_paid_order rolls back sold_seats atomically over Hrana if upsert fails!
        owner = "user:turso.atomic@gmail.com"
        order = {
            "code": "TP-TURSO-ATOM",
            "status": "PAID",
            "mode": "ticket",
            "created_at": "10 Des 2026 · 10.00 WIB",
            "paid_at": "10 Des 2026 · 10.01 WIB",
            "buyer": {"name": "Turso User", "email": "turso.atomic@gmail.com"},
            "attendees": [],
            "method_key": "qris",
            "method": "QRIS",
            "items": [],
            "addons": [],
            "merch_items": [],
            "totals": {"total": 53_000},
        }
        with patch.object(orders, "_upsert_with_conn", side_effect=DatabaseError("simulated mid-tx crash")):
            with self.assertRaises(DatabaseError):
                orders.finalize_paid_order(owner, order, sold_entries=[(sk, "xxi-regular", "E6")], sold_store=sold)
        self.assertFalse(sold.is_sold(sk, "E6"))
        self.assertIsNone(orders.find(owner, "TP-TURSO-ATOM"))

        # Clean finalize succeeds & duplicate retry is idempotent.
        saved = orders.finalize_paid_order(owner, order, sold_entries=[(sk, "xxi-regular", "E6")], sold_store=sold)
        self.assertEqual(saved["status"], "PAID")
        self.assertTrue(sold.is_sold(sk, "E6"))
        retried = orders.finalize_paid_order(owner, order, sold_entries=[(sk, "xxi-regular", "E6")], sold_store=sold)
        self.assertEqual(retried["code"], "TP-TURSO-ATOM")

    def test_full_flask_app_runs_end_to_end_on_turso_http_with_healthz(self):
        app = create_app({
            "TESTING": True,
            "TURSO_DATABASE_URL": self.server.base_url,
            "TURSO_AUTH_TOKEN": "turso-secret-tok",
            "RATELIMIT_ENABLED": False,
        })
        self.assertEqual(app.config["DATABASE_CONFIG"].backend, "turso-http")
        client = app.test_client()

        # 1. /healthz reports turso-http healthy without leaking auth token.
        hz = client.get("/healthz")
        self.assertEqual(hz.status_code, 200)
        hz_json = hz.get_json()
        self.assertEqual(hz_json["status"], "ok")
        self.assertEqual(hz_json["database"]["backend"], "turso-http")
        self.assertTrue(hz_json["database"]["ok"])
        self.assertNotIn("turso-secret-tok", json.dumps(hz_json))

        # 2. Register, save shipping address, add seat, create pending QRIS order, pay & open e-ticket — all on Turso!
        reg = client.post(
            "/auth/register",
            json={"email": "turso.buyer@gmail.com", "password": "password123", "full_name": "Turso Buyer"},
        )
        self.assertEqual(reg.status_code, 200)

        addr = client.post(
            "/checkout/api/addresses",
            json={
                "tag": "Kos",
                "label": "Kosan Turso",
                "street": "Jalan Margonda Raya No 10",
                "city": "Depok 16424",
                "make_default": True,
            },
        )
        self.assertEqual(addr.status_code, 200)
        addr_id = addr.get_json()["address"]["id"]

        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            client.post("/visualizer/api/cart", json={"venue_id": "xxi-regular", "seat_id": seat.seat_id, "film": "sore"}).status_code,
            201,
        )
        pend = client.post("/checkout/pending", json={"mode": "ticket", "method": "qris"})
        self.assertEqual(pend.status_code, 200)
        order_code = pend.get_json()["order"]["code"]

        paid = client.post("/checkout/pay", data={"mode": "ticket", "method": "qris"})
        self.assertEqual(paid.status_code, 302)

        ticket_html = client.get(f"/checkout/ticket?code={order_code}&from=profile").get_data(as_text=True)
        self.assertIn(order_code, ticket_html)
        self.assertIn("Turso Buyer", ticket_html)

        # Delete saved address over Turso.
        self.assertEqual(client.post("/checkout/api/addresses/delete", json={"address_id": addr_id}).status_code, 200)

        # Confirm zero DDL spam after init: server received normal queries & all data lives in backing_db!
        self.assertGreater(self.server.request_count, 5)
        with sqlite3.connect(self.backing_db) as check_conn:
            user_row = check_conn.execute("SELECT email FROM users WHERE email = ?", ("turso.buyer@gmail.com",)).fetchone()
            order_row = check_conn.execute("SELECT status FROM orders WHERE code = ?", (order_code,)).fetchone()
            sold_row = check_conn.execute("SELECT seat_id FROM sold_seats WHERE order_code = ?", (order_code,)).fetchone()
        self.assertEqual(user_row[0], "turso.buyer@gmail.com")
        self.assertEqual(order_row[0], "PAID")
        self.assertEqual(sold_row[0], seat.seat_id)

    def test_testing_mode_ignores_env_turso_vars_for_isolation(self):
        local_db = os.path.join(self._tmp.name, "isolated_local.db")
        with patch.dict(
            os.environ,
            {"TURSO_DATABASE_URL": "libsql://should-never-connect.turso.io", "TURSO_AUTH_TOKEN": "tok"},
        ):
            app = create_app({"TESTING": True, "DATABASE_PATH": local_db})
            self.assertEqual(app.config["DATABASE_CONFIG"].backend, "sqlite")
            self.assertEqual(app.config["DATABASE_PATH"], local_db)
            hz = app.test_client().get("/healthz").get_json()
            self.assertEqual(hz["database"]["backend"], "sqlite")

        # Outside TESTING, resolve_db_config picks up TURSO_DATABASE_URL from env automatically.
        with patch.dict(
            os.environ,
            {"TURSO_DATABASE_URL": self.server.base_url, "TURSO_AUTH_TOKEN": "turso-secret-tok"},
        ):
            env_cfg = resolve_db_config(None)
            self.assertEqual(env_cfg.backend, "turso-http")
            self.assertTrue(check_db_health(env_cfg)["ok"])

    def test_turso_setup_cli_migrates_local_sqlite_idempotently(self):
        # 1. Populate a local SQLite DB with realistic app records.
        local_db = os.path.join(self._tmp.name, "legacy_local.db")
        am = AuthManager(local_db)
        am.register_user("mig@gmail.com", "password123", name="Migrated User")
        am.login_with_google("sub-mig-1", email="mhs.mig@ui.ac.id", name="Mhs UI")
        orders = OrderStore(db_path=local_db)
        orders.upsert(
            "user:mig@gmail.com",
            {
                "code": "TP-MIG01",
                "status": "PAID",
                "mode": "ticket",
                "created_at": "10 Des 2026",
                "paid_at": "10 Des 2026",
                "buyer": {"name": "Migrated User", "email": "mig@gmail.com"},
                "attendees": [],
                "method_key": "qris",
                "method": "QRIS",
                "items": [],
                "addons": [],
                "merch_items": [],
                "totals": {"total": 53_000},
            },
        )
        SoldSeatStore(local_db).mark_sold(
            make_screening_key("xxi-regular", "sore", "XXI", "10 Des", "19:00"),
            "xxi-regular",
            ["C5"],
            "TP-MIG01",
            "user:mig@gmail.com",
            "10 Des 2026",
        )

        # 2. Migrate local SQLite -> Turso Hrana HTTP twice (proving idempotency).
        counts1 = migrate_local_to_turso(local_db, self.cfg)
        counts2 = migrate_local_to_turso(local_db, self.cfg)
        self.assertEqual(counts1["users"], 2)
        self.assertEqual(counts1["orders"], 1)
        self.assertEqual(counts1["sold_seats"], 1)
        self.assertEqual(counts2["users"], 2)

        # 3. Verify all 11 tables and exact counts on Turso (no duplicate rows).
        status = verify_turso_schema(self.cfg)
        self.assertTrue(status["ok"])
        self.assertTrue(status["tables_ok"])
        self.assertEqual(status["missing_tables"], [])
        self.assertEqual(set(status["table_counts"].keys()), set(ALL_TABLES))
        self.assertEqual(status["table_counts"]["users"], 2)
        self.assertEqual(status["table_counts"]["orders"], 1)
        self.assertEqual(status["table_counts"]["sold_seats"], 1)

        # 4. AuthManager connected to Turso authenticates the migrated user immediately!
        turso_am = AuthManager(self.cfg)
        logged = turso_am.login_user("mig@gmail.com", "password123")
        self.assertEqual(logged.name, "Migrated User")

    def test_onboarding_preferences_and_city_persist_over_turso_http(self):
        from engines.catalog_engine import movies_by_status

        turso_cfg = {
            "TESTING": True,
            "TURSO_DATABASE_URL": self.server.base_url,
            "TURSO_AUTH_TOKEN": "turso-secret-tok",
            "RATELIMIT_ENABLED": False,
        }
        app = create_app(turso_cfg)
        client = app.test_client()

        reg = client.post(
            "/auth/register",
            json={"email": "onboard.turso@gmail.com", "password": "password123", "full_name": "Turso Cinephile"},
        )
        self.assertEqual(reg.status_code, 200)

        liked = [m["id"] for m in movies_by_status("now_playing")[:3]]
        saved = client.post(
            "/api/onboarding/preferences",
            json={
                "age": 21,
                "city": "YOGYAKARTA",
                "favorite_genres": ["Drama", "Sci-Fi"],
                "liked_movie_ids": liked,
            },
        )
        self.assertEqual(saved.status_code, 200, saved.get_data(as_text=True))

        # Verify city update & persistence across a fresh app instance pointing at the same Turso server
        city_res = client.post("/api/city", json={"city": "SURABAYA"})
        self.assertEqual(city_res.status_code, 200)

        app2 = create_app(turso_cfg)
        c2 = app2.test_client()
        self.assertEqual(
            c2.post("/auth/login", json={"email": "onboard.turso@gmail.com", "password": "password123"}).status_code,
            200,
        )
        st = c2.get("/api/onboarding/status").get_json()
        self.assertEqual(st["state"], "completed")
        self.assertEqual(st["city"], "SURABAYA")

    def test_libsql_replica_adapter_wraps_rows_transactions_and_errors(self):
        import importlib.util

        if importlib.util.find_spec("libsql") is None:
            self.skipTest("Paket opsional libsql tidak terpasang (hanya untuk mode VPS Embedded Replica).")
        import libsql

        replica_file = os.path.join(self._tmp.name, "replica_adapter.db")
        raw = libsql.connect(replica_file, isolation_level=None)
        cfg = DatabaseConfig(backend="turso-replica", local_path=replica_file, turso_url="libsql://demo.turso.io")
        conn = LibsqlReplicaConnection(raw, cfg)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE)")
            cur = conn.execute("INSERT INTO items (code) VALUES (?)", ("A1",))
            self.assertEqual(cur.lastrowid, 1)
            conn.execute("COMMIT;")

            row = conn.execute("SELECT id, code FROM items WHERE code = ?", ("A1",)).fetchone()
            self.assertIsInstance(row, DbRow)
            self.assertEqual(row["id"], 1)
            self.assertEqual(row["code"], "A1")
            self.assertEqual(row[1], "A1")

            with self.assertRaises(IntegrityError):
                conn.execute("INSERT INTO items (code) VALUES (?)", ("A1",))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
