import os
import sqlite3
import unittest
from unittest.mock import patch
from werkzeug.security import generate_password_hash, check_password_hash

try:
    from app import create_app
    app = create_app()
except (ImportError, AttributeError):
    from app import app


class TestChangePasswordForm(unittest.TestCase):

    def setUp(self):
        self.app = app
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-secret-key"
        self.client = self.app.test_client()

        # Database pengujian sementara
        self.db_path = "test_titiket.db"
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                password_hash TEXT,
                password TEXT
            )
        """
        )

        hashed = generate_password_hash("oldpassword123")
        cursor.execute(
            "INSERT INTO users (id, email, password_hash) VALUES (?, ?, ?)",
            (1, "mahasiswa@ui.ac.id", hashed),
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    @patch("app.blueprints.auth.routes._get_db_paths")
    def test_change_password_success(self, mock_db_paths):
        mock_db_paths.return_value = [self.db_path]

        with self.client.session_transaction() as sess:
            sess["user_id"] = 1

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

        # Verifikasi auto-logout (user_id dihapus dari sesi)
        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)

        # Verifikasi password_hash ter-update di database
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT password_hash FROM users WHERE id = 1")
        row = cursor.fetchone()
        conn.close()

        self.assertTrue(check_password_hash(row[0], "newpassword456"))

    @patch("app.blueprints.auth.routes._get_db_paths")
    def test_change_password_wrong_old_password(self, mock_db_paths):
        mock_db_paths.return_value = [self.db_path]

        with self.client.session_transaction() as sess:
            sess["user_id"] = 1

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

    @patch("app.blueprints.auth.routes._get_db_paths")
    def test_change_password_mismatch_confirmation(self, mock_db_paths):
        mock_db_paths.return_value = [self.db_path]

        with self.client.session_transaction() as sess:
            sess["user_id"] = 1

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

    @patch("app.blueprints.auth.routes._get_db_paths")
    def test_change_password_short_new_password(self, mock_db_paths):
        mock_db_paths.return_value = [self.db_path]

        with self.client.session_transaction() as sess:
            sess["user_id"] = 1

        response = self.client.post(
            "/auth/change-password",
            data={
                "old_password": "oldpassword123",
                "new_password": "123",
                "confirm_password": "123",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"minimal 6 karakter", response.data.lower())

    @patch("app.blueprints.auth.routes._get_db_paths")
    def test_change_password_unauthorized(self, mock_db_paths):
        mock_db_paths.return_value = [self.db_path]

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

    @patch("app.blueprints.auth.routes._get_db_paths")
    def test_change_password_success(self, mock_db_paths):
        mock_db_paths.return_value = [self.db_path]

        with self.client.session_transaction() as sess:
            sess["user_id"] = 1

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

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT password_hash FROM users WHERE id = 1")
        row = cursor.fetchone()
        conn.close()

        self.assertTrue(check_password_hash(row[0], "newpassword456"))


if __name__ == "__main__":
    unittest.main()