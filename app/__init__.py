"""
TiketPOV — pemesanan tiket dengan visualizer POV 3D (proyek DDP 1).

`create_app()` adalah application factory yang mendaftarkan Blueprint.
/            → landing     (Teammate 1)  seru juga guis (deno note aowkaowkaokw)
/visualizer  → visualizer  (peta 2D + POV 3D + mesin Python) 
/checkout    → checkout    (Teammate 2)
"""
from __future__ import annotations

import os
from urllib.parse import quote

from dotenv import load_dotenv
from flask import Flask, g, redirect, url_for, jsonify, render_template, request, session

from .assets_sync import POSTER_FALLBACK_REL, asset_url, sync_reference_assets
from .shared_state import Cart, MerchCart, current_user, format_rupiah, format_rupiah_short, is_guest_checkout

SSO_UI_CAS_LOGIN = "https://sso.ui.ac.id/cas2/login"


def create_app(config: dict | None = None) -> Flask:
    load_dotenv()
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or os.environ.get("TIKETPOV_SECRET_KEY") or "dev-ddp1-ganti-sebelum-deploy",
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    app.json.sort_keys = False
    app.json.ensure_ascii = False
    if config:
        app.config.update(config)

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
    app.register_blueprint(visualizer_bp, url_prefix="/visualizer")
    app.register_blueprint(checkout_bp)
    app.add_url_rule("/studio_pov/<event_id>", endpoint="studio_pov", view_func=studio_pov)

    app.jinja_env.filters["rupiah"] = format_rupiah
    app.jinja_env.filters["rupiah_short"] = format_rupiah_short

    @app.context_processor
    def inject_globals() -> dict:
        try:
            current_path = request.full_path.rstrip("?") if request.path else "/home"
            if current_path.startswith(("/auth/", "/intro")) or current_path == "/":
                next_target = "/home"
            else:
                next_target = current_path
            sso_ui_login_url = f"/auth/sso/login?next={quote(next_target, safe='/?=&')}"
        except RuntimeError:
            sso_ui_login_url = "/auth/sso/login?next=/home"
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
            "poster_fallback_url": asset_url(POSTER_FALLBACK_REL) or "/static/images/posters/poster_fallback.svg",
            "sso_ui_login_url": sso_ui_login_url,
            "current_user": user,
            "is_authenticated": bool(user),
            "is_guest_checkout": is_guest_checkout(),
            "user_city": user_city,
            "user_has_prefs": user_has_prefs,
        }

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