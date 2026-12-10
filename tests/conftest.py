"""Fixture bersama untuk pytest: seed akun legacy & bersihkan state default agar tes terisolasi."""
from __future__ import annotations

import os
import tempfile
import pytest

from app import create_app
from app.db import reset_init_cache, transaction

TEST_ACCOUNTS = (
    "penguji@example.com",
    "bioskop@example.com",
    "konser@example.com",
    "dualroute@example.com",
    "evans@example.com",
)


@pytest.fixture(scope="session", autouse=True)
def seed_legacy_test_accounts():
    """Pastikan tes yang memakai create_app({'TESTING': True}) tanpa DATABASE_PATH memiliki akun legacy terisolasi."""
    prev_db = os.environ.get("TIKETPOV_DATABASE_PATH")
    tmp_dir = tempfile.TemporaryDirectory(prefix="titiket_pytest_")
    default_test_db = os.path.join(tmp_dir.name, "titiket_test.db")
    os.environ["TIKETPOV_DATABASE_PATH"] = default_test_db
    reset_init_cache()
    with create_app({"TESTING": True, "DATABASE_PATH": default_test_db}).test_client() as client:
        for email in TEST_ACCOUNTS:
            login = client.post("/auth/login", json={"email": email, "password": "password123"})
            if login.status_code != 200:
                client.post("/auth/register", json={"email": email, "password": "password123"})
            client.post("/auth/logout", json={})
    yield default_test_db
    if prev_db is None:
        os.environ.pop("TIKETPOV_DATABASE_PATH", None)
    else:
        os.environ["TIKETPOV_DATABASE_PATH"] = prev_db
    reset_init_cache()
    tmp_dir.cleanup()


@pytest.fixture(autouse=True)
def reset_default_test_orders_and_seats(seed_legacy_test_accounts):
    """Bersihkan tabel orders/sold_seats/seat_locks/cart pada DB uji default antar tes."""
    db_path = seed_legacy_test_accounts
    if db_path and os.path.exists(db_path):
        try:
            with transaction(db_path) as conn:
                conn.execute("DELETE FROM sold_seats")
                conn.execute("DELETE FROM seat_locks")
                conn.execute("DELETE FROM orders")
                conn.execute("DELETE FROM cart_items")
                conn.execute("DELETE FROM addon_cart_items")
                conn.execute("DELETE FROM merch_cart_items")
        except Exception:
            pass
    yield
