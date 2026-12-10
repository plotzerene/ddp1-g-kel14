import os
import tempfile
import unittest
from werkzeug.security import check_password_hash

from app import create_app
from engines.auth_engine import AuthManager, AuthError, User


class TestSSOAuth(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        # LANGSUNG TUTUP FILE DESCRIPTOR AGAR WINDOWS TIDAK MENGUNCI FILE DATABASE
        os.close(self.db_fd)
        
        self.auth = AuthManager(self.db_path)
        
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.app.config["DATABASE_PATH"] = self.db_path
        self.app.config["SECRET_KEY"] = "test-secret-key"
        self.client = self.app.test_client()

    def tearDown(self):
        if os.path.exists(self.db_path):
            try:
                os.remove(self.db_path)
            except OSError:
                pass

    def test_01_db_table_creation(self):
        with self.auth._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users';")
            row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["name"], "users")

    def test_02_register_user_hashes_password(self):
        user = self.auth.register_user("mahasiswa@ui.ac.id", "secret123", "Faiq Syadeno")
        self.assertIsInstance(user, User)
        self.assertEqual(user.email, "mahasiswa@ui.ac.id")

        with self.auth._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT password_hash FROM users WHERE email = ?", ("mahasiswa@ui.ac.id",))
            row = cursor.fetchone()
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

        result = self.auth.reset_password(token, "newpassword123")
        self.assertTrue(result)

        user = self.auth.login_user("reset@gmail.com", "newpassword123")
        self.assertIsNotNone(user)

        with self.assertRaises(AuthError):
            self.auth.reset_password(token, "anotherpassword123")

    def test_08_verify_sso_domain_validation(self):
        self.assertTrue(self.auth.verify_sso_email("mhs@ui.ac.id"))
        self.assertFalse(self.auth.verify_sso_email("mhs@gmail.com"))
        self.assertFalse(self.auth.verify_sso_email("mhs@ui.ac.id.fake.com"))

    def test_09_issue_otp_six_digits(self):
        otp = self.auth.issue_otp("mhs@ui.ac.id")
        self.assertEqual(len(otp), 6)
        self.assertTrue(otp.isdigit())

    def test_10_validate_otp_one_time_use(self):
        email = "mhs@ui.ac.id"
        otp = self.auth.issue_otp(email)
        self.assertFalse(self.auth.validate_otp(email, "000000"))
        self.assertTrue(self.auth.validate_otp(email, otp))
        self.assertFalse(self.auth.validate_otp(email, otp))

    def test_11_apply_student_discount(self):
        base_price = 100000
        discounted = self.auth.apply_student_discount(base_price, is_ui_student=True)
        self.assertEqual(discounted, 85000)

        no_discount = self.auth.apply_student_discount(base_price, is_ui_student=False)
        self.assertEqual(no_discount, 100000)

    def test_12_flask_route_sso_session(self):
        resp = self.client.post("/auth/sso/issue-otp", json={"email": "mhs@ui.ac.id"})
        self.assertEqual(resp.status_code, 200)
        otp_code = resp.get_json()["otp_code"]

        resp_val = self.client.post("/auth/sso/validate-otp", json={"email": "mhs@ui.ac.id", "code": otp_code})
        self.assertEqual(resp_val.status_code, 200)

        with self.client.session_transaction() as sess:
            self.assertTrue(sess.get("is_ui_student"))
            self.assertEqual(sess.get("user_email"), "mhs@ui.ac.id")

    def test_13_sso_login_real_db_persistence_onboarding_checkout_and_anti_idor(self):
        # 1. Guest sets onboarding preferences before SSO login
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

        # 2. SSO UI login (default demo user Evans Kano)
        sso_resp = self.client.get("/auth/sso/login?next=/home", follow_redirects=False)
        self.assertEqual(sso_resp.status_code, 302)
        self.assertTrue(sso_resp.headers["Location"].endswith("/home"))

        # 3. Verify real DB user record + migrated onboarding preferences
        with self.auth._db() as db:
            row = db.fetchone("SELECT id, email, full_name, is_ui_student FROM users WHERE LOWER(email) = ?", ("evans.kano@ui.ac.id",))
            self.assertIsNotNone(row)
            self.assertEqual(row["full_name"], "Evans Kano")
            self.assertTrue(bool(row["is_ui_student"]))
            sso_uid = int(row["id"])

            pref_row = db.fetchone("SELECT city FROM user_preferences WHERE user_id = ?", (sso_uid,))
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

        pay_payload = {
            "name": "Evans Kano",
            "email": "evans.kano@ui.ac.id",
            "method": "qris",
            "attendee_name_0": "Evans Kano",
            "attendee_email_0": "evans.kano@ui.ac.id",
        }
        pend_resp = self.client.post("/checkout/pending", json=pay_payload)
        self.assertEqual(pend_resp.status_code, 200, pend_resp.get_data(as_text=True))
        order_code = pend_resp.get_json()["order"]["code"]

        pay_resp = self.client.post("/checkout/pay", data=pay_payload, follow_redirects=False)
        self.assertEqual(pay_resp.status_code, 302)
        self.assertIn("/checkout/ticket", pay_resp.headers["Location"])

        with self.auth._db() as db:
            order_row = db.fetchone("SELECT code, owner, total_amount, status FROM orders WHERE code = ?", (order_code,))
            self.assertIsNotNone(order_row)
            self.assertEqual(order_row["owner"], "user:evans.kano@ui.ac.id")
            # Cinema seat Rp 50.000 + admin Rp 3.000 - 15% SSO UI discount (Rp 7.500) = Rp 45.500
            self.assertEqual(int(order_row["total_amount"]), 45500)
            self.assertEqual(order_row["status"], "PAID")

            booked = db.fetchone("SELECT seat_key FROM booked_seats WHERE order_code = ?", (order_code,))
            self.assertIsNotNone(booked)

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