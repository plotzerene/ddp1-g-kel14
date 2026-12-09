"""auth_engine.py: akun email + kata sandi, dan akun SSO UI lewat CAS 2.0 (lihat cas_sso.py).

Status pengguna SSO UI (`is_ui_student`, diskon 15%) hanya bisa didapat lewat `login_with_cas`,
yaitu setelah tiket CAS divalidasi langsung oleh sso.ui.ac.id. Mengetik email `@ui.ac.id` saat
registrasi biasa tidak diizinkan.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from werkzeug.security import check_password_hash, generate_password_hash


class AuthError(Exception):
    """Kesalahan yang aman ditampilkan ke pengguna."""


class EmailTakenError(AuthError):
    """Email sudah terdaftar."""


@dataclass(frozen=True)
class User:
    user_id: int
    email: str
    name: str
    is_ui_student: bool = False


UI_EMAIL_DOMAIN = "@ui.ac.id"
GOOGLE_EMAIL_DOMAIN = "@google.auth"
STUDENT_DISCOUNT_RATE = 0.15


class AuthManager:
    """Pengelola akun dengan SQLite database (WAL mode)."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
        self._init_db()

    @contextmanager
    def _get_connection(self):
        """Context manager yang menjamin koneksi SQLite (WAL mode) selalu ditutup."""
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        if self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        """Inisialisasi tabel users dan password_reset_tokens di SQLite."""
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
            conn.commit()

    def register_user(self, email: str, password: str, name: str = "", npm: Optional[str] = None) -> User:
        clean_email = email.strip().lower()
        clean_name = (name or "").strip() or clean_email.split("@")[0].title()

        if not re.match(r"^[^@]+@[^@]+\.[^@]+$", clean_email):
            raise AuthError("Format email tidak valid.")

        if self.verify_sso_email(clean_email):
            raise AuthError('Email @ui.ac.id harus masuk lewat tombol "Masuk dengan SSO UI".')

        if self.verify_google_email(clean_email):
            raise AuthError('Akun ini khusus untuk tombol "Masuk dengan Google".')

        if len(password) < 8:
            raise AuthError("Kata sandi minimal harus 8 karakter.")

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,))
            if cursor.fetchone():
                raise EmailTakenError("Email sudah terdaftar. Silakan gunakan email lain atau masuk.")

            hashed_pwd = generate_password_hash(password)
            cursor.execute("""
                INSERT INTO users (email, password_hash, full_name, npm, is_ui_student)
                VALUES (?, ?, ?, ?, 0)
            """, (clean_email, hashed_pwd, clean_name, npm))
            conn.commit()
            user_id = cursor.lastrowid

        return User(
            user_id=user_id,
            email=clean_email,
            name=clean_name,
            is_ui_student=False,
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
                is_ui_student=bool(row["is_ui_student"]),
            )

    def verify_sso_email(self, email: str) -> bool:
        clean_email = email.strip().lower()
        if not clean_email or clean_email.count("@") != 1:
            return False
        prefix, domain = clean_email.split("@")
        return bool(prefix) and domain == UI_EMAIL_DOMAIN.lstrip("@")

    def verify_google_email(self, email: str) -> bool:
        clean_email = email.strip().lower()
        if not clean_email or clean_email.count("@") != 1:
            return False
        prefix, domain = clean_email.split("@")
        return bool(prefix) and domain == GOOGLE_EMAIL_DOMAIN.lstrip("@")

    def login_with_google(self, google_sub: str) -> User:
        """Masukkan pengguna yang identitas Google OIDC (`sub`)-nya SUDAH divalidasi.

        Minimalisasi data: semua atribut profil/email Google diabaikan; hanya hash stabil
        dari `sub` yang dipakai sebagai pengenal lokal (bukan mahasiswa UI, tanpa kata sandi lokal).
        """
        clean_sub = (google_sub or "").strip()
        if not re.fullmatch(r"[\x21-\x7E]{1,255}", clean_sub):
            raise AuthError("Identitas akun Google tidak valid.")
        digest = hashlib.sha256(clean_sub.encode("utf-8")).hexdigest()
        email = f"google-{digest[:16]}{GOOGLE_EMAIL_DOMAIN}"
        display_name = f"Pengguna Google ({digest[:4].upper()})"
        unusable_password = generate_password_hash(secrets.token_urlsafe(32))

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (email,))
            row = cursor.fetchone()

            if row is None:
                cursor.execute("""
                    INSERT INTO users (email, password_hash, full_name, is_ui_student)
                    VALUES (?, ?, ?, 0)
                """, (email, unusable_password, display_name))
                conn.commit()
                return User(user_id=cursor.lastrowid, email=email, name=display_name, is_ui_student=False)

            return User(user_id=row["id"], email=row["email"], name=row["full_name"], is_ui_student=False)

    def login_with_cas(self, cas_username: str) -> User:
        """Masukkan pengguna yang tiket CAS-nya SUDAH divalidasi (lihat cas_sso.validate_ticket).

        Akun dikenali hanya dari username SSO UI (`<username>@ui.ac.id`). Semua atribut lain
        dari CAS diabaikan. Akun SSO tidak memakai kata sandi lokal (hash acak yang tidak dipakai).
        """
        username = (cas_username or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", username):
            raise AuthError("Username SSO UI tidak valid.")
        email = f"{username}{UI_EMAIL_DOMAIN}"
        display_name = re.sub(r"[._-]+", " ", username).title()
        unusable_password = generate_password_hash(secrets.token_urlsafe(32))

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (email,))
            row = cursor.fetchone()

            if row is None:
                cursor.execute("""
                    INSERT INTO users (email, password_hash, full_name, is_ui_student)
                    VALUES (?, ?, ?, 1)
                """, (email, unusable_password, display_name))
                conn.commit()
                return User(user_id=cursor.lastrowid, email=email, name=display_name, is_ui_student=True)

            if not row["is_ui_student"]:
                # Akun lama @ui.ac.id tanpa verifikasi CAS: hanguskan kata sandi lamanya.
                cursor.execute(
                    "UPDATE users SET is_ui_student = 1, password_hash = ? WHERE id = ?",
                    (unusable_password, row["id"]),
                )
                conn.commit()

            return User(user_id=row["id"], email=row["email"], name=row["full_name"], is_ui_student=True)

    def apply_student_discount(self, price: int, is_ui_student: bool) -> int:
        if is_ui_student:
            return int(price * (1 - STUDENT_DISCOUNT_RATE))
        return int(price)

    def generate_reset_token(self, email: str) -> str:
        clean_email = email.strip().lower()
        if self.verify_sso_email(clean_email):
            raise AuthError("Akun @ui.ac.id tidak memakai kata sandi. Masuk lewat SSO UI.")
        if self.verify_google_email(clean_email):
            raise AuthError("Akun Google tidak memakai kata sandi lokal. Masuk lewat tombol Google.")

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
            cursor.execute(
                "UPDATE users SET password_hash = ? WHERE LOWER(email) = ?",
                (hashed_pwd, row["email"].lower()),
            )
            cursor.execute("UPDATE password_reset_tokens SET used = 1 WHERE id = ?", (row["id"],))
            conn.commit()

        return True

    def change_password(self, user_id: int, old_password: str, new_password: str) -> None:
        """Ubah kata sandi akun lokal (minimal 8 karakter; ditolak untuk akun SSO UI)."""
        if len(new_password) < 8:
            raise AuthError("Kata sandi baru minimal 8 karakter.")

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()
            if not row:
                raise AuthError("Akun tidak ditemukan.")

            row_keys = set(row.keys())
            email = str(row["email"] or "") if "email" in row_keys else ""
            is_ui = bool(row["is_ui_student"]) if "is_ui_student" in row_keys else False
            if is_ui or self.verify_sso_email(email):
                raise AuthError("Akun SSO UI tidak memakai kata sandi lokal.")
            if self.verify_google_email(email):
                raise AuthError("Akun Google tidak memakai kata sandi lokal.")

            pwd_col = "password_hash" if ("password_hash" in row_keys and row["password_hash"]) else (
                "password" if "password" in row_keys else "password_hash"
            )
            stored_hash = row[pwd_col] if pwd_col in row_keys else None
            if not stored_hash or not check_password_hash(str(stored_hash), old_password):
                raise AuthError("Kata sandi lama tidak sesuai.")

            new_hash = generate_password_hash(new_password)
            cursor.execute(f"UPDATE users SET {pwd_col} = ? WHERE id = ?", (new_hash, user_id))
            conn.commit()
