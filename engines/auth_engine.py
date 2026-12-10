"""auth_engine.py: modul autentikasi dual-mode (Supabase PostgreSQL + SQLite)."""
from __future__ import annotations

import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional
from werkzeug.security import check_password_hash, generate_password_hash

from engines.db import get_connection, init_db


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
    """Pengelola akun yang mendukung Supabase PostgreSQL dan SQLite."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path
        init_db(self.db_path)

    @contextmanager
    def _get_connection(self):
        """Context manager koneksi mentah (kompatibel dengan tes unit SQLite lama)."""
        with get_connection(self.db_path) as conn:
            yield conn.raw

    @contextmanager
    def _db(self):
        with get_connection(self.db_path) as conn:
            yield conn

    def register_user(self, email: str, password: str, name: str = "", npm: Optional[str] = None) -> User:
        clean_email = email.strip().lower()
        clean_name = (name or "").strip() or clean_email.split("@")[0].title()

        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_email):
            raise AuthError("Format email tidak valid.")

        if len(password) < 8:
            raise AuthError("Kata sandi minimal harus 8 karakter.")

        with self._db() as db:
            if db.fetchone("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,)):
                raise AuthError("Email ini sudah terdaftar. Silakan masuk atau gunakan email lain.")

            is_ui = self.verify_sso_email(clean_email)
            hashed_pwd = generate_password_hash(password)
            ui_val = bool(is_ui) if db.dialect == "postgres" else (1 if is_ui else 0)

            user_id = db.insert_returning_id(
                """
                INSERT INTO users (email, password_hash, full_name, npm, is_ui_student)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_email, hashed_pwd, clean_name, npm, ui_val),
            )
            db.commit()

        return User(
            user_id=user_id,
            email=clean_email,
            name=clean_name,
            is_ui_student=is_ui,
        )

    def login_user(self, email: str, password: str) -> User:
        clean_email = email.strip().lower()

        with self._db() as db:
            row = db.fetchone("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))

            if not row or not check_password_hash(row["password_hash"], password):
                raise AuthError("Email atau kata sandi salah.")

            return User(
                user_id=int(row["id"]),
                email=str(row["email"]),
                name=str(row["full_name"]),
                is_ui_student=bool(row["is_ui_student"]),
            )

    def change_password(self, user_id: int, old_password: str, new_password: str) -> bool:
        if len(new_password) < 6:
            raise AuthError("Kata sandi baru minimal 6 karakter.")

        with self._db() as db:
            row = db.fetchone("SELECT id, password_hash FROM users WHERE id = ?", (int(user_id),))
            if not row or not row.get("password_hash"):
                raise AuthError("Akun tidak ditemukan.")
            if not check_password_hash(str(row["password_hash"]), old_password):
                raise AuthError("Kata sandi lama tidak sesuai.")
            new_hash = generate_password_hash(new_password)
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, int(user_id)))
            db.commit()
        return True

    def upsert_sso_user(self, email: str, name: str = "Evans Kano", npm: Optional[str] = None) -> User:
        clean_email = email.strip().lower()
        clean_name = (name or "").strip() or (
            "Evans Kano" if clean_email.endswith("@ui.ac.id") else clean_email.split("@")[0].title()
        )
        with self._db() as db:
            row = db.fetchone("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            ui_val = True if db.dialect == "postgres" else 1
            if row:
                u_name = str(row.get("full_name") or "")
                target_name = clean_name if (not u_name or u_name.strip() in ("Mahasiswa", "User", "Mahasiswa UI")) else u_name
                db.execute(
                    "UPDATE users SET full_name = ?, npm = COALESCE(?, npm), is_ui_student = ? WHERE id = ?",
                    (target_name, npm, ui_val, int(row["id"])),
                )
                db.commit()
                return User(
                    user_id=int(row["id"]),
                    email=str(row["email"]),
                    name=target_name,
                    is_ui_student=True,
                )

            dummy_password = secrets.token_urlsafe(16)
            hashed_pwd = generate_password_hash(dummy_password)
            user_id = db.insert_returning_id(
                """
                INSERT INTO users (email, password_hash, full_name, npm, is_ui_student)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_email, hashed_pwd, clean_name, npm, ui_val),
            )
            db.commit()
            return User(
                user_id=user_id,
                email=clean_email,
                name=clean_name,
                is_ui_student=True,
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

        with self._db() as db:
            used_false = False if db.dialect == "postgres" else 0
            db.execute(
                """
                INSERT INTO otp_codes (email, code, expires_at, used)
                VALUES (?, ?, ?, ?)
                """,
                (clean_email, otp_code, expires_at, used_false),
            )
            db.commit()

        return otp_code

    def validate_otp(self, email: str, code: str) -> bool:
        clean_email = email.strip().lower()
        clean_code = code.strip()
        now = datetime.now()

        with self._db() as db:
            used_false = False if db.dialect == "postgres" else 0
            used_true = True if db.dialect == "postgres" else 1
            row = db.fetchone(
                """
                SELECT id, expires_at FROM otp_codes
                WHERE LOWER(email) = ? AND code = ? AND used = ?
                ORDER BY id DESC LIMIT 1
                """,
                (clean_email, clean_code, used_false),
            )

            if not row:
                return False

            expires_at = datetime.fromisoformat(str(row["expires_at"]))
            if now > expires_at:
                return False

            db.execute("UPDATE otp_codes SET used = ? WHERE id = ?", (used_true, int(row["id"])))
            db.commit()
            return True

    def verify_sso_ui(self, ui_email: str) -> User:
        if not self.verify_sso_email(ui_email):
            raise AuthError("Bukan email domain mahasiswa Universitas Indonesia.")

        clean_email = ui_email.strip().lower()
        default_name = clean_email.split("@")[0].replace(".", " ").title()
        return self.upsert_sso_user(clean_email, name=default_name)

    def apply_student_discount(self, price: int, is_ui_student: bool) -> int:
        if is_ui_student:
            return int(price * (1 - STUDENT_DISCOUNT_RATE))
        return int(price)

    def generate_reset_token(self, email: str) -> str:
        clean_email = email.strip().lower()

        with self._db() as db:
            if not db.fetchone("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,)):
                raise AuthError("Email tidak terdaftar dalam sistem.")

            token = secrets.token_urlsafe(32)
            expires_at = (datetime.now() + timedelta(minutes=15)).isoformat()
            used_false = False if db.dialect == "postgres" else 0

            db.execute(
                """
                INSERT INTO password_reset_tokens (email, token, expires_at, used)
                VALUES (?, ?, ?, ?)
                """,
                (clean_email, token, expires_at, used_false),
            )
            db.commit()

        return token

    def reset_password(self, token: str, new_password: str) -> bool:
        if len(new_password) < 8:
            raise AuthError("Kata sandi baru minimal harus 8 karakter.")

        now = datetime.now()

        with self._db() as db:
            used_false = False if db.dialect == "postgres" else 0
            used_true = True if db.dialect == "postgres" else 1
            row = db.fetchone(
                """
                SELECT id, email, expires_at FROM password_reset_tokens
                WHERE token = ? AND used = ?
                """,
                (token, used_false),
            )

            if not row:
                raise AuthError("Token reset tidak valid atau sudah digunakan.")

            expires_at = datetime.fromisoformat(str(row["expires_at"]))
            if now > expires_at:
                raise AuthError("Token reset telah kedaluwarsa.")

            hashed_pwd = generate_password_hash(new_password)
            db.execute("UPDATE users SET password_hash = ? WHERE LOWER(email) = ?", (hashed_pwd, str(row["email"]).lower()))
            db.execute("UPDATE password_reset_tokens SET used = ? WHERE id = ?", (used_true, int(row["id"])))
            db.commit()

        return True
