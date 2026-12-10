"""Tes persistensi database SQLite WAL, isolasi jadwal, anti-double-booking, dan migrasi tamu."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest

from unittest.mock import patch

from app import create_app
from app.blueprints.visualizer.engine.seat_lock import SeatLockStore
from app.blueprints.visualizer.models import get_venue
from app.db import SeatAlreadySoldError, SoldSeatStore, make_screening_key
from app.shared_state import OrderStore


class FakeWallClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "titiket_test.db")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _new_app(self):
        return create_app({
            "TESTING": True,
            "SECRET_KEY": "persist-test-secret",
            "DATABASE_PATH": self.db_path,
        })

    def test_wal_mode_and_schema_initialized(self):
        app = self._new_app()
        self.assertEqual(app.config["DATABASE_PATH"], self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            for expected in (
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
            ):
                self.assertIn(expected, tables)
        finally:
            conn.close()

    def test_orders_addresses_and_sold_seats_survive_app_restart(self):
        # 1. Boot aplikasi pertama, daftar user, tambah alamat & kursi, lalu bayar.
        app1 = self._new_app()
        c1 = app1.test_client()

        reg = c1.post("/auth/register", json={
            "email": "budi@example.com",
            "password": "password123",
            "full_name": "Budi Santoso",
        })
        self.assertEqual(reg.status_code, 200)

        addr = c1.post("/checkout/api/addresses", json={
            "tag": "Kantor",
            "label": "Kantor Sudirman",
            "recipient": "Budi Santoso",
            "phone": "+62 811 2222 3333",
            "street": "Jl. Jend. Sudirman Kav. 52",
            "city": "Jakarta Selatan",
            "make_default": True,
        })
        self.assertEqual(addr.status_code, 200)
        self.assertEqual(addr.get_json()["active"]["label"], "Kantor Sudirman")

        available = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        add = c1.post("/visualizer/api/cart", json={
            "venue_id": "xxi-regular",
            "seat_id": available.seat_id,
            "film": "sore",
            "body_height_cm": 170,
        })
        self.assertEqual(add.status_code, 201)

        pending = c1.post("/checkout/pending", json={
            "mode": "ticket",
            "name": "Budi Santoso",
            "email": "budi@example.com",
            "method": "qris",
        })
        self.assertEqual(pending.status_code, 200)
        order_code = pending.get_json()["order"]["code"]

        paid = c1.post("/checkout/pay", data={
            "mode": "ticket",
            "name": "Budi Santoso",
            "email": "budi@example.com",
            "method": "qris",
        })
        self.assertEqual(paid.status_code, 302)

        # 2. Simulasikan server restart: buat instance aplikasi baru dari DB yang sama.
        del app1
        app2 = self._new_app()
        c2 = app2.test_client()
        login = c2.post("/auth/login", json={"email": "budi@example.com", "password": "password123"})
        self.assertEqual(login.status_code, 200)

        profile_html = c2.get("/pesanan?tab=completed").get_data(as_text=True)
        self.assertIn(order_code, profile_html)
        self.assertIn(available.label, profile_html)
        self.assertIn(f'/checkout/ticket?code={order_code}&amp;from=profile', profile_html)
        self.assertNotIn("data-open-eticket", profile_html)
        self.assertNotIn("profile-eticket-modal", profile_html)

        ticket_html = c2.get(f"/checkout/ticket?code={order_code}&from=profile").get_data(as_text=True)
        self.assertIn(order_code, ticket_html)
        self.assertIn("Budi Santoso", ticket_html)
        self.assertIn("Kembali ke Pesanan Saya", ticket_html)
        self.assertIn("boarding-pass", ticket_html)

        # Pesanan yang belum PAID tidak bisa dibuka di halaman e-tiket resmi.
        app2.config["ORDERS_STORE"].upsert(
            "user:budi@example.com",
            {
                "code": "TP-UNPAID99",
                "status": "PENDING",
                "mode": "ticket",
                "created_at": "09 Des 2026 · 22.00 WIB",
                "expires_ts": 9_999_999_999.0,
                "buyer": {"name": "Budi Santoso", "email": "budi@example.com"},
                "attendees": [],
                "method_key": "qris",
                "method": "QRIS",
                "items": [],
                "addons": [],
                "merch_items": [],
                "totals": {"total": 53_000},
            },
        )
        unpaid_resp = c2.get("/checkout/ticket?code=TP-UNPAID99")
        self.assertEqual(unpaid_resp.status_code, 302)
        self.assertIn("tab=pending", unpaid_resp.headers["Location"])

        addr_html = c2.get("/profile?tab=addresses").get_data(as_text=True)
        self.assertIn("Kantor Sudirman", addr_html)

        # 3. Pembeli lain tidak bisa membeli kursi yang sudah dibayar.
        other = app2.test_client()
        layout = other.get("/visualizer/api/venues/xxi-regular/layout?film=sore").get_json()
        seat_entry = next(s for s in layout["seats"] if s["id"] == available.seat_id)
        self.assertEqual(seat_entry["status"], "sold")

        pov = other.post("/visualizer/api/pov", json={
            "venue_id": "xxi-regular",
            "seat_id": available.seat_id,
            "film": "sore",
        }).get_json()
        self.assertEqual(pov["seat"]["status"], "sold")

        blocked = other.post("/visualizer/api/cart", json={
            "venue_id": "xxi-regular",
            "seat_id": available.seat_id,
            "film": "sore",
        })
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.get_json()["conflict_kind"], "sold")

    def test_screening_key_isolates_different_showtimes_and_cinemas(self):
        app = self._new_app()
        c1 = app.test_client()
        c2 = app.test_client()

        sched_a = {"cinema": "AGORA MALL XXI", "date": "Sabtu, 14 Nov 2026", "time": "14:00 WIB"}
        sched_b = {"cinema": "GRAND INDONESIA XXI", "date": "Sabtu, 14 Nov 2026", "time": "20:00 WIB"}

        r1 = c1.post("/visualizer/api/cart", json={
            "venue_id": "xxi-imax",
            "seat_id": "D11",
            "film": "avengers-endgame",
            "schedule": sched_a,
        })
        self.assertEqual(r1.status_code, 201)

        # Jadwal berbeda pada kursi fisik yang sama tetap dapat dipilih pembeli lain.
        r2 = c2.post("/visualizer/api/cart", json={
            "venue_id": "xxi-imax",
            "seat_id": "D11",
            "film": "avengers-endgame",
            "schedule": sched_b,
        })
        self.assertEqual(r2.status_code, 201)

        # Pembeli ketiga di jadwal A tetap diblokir.
        c3 = app.test_client()
        r3 = c3.post("/visualizer/api/cart", json={
            "venue_id": "xxi-imax",
            "seat_id": "D11",
            "film": "avengers-endgame",
            "schedule": sched_a,
        })
        self.assertEqual(r3.status_code, 409)
        self.assertEqual(r3.get_json()["conflict_kind"], "collision")

    def test_db_seat_lock_persists_across_instances_and_expires(self):
        clock = FakeWallClock()
        store1 = SeatLockStore(ttl_seconds=600, clock=clock, db_path=self.db_path)
        self.assertTrue(store1.acquire("s1", "owner-a"))

        # Instance baru membaca DB yang sama.
        store2 = SeatLockStore(ttl_seconds=600, clock=clock, db_path=self.db_path)
        self.assertEqual(store2.holder("s1"), "owner-a")
        self.assertFalse(store2.acquire("s1", "owner-b"))

        clock.advance(600)
        self.assertIsNone(store2.holder("s1"))
        self.assertTrue(store2.acquire("s1", "owner-b"))

    def test_concurrent_sold_seat_write_has_single_winner(self):
        sold_store = SoldSeatStore(self.db_path)
        sk = make_screening_key("xxi-imax", "avengers-endgame", "AGORA MALL XXI", "Sabtu, 14 Nov 2026", "19:00 WIB")
        barrier = threading.Barrier(12)
        guard = threading.Lock()
        winners: list[str] = []
        conflicts: list[str] = []

        def buy(idx: int) -> None:
            barrier.wait()
            try:
                sold_store.mark_sold_many(
                    [(sk, "xxi-imax", "D11")],
                    order_code=f"ORD-{idx}",
                    owner_key=f"user:{idx}@example.com",
                    sold_at="09 Des 2026 · 14.30 WIB",
                )
                with guard:
                    winners.append(f"ORD-{idx}")
            except SeatAlreadySoldError:
                with guard:
                    conflicts.append(f"ORD-{idx}")

        threads = [threading.Thread(target=buy, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(winners), 1)
        self.assertEqual(len(conflicts), 11)

    def test_guest_cart_addons_merch_and_address_migrate_on_login(self):
        app = self._new_app()
        # Buat user terlebih dahulu di klien terpisah.
        setup_client = app.test_client()
        self.assertEqual(
            setup_client.post("/auth/register", json={
                "email": "ani@example.com",
                "password": "password123",
                "full_name": "Ani Wijaya",
            }).status_code,
            200,
        )

        # Tamu mengisi keranjang, add-on, merch, dan alamat baru sebelum login.
        guest = app.test_client()
        available = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            guest.post("/visualizer/api/cart", json={
                "venue_id": "xxi-regular",
                "seat_id": available.seat_id,
                "film": "sore",
            }).status_code,
            201,
        )
        self.assertEqual(
            guest.post("/checkout/api/addons", json={"item_id": "combo-popcorn", "qty": 2, "note": "Less sugar"}).status_code,
            200,
        )
        self.assertEqual(
            guest.post("/api/merch-cart/add", json={"item_id": "xxi-tumbler-750", "delta": 1}).status_code,
            200,
        )
        self.assertEqual(
            guest.post("/checkout/api/addresses", json={
                "tag": "Rumah",
                "label": "Rumah Menteng",
                "recipient": "Ani Wijaya",
                "phone": "+62 812 9999 0000",
                "street": "Jl. Teuku Umar No. 10",
                "city": "Jakarta Pusat",
                "make_default": True,
            }).status_code,
            200,
        )

        # Login sebagai user terdaftar -> seluruh state tamu pindah ke user.
        self.assertEqual(
            guest.post("/auth/login", json={"email": "ani@example.com", "password": "password123"}).status_code,
            200,
        )

        cart_state = guest.get("/visualizer/api/cart").get_json()
        self.assertEqual(cart_state["count"], 1)
        self.assertEqual(cart_state["items"][0]["seat_id"], available.seat_id)

        # Klien baru (perangkat berbeda) login sebagai Ani -> merch & alamat tetap ada di DB!
        app2 = self._new_app()
        other_device = app2.test_client()
        self.assertEqual(
            other_device.post("/auth/login", json={"email": "ani@example.com", "password": "password123"}).status_code,
            200,
        )
        cart_html = other_device.get("/cart").get_data(as_text=True)
        self.assertIn("XXI Limited Stainless Tumbler 750ml", cart_html)
        self.assertIn("Rumah Menteng", cart_html)
        self.assertIn("Combo Popcorn + Minuman", cart_html)

    def test_finalize_paid_order_is_atomic_and_idempotent(self):
        orders = OrderStore(db_path=self.db_path)
        sold = SoldSeatStore(self.db_path)
        sk = make_screening_key("xxi-regular", "sore", "AGORA MALL XXI", "Sabtu, 14 Nov 2026", "19:00 WIB")
        owner = "user:atomic@example.com"
        pending_order = {
            "code": "TP-ATOMIC01",
            "status": "PENDING",
            "mode": "ticket",
            "created_at": "09 Des 2026 · 21.00 WIB",
            "expires_ts": 9_999_999_999.0,
            "buyer": {"name": "Atomic", "email": "atomic@example.com"},
            "attendees": [],
            "method_key": "qris",
            "method": "QRIS",
            "items": [],
            "addons": [],
            "merch_items": [],
            "totals": {"total": 53_000},
        }
        orders.upsert(owner, pending_order)

        # 1. Crash/error during order upsert MUST roll back sold_seats in the same transaction.
        paid_order = dict(pending_order, status="PAID", paid_at="09 Des 2026 · 21.01 WIB")
        with patch.object(orders, "_upsert_with_conn", side_effect=sqlite3.OperationalError("simulated crash")):
            with self.assertRaises(sqlite3.OperationalError):
                orders.finalize_paid_order(
                    owner,
                    paid_order,
                    sold_entries=[(sk, "xxi-regular", "D7")],
                    sold_store=sold,
                )

        self.assertFalse(sold.is_sold(sk, "D7"))
        self.assertEqual(orders.find(owner, "TP-ATOMIC01")["status"], "PENDING")

        # 2. Clean finalize succeeds and marks both sold_seats and orders.PAID together.
        saved = orders.finalize_paid_order(
            owner,
            paid_order,
            sold_entries=[(sk, "xxi-regular", "D7")],
            sold_store=sold,
        )
        self.assertEqual(saved["status"], "PAID")
        self.assertTrue(sold.is_sold(sk, "D7"))
        self.assertEqual(orders.find(owner, "TP-ATOMIC01")["status"], "PAID")

        # 3. Duplicate delivery (double-click / webhook retry) with same order code is idempotent.
        retried = orders.finalize_paid_order(
            owner,
            paid_order,
            sold_entries=[(sk, "xxi-regular", "D7")],
            sold_store=sold,
        )
        self.assertEqual(retried["code"], "TP-ATOMIC01")
        self.assertEqual(retried["status"], "PAID")

        # 4. Different order claiming the same sold seat fails and writes NO PAID order row.
        other_owner = "user:other@example.com"
        loser_order = dict(paid_order, code="TP-LOSER02", buyer={"name": "Other", "email": "other@example.com"})
        with self.assertRaises(SeatAlreadySoldError):
            orders.finalize_paid_order(
                other_owner,
                loser_order,
                sold_entries=[(sk, "xxi-regular", "D7")],
                sold_store=sold,
            )
        self.assertIsNone(orders.find(other_owner, "TP-LOSER02"))


if __name__ == "__main__":
    unittest.main()
