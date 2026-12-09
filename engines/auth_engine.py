"""auth_engine.py: akun email + kata sandi, SSO UI (CAS 2.0), dan Google OAuth 2.0 / OIDC.

Status pengguna Mahasiswa UI (`is_ui_student`, diskon 15%) HANYA bisa didapat lewat dua jalur
terverifikasi:
1. `login_with_cas` setelah tiket CAS divalidasi langsung oleh sso.ui.ac.id, atau
2. `login_with_google` dengan email `@ui.ac.id` yang sudah terverifikasi (`email_verified=true`) oleh Google.

Registrasi maupun login manual (email + kata sandi) untuk `@ui.ac.id` ditolak dan tidak pernah
memberikan status `is_ui_student` / diskon 15%.
"""
from __future__ import annotations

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
    has_local_password: bool = True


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
        """Inisialisasi & migrasi ringan tabel users dan password_reset_tokens di SQLite."""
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
                    google_sub TEXT,
                    has_local_password BOOLEAN DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("PRAGMA table_info(users)")
            existing_cols = {row[1] for row in cursor.fetchall()}
            if "google_sub" not in existing_cols:
                cursor.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
            if "has_local_password" not in existing_cols:
                cursor.execute("ALTER TABLE users ADD COLUMN has_local_password BOOLEAN DEFAULT 1")
                cursor.execute(
                    "UPDATE users SET has_local_password = 0 "
                    "WHERE is_ui_student = 1 OR LOWER(email) LIKE '%@google.auth'"
                )
            cursor.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub "
                "ON users(google_sub) WHERE google_sub IS NOT NULL"
            )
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

    def _row_has_local_password(self, row: sqlite3.Row) -> bool:
        keys = set(row.keys())
        if "has_local_password" in keys and row["has_local_password"] is not None:
            return bool(row["has_local_password"])
        email = str(row["email"] or "") if "email" in keys else ""
        is_ui = bool(row["is_ui_student"]) if "is_ui_student" in keys else False
        return not (is_ui or self.verify_sso_email(email) or self.verify_google_email(email))

    def register_user(self, email: str, password: str, name: str = "", npm: Optional[str] = None) -> User:
        clean_email = email.strip().lower()
        clean_name = (name or "").strip() or clean_email.split("@")[0].title()

        if not re.match(r"^[^@]+@[^@]+\.[^@]+$", clean_email):
            raise AuthError("Format email tidak valid.")

        if self.verify_sso_email(clean_email):
            raise AuthError('Email @ui.ac.id harus masuk lewat tombol "Masuk dengan SSO UI" atau "Masuk dengan Google".')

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
                INSERT INTO users (email, password_hash, full_name, npm, is_ui_student, has_local_password)
                VALUES (?, ?, ?, ?, 0, 1)
            """, (clean_email, hashed_pwd, clean_name, npm))
            conn.commit()
            user_id = cursor.lastrowid

        return User(
            user_id=user_id,
            email=clean_email,
            name=clean_name,
            is_ui_student=False,
            has_local_password=True,
        )

    def login_user(self, email: str, password: str) -> User:
        clean_email = email.strip().lower()
        if self.verify_sso_email(clean_email):
            raise AuthError('Akun @ui.ac.id harus masuk lewat tombol "Masuk dengan SSO UI" atau "Masuk dengan Google".')

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = cursor.fetchone()

            if (
                not row
                or not self._row_has_local_password(row)
                or not check_password_hash(row["password_hash"], password)
            ):
                raise AuthError("Email atau kata sandi salah.")

            # Login manual dengan email+sandi tidak pernah memberikan status Mahasiswa UI (diskon 15%).
            return User(
                user_id=row["id"],
                email=row["email"],
                name=row["full_name"],
                is_ui_student=False,
                has_local_password=True,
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

    def login_with_google(self, google_sub: str, email: str, name: str = "") -> User:
        """Masukkan pengguna yang identitas Google OIDC (`sub`, `email` terverifikasi, `name`)-nya SUDAH divalidasi.

        Aturan bebas konflik & verifikasi UI:
        - Pencarian utama memakai `google_sub` (ID stabil Google).
        - Jika belum ditautkan, pencarian fallback memakai `LOWER(email)` sehingga akun `@ui.ac.id`
          (Google Workspace UI) atau akun email lokal yang sudah ada langsung tertaut ke baris yang
          sama tanpa bentrok UNIQUE email dan tanpa menghapus kata sandi lokal akun non-UI.
        - Jika email tersebut sudah tertaut ke `google_sub` lain, login ditolak untuk mencegah takeover.
        - Jika email terverifikasi Google berakhiran `@ui.ac.id`, pengguna berhak atas `is_ui_student=True`
          (diskon 15%) dan kata sandi lokal dinonaktifkan; email non-UI selalu `is_ui_student=False`.
        """
        clean_sub = (google_sub or "").strip()
        if not re.fullmatch(r"[\x21-\x7E]{1,255}", clean_sub):
            raise AuthError("Identitas akun Google tidak valid.")

        clean_email = (email or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean_email):
            raise AuthError("Email akun Google tidak valid.")

        clean_name = " ".join((name or "").split())[:80]
        fallback_name = re.sub(r"[._-]+", " ", clean_email.split("@", 1)[0]).title() or "Pengguna Google"

        with self._get_connection() as conn:
            cursor = conn.cursor()

            # 1. Cari lewat subject ID stabil Google (`google_sub`).
            cursor.execute("SELECT * FROM users WHERE google_sub = ?", (clean_sub,))
            row = cursor.fetchone()
            if row is not None:
                resolved_email = str(row["email"])
                if clean_email != resolved_email.lower():
                    cursor.execute(
                        "SELECT id FROM users WHERE LOWER(email) = ? AND id != ?",
                        (clean_email, row["id"]),
                    )
                    if cursor.fetchone() is None:
                        resolved_email = clean_email
                resolved_name = clean_name or str(row["full_name"] or "") or fallback_name
                is_ui = self.verify_sso_email(resolved_email)
                has_local = False if is_ui else self._row_has_local_password(row)
                needs_update = (
                    resolved_email != row["email"]
                    or resolved_name != row["full_name"]
                    or (is_ui and (not row["is_ui_student"] or self._row_has_local_password(row)))
                )
                if needs_update:
                    if is_ui and self._row_has_local_password(row):
                        unusable_password = generate_password_hash(secrets.token_urlsafe(32))
                        cursor.execute(
                            "UPDATE users SET email = ?, full_name = ?, is_ui_student = 1, "
                            "password_hash = ?, has_local_password = 0 WHERE id = ?",
                            (resolved_email, resolved_name, unusable_password, row["id"]),
                        )
                    else:
                        cursor.execute(
                            "UPDATE users SET email = ?, full_name = ?, is_ui_student = ? WHERE id = ?",
                            (resolved_email, resolved_name, 1 if is_ui else int(bool(row["is_ui_student"])), row["id"]),
                        )
                    conn.commit()
                return User(
                    user_id=row["id"],
                    email=resolved_email,
                    name=resolved_name,
                    is_ui_student=is_ui,
                    has_local_password=has_local,
                )

            # 2. Belum ada `google_sub`: cek email yang sama (akun SSO UI `@ui.ac.id` atau akun lokal).
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = cursor.fetchone()
            if row is not None:
                existing_sub = row["google_sub"] if "google_sub" in row.keys() else None
                if existing_sub and existing_sub != clean_sub:
                    raise AuthError("Email ini sudah terhubung dengan akun Google lain.")
                resolved_name = clean_name or str(row["full_name"] or "") or fallback_name
                is_ui = self.verify_sso_email(row["email"])
                if is_ui:
                    unusable_password = generate_password_hash(secrets.token_urlsafe(32))
                    cursor.execute(
                        "UPDATE users SET google_sub = ?, full_name = ?, is_ui_student = 1, "
                        "password_hash = ?, has_local_password = 0 WHERE id = ?",
                        (clean_sub, resolved_name, unusable_password, row["id"]),
                    )
                    conn.commit()
                    return User(
                        user_id=row["id"],
                        email=row["email"],
                        name=resolved_name,
                        is_ui_student=True,
                        has_local_password=False,
                    )
                cursor.execute(
                    "UPDATE users SET google_sub = ?, full_name = ? WHERE id = ?",
                    (clean_sub, resolved_name, row["id"]),
                )
                conn.commit()
                return User(
                    user_id=row["id"],
                    email=row["email"],
                    name=resolved_name,
                    is_ui_student=False,
                    has_local_password=self._row_has_local_password(row),
                )

            # 3. Akun Google baru (`is_ui_student=1` hanya jika email terverifikasi Google berdomain `@ui.ac.id`).
            resolved_name = clean_name or fallback_name
            is_ui = self.verify_sso_email(clean_email)
            unusable_password = generate_password_hash(secrets.token_urlsafe(32))
            cursor.execute(
                """
                INSERT INTO users (email, password_hash, full_name, is_ui_student, google_sub, has_local_password)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (clean_email, unusable_password, resolved_name, 1 if is_ui else 0, clean_sub),
            )
            conn.commit()
            return User(
                user_id=cursor.lastrowid,
                email=clean_email,
                name=resolved_name,
                is_ui_student=is_ui,
                has_local_password=False,
            )

    def login_with_cas(self, cas_username: str) -> User:
        """Masukkan pengguna yang tiket CAS-nya SUDAH divalidasi (lihat cas_sso.validate_ticket).

        Akun dikenali hanya dari username SSO UI (`<username>@ui.ac.id`). Semua atribut lain
        dari CAS diabaikan. Akun SSO tidak memakai kata sandi lokal (hash acak yang tidak dipakai),
        namun tetap mempertahankan `google_sub` bila pengguna pernah masuk lewat Google Workspace UI.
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
                    INSERT INTO users (email, password_hash, full_name, is_ui_student, has_local_password)
                    VALUES (?, ?, ?, 1, 0)
                """, (email, unusable_password, display_name))
                conn.commit()
                return User(
                    user_id=cursor.lastrowid,
                    email=email,
                    name=display_name,
                    is_ui_student=True,
                    has_local_password=False,
                )

            if not row["is_ui_student"] or self._row_has_local_password(row):
                # Akun lama @ui.ac.id atau akun Google Workspace UI: aktifkan status SSO UI & hanguskan sandi lokal.
                cursor.execute(
                    "UPDATE users SET is_ui_student = 1, password_hash = ?, has_local_password = 0 WHERE id = ?",
                    (unusable_password, row["id"]),
                )
                conn.commit()

            return User(
                user_id=row["id"],
                email=row["email"],
                name=row["full_name"],
                is_ui_student=True,
                has_local_password=False,
            )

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
            cursor.execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = cursor.fetchone()
            if not row:
                raise AuthError("Email tidak terdaftar dalam sistem.")
            if not self._row_has_local_password(row):
                raise AuthError("Akun Google tidak memakai kata sandi lokal. Masuk lewat tombol Google.")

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
            if self.verify_google_email(email) or not self._row_has_local_password(row):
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
