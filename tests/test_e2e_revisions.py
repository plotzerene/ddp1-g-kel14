"""test_e2e_revisions.py: Test suite E2E untuk alur onboarding, demo reset, kota, filter, trailer, dan visualizer."""
from __future__ import annotations

import secrets
import pytest

from app import create_app
from engines.catalog_engine import movies_by_status


@pytest.fixture()
def client(tmp_path):
    db_file = str(tmp_path / "test_e2e.db")
    app = create_app({"TESTING": True, "DATABASE_PATH": db_file})
    with app.test_client() as c:
        yield c


def _pick_three_movie_ids() -> list[str]:
    now_playing = movies_by_status("now_playing")
    return [m["id"] for m in now_playing[:3]]


def test_new_user_unset_onboarding_then_complete_and_autosort(client):
    """(a) Daftar akun baru -> state unset di /home (200 OK) -> submit /onboarding -> completed -> muncul rekomendasi."""
    email = f"uji_{secrets.token_hex(4)}@example.com"
    reg = client.post(
        "/auth/register",
        json={
            "full_name": "Pengguna Uji",
            "email": email,
            "password": "Password123!",
            "agree_terms": True,
        },
    )
    assert reg.status_code in (200, 201)

    home_before = client.get("/home")
    assert home_before.status_code == 200
    html_before = home_before.get_data(as_text=True)
    assert 'data-logged-in="1"' in html_before
    assert 'data-onboarding-state="unset"' in html_before

    status_before = client.get("/api/onboarding/status").get_json()
    assert status_before["authenticated"] is True
    assert status_before["state"] == "unset"
    assert status_before["needs_onboarding"] is True

    liked = _pick_three_movie_ids()
    assert len(liked) == 3
    save = client.post(
        "/api/onboarding/preferences",
        json={
            "age": 21,
            "city": "BANDUNG",
            "favorite_genres": ["Action", "Sci-Fi"],
            "liked_movie_ids": liked,
        },
    )
    assert save.status_code == 200
    assert save.get_json()["state"] == "completed"

    home_after = client.get("/home")
    assert home_after.status_code == 200
    html_after = home_after.get_data(as_text=True)
    assert 'data-onboarding-state="completed"' in html_after
    assert "Rekomendasi Untukmu" in html_after
    assert "Urutan: Sesuai Seleramu" in html_after


def test_onboarding_demo_reset_endpoint_and_query(client):
    """(b) POST /api/onboarding/reset & ?demo_reset=1 mengembalikan state ke unset."""
    liked = _pick_three_movie_ids()
    save = client.post(
        "/api/onboarding/preferences",
        json={
            "age": 22,
            "city": "SURABAYA",
            "favorite_genres": ["Drama"],
            "liked_movie_ids": liked,
        },
    )
    assert save.status_code == 200
    assert client.get("/api/onboarding/status").get_json()["state"] == "completed"

    res_api = client.post("/api/onboarding/reset", json={})
    assert res_api.status_code == 200
    assert res_api.get_json()["state"] == "unset"
    assert client.get("/api/onboarding/status").get_json()["state"] == "unset"

    # Re-complete lalu reset via ?demo_reset=1 di /home
    client.post(
        "/api/onboarding/preferences",
        json={
            "age": 22,
            "city": "MALANG",
            "favorite_genres": ["Comedy"],
            "liked_movie_ids": liked,
        },
    )
    assert client.get("/api/onboarding/status").get_json()["state"] == "completed"
    res_home = client.get("/home?demo_reset=1")
    assert res_home.status_code == 200
    assert 'data-onboarding-state="unset"' in res_home.get_data(as_text=True)
    assert client.get("/api/onboarding/status").get_json()["state"] == "unset"


def test_city_sync_across_home_onboarding_and_movie_schedule(client):
    """(c) POST /api/city menyinkronkan kota ke /home, /onboarding, dan jadwal XXI."""
    res = client.post("/api/city", json={"city": "BANDUNG"})
    assert res.status_code == 200
    assert res.get_json()["city"] == "BANDUNG"

    home_html = client.get("/home").get_data(as_text=True)
    assert 'data-user-city="BANDUNG"' in home_html
    assert "nav-location-sheet-btn" not in home_html

    np = movies_by_status("now_playing")
    slug = np[0]["id"]
    sched = client.get(f"/api/movies/{slug}/schedules?city=BANDUNG")
    assert sched.status_code == 200
    payload = sched.get_json()
    assert payload["ok"] is True
    assert len(payload["schedules"]) > 0


def test_now_playing_and_coming_soon_exclusivity():
    """(d) Film di now_playing tidak boleh muncul bersamaan di coming_soon."""
    np_ids = {m["id"] for m in movies_by_status("now_playing")}
    cs_ids = {m["id"] for m in movies_by_status("coming_soon")}
    assert len(np_ids) > 0
    assert len(cs_ids) > 0
    assert np_ids.isdisjoint(cs_ids)


def test_home_filter_categories_genre_dropdown_and_search(client):
    """(e) Halaman /home memuat filter kategori, dropdown genre, dan atribut search."""
    res = client.get("/home")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert 'data-filter="all"' in html
    assert 'data-filter="film"' in html
    assert 'data-filter="imax"' in html
    assert 'data-filter="concert"' in html
    assert 'id="genre-filter-toggle"' in html
    assert 'id="genre-filter-menu"' in html
    assert 'data-genres=' in html
    assert 'data-search=' in html


def test_visualizer_xxi_unique_trailer_and_no_avengers_fallback(client):
    """(f) /visualizer/api/venues/xxi-regular/layout?film=<slug> mengembalikan trailer unik & tanpa video Avengers hardcoded."""
    with_trailer = [m for m in movies_by_status("now_playing") if m.get("trailer_youtube_id")]
    assert len(with_trailer) >= 2
    slug_a, slug_b = with_trailer[0]["id"], with_trailer[1]["id"]

    lay_a = client.get(f"/visualizer/api/venues/xxi-regular/layout?film={slug_a}").get_json()
    lay_b = client.get(f"/visualizer/api/venues/xxi-regular/layout?film={slug_b}").get_json()

    assert lay_a["media"]["video"] is None
    assert lay_b["media"]["video"] is None
    assert lay_a["media"]["trailer_youtube_id"] == with_trailer[0]["trailer_youtube_id"]
    assert lay_b["media"]["trailer_youtube_id"] == with_trailer[1]["trailer_youtube_id"]
    assert lay_a["media"]["trailer_youtube_id"] != lay_b["media"]["trailer_youtube_id"]
    assert lay_a["media"]["backdrop"]


def test_visualizer_seat_select_cart_and_cancel_flow(client):
    """(g) Alur pilih kursi -> tambah keranjang -> hapus/batal kembali ke peta."""
    np = movies_by_status("now_playing")
    slug = np[0]["id"]
    layout = client.get(f"/visualizer/api/venues/xxi-regular/layout?film={slug}").get_json()
    default_sel = layout["default_selector"]

    add = client.post(
        "/visualizer/api/cart",
        json={"venue_id": "xxi-regular", "selector": default_sel, "film": slug},
    )
    assert add.status_code in (200, 201)
    cart_after_add = add.get_json()
    assert cart_after_add["count"] == 1

    seat_id = cart_after_add["items"][0]["seat_id"]
    rm = client.post("/visualizer/api/cart/remove", json={"venue_id": "xxi-regular", "seat_id": seat_id})
    assert rm.status_code == 200
    assert rm.get_json()["count"] == 0
