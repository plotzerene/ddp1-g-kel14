"""Audit E2E menyeluruh: aset statis Vercel, Flow 1-6, anti double-booking, anti price-tampering, anti-IDOR, & coming_soon rating."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from app import create_app
from app.assets_sync import asset_url, sync_reference_assets
from app.db import make_screening_key, transaction
from app.shared_state import (
    CartItem,
    get_order_store,
)
from engines.catalog_engine import display_rating, movies_by_status


@pytest.fixture()
def app_ctx(tmp_path):
    db_file = str(tmp_path / "e2e_audit.db")
    app = create_app({
        "TESTING": True,
        "DATABASE_PATH": db_file,
        "DATABASE": db_file,
        "SECRET_KEY": "audit-test-secret",
    })
    return app


def _register_and_login(app, email: str, password: str = "Password123!", name: str = "Audit User"):
    client = app.test_client()
    res = client.post("/auth/register", json={"email": email, "password": password, "full_name": name})
    assert res.status_code == 200, res.get_data(as_text=True)
    return client


# =========================================================================== #
# Paket 1: Logo Makara UI & Aset Statis Vercel (Case-Sensitive + Zero Sync)
# =========================================================================== #
def test_makara_ui_and_payment_logos_served_from_static_images(app_ctx):
    client = app_ctx.test_client()

    # asset_url harus langsung mengarah ke /static/images/... tanpa butuh reference_assets/
    assert asset_url("makara_ui.png") == "/static/images/makara_ui.png"
    assert asset_url("payment_logos/qris.png") == "/static/images/payment_logos/qris.png"

    for path in ("/home", "/promo", "/intro", "/cart", "/checkout/"):
        resp = client.get(path)
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        # Tidak boleh ada <img src="/static/reference_assets/..."> yang 404 di Vercel
        assert not re.search(r'src="/static/reference_assets/', html), f"IMG reference_assets bocor di {path}"

    home_html = client.get("/home").get_data(as_text=True)
    assert "/static/images/makara_ui.png" in home_html
    assert "/static/images/payment_logos/bca.png" in home_html
    assert "/static/images/payment_logos/qris.png" in home_html

    promo_html = client.get("/promo").get_data(as_text=True)
    assert "/static/images/makara_ui.png" in promo_html

    # Pastikan semua aset statis penting mengembalikan HTTP 200
    for static_path in (
        "/static/images/makara_ui.png",
        "/static/images/bioskopbg.jpg",
        "/static/images/person_silhouette_clean.png",
        "/static/images/gemini-logo.png",
        "/static/images/poster_coldplay_konser.jpg",
        "/static/images/gbk_coldplay_stage_full3.jpg",
        "/static/img/favicon.svg",
        "/static/img/favicon-32x32.png",
        "/static/img/apple-touch-icon.png",
        "/static/models/gbk_exterior_prod.glb",
        "/static/images/payment_logos/bca.png",
        "/static/images/payment_logos/mandiri.png",
        "/static/images/payment_logos/bni.png",
        "/static/images/payment_logos/bri.png",
        "/static/images/payment_logos/qris.png",
        "/static/images/payment_logos/gopay.png",
        "/static/images/payment_logos/ovo.png",
        "/static/images/payment_logos/dana.png",
        "/static/images/payment_logos/shopeepay.png",
        "/static/images/payment_logos/indomaret.png",
        "/static/images/payment_logos/alfamart.png",
        "/static/images/payment_logos/alfamidi.png",
    ):
        r = client.get(static_path)
        assert r.status_code == 200, f"Aset statis gagal 200: {static_path}"
        r.close()


# =========================================================================== #
# Tambahan Wajib: Logika Tampilan Rating Film coming_soon
# =========================================================================== #
def test_coming_soon_hides_rating_and_now_playing_keeps_rating(app_ctx):
    client = app_ctx.test_client()

    # Unit check helper display_rating
    assert display_rating({"status": "coming_soon", "imdb_rating": 7.2}) is None
    assert display_rating({"status": "now_playing", "imdb_rating": 0}) is None
    assert display_rating({"status": "now_playing", "imdb_rating": -1}) is None
    assert display_rating({"status": "now_playing", "imdb_rating": "N/A"}) is None
    assert display_rating({"status": "now_playing", "imdb_rating": ""}) is None
    assert display_rating({"status": "now_playing", "imdb_rating": None}) is None
    assert display_rating({"status": "now_playing", "imdb_rating": 8.4}) == 8.4

    # Cek HTML /home bagian coming_soon tidak memuat badge rating bintang / 0.0 / N/A
    home_html = client.get("/home").get_data(as_text=True)
    cs_section = home_html.split('id="coming-soon-grid"', 1)[1].split("</ul>", 1)[0]
    assert "&#9733;" not in cs_section
    assert "★" not in cs_section
    assert "IMDb" not in cs_section
    assert "0.0" not in cs_section
    assert "N/A" not in cs_section

    # Cek SELURUH halaman detail film coming_soon: 200 OK, tanpa badge rating bintang / IMDb / N/A / 0.0
    cs_movies = movies_by_status("coming_soon")
    assert len(cs_movies) >= 1
    for m in cs_movies:
        resp = client.get(f"/movie/{m['id']}")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        badges_row = html.split('class="movie-badges-row"', 1)[1].split("</div>", 1)[0]
        assert "meta-badge-rating" not in html
        assert "rating-star" not in badges_row
        assert "IMDb" not in badges_row
        assert "0.0" not in badges_row
        assert "N/A" not in badges_row
        assert "★" not in badges_row
        assert "&#9733;" not in badges_row
        assert "Segera Tayang" in html
        assert "Jadwal tayang bioskop belum dibuka" in html

    # Film now_playing yang punya rating valid tetap menampilkan rating
    np_movies = [m for m in movies_by_status("now_playing") if display_rating(m)]
    assert len(np_movies) >= 1
    np_resp = client.get(f"/movie/{np_movies[0]['id']}")
    assert np_resp.status_code == 200
    np_html = np_resp.get_data(as_text=True)
    assert "meta-badge-rating" in np_html
    assert "IMDb <strong>" in np_html


# =========================================================================== #
# Flow 1: Pre-Landing -> Onboarding Validation -> Homepage -> Demo Reset
# =========================================================================== #
def test_flow1_onboarding_validation_and_demo_reset(app_ctx):
    client = app_ctx.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/onboarding").status_code == 200

    valid_movies = [m["id"] for m in movies_by_status("now_playing")[:4]]
    assert len(valid_movies) >= 3

    # Usia invalid: kosong, 0, negatif, >120, huruf, boolean
    for bad_age in ("", None, 0, -5, 125, "abc", True):
        r = client.post("/api/onboarding/preferences", json={
            "age": bad_age,
            "city": "JABODETABEK",
            "favorite_genres": ["Action"],
            "liked_movie_ids": valid_movies[:3],
        })
        assert r.status_code == 400, f"Age {bad_age!r} harus ditolak 400"

    # Film 0, 1, atau duplikat 3x
    for bad_movies in ([], [valid_movies[0]], [valid_movies[0], valid_movies[0], valid_movies[0]]):
        r = client.post("/api/onboarding/preferences", json={
            "age": 21,
            "city": "BANDUNG",
            "favorite_genres": ["Action"],
            "liked_movie_ids": bad_movies,
        })
        assert r.status_code == 400, f"Movies {bad_movies!r} harus ditolak 400"

    # Skip onboarding -> state skipped
    r_skip = client.post("/api/onboarding/skip", json={})
    assert r_skip.status_code == 200
    assert r_skip.get_json()["state"] == "skipped"

    # Complete onboarding -> state completed + rekomendasi tampil di /home
    r_ok = client.post("/api/onboarding/preferences", json={
        "age": 21,
        "city": "BANDUNG",
        "favorite_genres": ["Action", "Sci-Fi"],
        "liked_movie_ids": valid_movies[:3],
    })
    assert r_ok.status_code == 200
    assert r_ok.get_json()["state"] == "completed"

    home_html = client.get("/home").get_data(as_text=True)
    assert 'id="rekomendasi-untukmu"' in home_html
    assert 'data-onboarding-state="completed"' in home_html

    # Demo reset hanya mereset sesi/user aktif
    r_reset = client.post("/api/onboarding/reset", json={})
    assert r_reset.status_code == 200
    assert r_reset.get_json()["state"] == "unset"


# =========================================================================== #
# Flow 2: Katalog, 404 Slug, Sinkronisasi 6 Kota
# =========================================================================== #
def test_flow2_catalog_404_and_city_sync(app_ctx):
    client = app_ctx.test_client()

    # Slug ngawur -> 404 rapi (bukan 500)
    r_404 = client.get("/movie/slug-ngawur-404")
    assert r_404.status_code == 404

    # 0 duplikasi now_playing vs coming_soon
    np_ids = {m["id"] for m in movies_by_status("now_playing")}
    cs_ids = {m["id"] for m in movies_by_status("coming_soon")}
    assert np_ids.isdisjoint(cs_ids)

    # Sinkronisasi 6 kota via POST /api/city
    for city in ("JABODETABEK", "BANDUNG", "SURABAYA", "MALANG", "YOGYAKARTA", "MAKASSAR"):
        res = client.post("/api/city", json={"city": city})
        assert res.status_code == 200
        assert res.get_json()["city"] == city
        home_html = client.get("/home").get_data(as_text=True)
        assert city in home_html


# =========================================================================== #
# Flow 3: Auth Validation, Duplicate 409, Guest->User Onboarding Migration
# =========================================================================== #
def test_flow3_auth_duplicate_409_and_guest_onboarding_migration(app_ctx):
    guest = app_ctx.test_client()
    valid_movies = [m["id"] for m in movies_by_status("now_playing")[:3]]

    # Guest selesaikan onboarding dulu
    r_ob = guest.post("/api/onboarding/preferences", json={
        "age": 22,
        "city": "SURABAYA",
        "favorite_genres": ["Drama"],
        "liked_movie_ids": valid_movies,
    })
    assert r_ob.status_code == 200

    # Validasi input auth: email invalid, spasi di tengah, password pendek
    assert guest.post("/auth/register", json={"email": "bad-email", "password": "Password123!"}).status_code == 400
    assert guest.post("/auth/register", json={"email": "a b@mail.com", "password": "Password123!"}).status_code == 400
    assert guest.post("/auth/register", json={"email": "ok@mail.com", "password": "123"}).status_code == 400

    # Register normal -> preferensi guest langsung termigrasi ke DB
    r_reg = guest.post("/auth/register", json={
        "email": "migrasitest@example.com",
        "password": "Password123!",
        "full_name": "Migrasi User",
    })
    assert r_reg.status_code == 200

    # Register duplikat (case-insensitive + spasi pinggir) -> 409 tanpa menimpa password lama
    r_dup1 = app_ctx.test_client().post("/auth/register", json={
        "email": "  MIGRASITEST@Example.com ",
        "password": "NewPassword999!",
    })
    assert r_dup1.status_code == 409

    # Login di perangkat/sesi baru dengan password lama tetap berhasil & preferensi tetap ada
    fresh = app_ctx.test_client()
    assert fresh.post("/auth/login", json={"email": "migrasitest@example.com", "password": "WrongPassword!"}).status_code == 401
    assert fresh.post("/auth/login", json={"email": "notfound@example.com", "password": "Password123!"}).status_code == 401
    r_login = fresh.post("/auth/login", json={"email": "migrasitest@example.com", "password": "Password123!"})
    assert r_login.status_code == 200
    st = fresh.get("/api/onboarding/status").get_json()
    assert st["state"] == "completed"
    assert st["city"] == "SURABAYA"

    # Guest vs logged-in akses /profile & /pesanan -> 200 OK tanpa crash
    assert app_ctx.test_client().get("/profile").status_code == 200
    assert app_ctx.test_client().get("/pesanan").status_code == 200
    assert fresh.get("/profile").status_code == 200
    assert fresh.get("/pesanan").status_code == 200


# =========================================================================== #
# Flow 4: Composite Seat Booking Key & Anti Double-Booking
# =========================================================================== #
def test_flow4_composite_seat_key_and_anti_double_booking(app_ctx):
    user_a = _register_and_login(app_ctx, "usera_seat@example.com", name="User A")
    user_b = _register_and_login(app_ctx, "userb_seat@example.com", name="User B")

    sched_1 = {"cinema": "AGORA MALL XXI", "date": "Sabtu, 14 Nov 2026", "time": "19:00 WIB"}
    sched_2 = {"cinema": "Grand Indonesia XXI", "date": "Sabtu, 14 Nov 2026", "time": "21:00 WIB"}

    # User A pilih kursi C5 pada film 'sore' + sched_1 lalu bayar
    r_add_a = user_a.post("/visualizer/api/cart", json={
        "venue_id": "xxi-regular",
        "seat_id": "C5",
        "film": "sore",
        "schedule": sched_1,
    })
    assert r_add_a.status_code == 201

    r_pay_a = user_a.post("/checkout/pay", data={
        "name": "User A",
        "email": "usera_seat@example.com",
        "method": "qris",
    })
    assert r_pay_a.status_code == 302

    # User B membuka layout jadwal YANG SAMA -> C5 wajib berstatus 'sold'
    layout_same = user_b.get(
        "/visualizer/api/venues/xxi-regular/layout",
        query_string={"film": "sore", "cinema": sched_1["cinema"], "date": sched_1["date"], "time": sched_1["time"]},
    ).get_json()
    seat_c5_same = next(s for s in layout_same["seats"] if s["id"] == "C5")
    assert seat_c5_same["status"] == "sold"

    # User B mencoba add cart C5 pada jadwal yang sama -> ditolak 409
    r_add_b_same = user_b.post("/visualizer/api/cart", json={
        "venue_id": "xxi-regular",
        "seat_id": "C5",
        "film": "sore",
        "schedule": sched_1,
    })
    assert r_add_b_same.status_code == 409

    # Simulasi race condition / tampering: User B memaksa POST /checkout/pay untuk kursi C5 yang sama
    import json, time
    skey = make_screening_key("xxi-regular", "sore", sched_1["cinema"], sched_1["date"], sched_1["time"])
    tampered_item = CartItem(
        event_id="sore",
        venue_id="xxi-regular",
        venue_name="SORE · Regular 2D",
        seat_id="C5",
        seat_label="Baris C · Kursi 5",
        category="Regular 2D",
        price=50_000,
        pov={"cinema_name": sched_1["cinema"], "show_date": sched_1["date"], "show_time": sched_1["time"]},
        screening_key=skey,
    )
    with transaction(app_ctx.config["DATABASE_PATH"]) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cart_items (owner_key, item_key, screening_key, payload_json, position, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            ("user:userb_seat@example.com", tampered_item.key, skey, json.dumps(tampered_item.to_dict()), time.time()),
        )
    r_forced_pay = user_b.post(
        "/checkout/pay",
        data={"method": "qris"},
        headers={"Accept": "application/json"},
    )
    assert r_forced_pay.status_code == 409

    # Sebaliknya, kursi C5 di bioskop / jam tayang BERBEDA harus tetap 'available'!
    layout_diff = user_b.get(
        "/visualizer/api/venues/xxi-regular/layout",
        query_string={"film": "sore", "cinema": sched_2["cinema"], "date": sched_2["date"], "time": sched_2["time"]},
    ).get_json()
    seat_c5_diff = next(s for s in layout_diff["seats"] if s["id"] == "C5")
    assert seat_c5_diff["status"] == "available"


# =========================================================================== #
# Flow 5: Anti Price-Tampering, Empty Cart, & Anti-IDOR
# =========================================================================== #
def test_flow5_anti_price_tampering_empty_cart_and_anti_idor(app_ctx):
    user_a = _register_and_login(app_ctx, "buyer_a@example.com", name="Buyer A")
    user_b = _register_and_login(app_ctx, "buyer_b@example.com", name="Buyer B")

    # Empty cart checkout ditolak 400 untuk JSON
    r_empty = user_a.post(
        "/checkout/pay",
        data={"name": "Buyer A", "email": "buyer_a@example.com", "method": "qris"},
        headers={"Accept": "application/json"},
    )
    assert r_empty.status_code == 400

    # Tampering harga di DB/keranjang menjadi negatif -> server wajib hitung ulang harga resmi (50.000 + 3.000 admin = 53.000)
    import json, time
    skey_d4 = make_screening_key("xxi-regular", "sore", "AGORA MALL XXI", "Sabtu, 14 Nov 2026", "19:00 WIB")
    tampered_d4 = CartItem(
        event_id="sore",
        venue_id="xxi-regular",
        venue_name="SORE · Regular 2D",
        seat_id="D4",
        seat_label="Baris D · Kursi 4",
        category="Regular 2D",
        price=-99999,
        pov={"cinema_name": "AGORA MALL XXI", "show_date": "Sabtu, 14 Nov 2026", "show_time": "19:00 WIB"},
        screening_key=skey_d4,
    )
    with transaction(app_ctx.config["DATABASE_PATH"]) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cart_items (owner_key, item_key, screening_key, payload_json, position, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            ("user:buyer_a@example.com", tampered_d4.key, skey_d4, json.dumps(tampered_d4.to_dict()), time.time()),
        )
    r_pending = user_a.post("/checkout/pending", json={
        "method": "qris",
        "price": 0,
        "total": 0,
    })
    assert r_pending.status_code == 200
    pending_order = r_pending.get_json()["order"]
    assert pending_order["totals"]["subtotal"] == 50_000
    assert pending_order["totals"]["total"] == 53_000
    order_code = pending_order["code"]

    # Anti-IDOR: User B tidak boleh membatalkan pesanan milik User A
    r_idor = user_b.post("/checkout/cancel", json={"order_code": order_code, "action": "cancel_order"})
    assert r_idor.status_code == 403

    # Pesanan User A masih utuh & tidak muncul di /pesanan User B
    pesanan_b = user_b.get("/pesanan").get_data(as_text=True)
    assert order_code not in pesanan_b
    pesanan_a = user_a.get("/pesanan").get_data(as_text=True)
    assert order_code in pesanan_a


# =========================================================================== #
# Flow 6: TikBuddy Validation & VERCEL=1 Zero Disk Write
# =========================================================================== #
def test_flow6_tikbuddy_and_vercel_no_disk_write(app_ctx, monkeypatch):
    client = app_ctx.test_client()

    # Empty message -> 400
    assert client.post("/api/assistant/chat", json={"messages": []}).status_code == 400
    assert client.post("/api/assistant/chat", json={"messages": [{"role": "user", "text": "   "}]}).status_code == 400

    # Tanpa GEMINI_API_KEY -> graceful fallback 200 (bukan 500), termasuk input panjang
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r_long = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "text": "Rekomendasi film " + ("A" * 1200)}],
    })
    assert r_long.status_code == 200
    assert r_long.get_json().get("reply")

    # VERCEL=1 -> sync_reference_assets tidak menulis ke disk
    monkeypatch.setenv("VERCEL", "1")
    report = sync_reference_assets()
    assert report.source_found is False
    assert report.copied == []
