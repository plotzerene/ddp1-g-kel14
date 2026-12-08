"""Fixture bersama: akun uji yang dipakai test lama untuk /auth/login.

Sejak login memakai database (AuthManager), email yang belum terdaftar ditolak 401.
Test lama mengandalkan perilaku lama (login apa pun diterima), jadi akun-akun itu
didaftarkan sekali di awal sesi lewat endpoint publik /auth/register.
"""
from __future__ import annotations

import os
import pytest

from app import create_app
from engines.db import get_connection, reset_schema_cache

TEST_ACCOUNTS = (
    "penguji@example.com",
    "bioskop@example.com",
    "konser@example.com",
    "dualroute@example.com",
    "evans@example.com",
)


@pytest.fixture(scope="session", autouse=True)
def seed_legacy_test_accounts():
    if os.path.exists("instance/titiket_test.db"):
        try:
            os.remove("instance/titiket_test.db")
        except OSError:
            pass
    reset_schema_cache()
    with create_app({"TESTING": True}).test_client() as client:
        for email in TEST_ACCOUNTS:
            login = client.post("/auth/login", json={"email": email, "password": "password123"})
            if login.status_code != 200:
                client.post("/auth/register", json={"email": email, "password": "password123"})
            client.post("/auth/logout", json={})
    yield


@pytest.fixture(autouse=True)
def reset_default_test_orders_and_seats():
    """Bersihkan tabel orders/booked_seats pada DB uji default agar tes lama yang memakai kursi sama tetap terisolasi."""
    if os.path.exists("instance/titiket_test.db"):
        try:
            with get_connection("instance/titiket_test.db") as db:
                db.execute("DELETE FROM booked_seats")
                db.execute("DELETE FROM order_items")
                db.execute("DELETE FROM orders")
                db.commit()
        except Exception:
            pass
    yield
