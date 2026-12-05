"""auth_engine.py: modul autentikasi (DENOOOO (cihuy))."""
from __future__ import annotations

import os
import re
import sqlite3
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional
from werkzeug.security import generate_password_hash, check_password_hash


class AuthError(Exception):
    """Kesalahan yang aman ditampilkan ke pengguna."""


@dataclass(frozen=True)
class User:
    user_id: int
    email: str
    name: str
    is_ui_student: bool = False


UI_EMAIL_DOMAIN = "@ui.ac.id"
STUDENT_DISCOUNT_RATE = 0.15
OTP_LENGTH = 6


class AuthManager:
    """Pengelola akun dengan SQLite database."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
            
        self._init_db()

    @contextmanager
    def _get_connection(self):
        """Context manager yang menjamin koneksi SQLite selalu ditutup setelah digunakan."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        """Inisialisasi tabel users, password_reset_tokens, dan otp_codes di SQLite."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    npm TEXT,
                    is_ui_student BOOLEAN DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS password_reset_tokens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL,
                    token TEXT UNIQUE NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    used BOOLEAN DEFAULT 0
                )
            """)
            
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS otp_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL,
                    code TEXT NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    used BOOLEAN DEFAULT 0
                )
            """)
            conn.commit()

    def register_user(self, email: str, password: str, name: str = "", npm: Optional[str] = None) -> User:
        clean_email = email.strip().lower()
        clean_name = (name or "").strip() or clean_email.split("@")[0].title()

        if not re.match(r"^[^@]+@[^@]+\.[^@]+$", clean_email):
            raise AuthError("Format email tidak valid.")

        if len(password) < 8:
            raise AuthError("Kata sandi minimal harus 8 karakter.")

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,))
            if cursor.fetchone():
                raise AuthError("Email sudah terdaftar. Silakan gunakan email lain atau masuk.")

            is_ui = self.verify_sso_email(clean_email)
            hashed_pwd = generate_password_hash(password)

            cursor.execute("""
                INSERT INTO users (email, password_hash, full_name, npm, is_ui_student)
                VALUES (?, ?, ?, ?, ?)
            """, (clean_email, hashed_pwd, clean_name, npm, 1 if is_ui else 0))
            conn.commit()

            user_id = cursor.lastrowid

        return User(
            user_id=user_id,
            email=clean_email,
            name=clean_name,
            is_ui_student=is_ui
        )

    def login_user(self, email: str, password: str) -> User:
        clean_email = email.strip().lower()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = cursor.fetchone()

            if not row or not check_password_hash(row["password_hash"], password):
                raise AuthError("Email atau kata sandi salah.")

            return User(
                user_id=row["id"],
                email=row["email"],
                name=row["full_name"],
                is_ui_student=bool(row["is_ui_student"])
            )

    def verify_sso_email(self, email: str) -> bool:
        clean_email = email.strip().lower()
        if not clean_email or clean_email.count("@") != 1:
            return False
        
        prefix, domain = clean_email.split("@")
        return bool(prefix) and domain == UI_EMAIL_DOMAIN.lstrip("@")

    def issue_otp(self, email: str) -> str:
        if not self.verify_sso_email(email):
            raise AuthError("OTP SSO UI hanya dapat dikirimkan ke email berakhiran @ui.ac.id.")

        clean_email = email.strip().lower()
        otp_code = f"{secrets.randbelow(10**OTP_LENGTH):0{OTP_LENGTH}d}"
        expires_at = (datetime.now() + timedelta(minutes=5)).isoformat()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO otp_codes (email, code, expires_at, used)
                VALUES (?, ?, ?, 0)
            """, (clean_email, otp_code, expires_at))
            conn.commit()

        return otp_code

    def validate_otp(self, email: str, code: str) -> bool:
        clean_email = email.strip().lower()
        clean_code = code.strip()
        now = datetime.now()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, expires_at FROM otp_codes
                WHERE LOWER(email) = ? AND code = ? AND used = 0
                ORDER BY id DESC LIMIT 1
            """, (clean_email, clean_code))
            row = cursor.fetchone()

            if not row:
                return False

            expires_at = datetime.fromisoformat(str(row["expires_at"]))
            if now > expires_at:
                return False

            cursor.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            conn.commit()
            return True

    def verify_sso_ui(self, ui_email: str) -> User:
        if not self.verify_sso_email(ui_email):
            raise AuthError("Bukan email domain mahasiswa Universitas Indonesia.")

        clean_email = ui_email.strip().lower()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = cursor.fetchone()

            if row:
                cursor.execute("UPDATE users SET is_ui_student = 1 WHERE id = ?", (row["id"],))
                conn.commit()
                return User(
                    user_id=row["id"],
                    email=row["email"],
                    name=row["full_name"],
                    is_ui_student=True
                )

            default_name = clean_email.split("@")[0].replace(".", " ").title()
            dummy_password = secrets.token_urlsafe(16)
            hashed_pwd = generate_password_hash(dummy_password)

            cursor.execute("""
                INSERT INTO users (email, password_hash, full_name, is_ui_student)
                VALUES (?, ?, ?, 1)
            """, (clean_email, hashed_pwd, default_name))
            conn.commit()

            user_id = cursor.lastrowid

            return User(
                user_id=user_id,
                email=clean_email,
                name=default_name,
                is_ui_student=True
            )

    def apply_student_discount(self, price: int, is_ui_student: bool) -> int:
        if is_ui_student:
            return int(price * (1 - STUDENT_DISCOUNT_RATE))
        return int(price)

    def generate_reset_token(self, email: str) -> str:
        clean_email = email.strip().lower()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,))
            if not cursor.fetchone():
                raise AuthError("Email tidak terdaftar dalam sistem.")

            token = secrets.token_urlsafe(32)
            expires_at = (datetime.now() + timedelta(minutes=15)).isoformat()

            cursor.execute("""
                INSERT INTO password_reset_tokens (email, token, expires_at, used)
                VALUES (?, ?, ?, 0)
            """, (clean_email, token, expires_at))
            conn.commit()

        return token

    def reset_password(self, token: str, new_password: str) -> bool:
        if len(new_password) < 8:
            raise AuthError("Kata sandi baru minimal harus 8 karakter.")

        now = datetime.now()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, email, expires_at FROM password_reset_tokens
                WHERE token = ? AND used = 0
            """, (token,))
            row = cursor.fetchone()

            if not row:
                raise AuthError("Token reset tidak valid atau sudah digunakan.")

            expires_at = datetime.fromisoformat(str(row["expires_at"]))
            if now > expires_at:
                raise AuthError("Token reset telah kedaluwarsa.")

            hashed_pwd = generate_password_hash(new_password)
            cursor.execute("UPDATE users SET password_hash = ? WHERE LOWER(email) = ?", (hashed_pwd, row["email"].lower()))
            cursor.execute("UPDATE password_reset_tokens SET used = 1 WHERE id = ?", (row["id"],))
            conn.commit()

        return True