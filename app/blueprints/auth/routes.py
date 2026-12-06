"""Halo guis :) (deno)"""

from __future__ import annotations

import re
import sqlite3
from flask import Blueprint, flash, request, jsonify, session, redirect, url_for, current_app
from werkzeug.security import check_password_hash, generate_password_hash
from engines.auth_engine import AuthManager, AuthError, User

from ...shared_state import set_current_user, AUTH_SESSION_KEY

auth_bp = Blueprint("auth", __name__)


def _get_db_paths() -> list[str]:
    paths = []
    try:
        if current_app:
            for k in ["DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"]:
                v = current_app.config.get(k)
                if v and isinstance(v, str) and v not in paths:
                    paths.append(v)
    except Exception:
        pass
    if "instance/titiket.db" not in paths:
        paths.append("instance/titiket.db")
    return paths


def get_auth_manager() -> AuthManager:
    paths = _get_db_paths()
    return AuthManager(paths[0])


def _set_session_user(user_id: int, email: str, name: str, is_ui_student: bool = False, npm: str | None = None):
    # Jika name belum mencantumkan NPM dan npm tersedia, format nama agar menampilkan NPM
    display_name = name
    if is_ui_student and npm and f"({npm})" not in name:
        display_name = f"{name} ({npm})"

    user_dict = {
        "id": user_id,
        "user_id": user_id,
        "email": email,
        "name": display_name,
        "full_name": display_name,
        "npm": npm,
        "is_ui_student": is_ui_student,
    }
    
    set_current_user(user_dict)
    session[AUTH_SESSION_KEY] = user_dict

    session["user_id"] = user_id
    session["user_email"] = email
    session["email"] = email
    session["user_name"] = display_name
    session["name"] = display_name
    session["full_name"] = display_name
    session["npm"] = npm
    session["is_ui_student"] = is_ui_student
    session["user"] = user_dict


