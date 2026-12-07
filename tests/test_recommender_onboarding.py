"""Pragmatic TDD untuk ML Recommender (Scikit-learn), Onboarding 2.5D, Katalog TMDB, & Jadwal XXI."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from app import create_app
from engines.catalog_engine import load_catalog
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


def test_live_catalog_has_at_least_50_movies_with_valid_posters():
    assert LIVE_CATALOG_PATH.is_file()
    data = json.loads(LIVE_CATALOG_PATH.read_text(encoding="utf-8"))
    movies = data.get("movies", [])
    assert len(movies) >= 50
    tmdb_posters = [m for m in movies if str(m.get("poster_url", "")).startswith("https://image.tmdb.org/t/p/w500")]
    assert len(tmdb_posters) >= 45
    for m in movies:
        assert m.get("id") and m.get("title")
        assert float(m.get("imdb_rating") or m.get("rating") or 0) > 0


def test_recommender_cosine_similarity_ranking_and_speed():
    # Pre-warm cache
    rec = get_recommender()
    assert rec.feature_matrix.shape[0] >= 50

    t0 = time.perf_counter()
    results = recommend_movies(
        liked_movie_ids=["interstellar", "inception", "dune"],
        favorite_genres=["Sci-Fi", "Adventure"],
        age=22,
        limit=6,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"Inferensi terlalu lambat: {elapsed_ms:.2f} ms"
    assert len(results) == 6

    # Film yang sudah disukai tidak boleh muncul lagi di rekomendasi
    rec_ids = {r["id"] for r in results}
    assert not (rec_ids & {"interstellar", "inception", "dune"})

    # Top rekomendasi harus relevan dengan Sci-Fi / Adventure
    top_genres = {g for r in results[:3] for g in r["genres"]}
    assert "Sci-Fi" in top_genres or "Adventure" in top_genres

    for r in results:
        assert 0 <= r["match_score"] <= 99
        assert "cocok" in r["reason"].lower()
        assert "--" not in r["reason"]


def test_recommender_age_rating_guard():
    under_17 = recommend_movies(
        liked_movie_ids=["avengers-endgame"],
        favorite_genres=["Horror", "Thriller", "Action"],
        age=15,
        limit=20,
    )
    assert len(under_17) > 0
    for m in under_17:
        assert m["age_rating"] not in ("17+", "21+"), f"Film {m['title']} ({m['age_rating']}) lolos filter usia 15"

    under_13 = recommend_movies(
        liked_movie_ids=["boboiboy-the-movie"],
        favorite_genres=["Animation", "Comedy"],
        age=11,
        limit=15,
    )
    assert len(under_13) > 0
    for m in under_13:
        assert m["age_rating"] not in ("17+", "21+")


def test_xxi_cinemas_dataset_and_deterministic_schedules():
    cinemas = load_xxi_cinemas()
    assert len(cinemas) == 21
    cities_present = {c["city_group"] for c in cinemas}
    assert cities_present == set(XXI_CITIES)

    s1 = generate_cinema_schedules("interstellar", "2026-11-14", city_group="BANDUNG")
    s2 = generate_cinema_schedules("interstellar", "2026-11-14", city_group="BANDUNG")
    assert len(s1) == 3
    assert s1 == s2  # Deterministik penuh

    s_other_date = generate_cinema_schedules("interstellar", "2026-11-15", city_group="BANDUNG")
    assert s1 != s_other_date  # Berbeda tanggal -> variasi jadwal deterministik


def test_onboarding_routes_and_home_ml_shelf_flow(client):
    # Halaman onboarding dapat dibuka
    page = client.get("/onboarding")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "museum-viewport" in html
    assert "Aktifkan Rekomendasi AI" in html

    # Tanpa login -> simpan preferensi ditolak 401
    unauth = client.post("/api/onboarding/preferences", json={})
    assert unauth.status_code == 401

    _register_and_login(client)

    status_before = client.get("/api/onboarding/status").get_json()
    assert status_before["authenticated"] is True
    assert status_before["needs_onboarding"] is True

    # Simpan preferensi valid
    save = client.post(
        "/api/onboarding/preferences",
        json={
            "age": 21,
            "city": "BANDUNG",
            "favorite_genres": ["Sci-Fi", "Thriller"],
            "liked_movie_ids": ["interstellar", "inception", "parasite"],
        },
    )
    assert save.status_code == 200
    assert save.get_json()["ok"] is True

    status_after = client.get("/api/onboarding/status").get_json()
    assert status_after["needs_onboarding"] is False
    assert status_after["city"] == "BANDUNG"

    # API recommendations mengembalikan hasil personalisasi
    recs = client.get("/api/recommendations?limit=5").get_json()
    assert recs["ok"] is True
    assert recs["personalized"] is True
    assert recs["city"] == "BANDUNG"
    assert len(recs["recommendations"]) == 5

    # /home menampilkan rak Rekomendasi Untukmu dengan % Cocok & tombol Ubah Selera
    home_html = client.get("/home").get_data(as_text=True)
    assert "Rekomendasi Untukmu" in home_html
    assert "% Cocok" in home_html
    assert "Ubah Selera" in home_html
    assert 'data-user-city="BANDUNG"' in home_html

    # Detail film baru dari TMDB (mis. Interstellar) & API jadwalnya bekerja
    detail = client.get("/movie/interstellar")
    assert detail.status_code == 200
    detail_html = detail.get_data(as_text=True)
    assert "Interstellar" in detail_html
    assert "Ciwalk XXI" in detail_html

    sched_api = client.get("/api/movies/interstellar/schedules?date=2026-11-14&city=BANDUNG")
    assert sched_api.status_code == 200
    assert len(sched_api.get_json()["schedules"]) == 3


def test_onboarding_skip_flow(client):
    _register_and_login(client, email="skipper@example.com")
    res = client.post("/api/onboarding/skip", json={})
    assert res.status_code == 200
    assert res.get_json()["ok"] is True

    st = client.get("/api/onboarding/status").get_json()
    assert st["needs_onboarding"] is False
    assert st["has_preferences"] is False


def test_env_is_gitignored_and_no_secret_in_code():
    proc = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0
    assert ".env" in proc.stdout

    sync_src = (ROOT / "scripts" / "sync_movies_api.py").read_text(encoding="utf-8")
    assert "9a59e6f232b0d1fa5749f0982f87c8bd" not in sync_src
    assert "470a2556" not in sync_src
