"""Pragmatic TDD untuk Katalog Live API, ML Recommender, Onboarding 3-State, & Auto-Sorting."""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

import pytest

from app import create_app
from engines.catalog_engine import load_catalog, movies_by_status
from engines.cinema_schedule_engine import XXI_CITIES, generate_cinema_schedules, load_xxi_cinemas
from engines.recommender_engine import get_recommender, recommend_movies

ROOT = Path(__file__).resolve().parents[1]
LIVE_CATALOG_PATH = ROOT / "app" / "data" / "movies_catalog.json"


@pytest.fixture
def client(tmp_path):
    db_file = str(tmp_path / "test_onboarding.db")
    app = create_app({"TESTING": True, "DATABASE_PATH": db_file})
    with app.test_client() as c:
        yield c


def _register_and_login(client, email="mltester@example.com", password="password123"):
    res = client.post(
        "/auth/register",
        json={"email": email, "password": password, "full_name": "ML Tester"},
    )
    assert res.status_code == 200


def test_live_catalog_is_100_percent_api_and_mutually_exclusive(client):
    assert LIVE_CATALOG_PATH.is_file()
    data = json.loads(LIVE_CATALOG_PATH.read_text(encoding="utf-8"))
    movies = data.get("movies", [])
    assert len(movies) >= 50
    assert data.get("catalog_source") == "tmdb_live_api_id"

    now_ids = {m["id"] for m in movies if m.get("status") == "now_playing"}
    soon_ids = {m["id"] for m in movies if m.get("status") == "coming_soon"}
    assert len(now_ids) >= 10
    assert len(soon_ids) >= 1
    assert now_ids.isdisjoint(soon_ids), "Film now_playing dilarang muncul di coming_soon"

    for m in movies:
        assert m.get("id") and m.get("title")
        assert str(m.get("poster_url", "")).startswith("https://image.tmdb.org/t/p/w500")
        assert float(m.get("imdb_rating") or m.get("rating") or 0) > 0
        assert "trailer_youtube_id" in m and "trailer_url" in m and "trailer_embed_url" in m

    # Cek eksklusivitas di level render /home
    home_html = client.get("/home").get_data(as_text=True)
    now_block = home_html.split('id="now-playing-grid"', 1)[1].split('id="coming-soon"', 1)[0]
    soon_block = home_html.split('id="coming-soon-grid"', 1)[1].split('id="official-merch"', 1)[0]
    rendered_now = set(re.findall(r'href="/movie/([^"]+)"', now_block))
    rendered_soon = set(re.findall(r'href="/movie/([^"]+)"', soon_block))
    assert len(rendered_now) >= 10
    assert rendered_now.isdisjoint(rendered_soon), "Duplikasi film antara Lagi tayang dan Coming Soon di /home"


