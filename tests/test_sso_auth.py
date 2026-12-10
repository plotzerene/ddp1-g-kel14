import os
import sqlite3
import tempfile
import unittest
from werkzeug.security import check_password_hash, generate_password_hash

from app import create_app
from auth_helpers import login_via_sso
from engines.auth_engine import AuthError, AuthManager, EmailTakenError, User


class TestSSOAuth(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "sso_auth.db")
        self.auth = AuthManager(self.db_path)
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "DATABASE_PATH": self.db_path,
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_01_db_table_creation(self):
        with self.auth._get_connection() as conn:
            row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users';").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["name"], "users")

    def test_02_register_user_hashes_password(self):
        user = self.auth.register_user("faiq@gmail.com", "secret123", "Faiq Syadeno")
        self.assertIsInstance(user, User)
        self.assertEqual(user.email, "faiq@gmail.com")

        with self.auth._get_connection() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("faiq@gmail.com",)).fetchone()
            self.assertIsNotNone(row)
            self.assertNotEqual(row["password_hash"], "secret123")
            self.assertTrue(check_password_hash(row["password_hash"], "secret123"))

    def test_03_register_duplicate_email_raises_autherror(self):
        self.auth.register_user("user@example.com", "password123", "User Pertama")
        with self.assertRaises(AuthError):
            self.auth.register_user("user@example.com", "password456", "User Kedua")

    def test_04_register_invalid_email_or_short_password(self):
        with self.assertRaises(AuthError):
            self.auth.register_user("invalid-email", "password123", "Nama")
        with self.assertRaises(AuthError):
            self.auth.register_user("user@example.com", "short", "Nama")

    def test_05_login_success(self):
        self.auth.register_user("budi@gmail.com", "password123", "Budi")
        user = self.auth.login_user("budi@gmail.com", "password123")
        self.assertEqual(user.email, "budi@gmail.com")
        self.assertEqual(user.name, "Budi")

    def test_06_login_failure(self):
        self.auth.register_user("budi@gmail.com", "password123", "Budi")
        with self.assertRaises(AuthError):
            self.auth.login_user("budi@gmail.com", "wrongpassword")
        with self.assertRaises(AuthError):
            self.auth.login_user("notfound@gmail.com", "password123")

    def test_07_reset_password_flow(self):
        self.auth.register_user("reset@gmail.com", "oldpassword123", "Reset User")
        token = self.auth.generate_reset_token("reset@gmail.com")
        self.assertIsNotNone(token)
        self.assertTrue(self.auth.reset_password(token, "newpassword123"))
        self.assertIsNotNone(self.auth.login_user("reset@gmail.com", "newpassword123"))
        with self.assertRaises(AuthError):
            self.auth.reset_password(token, "anotherpassword123")

    def test_08_verify_sso_domain_validation(self):
        self.assertTrue(self.auth.verify_sso_email("mhs@ui.ac.id"))
        self.assertFalse(self.auth.verify_sso_email("mhs@gmail.com"))
        self.assertFalse(self.auth.verify_sso_email("mhs@ui.ac.id.fake.com"))

    def test_09_register_rejects_ui_email_and_never_self_grants_student(self):
        with self.assertRaises(AuthError):
            self.auth.register_user("budi@ui.ac.id", "password123", "Budi")
        user = self.auth.register_user("budi@gmail.com", "password123", "Budi")
        self.assertFalse(user.is_ui_student)

    def test_10_duplicate_email_is_a_distinct_error(self):
        self.auth.register_user("dup@gmail.com", "password123", "Dup")
        with self.assertRaises(EmailTakenError):
            self.auth.register_user("DUP@gmail.com", "password456", "Dup 2")
        self.assertEqual(self.auth.login_user("dup@gmail.com", "password123").email, "dup@gmail.com")

    def test_11_apply_student_discount(self):
        self.assertEqual(self.auth.apply_student_discount(100000, is_ui_student=True), 85000)
        self.assertEqual(self.auth.apply_student_discount(100000, is_ui_student=False), 100000)

    def test_12_login_with_cas_creates_student_without_usable_password(self):
        user = self.auth.login_with_cas("Budi.Santoso")
        self.assertTrue(user.is_ui_student)
        self.assertEqual(user.email, "budi.santoso@ui.ac.id")
        self.assertEqual(user.name, "Budi Santoso")
        again = self.auth.login_with_cas("budi.santoso")
        self.assertEqual(again.user_id, user.user_id)
        with self.assertRaises(AuthError):
            self.auth.login_user("budi.santoso@ui.ac.id", "password123")
        with self.assertRaises(AuthError):
            self.auth.generate_reset_token("budi.santoso@ui.ac.id")
        for bad in ("", "a b", "x@y", "../etc", "-x"):
            with self.assertRaises(AuthError):
                self.auth.login_with_cas(bad)

    def test_13_cas_login_voids_password_of_unverified_ui_account(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO users (email, password_hash, full_name, is_ui_student) VALUES (?, ?, ?, 0)",
                ("squat@ui.ac.id", generate_password_hash("attacker-pass"), "Penyerobot"),
            )
        user = self.auth.login_with_cas("squat")
        self.assertTrue(user.is_ui_student)
        with sqlite3.connect(self.db_path) as conn:
            stored = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("squat@ui.ac.id",)).fetchone()[0]
        self.assertFalse(check_password_hash(stored, "attacker-pass"))

    def test_14_flask_sso_callback_sets_student_session(self):
        login_via_sso(self.client, "mhs")
        with self.client.session_transaction() as sess:
            self.assertTrue(sess.get("is_ui_student"))
            self.assertTrue(sess.get("sso_authenticated"))
            self.assertEqual(sess.get("user_email"), "mhs@ui.ac.id")

    def test_15_old_simulated_endpoints_are_gone(self):
        for path in ("/auth/sso/issue-otp", "/auth/sso/validate-otp", "/auth/sso/verify-otp"):
            self.assertEqual(self.client.post(path, json={"email": "mhs@ui.ac.id"}).status_code, 404, path)
        for path in ("/auth/sso/session", "/auth/sso/verify", "/auth/sso/callback"):
            self.assertEqual(self.client.get(path + "?email=mhs@ui.ac.id").status_code, 404, path)
        with self.client.session_transaction() as sess:
            self.assertFalse(sess.get("is_ui_student"))

    def test_16_http_register_login_conflicts_and_ui_email(self):
        ok = self.client.post("/auth/register", json={"email": "a@gmail.com", "password": "password123"})
        self.assertEqual(ok.status_code, 200)
        dup = self.client.post("/auth/register", json={"email": "a@gmail.com", "password": "other-pass-1"})
        self.assertEqual(dup.status_code, 409)
        ui = self.client.post("/auth/register", json={"email": "x@ui.ac.id", "password": "password123"})
        self.assertEqual(ui.status_code, 400)
        fresh = self.app.test_client()
        self.assertEqual(fresh.post("/auth/login", json={"email": "a@gmail.com", "password": "other-pass-1"}).status_code, 401)
        self.assertEqual(fresh.post("/auth/login", json={"email": "a@gmail.com", "password": "password123"}).status_code, 200)
        self.assertEqual(fresh.post("/auth/login", json={"email": "nobody@gmail.com", "password": "password123"}).status_code, 401)

    def test_17_sso_cas_real_db_persistence_onboarding_checkout_and_anti_idor(self):
        import json

        # 1. Guest sets onboarding preferences before SSO CAS login
        movies_resp = self.client.get("/api/onboarding/movies?genres=Action,Sci-Fi&limit=24")
        self.assertEqual(movies_resp.status_code, 200)
        liked_ids = [m["id"] for m in (movies_resp.get_json().get("movies") or [])[:3]]
        pref_resp = self.client.post(
            "/api/onboarding/preferences",
            json={
                "age": 20,
                "city": "BANDUNG",
                "favorite_genres": ["Action", "Sci-Fi"],
                "liked_movie_ids": liked_ids,
            },
        )
        self.assertEqual(pref_resp.status_code, 200)

        # 2. Real CAS 2.0 SSO UI login
        login_via_sso(self.client, "evans.kano", next_path="/home")

        # 3. Verify real DB user record + migrated onboarding preferences
        with self.auth._get_connection() as conn:
            row = conn.execute(
                "SELECT id, email, full_name, is_ui_student FROM users WHERE LOWER(email) = ?",
                ("evans.kano@ui.ac.id",),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["full_name"], "Evans Kano")
            self.assertTrue(bool(row["is_ui_student"]))
            sso_uid = int(row["id"])

            pref_row = conn.execute("SELECT city FROM user_preferences WHERE user_id = ?", (sso_uid,)).fetchone()
            self.assertIsNotNone(pref_row)
            self.assertEqual(pref_row["city"], "BANDUNG")

        # 4. Verify session persists across pages
        for path in ("/home", "/profile", "/pesanan"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertIn("Evans Kano", r.get_data(as_text=True))

        # 5. Add seat to cart & checkout with server-side 15% SSO UI discount
        cart_resp = self.client.post(
            "/visualizer/api/cart",
            json={"venue_id": "xxi-regular", "seat_id": "F8", "body_height_cm": 170},
        )
        self.assertIn(cart_resp.status_code, (200, 201))

        pay_payload = {"method": "qris"}
        pend_resp = self.client.post("/checkout/pending", json=pay_payload)
        self.assertEqual(pend_resp.status_code, 200, pend_resp.get_data(as_text=True))
        order_code = pend_resp.get_json()["order"]["code"]

        pay_resp = self.client.post("/checkout/pay", data=pay_payload, follow_redirects=False)
        self.assertEqual(pay_resp.status_code, 302)
        self.assertIn("/checkout/ticket", pay_resp.headers["Location"])

        with self.auth._get_connection() as conn:
            order_row = conn.execute(
                "SELECT code, owner_key, totals_json, status FROM orders WHERE code = ?",
                (order_code,),
            ).fetchone()
            self.assertIsNotNone(order_row)
            self.assertEqual(order_row["owner_key"], "user:evans.kano@ui.ac.id")
            totals = json.loads(order_row["totals_json"])
            # Cinema seat Rp 50.000 + admin Rp 3.000 - 15% SSO UI discount (Rp 7.500) = Rp 45.500
            self.assertEqual(int(totals["total"]), 45500)
            self.assertEqual(order_row["status"], "PAID")

            sold_row = conn.execute("SELECT seat_id FROM sold_seats WHERE order_code = ?", (order_code,)).fetchone()
            self.assertIsNotNone(sold_row)

        pesanan_html = self.client.get("/pesanan").get_data(as_text=True)
        self.assertIn(order_code, pesanan_html)

        # 6. Anti-IDOR: another user cannot cancel (HTTP 403) or view this SSO UI order's e-ticket
        other_client = self.app.test_client()
        other_client.post(
            "/auth/register",
            json={"email": "other.user@example.com", "password": "password123", "full_name": "Other User"},
        )
        idor_cancel = other_client.post(
            "/checkout/cancel",
            json={"order_code": order_code, "action": "cancel_order"},
        )
        self.assertEqual(idor_cancel.status_code, 403)
        idor_ticket = other_client.get(f"/checkout/ticket?code={order_code}", follow_redirects=False)
        self.assertIn(idor_ticket.status_code, (302, 403, 404))


if __name__ == "__main__":
    unittest.main()
