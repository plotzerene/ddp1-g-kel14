"""Fixture bersama: akun uji yang dipakai test lama untuk /auth/login.

Sejak login memakai database (AuthManager), email yang belum terdaftar ditolak 401.
Test lama mengandalkan perilaku lama (login apa pun diterima), jadi akun-akun itu
didaftarkan sekali di awal sesi lewat endpoint publik /auth/register.
"""
from __future__ import annotations

import pytest

from app import create_app

TEST_ACCOUNTS = (
    "penguji@example.com",
    "bioskop@example.com",
    "konser@example.com",
    "dualroute@example.com",
    "evans@example.com",
)


@pytest.fixture(scope="session", autouse=True)
def seed_legacy_test_accounts():
    with create_app({"TESTING": True}).test_client() as client:
        for email in TEST_ACCOUNTS:
            login = client.post("/auth/login", json={"email": email, "password": "password123"})
            if login.status_code != 200:
                client.post("/auth/register", json={"email": email, "password": "password123"})
            client.post("/auth/logout", json={})
    yield