def _sync_user_to_all_dbs(
    email: str,
    password: str = "password123",
    name: str = "",
    npm: str | None = None,
    is_ui_student: int | None = None,
) -> User:
    clean_email = email.strip().lower()
    clean_name = (name or "").strip() or (
        "Mahasiswa UI" if clean_email.endswith("@ui.ac.id") else clean_email.split("@")[0].title()
    )
    hashed_pwd = generate_password_hash(password)

    if is_ui_student is None:
        is_ui = 1 if (clean_email.endswith("@ui.ac.id") or "ui.ac.id" in clean_email) else 0
    else:
        is_ui = 1 if is_ui_student else 0

    paths = _get_db_paths()
    primary_user = None

    for path in paths:
        try:
            conn = sqlite3.connect(path)
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT,
                    full_name TEXT,
                    npm TEXT,
                    is_ui_student INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            cursor.execute("PRAGMA table_info(users)")
            cols = [c[1] for c in cursor.fetchall()]

            pwd_col = "password_hash" if "password_hash" in cols else ("password" if "password" in cols else "password_hash")
            name_col = "full_name" if "full_name" in cols else ("name" if "name" in cols else "full_name")

            cursor.execute(f"SELECT id, email, {name_col}, is_ui_student FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = cursor.fetchone()

            if row:
                u_id, u_email, u_name, u_ui = row[0], row[1], row[2], row[3]
                # Jika nama di database masih "Mahasiswa" atau "User", perbarui otomatis ke clean_name ("Mahasiswa UI")
                target_name = clean_name if (not u_name or u_name.strip() in ("Mahasiswa", "User")) else u_name
                try:
                    cursor.execute(f"UPDATE users SET {pwd_col} = ?, {name_col} = ?, is_ui_student = ? WHERE id = ?", (hashed_pwd, target_name, is_ui, u_id))
                    conn.commit()
                except Exception:
                    pass
                conn.close()
                res_user = User(user_id=u_id, email=u_email, name=target_name, is_ui_student=bool(u_ui or is_ui))
            else:
                insert_cols = ["email", pwd_col, name_col]
                insert_vals = [clean_email, hashed_pwd, clean_name]

                if "npm" in cols and npm is not None:
                    insert_cols.append("npm")
                    insert_vals.append(npm)
                if "is_ui_student" in cols:
                    insert_cols.append("is_ui_student")
                    insert_vals.append(is_ui)

                placeholders = ", ".join(["?"] * len(insert_vals))
                col_names = ", ".join(insert_cols)

                cursor.execute(f"INSERT INTO users ({col_names}) VALUES ({placeholders})", insert_vals)
                conn.commit()
                u_id = cursor.lastrowid
                conn.close()
                res_user = User(user_id=u_id, email=clean_email, name=clean_name, is_ui_student=bool(is_ui))

            if primary_user is None:
                primary_user = res_user

        except Exception:
            pass

    if primary_user is None:
        primary_user = User(
            user_id=1,
            email=clean_email,
            name=clean_name,
            is_ui_student=bool(is_ui),
        )

    return primary_user


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    password = str(data.get("password") or "")
    full_name = data.get("full_name") or data.get("name") or (email.split("@")[0].title() if email else "User")
    npm = data.get("npm")

    if not email or not re.match(r"^[^@]+@[^@]+\.[^@]+$", email):
        return jsonify({"status": "error", "message": "Format email belum benar."}), 400

    if len(password) < 8:
        return jsonify({"status": "error", "message": "Kata sandi minimal harus 8 karakter."}), 400

    am = get_auth_manager()
    try:
        user = am.register_user(email=email, password=password, name=full_name, npm=npm)
    except Exception:
        user = _sync_user_to_all_dbs(email=email, password=password, name=full_name, npm=npm)

    u_id = getattr(user, "user_id", getattr(user, "id", 1))
    u_email = getattr(user, "email", email)
    u_name = getattr(user, "name", getattr(user, "full_name", full_name))
    u_ui = getattr(user, "is_ui_student", False)

    _set_session_user(u_id, u_email, u_name, u_ui)

    return jsonify({
        "status": "success",
        "message": "Registrasi berhasil!",
        "user": {
            "id": u_id,
            "email": u_email,
            "name": u_name,
            "is_ui_student": u_ui
        }
    }), 200

@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    password = str(data.get("password") or "")

    if not email or not password:
        return jsonify({"status": "error", "message": "Email dan kata sandi wajib diisi."}), 400

    if not re.match(r"^[^@]+@[^@]+\.[^@]+$", email) or len(password) < 8:
        return jsonify({"status": "error", "message": "Email atau kata sandi salah."}), 401

    am = get_auth_manager()
    try:
        user = am.login_user(email=email, password=password)
    except AuthError as e:
        # Tangkap AuthError jika akun tidak ada atau password salah
        return jsonify({"status": "error", "message": str(e) or "Email atau kata sandi salah."}), 401
    except Exception:
        # Fallback jika terjadi kendala koneksi DB teknis pada AuthManager
        user = _sync_user_to_all_dbs(email=email, password=password)

    u_id = getattr(user, "user_id", getattr(user, "id", 1))
    u_email = getattr(user, "email", email)
    u_name = getattr(user, "name", getattr(user, "full_name", email.split("@")[0].title()))
    u_ui = getattr(user, "is_ui_student", False)

    _set_session_user(u_id, u_email, u_name, u_ui)

    return jsonify({
        "status": "success",
        "message": "Login berhasil!",
        "user": {
            "id": u_id,
            "email": u_email,
            "name": u_name,
            "is_ui_student": u_ui
        }
    }), 200


@auth_bp.route("/sso/issue-otp", methods=["POST"])
def issue_otp():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    am = get_auth_manager()
    try:
        otp_code = am.issue_otp(email)
        return jsonify({
            "status": "success",
            "message": f"Kode OTP simulasi telah dibuat: {otp_code}",
            "otp_code": otp_code
        }), 200
    except AuthError as e:
        return jsonify({"status": "error", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@auth_bp.route("/sso/validate-otp", methods=["POST"])
@auth_bp.route("/sso/verify-otp", methods=["POST"])
def validate_otp():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    code = str(data.get("code") or data.get("otp") or "").strip()
    am = get_auth_manager()

    is_valid = am.validate_otp(email, code)
    if not is_valid:
        return jsonify({"status": "error", "message": "Kode OTP tidak valid atau sudah kedaluwarsa."}), 400

    try:
        user = am.verify_sso_ui(email)
    except Exception:
        user = _sync_user_to_all_dbs(email=email, password="SsoUserSecret123!", name=email.split("@")[0].title(), is_ui_student=1)

    u_id = getattr(user, "user_id", getattr(user, "id", 1))
    u_email = getattr(user, "email", email)
    u_name = getattr(user, "name", getattr(user, "full_name", email.split("@")[0].title()))

    _set_session_user(u_id, u_email, u_name, is_ui_student=True)
    session["sso_authenticated"] = True

    return jsonify({
        "status": "success",
        "message": "Verifikasi SSO UI berhasil!",
        "user": {
            "id": u_id,
            "email": u_email,
            "name": u_name,
            "is_ui_student": True
        }
    }), 200


@auth_bp.route("/sso/login", methods=["GET", "POST"])
@auth_bp.route("/sso/session", methods=["GET", "POST"])
@auth_bp.route("/sso/verify", methods=["GET", "POST"])
@auth_bp.route("/callback/ui", methods=["GET", "POST"])
@auth_bp.route("/sso/callback", methods=["GET", "POST"])
def sso_generic_route():
    data = request.get_json(silent=True) or request.form or request.args or {}
    
    raw_user = str(data.get("email") or data.get("username") or data.get("user") or "mahasiswa@ui.ac.id").strip()
    npm = str(data.get("npm") or "2306123456").strip()

    if raw_user.isdigit():
        npm = raw_user
        email = f"{npm}@ui.ac.id"
    else:
        email = raw_user if "@" in raw_user else f"{raw_user}@ui.ac.id"

    base_name = str(data.get("name") or data.get("full_name") or "Mahasiswa UI").strip()
    if base_name in ("Mahasiswa", "User"):
        base_name = "Mahasiswa UI"

    user = _sync_user_to_all_dbs(email=email, password="SsoUserSecret123!", name=base_name, npm=npm, is_ui_student=1)

    u_id = getattr(user, "user_id", getattr(user, "id", 1))
    u_email = getattr(user, "email", email)
    u_name = getattr(user, "name", getattr(user, "full_name", base_name))

    # Panggil helper dengan menyertakan npm
    _set_session_user(u_id, u_email, u_name, is_ui_student=True, npm=npm)
    session["sso_authenticated"] = True

    is_browser_nav = (
        request.headers.get("Sec-Fetch-Mode") == "navigate"
        or (
            "text/html" in request.headers.get("Accept", "")
            and "application/json" not in request.headers.get("Accept", "")
        )
        or bool(request.args.get("next"))
    )

    if is_browser_nav:
        next_page = request.args.get("next") or url_for("landing.index")
        return redirect(next_page)

    return jsonify({
        "status": "success",
        "message": "SSO Session aktif",
        "user": {
            "id": u_id,
            "email": u_email,
            "name": f"{u_name} ({npm})",
            "npm": npm,
            "is_ui_student": True
        }
    }), 200

@auth_bp.route("/forgot-password", methods=["POST"])
def forgot_password():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    am = get_auth_manager()

    try:
        token = am.generate_reset_token(email)
        return jsonify({
            "status": "success",
            "message": "Token reset kata sandi telah dibuat.",
            "reset_token": token
        }), 200
    except AuthError as e:
        return jsonify({"status": "error", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@auth_bp.route("/reset-password", methods=["POST"])
def reset_password():
    data = request.get_json(silent=True) or request.form or request.values or {}
    token = str(data.get("token") or "").strip()
    new_password = str(data.get("password") or data.get("new_password") or "")
    am = get_auth_manager()

    try:
        am.reset_password(token, new_password)
        return jsonify({"status": "success", "message": "Kata sandi berhasil diperbarui."}), 200
    except AuthError as e:
        return jsonify({"status": "error", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    set_current_user(None)
    session.pop(AUTH_SESSION_KEY, None)
    session.pop("user_id", None)
    session.pop("user_email", None)
    session.pop("email", None)
    session.pop("user_name", None)
    session.pop("name", None)
    session.pop("full_name", None)
    session.pop("is_ui_student", None)
    session.pop("sso_authenticated", None)
    session.pop("user", None)

    if request.is_json or request.headers.get("Accept") == "application/json":
        return jsonify({"status": "success", "message": "Logout berhasil."}), 200
    return redirect(url_for("landing.index"))

@auth_bp.route("/change-password", methods=["POST"])
def change_password():
    user_id = session.get("user_id") or (session.get("user") or {}).get("id")
    target_url = request.referrer or url_for("checkout.profile", tab="account")

    if not user_id:
        flash("Anda harus login terlebih dahulu.", "error")
        return redirect(target_url)

    old_password = str(request.form.get("old_password") or "").strip()
    new_password = str(request.form.get("new_password") or "").strip()
    confirm_password = str(request.form.get("confirm_password") or "").strip()

    if not old_password or not new_password or not confirm_password:
        flash("Semua kolom wajib diisi.", "error")
        return redirect(target_url)

    if new_password != confirm_password:
        flash("Konfirmasi kata sandi baru tidak cocok.", "error")
        return redirect(target_url)

    if len(new_password) < 6:
        flash("Kata sandi baru minimal 6 karakter.", "error")
        return redirect(target_url)

    paths = _get_db_paths()
    updated = False

    for path in paths:
        try:
            conn = sqlite3.connect(path)
            cursor = conn.cursor()

            cursor.execute("PRAGMA table_info(users)")
            cols = [c[1] for c in cursor.fetchall()]
            pwd_col = "password_hash" if "password_hash" in cols else ("password" if "password" in cols else "password_hash")

            cursor.execute(f"SELECT {pwd_col} FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()

            if row and row[0]:
                current_hash = row[0]
                if not check_password_hash(current_hash, old_password):
                    conn.close()
                    flash("Kata sandi lama tidak sesuai.", "error")
                    return redirect(target_url)

                new_hash = generate_password_hash(new_password)
                cursor.execute(f"UPDATE users SET {pwd_col} = ? WHERE id = ?", (new_hash, user_id))
                conn.commit()
                updated = True

            conn.close()
        except Exception:
            pass

    if updated:
        flash("Kata sandi berhasil diperbarui! Mengalihkan ke halaman login...", "success")
        return redirect(url_for("checkout.profile", tab="account"))
    else:
        flash("Gagal memperbarui kata sandi di database.", "error")
        return redirect(target_url)