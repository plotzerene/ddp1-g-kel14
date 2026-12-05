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


if __name__ == "__main__":
    unittest.main()