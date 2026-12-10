"""
TiketPOV — pemesanan tiket dengan visualizer POV 3D (proyek DDP 1).

`create_app()` adalah application factory yang mendaftarkan seluruh Blueprint:
/            → welcome     (pre-landing 2.5D Nusantara)
/home        → landing     (katalog live, rekomendasi personal, & promo)
/onboarding  → onboarding  (wizard 3 langkah + ML content-based recommender)
/visualizer  → visualizer  (peta 2D + POV 3D + mesin geometri Python)
/checkout    → checkout    (keranjang, pembayaran QRIS dinamis, e-tiket, pesanan)
/qris        → qris        (konverter QRIS statis → dinamis EMVCo CRC16)
/auth        → auth        (akun lokal, SSO UI CAS 2.0, Google OAuth 2.0 + PKCE)
"""
from __future__ import annotations

import os
import sqlite3
import tempfile

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, session, url_for

from .assets_sync import POSTER_FALLBACK_REL, asset_url, sync_reference_assets
from .db import (
    DatabaseError,
    SoldSeatStore,
    TursoConfigError,
    check_db_health,
    init_db,
    is_serverless_env,
    resolve_db_config,
    resolve_db_path,
)
from .security import DEV_SECRET_KEY, init_security
from .shared_state import (
    Cart,
    MerchCart,
    OrderStore,
    current_user,
    format_rupiah,
    format_rupiah_short,
    is_guest_checkout,
)


def create_app(config: dict | None = None) -> Flask:
    load_dotenv()
    serverless = is_serverless_env()
    flask_kwargs: dict = {}
    if serverless:
        flask_kwargs["instance_path"] = os.path.join(tempfile.gettempdir(), "titiket-instance")
    app = Flask(__name__, **flask_kwargs)
    app.config.update(
        SECRET_KEY=os.environ.get("TIKETPOV_SECRET_KEY") or os.environ.get("SECRET_KEY") or DEV_SECRET_KEY,
        MAX_CONTENT_LENGTH=4 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    app.json.sort_keys = False
    app.json.ensure_ascii = False
    if config:
        app.config.update(config)

    db_config = resolve_db_config(app)
    app.config["DATABASE_CONFIG"] = db_config
    db_target = resolve_db_path(app)
    app.config["DATABASE_PATH"] = db_config.local_path if db_config.backend == "sqlite" else db_config.redacted_target
    if serverless:
        try:
            init_db(db_target)
        except (sqlite3.Error, DatabaseError, TursoConfigError, OSError) as exc:
            app.logger.error("Inisialisasi database saat cold-start serverless gagal (akan dicoba ulang lazy): %s", exc)
    else:
        init_db(db_target)
    init_security(app, config)

    from .blueprints.visualizer.engine.seat_lock import SeatLockStore

    app.config.setdefault("SEAT_LOCKS", SeatLockStore(db_path=db_target, defer_init=serverless))
    app.config.setdefault("ORDERS_STORE", OrderStore(db_path=db_target, defer_init=serverless))
    app.config.setdefault("SOLD_SEATS", SoldSeatStore(db_target, defer_init=serverless))
    app.logger.info("Database aktif: backend=%s target=%s", db_config.backend, db_config.redacted_target)

    report = sync_reference_assets()
    app.config["ASSET_REPORT"] = report
    app.logger.info(report.summary())

    from .blueprints.assistant import assistant_bp
    from .blueprints.auth import auth_bp
    from .blueprints.checkout import checkout_bp
    from .blueprints.events import events_bp
    from .blueprints.intro import intro_bp
    from .blueprints.landing import landing_bp
    from .blueprints.onboarding import onboarding_bp
    from .blueprints.qris import qris_bp
    from .blueprints.visualizer import visualizer_bp
    from .blueprints.visualizer.routes import studio_pov
    from .blueprints.welcome import welcome_bp

    app.register_blueprint(welcome_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(assistant_bp)
    app.register_blueprint(intro_bp)
    app.register_blueprint(events_bp)
    app.register_blueprint(landing_bp)
    app.register_blueprint(onboarding_bp)
    app.register_blueprint(qris_bp)
    app.register_blueprint(visualizer_bp, url_prefix="/visualizer")
    app.register_blueprint(checkout_bp)
    app.add_url_rule("/studio_pov/<event_id>", endpoint="studio_pov", view_func=studio_pov)

    app.jinja_env.filters["rupiah"] = format_rupiah
    app.jinja_env.filters["rupiah_short"] = format_rupiah_short

    def static_v(filename: str) -> int:
        try:
            return int(os.path.getmtime(os.path.join(app.static_folder or "", filename)))
        except OSError:
            return 0

    @app.context_processor
    def inject_globals() -> dict:
        try:
            # Tombol "Masuk dengan SSO UI" & "Masuk dengan Google": redirect OAuth/CAS server-side.
            current_path = request.full_path.rstrip("?") if request.path else "/home"
            if current_path.startswith(("/auth/", "/intro")) or current_path == "/":
                next_target = "/home"
            else:
                next_target = current_path
            sso_ui_login_url = url_for("auth.sso_login", next=next_target)
            google_login_url = url_for("auth.google_login", next=next_target)
        except RuntimeError:
            sso_ui_login_url = "/auth/sso/login?next=/home"
            google_login_url = "/auth/google/login?next=/home"
        user = current_user()
        user_city = None
        user_has_prefs = False
        if user:
            try:
                from engines.preferences_store import get_preferences
                prefs = get_preferences(user.get("user_id") or user.get("id"))
                if prefs:
                    user_city = prefs.get("city")
                    user_has_prefs = not prefs.get("onboarding_skipped")
            except Exception:
                pass
        if not user_city:
            user_city = session.get("selected_city") or None
        if user_city:
            user_city = str(user_city).strip().upper()
        ticket_count = Cart().count
        merch_count = MerchCart().count
        return {
            "cart_count": ticket_count + merch_count,
            "ticket_cart_count": ticket_count,
            "merch_cart_count": merch_count,
            "asset_url": asset_url,
            "static_v": static_v,
            "poster_fallback_url": asset_url(POSTER_FALLBACK_REL) or "/static/images/posters/poster_fallback.svg",
            "sso_ui_login_url": sso_ui_login_url,
            "google_login_url": google_login_url,
            "current_user": user,
            "is_authenticated": bool(user),
            "is_guest_checkout": is_guest_checkout(),
            "user_city": user_city,
            "user_has_prefs": user_has_prefs,
        }

    @app.get("/healthz")
    def healthz():
        db_status = check_db_health(resolve_db_path(app))
        code = 200 if db_status.get("ok") else 503
        return jsonify(status="ok" if code == 200 else "degraded", database=db_status), code

    @app.errorhandler(404)
    def not_found(error):
        if "/api/" in request.path:
            return jsonify(error="Endpoint tidak ditemukan."), 404
        return render_template("error.html", code=404, message="Halaman yang kamu cari tidak ada."), 404

    @app.errorhandler(500)
    def server_error(error):
        if "/api/" in request.path:
            return jsonify(error="Terjadi kesalahan di server."), 500
        return render_template("error.html", code=500, message="Terjadi kesalahan di server. Coba muat ulang."), 500

    return app
