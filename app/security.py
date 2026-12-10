"""security.py — Proteksi CSRF, rate limiting berbasis SQLite WAL, header keamanan, & validasi produksi."""
from __future__ import annotations

import hmac
import math
import os
import secrets
import time
from typing import Callable

from flask import Flask, current_app, jsonify, render_template, request, session

from .db import init_db, is_serverless_env, resolve_db_path, transaction

DEV_SECRET_KEY = "dev-ddp1-ganti-sebelum-deploy"
CSRF_SESSION_KEY = "_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Endpoint POST baca-saja (kalkulasi geometri POV tanpa mengubah state sesi/DB).
CSRF_EXEMPT_PATHS = frozenset({"/visualizer/api/pov", "/visualizer/api/recommend"})

# (method, path_or_rule_key): (max_requests, window_seconds)
RATE_LIMIT_RULES: dict[tuple[str, str], tuple[int, int]] = {
    ("POST", "/auth/login"): (10, 300),
    ("POST", "/auth/register"): (5, 600),
    ("POST", "/auth/forgot-password"): (5, 900),
    ("POST", "/auth/reset-password"): (10, 900),
    ("POST", "/auth/change-password"): (10, 900),
    ("POST", "/api/assistant/chat"): (20, 300),
    ("POST", "/checkout/pending"): (20, 300),
    ("POST", "/checkout/pay"): (15, 300),
    ("POST", "/visualizer/api/cart"): (30, 60),
    ("POST", "/checkout/api/addresses"): (15, 300),
    ("POST", "/checkout/api/addresses/delete"): (20, 300),
    ("POST", "/qris/api/convert"): (30, 60),
    ("POST", "/api/onboarding/preferences"): (20, 300),
    ("POST", "/api/onboarding/skip"): (30, 300),
    ("POST", "/api/onboarding/reset"): (20, 300),
    ("POST", "/api/city"): (60, 60),
    ("GET", "heatmap"): (30, 60),
}

# Content-Security-Policy: aset self-hosted + poster TMDB + embed trailer YouTube; `wasm-unsafe-eval` + `blob:` untuk Three.js GLTF/DRACO.
DEFAULT_CSP = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https://image.tmdb.org https://i.ytimg.com",
        "font-src 'self' data:",
        "media-src 'self' blob:",
        "connect-src 'self' blob: data:",
        "frame-src 'self' https://www.youtube-nocookie.com https://www.youtube.com",
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "frame-ancestors 'self'",
        "form-action 'self'",
    )
)
HSTS_HEADER_VALUE = "max-age=31536000; includeSubDomains"


def is_production_env() -> bool:
    for var in ("TIKETPOV_ENV", "FLASK_ENV", "APP_ENV"):
        if os.environ.get(var, "").strip().lower() in ("prod", "production"):
            return True
    return False


def validate_production_config(app: Flask, explicit_config: dict | None = None) -> None:
    """Pastikan SECRET_KEY kuat dan cookie aman saat berjalan di lingkungan produksi."""
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config.setdefault("SESSION_COOKIE_SAMESITE", "Lax")

    cookie_secure_env = os.environ.get("TIKETPOV_COOKIE_SECURE", "").strip().lower()
    if cookie_secure_env in ("1", "true", "yes"):
        app.config["SESSION_COOKIE_SECURE"] = True

    if is_production_env() or app.config.get("ENV") == "production":
        secret = str(app.config.get("SECRET_KEY") or "")
        if not secret or secret == DEV_SECRET_KEY or len(secret) < 24:
            raise RuntimeError(
                "TIKETPOV_SECRET_KEY wajib diisi dengan nilai acak minimal 24 karakter di produksi."
            )
        explicit_secure = bool(explicit_config and "SESSION_COOKIE_SECURE" in explicit_config)
        if not explicit_secure and cookie_secure_env not in ("0", "false", "no"):
            app.config["SESSION_COOKIE_SECURE"] = True
        app.config.setdefault("HSTS_ENABLED", bool(app.config.get("SESSION_COOKIE_SECURE", False)))
    else:
        app.config.setdefault("HSTS_ENABLED", False)


def get_csrf_token() -> str:
    """Ambil atau buat token CSRF per sesi."""
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or len(token) < 16:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
        session.modified = True
    return token


def _extract_submitted_csrf() -> str:
    header_tok = (request.headers.get(CSRF_HEADER_NAME) or "").strip()
    if header_tok:
        return header_tok
    form_tok = (request.form.get("csrf_token") or "").strip()
    if form_tok:
        return form_tok
    if request.is_json:
        payload = request.get_json(silent=True)
        if isinstance(payload, dict):
            return str(payload.get("csrf_token") or "").strip()
    return ""


def verify_csrf_request() -> bool:
    expected = session.get(CSRF_SESSION_KEY)
    submitted = _extract_submitted_csrf()
    if not isinstance(expected, str) or not expected or not submitted:
        return False
    return hmac.compare_digest(expected, submitted)


