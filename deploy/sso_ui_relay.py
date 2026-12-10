"""Standalone CAS ticket relay untuk host di bawah domain *.ui.ac.id.

Dipakai bila aplikasi utama di-deploy di domain non-UI (misalnya https://titiket.com),
karena sso.ui.ac.id/cas2 hanya mengizinkan `service` dari localhost atau *.ui.ac.id.

Alur aman (tanpa pernah menyentuh kata sandi pengguna):
1. Aplikasi utama (https://titiket.com) set:
       SSO_UI_SERVICE_URL=https://<host-anda>.ui.ac.id/auth/sso/relay
2. Browser login di https://sso.ui.ac.id/cas2/login?service=<SSO_UI_SERVICE_URL>.
3. CAS mengembalikan browser ke relay ini dengan `?ticket=ST-...`.
4. Relay ini TIDAK memvalidasi tiket dan TIDAK menerima target redirect dari query string
   (bebas open-redirect). Ia hanya meneruskan `?ticket=ST-...` ke `SSO_RELAY_TARGET_URL`
   (misalnya https://titiket.com/auth/callback/ui).
5. Server aplikasi utama memanggil `sso.ui.ac.id/cas2/serviceValidate` langsung dengan
   `service=<SSO_UI_SERVICE_URL>` dan `ticket=ST-...`.

Menjalankan mandiri (WSGI / Flask):
    SSO_RELAY_TARGET_URL=https://titiket.com/auth/callback/ui gunicorn deploy.sso_ui_relay:app
"""
from __future__ import annotations

import os
from urllib.parse import urlencode

from flask import Flask, redirect, request

from engines.cas_sso import is_valid_ticket_format


def create_relay_app(target_url: str | None = None) -> Flask:
    app = Flask(__name__)
    resolved_target = (target_url or os.environ.get("SSO_RELAY_TARGET_URL") or "").strip()

    @app.get("/auth/sso/relay")
    @app.get("/")
    def relay():
        if not resolved_target:
            return "SSO_RELAY_TARGET_URL belum dikonfigurasi.", 503
        ticket = (request.args.get("ticket") or "").strip()
        if not is_valid_ticket_format(ticket):
            return "Tiket CAS tidak valid.", 400
        sep = "&" if "?" in resolved_target else "?"
        return redirect(f"{resolved_target}{sep}{urlencode({'ticket': ticket})}", code=302)

    @app.get("/healthz")
    def healthz():
        return {"ok": bool(resolved_target)}, 200 if resolved_target else 503

    return app


app = create_relay_app()