def test_recommender_cosine_similarity_ranking_and_speed():
    rec = get_recommender()
    assert rec.feature_matrix.shape[0] >= 50

    catalog = load_catalog()
    liked_ids = [m["id"] for m in catalog[:3]]
    target_genres = list(catalog[0].get("genres") or ["Action"])[:2]

    t0 = time.perf_counter()
    results = recommend_movies(
        liked_movie_ids=liked_ids,
        favorite_genres=target_genres,
        age=22,
        limit=6,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"Inferensi terlalu lambat: {elapsed_ms:.2f} ms"
    assert len(results) == 6

    rec_ids = {r["id"] for r in results}
    assert not (rec_ids & set(liked_ids))

    for r in results:
        assert 0 <= r["match_score"] <= 99
        assert "cocok" in r["reason"].lower()
        assert "--" not in r["reason"]


def test_recommender_age_rating_guard():
    catalog = load_catalog()
    sample_id = catalog[0]["id"]
    under_17 = recommend_movies(
        liked_movie_ids=[sample_id],
        favorite_genres=["Horror", "Thriller", "Action"],
        age=15,
        limit=20,
    )
    assert len(under_17) > 0
    for m in under_17:
        assert m["age_rating"] not in ("17+", "21+", "D17+"), f"Film {m['title']} ({m['age_rating']}) lolos filter usia 15"


def test_xxi_cinemas_dataset_and_deterministic_schedules():
    cinemas = load_xxi_cinemas()
    assert len(cinemas) == 21
    cities_present = {c["city_group"] for c in cinemas}
    assert cities_present == set(XXI_CITIES)

    sample_slug = movies_by_status("now_playing")[0]["id"]
    s1 = generate_cinema_schedules(sample_slug, "2026-11-14", city_group="BANDUNG")
    s2 = generate_cinema_schedules(sample_slug, "2026-11-14", city_group="BANDUNG")
    assert len(s1) == 3
    assert s1 == s2

    s_other_date = generate_cinema_schedules(sample_slug, "2026-11-15", city_group="BANDUNG")
    assert s1 != s_other_date


def test_onboarding_three_states_and_home_autosort_flow(client):
    page = client.get("/onboarding")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "museum-viewport" in html
    assert "Simpan &amp; Lihat Rekomendasi" in html
    assert "Aktifkan Rekomendasi AI" not in html

    # Invalid empty payload -> 400
    bad = client.post("/api/onboarding/preferences", json={})
    assert bad.status_code == 400

    # Guest state awal: unset -> banner tampil di /home (200 OK, tanpa 302)
    home_unset = client.get("/home")
    assert home_unset.status_code == 200
    assert 'id="onboarding-invite-banner"' in home_unset.get_data(as_text=True)

    # Guest simpan preferensi di session -> state completed, lalu sync ke DB saat login
    catalog = load_catalog()
    liked_three = [m["id"] for m in catalog[:3]]
    guest_save = client.post(
        "/api/onboarding/preferences",
        json={
            "age": 21,
            "city": "BANDUNG",
            "favorite_genres": ["Action", "Thriller"],
            "liked_movie_ids": liked_three,
        },
    )
    assert guest_save.status_code == 200
    assert guest_save.get_json()["state"] == "completed"

    _register_and_login(client)

    status_after = client.get("/api/onboarding/status").get_json()
    assert status_after["authenticated"] is True
    assert status_after["state"] == "completed"
    assert status_after["needs_onboarding"] is False
    assert status_after["city"] == "BANDUNG"

    recs = client.get("/api/recommendations?limit=5").get_json()
    assert recs["ok"] is True
    assert recs["personalized"] is True
    assert recs["city"] == "BANDUNG"
    assert len(recs["recommendations"]) == 5

    # /home: banner hilang, rak Rekomendasi Untukmu muncul, auto-sorting aktif
    home_html = client.get("/home").get_data(as_text=True)
    assert 'id="onboarding-invite-banner"' not in home_html
    assert "Rekomendasi Untukmu" in home_html
    assert "% Cocok" in home_html
    assert "Ubah Selera" in home_html
    assert "Urutan: Sesuai Seleramu" in home_html
    assert 'data-user-city="BANDUNG"' in home_html

    # Detail film API & jadwalnya bekerja
    sample_movie = movies_by_status("now_playing")[0]
    detail = client.get(f"/movie/{sample_movie['id']}")
    assert detail.status_code == 200
    assert "Ciwalk XXI" in detail.get_data(as_text=True)

    sched_api = client.get(f"/api/movies/{sample_movie['id']}/schedules?date=2026-11-14&city=BANDUNG")
    assert sched_api.status_code == 200
    assert len(sched_api.get_json()["schedules"]) == 3


def test_onboarding_skip_flow(client):
    _register_and_login(client, email="skipper@example.com")
    res = client.post("/api/onboarding/skip", json={})
    assert res.status_code == 200
    assert res.get_json()["state"] == "skipped"

    st = client.get("/api/onboarding/status").get_json()
    assert st["state"] == "skipped"
    assert st["needs_onboarding"] is False
    assert st["has_preferences"] is False

    home_html = client.get("/home").get_data(as_text=True)
    assert 'id="onboarding-invite-banner"' not in home_html
    assert 'id="subtle-taste-btn"' in home_html


def test_env_is_gitignored_and_no_secret_in_code():
    proc = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0
    assert ".env" in proc.stdout

    sync_src = (ROOT / "scripts" / "sync_movies_api.py").read_text(encoding="utf-8")
    assert "9a59e6f232b0d1fa5749f0982f87c8bd" not in sync_src
    assert "470a2556" not in sync_src