class SqliteRateLimiter:
    """Fixed-window rate limiter atomik berbasis SQLite WAL (aman untuk multi-worker)."""

    def __init__(
        self,
        db_path: str,
        clock: Callable[[], float] = time.time,
        *,
        defer_init: bool = False,
    ) -> None:
        self.db_path = db_path
        self._clock = clock
        if not defer_init:
            init_db(db_path)

    def hit(self, bucket_key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        """Catat 1 permintaan. Mengembalikan `(allowed, retry_after_seconds)`."""
        init_db(self.db_path)
        now = float(self._clock())
        with transaction(self.db_path) as conn:
            conn.execute("DELETE FROM rate_limits WHERE reset_at <= ?", (now,))
            row = conn.execute(
                "SELECT count, reset_at FROM rate_limits WHERE bucket_key = ?",
                (bucket_key,),
            ).fetchone()
            if row is None or float(row["reset_at"]) <= now:
                reset_at = now + float(window_seconds)
                conn.execute(
                    """
                    INSERT INTO rate_limits (bucket_key, count, reset_at)
                    VALUES (?, 1, ?)
                    ON CONFLICT(bucket_key) DO UPDATE SET count = 1, reset_at = excluded.reset_at
                    """,
                    (bucket_key, reset_at),
                )
                return True, 0
            current_count = int(row["count"])
            reset_at = float(row["reset_at"])
            if current_count >= limit:
                retry_after = max(1, int(math.ceil(reset_at - now)))
                return False, retry_after
            conn.execute(
                "UPDATE rate_limits SET count = ? WHERE bucket_key = ?",
                (current_count + 1, bucket_key),
            )
            return True, 0


def _client_ip() -> str:
    forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return (forwarded or request.remote_addr or "unknown")[:64]


def _match_rate_limit() -> tuple[str, int, int] | None:
    path = request.path.rstrip("/") or "/"
    key = (request.method, path)
    if key in RATE_LIMIT_RULES:
        limit, window = RATE_LIMIT_RULES[key]
        return f"{request.method}:{path}", limit, window
    if request.method == "GET" and path.startswith("/visualizer/api/venues/") and path.endswith("/heatmap"):
        limit, window = RATE_LIMIT_RULES[("GET", "heatmap")]
        return "GET:heatmap", limit, window
    return None


def _wants_json() -> bool:
    return (
        request.is_json
        or "/api/" in request.path
        or "application/json" in (request.headers.get("Accept") or "")
    )


def init_security(app: Flask, explicit_config: dict | None = None) -> None:
    """Pasang CSRF, rate limiting, dan HTTP security headers pada aplikasi Flask."""
    validate_production_config(app, explicit_config)
    testing = bool(app.config.get("TESTING", False))
    app.config.setdefault("CSRF_ENABLED", not testing)
    app.config.setdefault("RATELIMIT_ENABLED", not testing)

    db_path = resolve_db_path(app)
    app.config.setdefault("RATE_LIMITER", SqliteRateLimiter(db_path, defer_init=is_serverless_env()))

    app.jinja_env.globals["csrf_token"] = get_csrf_token

    @app.before_request
    def _enforce_security():
        # 1. Rate limiting (jalan sebelum memproses body berat atau memanggil AI/hashing)
        if app.config.get("RATELIMIT_ENABLED"):
            matched = _match_rate_limit()
            if matched is not None:
                rule_name, limit, window = matched
                limiter: SqliteRateLimiter = current_app.config["RATE_LIMITER"]
                allowed, retry_after = limiter.hit(f"{rule_name}:{_client_ip()}", limit, window)
                if not allowed:
                    if _wants_json():
                        resp = jsonify(
                            status="error",
                            error="Terlalu banyak permintaan. Coba lagi sebentar lagi.",
                            message="Terlalu banyak permintaan. Coba lagi sebentar lagi.",
                        )
                        resp.status_code = 429
                    else:
                        resp = current_app.make_response((
                            render_template(
                                "error.html",
                                code=429,
                                message="Terlalu banyak permintaan. Coba lagi sebentar lagi.",
                            ),
                            429,
                        ))
                    resp.headers["Retry-After"] = str(retry_after)
                    return resp

        # 2. Proteksi CSRF pada semua permintaan mutasi (POST/PUT/PATCH/DELETE)
        if (
            app.config.get("CSRF_ENABLED")
            and request.method in MUTATING_METHODS
            and (request.path.rstrip("/") or "/") not in CSRF_EXEMPT_PATHS
        ):
            if not verify_csrf_request():
                if _wants_json():
                    return jsonify(
                        status="error",
                        error="Sesi keamanan (CSRF) tidak valid. Muat ulang halaman lalu coba lagi.",
                        message="Sesi keamanan (CSRF) tidak valid. Muat ulang halaman lalu coba lagi.",
                    ), 403
                return render_template(
                    "error.html",
                    code=403,
                    message="Sesi keamanan tidak valid. Muat ulang halaman lalu coba lagi.",
                ), 403

    @app.after_request
    def _apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        csp = app.config.get("CONTENT_SECURITY_POLICY", DEFAULT_CSP)
        if csp:
            response.headers.setdefault("Content-Security-Policy", str(csp))
        if app.config.get("HSTS_ENABLED"):
            response.headers.setdefault("Strict-Transport-Security", HSTS_HEADER_VALUE)
        return response
