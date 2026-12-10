"""Pragmatic TDD untuk DB isolation (Turso/SQLite), auth 409, persistensi order, favicon, empty cart, CSP/CSRF onboarding, & Vercel."""
from __future__ import annotations

import re

import pytest

from app import create_app
from app.db import resolve_db_config
from app.security import DEFAULT_CSP


@pytest.fixture
def isolated_db(tmp_path):
    return str(tmp_path / "hardening.db")


def test_testing_mode_isolates_from_env_turso(monkeypatch, isolated_db):
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://prod-db.turso.io")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "secret-token")
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    cfg = resolve_db_config(app)
    assert cfg.backend == "sqlite"
    assert cfg.local_path == isolated_db


def test_register_duplicate_returns_409_and_preserves_password(isolated_db):
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        r1 = client.post(
            "/auth/register",
            json={"email": "aman@example.com", "password": "PasswordAsli123", "full_name": "Akun Asli"},
        )
        assert r1.status_code == 200

        client.post("/auth/logout", json={})

        r2 = client.post(
            "/auth/register",
            json={"email": "aman@example.com", "password": "PasswordPalsu999", "full_name": "Pembajak"},
        )
        assert r2.status_code == 409
        body = r2.get_json()
        assert "sudah terdaftar" in body["message"].lower()

        bad_login = client.post(
            "/auth/login",
            json={"email": "aman@example.com", "password": "PasswordPalsu999"},
        )
        assert bad_login.status_code == 401

        good_login = client.post(
            "/auth/login",
            json={"email": "aman@example.com", "password": "PasswordAsli123"},
        )
        assert good_login.status_code == 200


def test_order_and_eticket_persist_across_app_restart(isolated_db):
    app1 = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app1.test_client() as client1:
        reg = client1.post(
            "/auth/register",
            json={"email": "pembeli@example.com", "password": "password123", "full_name": "Pembeli Setia"},
        )
        assert reg.status_code == 200

        add_res = client1.post(
            "/visualizer/api/cart",
            json={"venue_id": "xxi-regular", "seat_id": "F8", "film": "sore"},
        )
        assert add_res.status_code == 201

        pay_res = client1.post(
            "/checkout/pay",
            data={"method": "qris"},
            follow_redirects=False,
        )
        assert pay_res.status_code == 302

    # Simulasi server restart: instance Flask baru dengan DB yang sama
    app2 = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app2.test_client() as client2:
        login = client2.post(
            "/auth/login",
            json={"email": "pembeli@example.com", "password": "password123"},
        )
        assert login.status_code == 200

        profile = client2.get("/pesanan?tab=completed")
        assert profile.status_code == 200
        html = profile.get_data(as_text=True)
        assert "Lunas" in html
        assert "Baris F" in html or "F8" in html


def test_empty_checkout_has_zero_empty_src_img(isolated_db):
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        resp = client.get("/checkout/")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        empty_imgs = re.findall(r'<img\b[^>]*\bsrc=["\']\s*["\']', html, flags=re.IGNORECASE)
        assert empty_imgs == [], f"Ditemukan <img> dengan src kosong: {empty_imgs}"


def test_custom_favicon_served_and_linked(isolated_db):
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        for path in ("/", "/home", "/visualizer/studio/xxi-regular", "/checkout/", "/profile"):
            resp = client.get(path)
            assert resp.status_code == 200
            html = resp.get_data(as_text=True)
            assert "/static/img/favicon.svg" in html
            assert "data:image/svg+xml" not in html

        for asset in ("/static/img/favicon.svg", "/static/img/favicon-32x32.png", "/static/img/apple-touch-icon.png"):
            res = client.get(asset)
            assert res.status_code == 200
            assert len(res.data) > 50


def test_csp_allows_tmdb_posters_and_youtube_embeds(isolated_db):
    assert "https://image.tmdb.org" in DEFAULT_CSP
    assert "https://www.youtube-nocookie.com" in DEFAULT_CSP
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        resp = client.get("/home")
        csp = resp.headers.get("Content-Security-Policy", "")
        assert "https://image.tmdb.org" in csp
        assert "https://www.youtube-nocookie.com" in csp


def test_onboarding_and_city_endpoints_enforce_csrf(isolated_db):
    from pathlib import Path

    app = create_app({"TESTING": True, "CSRF_ENABLED": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        assert client.post("/api/city", json={"city": "BANDUNG"}).status_code == 403
        assert client.post("/api/onboarding/skip", json={}).status_code == 403

        home_html = client.get("/home").get_data(as_text=True)
        match = re.search(r'<meta name="csrf-token" content="([^"]+)"', home_html)
        assert match is not None
        token = match.group(1)

        ok_city = client.post("/api/city", json={"city": "BANDUNG"}, headers={"X-CSRF-Token": token})
        assert ok_city.status_code == 200
        assert ok_city.get_json()["city"] == "BANDUNG"

        # Cinema landing register -> logout flow with rotated CSRF tokens
        reg = client.post(
            "/auth/register",
            json={"email": "csrf_welcome@example.com", "password": "password123", "full_name": "Welcome User"},
            headers={"X-CSRF-Token": token},
        )
        assert reg.status_code == 200
        rotated = reg.get_json().get("csrf_token")
        assert rotated and rotated != token
        # Old token must be rejected, rotated token must succeed on /auth/logout
        assert client.post("/auth/logout", json={}, headers={"X-CSRF-Token": token}).status_code == 403
        assert client.post("/auth/logout", json={}, headers={"X-CSRF-Token": rotated}).status_code == 200

    cinema_js = (Path(__file__).resolve().parents[1] / "app/static/js/cinema_landing.js").read_text(encoding="utf-8")
    assert "TitiketCsrf.setToken" in cinema_js


def test_studio_and_gbk_static_photos_served_cleanly(isolated_db):
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        for asset in (
            "/static/images/xxi_regular_studio.jpg",
            "/static/images/xxi_the_premiere.jpg",
            "/static/images/xxi_imax_studio.jpg",
            "/static/images/gbk_coldplay_festival_pov.jpg",
            "/static/images/gbk_coldplay_seating_map.jpg",
        ):
            res = client.get(asset)
            assert res.status_code == 200, asset
            assert len(res.data) > 500


def test_vercel_entrypoint_imports_cleanly(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    import importlib
    import api.index as vercel_entry

    importlib.reload(vercel_entry)
    assert vercel_entry.app is not None
    assert hasattr(vercel_entry.app, "wsgi_app")
