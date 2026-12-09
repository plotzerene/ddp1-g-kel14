import os
import sqlite3
import tempfile
import unittest
from werkzeug.security import check_password_hash

from app import create_app
from engines.auth_engine import AuthManager


class TestChangePasswordForm(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "change_pwd_test.db")
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "DATABASE_PATH": self.db_path,
        })
        self.client = self.app.test_client()
        self.auth = AuthManager(self.db_path)
        self.user = self.auth.register_user("user@gmail.com", "oldpassword123", "User Reguler")
        self.sso_user = self.auth.login_with_cas("mhs.ui")

    def tearDown(self):
        self._tmp.cleanup()

    def test_change_password_success_updates_hash_and_logs_out(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.user.user_id

        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "oldpassword123",
                "new_password": "newpassword456",
                "confirm_password": "newpassword456",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"berhasil diperbarui", response.data.lower())

        # Verifikasi auto-logout di server (user_id dihapus dari sesi).
        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)

        conn = sqlite3.connect(self.db_path)
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (self.user.user_id,)).fetchone()
        conn.close()
        self.assertTrue(check_password_hash(row[0], "newpassword456"))

    def test_change_password_wrong_old_password(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.user.user_id

        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "salah_password",
                "new_password": "newpassword456",
                "confirm_password": "newpassword456",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"tidak sesuai", response.data.lower())

    def test_change_password_mismatch_confirmation(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.user.user_id

        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "oldpassword123",
                "new_password": "newpassword456",
                "confirm_password": "bukan_password_sama",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"tidak cocok", response.data.lower())

    def test_change_password_short_new_password_enforces_8_chars(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.user.user_id

        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "oldpassword123",
                "new_password": "1234567",
                "confirm_password": "1234567",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"minimal 8 karakter", response.data.lower())

    def test_change_password_blocks_sso_ui_accounts(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.sso_user.user_id

        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "anypassword123",
                "new_password": "newpassword456",
                "confirm_password": "newpassword456",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"sso ui", response.data.lower())

    def test_change_password_unauthorized(self):
        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "oldpassword123",
                "new_password": "newpassword456",
                "confirm_password": "newpassword456",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"login terlebih dahulu", response.data.lower())


if __name__ == "__main__":
    unittest.main()
