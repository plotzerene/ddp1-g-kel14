"""Rute autentikasi: akun email + kata sandi, dan SSO UI (CAS 2.0) untuk akun UI."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import sqlite3
import time
from urllib.parse import urlencode, urlsplit

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for

from engines import cas_sso, google_oauth
from engines.auth_engine import AuthError, AuthManager, EmailTakenError

from ...db import resolve_db_path
from ...mailer import send_password_reset_email
from ...security import CSRF_SESSION_KEY, get_csrf_token
from ...shared_state import AUTH_SESSION_KEY, ORDER_OWNER_KEY, migrate_guest_state, set_current_user

auth_bp = Blueprint("auth", __name__)

SSO_NEXT_KEY = "sso_next"
SSO_LOGIN_TS_KEY = "sso_login_ts"
SSO_LOGIN_TTL_SECONDS = 600.0
GOOGLE_STATE_KEY = "google_oauth_state"
GOOGLE_VERIFIER_KEY = "google_oauth_verifier"
GOOGLE_NONCE_KEY = "google_oauth_nonce"
GOOGLE_NEXT_KEY = "google_oauth_next"
GOOGLE_LOGIN_TS_KEY = "google_oauth_ts"
GOOGLE_LOGIN_TTL_SECONDS = 600.0
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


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
    resolved = resolve_db_path(current_app if current_app else None)
    if resolved and resolved not in paths:
        paths.append(resolved)
    if "instance/titiket.db" not in paths:
        paths.append("instance/titiket.db")
    return paths


def get_auth_manager() -> AuthManager:
    paths = _get_db_paths()
    return AuthManager(paths[0])


def _clear_auth_session() -> None:
    set_current_user(None)
    for key in (
        AUTH_SESSION_KEY,
        "user_id",
        "user_email",
        "email",
        "user_name",
        "name",
        "full_name",
        "npm",
        "is_ui_student",
        "sso_authenticated",
        "google_authenticated",
        "user",
        SSO_NEXT_KEY,
        SSO_LOGIN_TS_KEY,
        GOOGLE_STATE_KEY,
        GOOGLE_VERIFIER_KEY,
        GOOGLE_NONCE_KEY,
        GOOGLE_NEXT_KEY,
        GOOGLE_LOGIN_TS_KEY,
        CSRF_SESSION_KEY,
    ):
        session.pop(key, None)


def _set_session_user(
    user_id: int,
    email: str,
    name: str,
    is_ui_student: bool = False,
    npm: str | None = None,
    *,
    has_local_password: bool = True,
    provider: str = "Email",
):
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
        "has_local_password": has_local_password,
        "provider": provider,
    }

    sess_owner_token = session.get(ORDER_OWNER_KEY)
    if sess_owner_token and email:
        try:
            migrate_guest_state(str(sess_owner_token), email, resolve_db_path(current_app))
        except Exception:
            pass

    # Rotasi token CSRF saat status autentikasi berubah (mitigasi session fixation)
    # dan langsung buat token baru agar AJAX client bisa menyinkronkannya tanpa reload.
    session.pop(CSRF_SESSION_KEY, None)
    get_csrf_token()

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


def _user_payload(user) -> dict:
    return {"id": user.user_id, "email": user.email, "name": user.name, "is_ui_student": user.is_ui_student}


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    password = str(data.get("password") or "")
    full_name = data.get("full_name") or data.get("name") or (email.split("@")[0].title() if email else "User")
    npm = data.get("npm")

    if not email or not EMAIL_RE.match(email):
        return jsonify({"status": "error", "message": "Format email belum benar."}), 400

    if len(password) < 8:
        return jsonify({"status": "error", "message": "Kata sandi minimal harus 8 karakter."}), 400

    try:
        user = get_auth_manager().register_user(email=email, password=password, name=full_name, npm=npm)
    except EmailTakenError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 409
    except AuthError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except sqlite3.Error:
        current_app.logger.exception("Registrasi gagal: kesalahan database")
        return jsonify({"status": "error", "message": "Layanan akun sedang bermasalah. Coba lagi nanti."}), 503

    _set_session_user(
        user.user_id,
        user.email,
        user.name,
        is_ui_student=False,
        has_local_password=True,
        provider="Email",
    )
    session.pop("sso_authenticated", None)
    session.pop("google_authenticated", None)
    return jsonify({
        "status": "success",
        "message": "Registrasi berhasil!",
        "user": _user_payload(user),
        "csrf_token": get_csrf_token(),
    }), 200


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip()
    password = str(data.get("password") or "")

    if not email or not password:
        return jsonify({"status": "error", "message": "Email dan kata sandi wajib diisi."}), 400

    try:
        user = get_auth_manager().login_user(email=email, password=password)
    except AuthError as exc:
        return jsonify({"status": "error", "message": str(exc) or "Email atau kata sandi salah."}), 401
    except sqlite3.Error:
        current_app.logger.exception("Login gagal: kesalahan database")
        return jsonify({"status": "error", "message": "Layanan akun sedang bermasalah. Coba lagi nanti."}), 503

    _set_session_user(
        user.user_id,
        user.email,
        user.name,
        is_ui_student=False,
        has_local_password=user.has_local_password,
        provider="Email",
    )
    session.pop("sso_authenticated", None)
    session.pop("google_authenticated", None)
    return jsonify({
        "status": "success",
        "message": "Login berhasil!",
        "user": _user_payload(user),
        "csrf_token": get_csrf_token(),
    }), 200


# --------------------------------------------------------------------------- #
# SSO UI (CAS 2.0). Hanya memeriksa apakah pengguna memiliki akun SSO UI.
# Kebijakan domain `service`: hanya `localhost` atau `https://*.ui.ac.id`.
# --------------------------------------------------------------------------- #
def _safe_next(target: str | None) -> str:
    """Hanya jalur relatif di situs ini; selain itu ke beranda (mencegah open redirect)."""
    fallback = url_for("landing.index")
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return fallback
    parts = urlsplit(target)
    return fallback if parts.scheme or parts.netloc else target


def _configured_service_url() -> str | None:
    raw = current_app.config.get("SSO_UI_SERVICE_URL") or os.environ.get("SSO_UI_SERVICE_URL")
    return str(raw).strip() if raw and str(raw).strip() else None


def _service_url() -> str:
    """Alamat `service` yang didaftarkan ke CAS (wajib `localhost` atau `https://*.ui.ac.id`).

    - Lokal: kosongkan `SSO_UI_SERVICE_URL` agar otomatis memakai `http://localhost:<port>/auth/callback/ui`.
    - Produksi pada domain `*.ui.ac.id`: isi `SSO_UI_SERVICE_URL=https://<app>.ui.ac.id/auth/callback/ui`.
    - Produksi pada domain eksternal (mis. `https://titiket.com`): isi `SSO_UI_SERVICE_URL` dengan
      alamat relay di bawah `*.ui.ac.id`, mis. `https://<relay>.ui.ac.id/auth/sso/relay`.
    """
    configured = _configured_service_url()
    candidate = configured or url_for("auth.sso_callback", _external=True)
    return cas_sso.validate_service_url(candidate)


@auth_bp.get("/sso/login")
def sso_login():
    # Di pengembangan lokal, pengguna sering membuka 127.0.0.1. Pindahkan ke localhost dulu
    # supaya cookie sesi dan parameter `service` CAS keduanya berada di host `localhost`.
    if not _configured_service_url():
        localhost_url = cas_sso.rewrite_loopback_to_localhost(request.url)
        if localhost_url:
            return redirect(localhost_url, code=302)

    try:
        service = _service_url()
    except cas_sso.InvalidServiceUrlError as exc:
        current_app.logger.error("Konfigurasi SSO_UI_SERVICE_URL tidak valid: %s", exc)
        return render_template("error.html", code=500, message=str(exc)), 500

    session[SSO_NEXT_KEY] = _safe_next(request.args.get("next"))
    session[SSO_LOGIN_TS_KEY] = time.time()
    renew = request.args.get("renew") in ("1", "true", "yes")
    return redirect(cas_sso.login_url(service, renew=renew))


@auth_bp.get("/sso/relay")
def sso_relay():
    """Relay tiket CAS opsional untuk host `*.ui.ac.id` yang meneruskan `?ticket=` ke domain eksternal."""
    target = str(
        current_app.config.get("SSO_RELAY_TARGET_URL") or os.environ.get("SSO_RELAY_TARGET_URL") or ""
    ).strip()
    if not target:
        return render_template("error.html", code=404, message="Halaman yang kamu cari tidak ada."), 404
    ticket = (request.args.get("ticket") or "").strip()
    if not cas_sso.is_valid_ticket_format(ticket):
        return render_template("error.html", code=400, message="Tiket SSO UI tidak valid."), 400
    sep = "&" if "?" in target else "?"
    return redirect(f"{target}{sep}{urlencode({'ticket': ticket})}", code=302)


@auth_bp.get("/callback/ui")
def sso_callback():
    def fail(message: str, status: int):
        return render_template("error.html", code=status, message=message), status

    started_at = session.pop(SSO_LOGIN_TS_KEY, None)
    if not isinstance(started_at, (int, float)) or (time.time() - float(started_at)) > SSO_LOGIN_TTL_SECONDS:
        return fail("Sesi login SSO UI tidak ditemukan atau sudah kedaluwarsa. Coba masuk lagi.", 401)

    try:
        service = _service_url()
        identity = cas_sso.validate_ticket(request.args.get("ticket", ""), service)
        user = get_auth_manager().login_with_cas(identity.username)
    except cas_sso.InvalidServiceUrlError as exc:
        current_app.logger.error("Konfigurasi SSO_UI_SERVICE_URL tidak valid: %s", exc)
        return fail(str(exc), 500)
    except cas_sso.CasError as exc:
        current_app.logger.warning("Login SSO UI gagal: %s", exc)
        return fail(str(exc), 502 if exc.upstream else 401)
    except AuthError as exc:
        return fail(str(exc), 401)
    except sqlite3.Error:
        current_app.logger.exception("Login SSO UI gagal: kesalahan database")
        return fail("Layanan akun sedang bermasalah. Coba lagi nanti.", 503)

    _set_session_user(
        user.user_id,
        user.email,
        user.name,
        is_ui_student=True,
        has_local_password=False,
        provider="SSO UI",
    )
    session["sso_authenticated"] = True
    session.pop("google_authenticated", None)
    return redirect(_safe_next(session.pop(SSO_NEXT_KEY, None)))


# --------------------------------------------------------------------------- #
# Google OAuth 2.0 + OIDC + PKCE (S256): ambil `sub`, `email` terverifikasi, `name`.
# --------------------------------------------------------------------------- #
def _google_credentials() -> tuple[str, str]:
    cid = str(current_app.config.get("GOOGLE_CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    csec = str(current_app.config.get("GOOGLE_CLIENT_SECRET") or os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    return cid, csec


def _configured_google_redirect_uri() -> str | None:
    raw = current_app.config.get("GOOGLE_REDIRECT_URI") or os.environ.get("GOOGLE_REDIRECT_URI")
    return str(raw).strip() if raw and str(raw).strip() else None


def _google_redirect_uri() -> str:
    configured = _configured_google_redirect_uri()
    candidate = configured or url_for("auth.google_callback", _external=True)
    return google_oauth.validate_redirect_uri(candidate)


@auth_bp.get("/google/login")
def google_login():
    if not _configured_google_redirect_uri():
        localhost_url = google_oauth.rewrite_loopback_to_localhost(request.url)
        if localhost_url:
            return redirect(localhost_url, code=302)

    client_id, client_secret = _google_credentials()
    try:
        redirect_uri = _google_redirect_uri()
    except google_oauth.GoogleConfigError as exc:
        current_app.logger.error("Konfigurasi GOOGLE_REDIRECT_URI tidak valid: %s", exc)
        return render_template("error.html", code=500, message=str(exc)), 500

    if not client_id or not client_secret:
        msg = (
            "Login Google belum dikonfigurasi di server. Isi GOOGLE_CLIENT_ID dan GOOGLE_CLIENT_SECRET "
            f"pada berkas .env lalu daftarkan Authorized Redirect URI: {redirect_uri}"
        )
        return render_template("error.html", code=503, message=msg), 503

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    code_verifier, code_challenge = google_oauth.generate_pkce_pair()

    session[GOOGLE_STATE_KEY] = state
    session[GOOGLE_VERIFIER_KEY] = code_verifier
    session[GOOGLE_NONCE_KEY] = nonce
    session[GOOGLE_NEXT_KEY] = _safe_next(request.args.get("next"))
    session[GOOGLE_LOGIN_TS_KEY] = time.time()

    return redirect(
        google_oauth.authorization_url(
            client_id,
            redirect_uri,
            state=state,
            nonce=nonce,
            code_challenge=code_challenge,
        )
    )


@auth_bp.get("/callback/google")
def google_callback():
    def fail(message: str, status: int):
        return render_template("error.html", code=status, message=message), status

    expected_state = session.pop(GOOGLE_STATE_KEY, None)
    code_verifier = session.pop(GOOGLE_VERIFIER_KEY, None)
    expected_nonce = session.pop(GOOGLE_NONCE_KEY, None)
    next_target = session.pop(GOOGLE_NEXT_KEY, None)
    started_at = session.pop(GOOGLE_LOGIN_TS_KEY, None)

    oauth_error = (request.args.get("error") or "").strip()
    if oauth_error:
        if oauth_error == "access_denied":
            return fail("Login dengan Google dibatalkan. Kamu bisa mencoba masuk lagi kapan saja.", 401)
        return fail("Otorisasi Google gagal. Coba masuk lagi.", 401)

    if not isinstance(started_at, (int, float)) or (time.time() - float(started_at)) > GOOGLE_LOGIN_TTL_SECONDS:
        return fail("Sesi login Google tidak ditemukan atau sudah kedaluwarsa. Coba masuk lagi.", 401)

    returned_state = (request.args.get("state") or "").strip()
    if (
        not isinstance(expected_state, str)
        or not expected_state
        or not returned_state
        or not hmac.compare_digest(returned_state, expected_state)
    ):
        return fail("Validasi sesi login Google gagal (state tidak cocok). Coba masuk lagi.", 401)

    if not isinstance(code_verifier, str) or not code_verifier or not isinstance(expected_nonce, str) or not expected_nonce:
        return fail("Sesi login Google tidak lengkap. Coba masuk lagi.", 401)

    client_id, client_secret = _google_credentials()
    if not client_id or not client_secret:
        return fail("Login Google belum dikonfigurasi di server.", 503)

    try:
        redirect_uri = _google_redirect_uri()
        identity = google_oauth.exchange_code_for_identity(
            request.args.get("code", ""),
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
            expected_nonce=expected_nonce,
        )
        user = get_auth_manager().login_with_google(
            identity.sub,
            email=identity.email,
            name=identity.name,
        )
    except google_oauth.GoogleConfigError as exc:
        current_app.logger.error("Konfigurasi Google OAuth tidak valid: %s", exc)
        return fail(str(exc), 500)
    except google_oauth.GoogleOAuthError as exc:
        current_app.logger.warning("Login Google gagal: %s", exc)
        return fail(str(exc), 502 if exc.upstream else 401)
    except AuthError as exc:
        return fail(str(exc), 401)
    except sqlite3.Error:
        current_app.logger.exception("Login Google gagal: kesalahan database")
        return fail("Layanan akun sedang bermasalah. Coba lagi nanti.", 503)

    _set_session_user(
        user.user_id,
        user.email,
        user.name,
        is_ui_student=user.is_ui_student,
        has_local_password=user.has_local_password,
        provider="Google",
    )
    session["google_authenticated"] = True
    session.pop("sso_authenticated", None)
    return redirect(_safe_next(next_target))


@auth_bp.route("/forgot-password", methods=["POST"])
def forgot_password():
    data = request.get_json(silent=True) or request.form or request.values or {}
    email = str(data.get("email") or "").strip().lower()
    if not email or not EMAIL_RE.match(email):
        return jsonify({"status": "error", "message": "Format email belum benar."}), 400

    am = get_auth_manager()
    if am.verify_sso_email(email):
        return jsonify({
            "status": "error",
            "message": "Akun @ui.ac.id tidak memakai kata sandi lokal. Silakan masuk lewat SSO UI atau Google.",
        }), 400
    if am.verify_google_email(email):
        return jsonify({
            "status": "error",
            "message": "Akun Google tidak memakai kata sandi lokal. Silakan masuk lewat tombol Google.",
        }), 400

    # Jangan pernah bocorkan reset_token di respons HTTP atau membuka enumerasi email.
    try:
        token = am.generate_reset_token(email)
    except AuthError:
        token = None
    except sqlite3.Error:
        current_app.logger.exception("Forgot password gagal: kesalahan database")
        return jsonify({"status": "error", "message": "Layanan akun sedang bermasalah. Coba lagi nanti."}), 503

    if token:
        try:
            send_password_reset_email(email, token)
        except Exception:
            current_app.logger.exception("Gagal mengirim email reset kata sandi")

    return jsonify({
        "status": "success",
        "message": "Jika email terdaftar, instruksi reset kata sandi telah dikirim ke email kamu.",
    }), 200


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
    except sqlite3.Error:
        current_app.logger.exception("Reset password gagal: kesalahan database")
        return jsonify({"status": "error", "message": "Layanan akun sedang bermasalah. Coba lagi nanti."}), 503


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    was_sso = bool(session.get("sso_authenticated"))
    _clear_auth_session()

    if request.is_json or request.headers.get("Accept") == "application/json":
        return jsonify({
            "status": "success",
            "message": "Logout berhasil.",
            "csrf_token": get_csrf_token(),
        }), 200
    if was_sso and request.args.get("cas") in ("1", "true", "yes"):
        return redirect(cas_sso.logout_url(url_for("landing.index", _external=True)))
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

    if len(new_password) < 8:
        flash("Kata sandi baru minimal 8 karakter.", "error")
        return redirect(target_url)

    try:
        get_auth_manager().change_password(int(user_id), old_password, new_password)
    except AuthError as exc:
        flash(str(exc), "error")
        return redirect(target_url)
    except sqlite3.Error:
        current_app.logger.exception("Ubah kata sandi gagal: kesalahan database")
        flash("Gagal memperbarui kata sandi di database.", "error")
        return redirect(target_url)

    _clear_auth_session()
    flash("Kata sandi berhasil diperbarui! Silakan masuk kembali dengan kata sandi baru.", "success")
    return redirect(url_for("checkout.profile", tab="account"))
