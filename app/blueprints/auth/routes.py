"""routes.py (auth): Register, Login, SSO UI, Reset & Change Password (Supabase PostgreSQL + SQLite)."""
from __future__ import annotations

import re
from flask import Blueprint, flash, request, jsonify, session, redirect, url_for, current_app
from engines.auth_engine import AuthManager, AuthError, User

from ...shared_state import set_current_user, AUTH_SESSION_KEY

auth_bp = Blueprint("auth", __name__)


def _get_db_paths() -> list[str]:
    paths: list[str] = []
    try:
        if current_app:
            for k in ("DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"):
                v = current_app.config.get(k)
                if v and isinstance(v, str) and v not in paths:
                    paths.append(v)
    except Exception:
        pass
    return paths


def get_auth_manager(db_path: str | None = None) -> AuthManager:
    if db_path is not None:
        return AuthManager(db_path)
    paths = _get_db_paths()
    return AuthManager(paths[0] if paths else None)


def _set_session_user(user_id: int, email: str, name: str, is_ui_student: bool = False, npm: str | None = None):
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
    session.permanent = True


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    password = str(data.get("password") or "")
    full_name = str(data.get("full_name") or data.get("name") or (email.split("@")[0].title() if email else "User")).strip()
    npm = data.get("npm")

    if not email or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        return jsonify({"status": "error", "message": "Format email belum benar."}), 400

    if len(password) < 8:
        return jsonify({"status": "error", "message": "Kata sandi minimal harus 8 karakter."}), 400

    am = get_auth_manager()
    try:
        user = am.register_user(email=email, password=password, name=full_name, npm=npm)
    except AuthError as e:
        msg = str(e)
        if "sudah terdaftar" in msg.lower():
            return jsonify({
                "status": "error",
                "message": "Email ini sudah terdaftar. Silakan masuk atau gunakan email lain.",
            }), 409
        return jsonify({"status": "error", "message": msg}), 400
    except Exception:
        return jsonify({"status": "error", "message": "Gagal mendaftarkan akun. Coba lagi beberapa saat."}), 500

    _set_session_user(user.user_id, user.email, user.name, user.is_ui_student, npm=npm)
    try:
        from app.blueprints.onboarding.routes import resolve_user_onboarding
        resolve_user_onboarding()
    except Exception:
        pass

    return jsonify({
        "status": "success",
        "message": "Registrasi berhasil!",
        "user": {
            "id": user.user_id,
            "email": user.email,
            "name": user.name,
            "is_ui_student": user.is_ui_student,
        },
    }), 200


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    password = str(data.get("password") or "")

    if not email or not password:
        return jsonify({"status": "error", "message": "Email dan kata sandi wajib diisi."}), 400

    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(password) < 6:
        return jsonify({"status": "error", "message": "Email atau kata sandi salah."}), 401

    am = get_auth_manager()
    try:
        user = am.login_user(email=email, password=password)
    except AuthError as e:
        return jsonify({"status": "error", "message": str(e) or "Email atau kata sandi salah."}), 401
    except Exception:
        return jsonify({"status": "error", "message": "Gagal memverifikasi akun. Coba lagi."}), 500

    _set_session_user(user.user_id, user.email, user.name, user.is_ui_student)
    try:
        from app.blueprints.onboarding.routes import resolve_user_onboarding
        resolve_user_onboarding()
    except Exception:
        pass

    return jsonify({
        "status": "success",
        "message": "Login berhasil!",
        "user": {
            "id": user.user_id,
            "email": user.email,
            "name": user.name,
            "is_ui_student": user.is_ui_student,
        },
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
            "otp_code": otp_code,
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

    user = am.verify_sso_ui(email)
    _set_session_user(user.user_id, user.email, user.name, is_ui_student=True)
    session["sso_authenticated"] = True
    try:
        from app.blueprints.onboarding.routes import resolve_user_onboarding
        resolve_user_onboarding()
    except Exception:
        pass

    return jsonify({
        "status": "success",
        "message": "Verifikasi SSO UI berhasil!",
        "user": {
            "id": user.user_id,
            "email": user.email,
            "name": user.name,
            "is_ui_student": True,
        },
    }), 200


@auth_bp.route("/sso/login", methods=["GET", "POST"])
@auth_bp.route("/sso/session", methods=["GET", "POST"])
@auth_bp.route("/sso/verify", methods=["GET", "POST"])
@auth_bp.route("/callback/ui", methods=["GET", "POST"])
@auth_bp.route("/sso/callback", methods=["GET", "POST"])
def sso_generic_route():
    data = request.get_json(silent=True) or request.form or request.args or {}

    raw_user = str(data.get("email") or data.get("username") or data.get("user") or "evans.kano@ui.ac.id").strip()
    npm = str(data.get("npm") or "2306123456").strip()

    if raw_user.isdigit():
        npm = raw_user
        email = f"{npm}@ui.ac.id"
    else:
        email = raw_user if "@" in raw_user else f"{raw_user}@ui.ac.id"

    base_name = str(data.get("name") or data.get("full_name") or "Evans Kano").strip()
    if base_name in ("Mahasiswa", "User", "Mahasiswa UI"):
        base_name = "Evans Kano"

    am = get_auth_manager()
    user = am.upsert_sso_user(email=email, name=base_name, npm=npm)

    _set_session_user(user.user_id, user.email, user.name, is_ui_student=True, npm=npm)
    session["sso_authenticated"] = True
    try:
        from app.blueprints.onboarding.routes import resolve_user_onboarding
        resolve_user_onboarding()
    except Exception:
        pass

    is_browser_nav = (
        request.headers.get("Sec-Fetch-Mode") == "navigate"
        or (
            "text/html" in request.headers.get("Accept", "")
            and "application/json" not in request.headers.get("Accept", "")
        )
        or bool(request.args.get("next"))
    )

    if is_browser_nav:
        raw_next = str(request.args.get("next") or "").strip()
        next_page = raw_next if (raw_next.startswith("/") and not raw_next.startswith("//")) else url_for("landing.index")
        return redirect(next_page)

    return jsonify({
        "status": "success",
        "message": "SSO Session aktif",
        "user": {
            "id": user.user_id,
            "email": user.email,
            "name": f"{user.name} ({npm})" if f"({npm})" not in user.name else user.name,
            "npm": npm,
            "is_ui_student": True,
        },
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
            "reset_token": token,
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
    session.pop("tiketpov_last_order", None)
    session.pop("tiketpov_pending_order", None)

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
    am = get_auth_manager(paths[0] if paths else None)
    try:
        am.change_password(int(user_id), old_password, new_password)
    except AuthError as e:
        flash(str(e), "error")
        return redirect(target_url)
    except Exception:
        flash("Gagal memperbarui kata sandi di database.", "error")
        return redirect(target_url)

    flash("Kata sandi berhasil diperbarui! Mengalihkan ke halaman login...", "success")
    return redirect(url_for("checkout.profile", tab="account"))
