"""Pragmatic TDD untuk Supabase dual-mode DB, hardening auth 409, persistensi order, favicon, empty cart, & Vercel."""
from __future__ import annotations

import os
import re
import time

import pytest

from app import create_app
from engines.db import is_postgres_url, normalize_postgres_url, resolve_db_target


@pytest.fixture
def isolated_db(tmp_path):
    return str(tmp_path / "hardening.db")


def test_db_adapter_url_detection_and_ssl():
    assert is_postgres_url("postgres://user:pass@host:6543/db") is True
    assert is_postgres_url("postgresql://user:pass@host:6543/db") is True
    assert is_postgres_url("instance/titiket.db") is False
    assert is_postgres_url(None) is False

    normalized = normalize_postgres_url("postgres://u:p@h:6543/postgres")
    assert normalized.startswith("postgresql://")
    assert "sslmode=require" in normalized

    # Saat pytest aktif, resolve_db_target tanpa db_path selalu memakai SQLite terisolasi
    dialect, _ = resolve_db_target()
    assert dialect == "sqlite"


def test_register_duplicate_returns_409_and_preserves_password(isolated_db):
    app = create_app({"TESTING": True, "DATABASE_PATH": isolated_db})
    with app.test_client() as client:
        r1 = client.post(
            "/auth/register",
            json={"email": "aman@example.com", "password": "PasswordAsli123", "full_name": "Akun Asli"},
        )
        assert r1.status_code == 200

        client.post("/auth/logout", json={})

        # Daftar ulang email sama harus ditolak 409 dan tidak menimpa password lama
        r2 = client.post(
            "/auth/register",
            json={"email": "aman@example.com", "password": "PasswordPalsu999", "full_name": "Pembajak"},
        )
        assert r2.status_code == 409
        body = r2.get_json()
        assert "sudah terdaftar" in body["message"].lower()

        # Password palsu ditolak
        bad_login = client.post(
            "/auth/login",
            json={"email": "aman@example.com", "password": "PasswordPalsu999"},
        )
        assert bad_login.status_code == 401

        # Password asli tetap bisa login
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
            data={"name": "Pembeli Setia", "email": "pembeli@example.com", "method": "qris"},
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


def test_vercel_entrypoint_imports_cleanly(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    import importlib
    import api.index as vercel_entry

    importlib.reload(vercel_entry)
    assert vercel_entry.app is not None
    assert hasattr(vercel_entry.app, "wsgi_app")
