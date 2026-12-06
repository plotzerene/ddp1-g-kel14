"""welcome: pintu masuk utama titiket.com (GET /).

Katalog tetap di landing.index (/home). Halaman ini menampilkan studio bioskop
ilustrasi SVG 2.5D beserta tombol Masuk, Daftar, dan Masuk sebagai tamu.
Pengguna yang sudah masuk langsung diteruskan ke /home, kecuali ?preview=1.
"""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, url_for

from app.shared_state import current_user

welcome_bp = Blueprint("welcome", __name__)


@welcome_bp.get("/")
def index():
    if current_user() and request.args.get("preview") != "1":
        return redirect(url_for("landing.index"))
    return render_template("welcome/cinema_landing.html")
