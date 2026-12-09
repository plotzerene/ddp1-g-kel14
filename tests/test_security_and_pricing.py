"""Tes Priority 1: diskon SSO server-side, forgot-password tanpa kebocoran token, CSRF, rate limit, & TTL."""
from __future__ import annotations

import os
import re
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from app.blueprints.checkout.routes import PENDING_PAYMENT_SECONDS
from app.blueprints.visualizer.engine.seat_lock import LOCK_SECONDS, SeatLockStore
from app.blueprints.visualizer.models import get_venue
from auth_helpers import login_as, login_via_sso


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ServerSidePricingAndTtlTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "pricing_test.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "SECRET_KEY": "test-secret-key-for-pricing-tests",
        })

    def tearDown(self):
        self._tmp.cleanup()

    def test_sso_discount_is_computed_server_side_on_ticket_subtotal_only(self):
        # 1. Pengguna SSO UI membeli 1 tiket bioskop (Rp 50.000) + 1 combo popcorn (Rp 45.000).
        sso_client = self.app.test_client()
        login_via_sso(sso_client, "mhs.diskon")
        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            sso_client.post("/visualizer/api/cart", json={
                "venue_id": "xxi-regular",
                "seat_id": seat.seat_id,
                "film": "sore",
            }).status_code,
            201,
        )
        addon_resp = sso_client.post("/checkout/api/addons", json={"item_id": "combo-popcorn", "qty": 1})
        self.assertEqual(addon_resp.status_code, 200)
        totals = addon_resp.get_json()["totals"]
        # 15% dari Rp 50.000 = Rp 7.500 (tidak memotong admin Rp 3.000 maupun add-on Rp 45.000).
        self.assertEqual(totals["subtotal"], 50_000)
        self.assertEqual(totals["admin"], 3_000)
        self.assertEqual(totals["addon_subtotal"], 45_000)
        self.assertEqual(totals["sso_discount"], 7_500)
        self.assertEqual(totals["total"], 50_000 - 7_500 + 3_000 + 45_000)

        checkout_html = sso_client.get("/checkout/").get_data(as_text=True)
        self.assertIn("- Rp 7.500", checkout_html)
        self.assertIn('data-discount="7500"', checkout_html)
        self.assertIn('data-total="90500"', checkout_html)

        pending = sso_client.post("/checkout/pending", json={
            "mode": "ticket",
            "name": "Mhs Diskon",
            "email": "mhs.diskon@ui.ac.id",
            "method": "qris",
        })
        self.assertEqual(pending.status_code, 200)
        self.assertEqual(pending.get_json()["order"]["totals"]["sso_discount"], 7_500)
        self.assertEqual(pending.get_json()["order"]["totals"]["total"], 90_500)

        paid = sso_client.post("/checkout/pay", data={
            "mode": "ticket",
            "name": "Mhs Diskon",
            "email": "mhs.diskon@ui.ac.id",
            "method": "qris",
        })
        self.assertEqual(paid.status_code, 302)
        ticket_html = sso_client.get("/checkout/ticket").get_data(as_text=True)
        self.assertIn("- Rp 7.500", ticket_html)
        self.assertIn("Rp 90.500", ticket_html)

    def test_regular_user_never_receives_sso_discount(self):
        reg_client = self.app.test_client()
        login_as(reg_client, "biasa@gmail.com")
        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            reg_client.post("/visualizer/api/cart", json={
                "venue_id": "xxi-regular",
                "seat_id": seat.seat_id,
                "film": "sore",
            }).status_code,
            201,
        )
        pending = reg_client.post("/checkout/pending", json={
            "mode": "ticket",
            "name": "User Biasa",
            "email": "biasa@gmail.com",
            "method": "qris",
        })
        self.assertEqual(pending.status_code, 200)
        totals = pending.get_json()["order"]["totals"]
        self.assertEqual(totals["sso_discount"], 0)
        self.assertEqual(totals["total"], 53_000)

    def test_pending_order_extends_seat_lock_to_match_15_minute_payment_window(self):
        clock = FakeClock()
        self.app.config["SEAT_LOCKS"] = SeatLockStore(ttl_seconds=LOCK_SECONDS, clock=clock, db_path=self.db_path)

        buyer = self.app.test_client()
        other = self.app.test_client()
        login_as(buyer, "pembeli1@gmail.com")
        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)

        self.assertEqual(
            buyer.post("/visualizer/api/cart", json={"venue_id": "xxi-regular", "seat_id": seat.seat_id}).status_code,
            201,
        )
        # Buat pesanan pending (15 menit) -> kunci kursi ikut diperpanjang ke 15 menit.
        self.assertEqual(
            buyer.post("/checkout/pending", json={
                "mode": "ticket",
                "name": "Pembeli Satu",
                "email": "pembeli1@gmail.com",
                "method": "qris",
            }).status_code,
            200,
        )

        # Lewat 11 menit (> 10 menit kunci awal, masih < 15 menit batas bayar): pembeli lain TETAP diblokir!
        clock.advance(LOCK_SECONDS + 60)
        blocked = other.post("/visualizer/api/cart", json={"venue_id": "xxi-regular", "seat_id": seat.seat_id})
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.get_json()["conflict_kind"], "collision")

        # Setelah 15 menit penuh lewat, kunci akhirnya bebas.
        clock.advance(PENDING_PAYMENT_SECONDS)
        allowed = other.post("/visualizer/api/cart", json={"venue_id": "xxi-regular", "seat_id": seat.seat_id})
        self.assertEqual(allowed.status_code, 201)

    def test_new_user_starts_with_clean_empty_address_book(self):
        client = self.app.test_client()
        login_as(client, "baru@gmail.com")
        html = client.get("/profile?tab=addresses").get_data(as_text=True)
        self.assertNotIn("Evans Kano", html)
        self.assertNotIn("Kosan Kukusan Depok (Utama)", html)
        self.assertIn("Belum ada alamat pengiriman tersimpan", html)
        self.assertNotIn("NIK TERSIMPAN", html)
        self.assertNotIn("NOMOR WHATSAPP", html)
        self.assertNotIn('id="auth-reg-phone"', html)

    def test_merch_checkout_requires_saved_shipping_address(self):
        client = self.app.test_client()
        login_as(client, "merch.buyer@gmail.com")
        add = client.post("/api/merch-cart/add", json={"item_id": "xxi-tumbler-750", "delta": 1})
        self.assertEqual(add.status_code, 200)

        # 1. Without a saved address: /cart & /checkout/?mode=merch disable checkout and show address CTA.
        cart_no_addr = client.get("/cart").get_data(as_text=True)
        self.assertIn('id="proceed-merch-checkout-btn" disabled aria-disabled="true"', cart_no_addr)
        self.assertIn('id="add-merch-address-btn"', cart_no_addr)

        chk_no_addr = client.get("/checkout/?mode=merch").get_data(as_text=True)
        self.assertIn('id="merch-address-required-alert"', chk_no_addr)
        self.assertIn('id="pay-submit-btn" disabled aria-disabled="true"', chk_no_addr)
        self.assertIn('"has_shipping_address": false', chk_no_addr)

        # 2. Backend blocks both /checkout/pending and /checkout/pay for mode=merch with 400.
        pend_blocked = client.post("/checkout/pending", json={"mode": "merch", "method": "qris"})
        self.assertEqual(pend_blocked.status_code, 400)
        pend_json = pend_blocked.get_json()
        self.assertFalse(pend_json["ok"])
        self.assertTrue(pend_json.get("requires_address"))
        self.assertIn("Buku Alamat Pengiriman", pend_json["error"])

        pay_blocked = client.post("/checkout/pay", data={"mode": "merch", "method": "qris"})
        self.assertEqual(pay_blocked.status_code, 400)
        pay_html = pay_blocked.get_data(as_text=True)
        self.assertIn("Buku Alamat Pengiriman", pay_html)
        self.assertIn("Merchandise Pengiriman Fisik", pay_html)

        # 3. After adding an address in Buku Alamat Pengiriman, cart & checkout unlock and persist shipping_address.
        save_addr = client.post(
            "/checkout/api/addresses",
            json={
                "tag": "Kos",
                "label": "Kosan UI",
                "recipient": "Merch Buyer",
                "phone": "+62 812 1111 2222",
                "street": "Jalan Raya Kukusan No 29",
                "city": "Depok 16424",
                "make_default": True,
            },
        )
        self.assertEqual(save_addr.status_code, 200)

        cart_ok = client.get("/cart").get_data(as_text=True)
        self.assertIn('id="proceed-merch-checkout-btn" href="/checkout/?mode=merch"', cart_ok)

        chk_ok = client.get("/checkout/?mode=merch").get_data(as_text=True)
        self.assertNotIn('id="merch-address-required-alert"', chk_ok)
        self.assertNotIn('id="pay-submit-btn" disabled', chk_ok)
        self.assertIn('"has_shipping_address": true', chk_ok)

        pend_ok = client.post("/checkout/pending", json={"mode": "merch", "method": "qris"})
        self.assertEqual(pend_ok.status_code, 200)
        order_code = pend_ok.get_json()["order"]["code"]
        self.assertEqual(pend_ok.get_json()["order"]["shipping_address"]["label"], "Kosan UI")

        pay_ok = client.post("/checkout/pay", data={"mode": "merch", "method": "qris"})
        self.assertEqual(pay_ok.status_code, 302)
        paid = self.app.config["ORDERS_STORE"].find("user:merch.buyer@gmail.com", order_code)
        self.assertIsNotNone(paid)
        self.assertEqual(paid["status"], "PAID")
        self.assertEqual(paid["shipping_address"]["street"], "Jalan Raya Kukusan No 29")

    def test_delete_shipping_address_promotes_default_isolates_owners_and_reblocks_merch(self):
        c1 = self.app.test_client()
        c2 = self.app.test_client()
        login_as(c1, "addr.owner@gmail.com")
        login_as(c2, "addr.other@gmail.com")

        # Add two addresses for c1: first is default, second is non-default.
        r1 = c1.post(
            "/checkout/api/addresses",
            json={
                "tag": "Kos",
                "label": "Kosan Pertama",
                "street": "Jalan Raya Kukusan No 1",
                "city": "Depok 16424",
                "make_default": True,
            },
        )
        self.assertEqual(r1.status_code, 200)
        id1 = r1.get_json()["address"]["id"]

        r2 = c1.post(
            "/checkout/api/addresses",
            json={
                "tag": "Rumah",
                "label": "Rumah Kedua",
                "street": "Jalan Margonda Raya No 2",
                "city": "Depok 16424",
                "make_default": False,
            },
        )
        self.assertEqual(r2.status_code, 200)
        id2 = r2.get_json()["address"]["id"]

        # Profile renders delete buttons for saved addresses.
        prof_html = c1.get("/profile?tab=addresses").get_data(as_text=True)
        self.assertIn(f'data-delete-addr="{id1}"', prof_html)
        self.assertIn(f'data-delete-addr="{id2}"', prof_html)

        # Another user cannot delete c1's address (404 + untouched).
        hijack = c2.post("/checkout/api/addresses/delete", json={"address_id": id1})
        self.assertEqual(hijack.status_code, 404)

        # Deleting the default address promotes the remaining address to default.
        del1 = c1.post("/checkout/api/addresses/delete", json={"address_id": id1})
        self.assertEqual(del1.status_code, 200)
        del1_json = del1.get_json()
        self.assertEqual(len(del1_json["addresses"]), 1)
        self.assertEqual(del1_json["active"]["id"], id2)
        self.assertTrue(del1_json["addresses"][0]["is_default"])

        # Deleting the last address leaves none and re-blocks merch checkout.
        del2 = c1.post("/checkout/api/addresses/delete", json={"address_id": id2})
        self.assertEqual(del2.status_code, 200)
        self.assertEqual(del2.get_json()["addresses"], [])
        self.assertIsNone(del2.get_json()["active"])

        # Deleting again returns 404.
        self.assertEqual(c1.post("/checkout/api/addresses/delete", json={"address_id": id2}).status_code, 404)

        self.assertEqual(c1.post("/api/merch-cart/add", json={"item_id": "xxi-tumbler-750", "delta": 1}).status_code, 200)
        blocked = c1.post("/checkout/pending", json={"mode": "merch", "method": "qris"})
        self.assertEqual(blocked.status_code, 400)
        self.assertTrue(blocked.get_json().get("requires_address"))


class SecurityHardeningTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "security_test.db")

    def tearDown(self):
        self._tmp.cleanup()

    def _secure_app(self, **extra):
        cfg = {
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "SECRET_KEY": "super-secret-key-at-least-32-chars-long!",
            "CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": False,
        }
        cfg.update(extra)
        return create_app(cfg)

    def test_forgot_password_never_leaks_token_and_uses_mailer_outbox(self):
        app = self._secure_app(CSRF_ENABLED=False)
        client = app.test_client()
        client.post("/auth/register", json={"email": "alice@gmail.com", "password": "password123", "full_name": "Alice"})

        # 1. Email terdaftar -> token tidak muncul di respons HTTP, melainkan dikirim lewat mailer.
        res_ok = client.post("/auth/forgot-password", json={"email": "alice@gmail.com"})
        self.assertEqual(res_ok.status_code, 200)
        body_ok = res_ok.get_json()
        self.assertNotIn("reset_token", body_ok)
        self.assertEqual(body_ok["status"], "success")

        outbox = app.config.get("MAIL_OUTBOX", [])
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["to"], "alice@gmail.com")
        match = re.search(r"token reset \(berlaku 15 menit\):\s*(\S+)", outbox[0]["body"])
        self.assertIsNotNone(match)
        token = match.group(1)

        # 2. Email tidak terdaftar -> respons 200 identik (tanpa enumerasi email) dan tidak kirim email.
        res_missing = client.post("/auth/forgot-password", json={"email": "nobody@gmail.com"})
        self.assertEqual(res_missing.status_code, 200)
        self.assertEqual(res_missing.get_json(), body_ok)
        self.assertEqual(len(app.config.get("MAIL_OUTBOX", [])), 1)

        # 3. Token dari email benar-benar bisa dipakai untuk reset kata sandi.
        reset = client.post("/auth/reset-password", json={"token": token, "new_password": "newpassword123"})
        self.assertEqual(reset.status_code, 200)
        login_new = client.post("/auth/login", json={"email": "alice@gmail.com", "password": "newpassword123"})
        self.assertEqual(login_new.status_code, 200)

        # 4. Akun @ui.ac.id ditolak cleanly.
        res_ui = client.post("/auth/forgot-password", json={"email": "mhs@ui.ac.id"})
        self.assertEqual(res_ui.status_code, 400)

    def test_csrf_blocks_missing_or_invalid_token_and_accepts_valid_token(self):
        app = self._secure_app(CSRF_ENABLED=True)
        client = app.test_client()

        # POST tanpa token CSRF -> 403
        blocked_json = client.post("/auth/register", json={"email": "csrf@gmail.com", "password": "password123"})
        self.assertEqual(blocked_json.status_code, 403)

        # Ambil token CSRF dari meta tag di halaman GET
        home_html = client.get("/home").get_data(as_text=True)
        m = re.search(r'<meta name="csrf-token" content="([^"]+)"', home_html)
        self.assertIsNotNone(m)
        token = m.group(1)

        # Token palsu -> 403
        bad = client.post(
            "/auth/register",
            json={"email": "csrf@gmail.com", "password": "password123"},
            headers={"X-CSRF-Token": "wrong-token"},
        )
        self.assertEqual(bad.status_code, 403)

        # Token valid -> 200
        ok = client.post(
            "/auth/register",
            json={"email": "csrf@gmail.com", "password": "password123"},
            headers={"X-CSRF-Token": token},
        )
        self.assertEqual(ok.status_code, 200)

    def test_rate_limiting_enforced_on_login_assistant_and_heatmap(self):
        app = self._secure_app(CSRF_ENABLED=False, RATELIMIT_ENABLED=True)
        client = app.test_client()

        # 1. Login: 10 kali boleh, ke-11 kena 429 + Retry-After
        for _ in range(10):
            r = client.post("/auth/login", json={"email": "x@gmail.com", "password": "wrongpassword"})
            self.assertEqual(r.status_code, 401)
        limited = client.post("/auth/login", json={"email": "x@gmail.com", "password": "wrongpassword"})
        self.assertEqual(limited.status_code, 429)
        self.assertIn("Retry-After", limited.headers)

        # 2. Assistant: 20 kali boleh, ke-21 kena 429
        for _ in range(20):
            r = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "text": "halo"}]})
            self.assertNotEqual(r.status_code, 429)
        limited_ai = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "text": "halo"}]})
        self.assertEqual(limited_ai.status_code, 429)

        # 3. Heatmap: 30 kali boleh, ke-31 kena 429
        for _ in range(30):
            r = client.get("/visualizer/api/venues/xxi-premiere/heatmap")
            self.assertEqual(r.status_code, 200)
        limited_hm = client.get("/visualizer/api/venues/xxi-premiere/heatmap")
        self.assertEqual(limited_hm.status_code, 429)

        # 4. Checkout, Cart, Addresses, dan QRIS endpoints juga terkena rate limit + Retry-After
        extra_limits = [
            ("/checkout/pending", 20, {"mode": "ticket", "method": "qris"}),
            ("/checkout/pay", 15, {"mode": "ticket", "method": "qris"}),
            ("/visualizer/api/cart", 30, {"venue_id": "invalid-venue", "seat_id": "X1"}),
            ("/checkout/api/addresses", 15, {"street": "x", "city": "y"}),
            ("/qris/api/convert", 30, {"amount": 0}),
        ]
        for path, max_hits, body in extra_limits:
            for _ in range(max_hits):
                r = client.post(path, json=body)
                self.assertNotEqual(r.status_code, 429, f"{path} hit 429 too early")
            blocked = client.post(path, json=body)
            self.assertEqual(blocked.status_code, 429, f"{path} should be rate-limited after {max_hits} hits")
            self.assertIn("Retry-After", blocked.headers)

    def test_production_rejects_weak_secret_key_and_sets_security_headers(self):
        with patch.dict(os.environ, {"TIKETPOV_ENV": "production", "TIKETPOV_SECRET_KEY": ""}):
            with self.assertRaises(RuntimeError):
                create_app({"DATABASE_PATH": self.db_path})

        # Mode dev: CSP tetap aktif, tetapi HSTS TIDAK dikirim (agar localhost HTTP tetap bisa dibuka).
        with patch.dict(os.environ, {"TIKETPOV_ENV": "development"}):
            dev_app = create_app({"TESTING": True, "DATABASE_PATH": self.db_path})
        dev_resp = dev_app.test_client().get("/home")
        dev_csp = dev_resp.headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", dev_csp)
        self.assertIn("object-src 'none'", dev_csp)
        self.assertIn("frame-ancestors 'self'", dev_csp)
        self.assertIn("worker-src 'self' blob:", dev_csp)
        self.assertNotIn("'unsafe-eval'", dev_csp)
        self.assertNotIn("Strict-Transport-Security", dev_resp.headers)

        with patch.dict(os.environ, {"TIKETPOV_ENV": "production"}):
            prod_app = create_app({
                "DATABASE_PATH": self.db_path,
                "SECRET_KEY": "a-very-strong-production-secret-key-123456",
            })
        self.assertTrue(prod_app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertTrue(prod_app.config["SESSION_COOKIE_SECURE"])
        self.assertEqual(prod_app.config["SESSION_COOKIE_SAMESITE"], "Lax")

        resp = prod_app.test_client().get("/home")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(resp.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))
        self.assertIn("form-action 'self'", resp.headers.get("Content-Security-Policy", ""))
        self.assertEqual(
            resp.headers.get("Strict-Transport-Security"),
            "max-age=31536000; includeSubDomains",
        )

    def test_checkout_derives_buyer_from_session_and_ignores_spoofed_identity(self):
        app = self._secure_app(CSRF_ENABLED=False, RATELIMIT_ENABLED=False)
        client = app.test_client()
        login_as(client, "asli@gmail.com")
        available = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        self.assertEqual(
            client.post("/visualizer/api/cart", json={"venue_id": "xxi-regular", "seat_id": available.seat_id}).status_code,
            201,
        )

        # Checkout attendee section & #pay-form must not attach name="name" or name="email" inputs.
        html = client.get("/checkout/").get_data(as_text=True)
        checkout_body = html.split('<div class="container checkout">', 1)[1].split('<div class="auth-modal"', 1)[0]
        self.assertNotIn('name="name"', checkout_body)
        self.assertNotIn('name="email"', checkout_body)

        # Pending & pay succeed without sending name/email, and ignore any spoofed name/email.
        pend = client.post(
            "/checkout/pending",
            json={"mode": "ticket", "method": "qris", "name": "Hacker", "email": "spoof@evil.test"},
        )
        self.assertEqual(pend.status_code, 200)
        p_order = pend.get_json()["order"]
        self.assertEqual(p_order["buyer"], {"name": "Asli", "email": "asli@gmail.com"})
        self.assertEqual(p_order["attendees"][0]["name"], "Asli")
        self.assertEqual(p_order["attendees"][0]["email"], "asli@gmail.com")

        paid = client.post(
            "/checkout/pay",
            data={"mode": "ticket", "method": "qris", "name": "Hacker", "email": "spoof@evil.test"},
        )
        self.assertEqual(paid.status_code, 302)
        paid_order = app.config["ORDERS_STORE"].find("user:asli@gmail.com", p_order["code"])
        self.assertIsNotNone(paid_order)
        self.assertEqual(paid_order["status"], "PAID")
        self.assertEqual(paid_order["buyer"], {"name": "Asli", "email": "asli@gmail.com"})
        self.assertEqual(paid_order["attendees"][0]["name"], "Asli")
        self.assertEqual(paid_order["attendees"][0]["email"], "asli@gmail.com")
        ticket_html = client.get("/checkout/ticket").get_data(as_text=True)
        self.assertNotIn("Hacker", ticket_html)
        self.assertNotIn("spoof@evil.test", ticket_html)

    def test_ajax_auth_rotates_and_returns_fresh_csrf_for_subsequent_posts(self):
        app = self._secure_app(CSRF_ENABLED=True, RATELIMIT_ENABLED=False)
        client = app.test_client()

        home_html = client.get("/home").get_data(as_text=True)
        old_token = re.search(r'<meta name="csrf-token" content="([^"]+)"', home_html).group(1)

        # 1. AJAX register rotates CSRF and returns the new token in JSON.
        reg = client.post(
            "/auth/register",
            json={"email": "csrf.sync@gmail.com", "password": "password123", "full_name": "Csrf Sync"},
            headers={"X-CSRF-Token": old_token},
        )
        self.assertEqual(reg.status_code, 200)
        reg_token = reg.get_json().get("csrf_token")
        self.assertTrue(reg_token)
        self.assertNotEqual(reg_token, old_token)

        # 2. Old token is rejected (session fixation protection intact).
        stale = client.post(
            "/checkout/api/addresses",
            json={"street": "Jalan Raya Kukusan 29", "city": "Depok"},
            headers={"X-CSRF-Token": old_token},
        )
        self.assertEqual(stale.status_code, 403)

        # 3. Short/null address or < 5 char city fails with clear 400; 5+ char city succeeds.
        bad_addr = client.post(
            "/checkout/api/addresses",
            json={"street": None, "city": "UI"},
            headers={"X-CSRF-Token": reg_token},
        )
        self.assertEqual(bad_addr.status_code, 400)
        self.assertIn("minimal 5 karakter", bad_addr.get_json()["error"])

        short_city = client.post(
            "/checkout/api/addresses",
            json={"tag": "Kos", "label": "Kosan UI", "street": "Jalan Raya Kukusan 29", "city": "Kota"},
            headers={"X-CSRF-Token": reg_token},
        )
        self.assertEqual(short_city.status_code, 400)
        self.assertIn("minimal 5 karakter", short_city.get_json()["error"])

        ok_addr = client.post(
            "/checkout/api/addresses",
            json={"tag": "Kos", "label": "Kosan UI", "street": "Jalan Raya Kukusan 29", "city": "Depok"},
            headers={"X-CSRF-Token": reg_token},
        )
        self.assertEqual(ok_addr.status_code, 200)
        self.assertTrue(ok_addr.get_json()["ok"])

        # 4. Profile page renders minlength attributes and inline error slot.
        prof_html = client.get("/profile?tab=addresses").get_data(as_text=True)
        self.assertIn('id="addr-street"', prof_html)
        self.assertIn('minlength="5"', prof_html)
        self.assertIn('id="address-form-error"', prof_html)

        # 5. AJAX logout rotates CSRF and returns a fresh token so login works right away.
        logout = client.post("/auth/logout", json={}, headers={"X-CSRF-Token": reg_token})
        self.assertEqual(logout.status_code, 200)
        logout_token = logout.get_json().get("csrf_token")
        self.assertTrue(logout_token)
        self.assertNotEqual(logout_token, reg_token)

        login = client.post(
            "/auth/login",
            json={"email": "csrf.sync@gmail.com", "password": "password123"},
            headers={"X-CSRF-Token": logout_token},
        )
        self.assertEqual(login.status_code, 200)
        login_token = login.get_json().get("csrf_token")
        self.assertTrue(login_token)
        self.assertNotEqual(login_token, logout_token)

        # 6. Subsequent cart POST (as done by auth_modal.js after modal login) succeeds immediately!
        seat = next(s for s in get_venue("xxi-regular").candidate_seats() if s.is_available)
        add_cart = client.post(
            "/visualizer/api/cart",
            json={"venue_id": "xxi-regular", "seat_id": seat.seat_id},
            headers={"X-CSRF-Token": login_token},
        )
        self.assertEqual(add_cart.status_code, 201)


if __name__ == "__main__":
    unittest.main()
