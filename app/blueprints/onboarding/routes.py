"""routes.py (onboarding): /onboarding, /api/onboarding/*, dan /api/recommendations."""
from __future__ import annotations

import random
from typing import Any

from flask import Blueprint, jsonify, render_template, request, session

from app.shared_state import current_user
from engines.catalog_engine import catalog_by_id, load_catalog, resolve_poster_url
from engines.cinema_schedule_engine import XXI_CITIES, cinemas_by_city
from engines.preferences_store import (
    delete_preferences,
    get_onboarding_state,
    get_preferences,
    save_preferences,
    skip_onboarding,
)
from engines.recommender_engine import recommend_movies

onboarding_bp = Blueprint("onboarding", __name__)

GUEST_ONBOARDING_SESSION_KEY = "guest_onboarding_v1"

ONBOARDING_GENRES: tuple[str, ...] = (
    "Sci-Fi",
    "Action",
    "Thriller",
    "Drama",
    "Romance",
    "Comedy",
    "Horror",
    "Animation",
    "Adventure",
    "Crime",
    "Fantasy",
    "Musical",
)

CITY_DESCRIPTIONS: dict[str, str] = {
    "JABODETABEK": "Jakarta · Depok · Tangerang · BSD",
    "BANDUNG": "Cihampelas · Gatot Subroto · Sukajadi",
    "SURABAYA": "Tunjungan · Pakuwon · Ciputra World",
    "MALANG": "Araya · Dieng · Klojen",
    "YOGYAKARTA": "Ambarrukmo · Urip Sumoharjo",
    "MAKASSAR": "Panakkukang · Metro Tanjung Bunga",
}


def resolve_user_onboarding() -> tuple[str, dict[str, Any] | None]:
    """Resolusi state onboarding ('unset'|'skipped'|'completed') + preferensi.

    - User login (akun baru, lama, SSO UI): baca dari SQLite; jika ada preferensi Guest di session
      dan DB masih kosong, sinkronkan otomatis ke DB lalu bersihkan session.
    - Guest: baca dari session Flask.
    """
    user = current_user()
    guest_blob = session.get(GUEST_ONBOARDING_SESSION_KEY)

    if user:
        uid = user.get("user_id") or user.get("id")
        db_prefs = get_preferences(uid)
        if db_prefs is None and isinstance(guest_blob, dict):
            g_state = guest_blob.get("state")
            g_prefs = guest_blob.get("prefs") or {}
            if g_state == "completed" and (g_prefs.get("liked_movie_ids") or g_prefs.get("favorite_genres")):
                db_prefs = save_preferences(
                    uid,
                    age=g_prefs.get("age"),
                    city=str(g_prefs.get("city") or "JABODETABEK"),
                    favorite_genres=list(g_prefs.get("favorite_genres") or []),
                    liked_movie_ids=list(g_prefs.get("liked_movie_ids") or []),
                    onboarding_skipped=0,
                )
            elif g_state == "skipped":
                db_prefs = skip_onboarding(uid)
            session.pop(GUEST_ONBOARDING_SESSION_KEY, None)
        return get_onboarding_state(db_prefs), db_prefs

    if isinstance(guest_blob, dict):
        g_state = str(guest_blob.get("state") or "unset")
        g_prefs = guest_blob.get("prefs")
        if g_state in ("skipped", "completed"):
            return g_state, g_prefs if isinstance(g_prefs, dict) else None
    return "unset", None


def _wall_movies_pool(
    *,
    preferred_genres: list[str] | None = None,
    limit: int = 32,
    shuffle_seed: int | None = None,
    exclude_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Pilih 24-36 film beragam dari katalog API untuk Langkah 3 Onboarding."""
    catalog = load_catalog()
    pref_set = {g.strip().lower() for g in (preferred_genres or []) if g.strip()}
    excluded = exclude_ids or set()

    candidates: list[tuple[int, float, dict[str, Any]]] = []
    for movie in catalog:
        mid = movie.get("id")
        if not mid or mid in excluded:
            continue
        poster = resolve_poster_url(movie)
        if not poster or "poster_fallback" in poster:
            continue
        m_genres = list(movie.get("genres") or [])
        overlap = sum(1 for g in m_genres if g.lower() in pref_set)
        # Prioritaskan pool 'catalog' & 'now_playing' agar kaya tanpa membocorkan coming_soon dulu
        pool_bonus = 2 if movie.get("status") in ("catalog", "now_playing") else 0
        score = overlap * 10 + pool_bonus
        popularity = float(movie.get("popularity") or movie.get("imdb_rating") or 7.0)
        candidates.append((
            score,
            popularity,
            {
                "id": mid,
                "title": movie["title"],
                "year": movie.get("year") or 2026,
                "imdb_rating": round(float(movie.get("imdb_rating") or movie.get("rating") or 7.5), 1),
                "genres": m_genres[:2],
                "age_rating": movie.get("age_rating") or "R13+",
                "poster_url": poster,
            },
        ))

    if shuffle_seed is not None:
        rng = random.Random(shuffle_seed)
        # Acak dalam kelompok relevansi agar tetap relevan dengan genre user
        high = [c[2] for c in candidates if c[0] >= 10]
        rest = [c[2] for c in candidates if c[0] < 10]
        rng.shuffle(high)
        rng.shuffle(rest)
        ordered = high + rest
    else:
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        ordered = [c[2] for c in candidates]

    return ordered[: max(24, min(36, limit))]


def reset_user_onboarding() -> None:
    """Hapus preferensi onboarding user aktif (SQLite + session) untuk demo reset."""
    user = current_user()
    if user:
        uid = user.get("user_id") or user.get("id")
        delete_preferences(uid)
    session.pop(GUEST_ONBOARDING_SESSION_KEY, None)
    session.pop("selected_city", None)
    session.modified = True


@onboarding_bp.get("/onboarding")
def onboarding_page():
    if request.args.get("demo_reset") == "1":
        reset_user_onboarding()
    _, prefs = resolve_user_onboarding()
    grouped = cinemas_by_city()
    cities = [
        {
            "code": code,
            "desc": CITY_DESCRIPTIONS.get(code, ""),
            "count": len(grouped.get(code, [])),
        }
        for code in XXI_CITIES
    ]
    saved_genres = (prefs.get("favorite_genres") or []) if prefs else []
    return render_template(
        "onboarding/index.html",
        cities=cities,
        genres=ONBOARDING_GENRES,
        wall_movies=_wall_movies_pool(preferred_genres=saved_genres, limit=32),
        existing_prefs=prefs,
    )


@onboarding_bp.get("/api/onboarding/movies")
def api_onboarding_movies():
    raw_genres = request.args.get("genres", "")
    genres = [g.strip() for g in raw_genres.split(",") if g.strip()]
    seed = request.args.get("seed", type=int)
    limit = min(36, max(24, request.args.get("limit", default=32, type=int)))
    movies = _wall_movies_pool(preferred_genres=genres, limit=limit, shuffle_seed=seed)
    return jsonify(ok=True, count=len(movies), movies=movies)


@onboarding_bp.get("/api/onboarding/status")
def api_onboarding_status():
    user = current_user()
    state, prefs = resolve_user_onboarding()
    return jsonify(
        authenticated=bool(user),
        state=state,
        needs_onboarding=(state == "unset"),
        has_preferences=(state == "completed"),
        city=prefs.get("city") if prefs else None,
    )


@onboarding_bp.post("/api/onboarding/preferences")
def api_save_preferences():
    data = request.get_json(silent=True) or {}
    raw_age = data.get("age")
    if isinstance(raw_age, bool) or raw_age is None or str(raw_age).strip() == "":
        return jsonify(ok=False, error="Umur harus berupa angka antara 10 sampai 99."), 400
    try:
        age = int(raw_age)
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Umur harus berupa angka antara 10 sampai 99."), 400
    if not 10 <= age <= 99:
        return jsonify(ok=False, error="Umur harus berada di rentang 10 sampai 99 tahun."), 400

    city = str(data.get("city") or "").strip().upper()
    if city not in XXI_CITIES:
        return jsonify(ok=False, error="Pilih kota Cinema XXI yang tersedia."), 400

    raw_genres = data.get("favorite_genres") or []
    if not isinstance(raw_genres, list):
        return jsonify(ok=False, error="Format genre favorit tidak valid."), 400
    favorite_genres = [str(g).strip() for g in raw_genres if str(g).strip()][:5]
    if not favorite_genres:
        return jsonify(ok=False, error="Pilih minimal 1 genre favorit."), 400

    raw_movies = data.get("liked_movie_ids") or []
    if not isinstance(raw_movies, list):
        return jsonify(ok=False, error="Format film favorit tidak valid."), 400
    valid_ids = catalog_by_id()
    seen_ids: set[str] = set()
    liked_movie_ids: list[str] = []
    for mid in raw_movies:
        clean_id = str(mid).strip()
        if clean_id in valid_ids and clean_id not in seen_ids:
            seen_ids.add(clean_id)
            liked_movie_ids.append(clean_id)
            if len(liked_movie_ids) >= 5:
                break
    if len(liked_movie_ids) < 3:
        return jsonify(ok=False, error="Pilih minimal 3 film favorit dulu."), 400

    user = current_user()
    if user:
        uid = user.get("user_id") or user.get("id")
        prefs = save_preferences(
            uid,
            age=age,
            city=city,
            favorite_genres=favorite_genres,
            liked_movie_ids=liked_movie_ids,
            onboarding_skipped=0,
        )
        session.pop(GUEST_ONBOARDING_SESSION_KEY, None)
        return jsonify(ok=True, state="completed", preferences=prefs, redirect="/home"), 200

    guest_prefs = {
        "age": age,
        "city": city,
        "favorite_genres": favorite_genres,
        "liked_movie_ids": liked_movie_ids,
        "onboarding_skipped": False,
    }
    session[GUEST_ONBOARDING_SESSION_KEY] = {"state": "completed", "prefs": guest_prefs}
    session.modified = True
    return jsonify(ok=True, state="completed", preferences=guest_prefs, redirect="/home"), 200


@onboarding_bp.post("/api/onboarding/skip")
def api_skip_onboarding():
    user = current_user()
    if user:
        uid = user.get("user_id") or user.get("id")
        skip_onboarding(uid)
        session.pop(GUEST_ONBOARDING_SESSION_KEY, None)
    else:
        existing = session.get(GUEST_ONBOARDING_SESSION_KEY) or {}
        session[GUEST_ONBOARDING_SESSION_KEY] = {
            "state": "skipped",
            "prefs": existing.get("prefs"),
        }
        session.modified = True
    return jsonify(ok=True, state="skipped", redirect="/home"), 200


@onboarding_bp.post("/api/onboarding/reset")
def api_reset_onboarding():
    reset_user_onboarding()
    return jsonify(ok=True, state="unset", redirect="/onboarding"), 200


@onboarding_bp.post("/api/city")
def api_set_city():
    data = request.get_json(silent=True) or {}
    city = str(data.get("city") or "").strip().upper()
    if city not in XXI_CITIES:
        return jsonify(ok=False, error="Kota tidak tersedia."), 400
    session["selected_city"] = city
    session.modified = True
    user = current_user()
    if user:
        uid = user.get("user_id") or user.get("id")
        existing = get_preferences(uid)
        if existing:
            save_preferences(
                uid,
                age=existing.get("age"),
                city=city,
                favorite_genres=list(existing.get("favorite_genres") or []),
                liked_movie_ids=list(existing.get("liked_movie_ids") or []),
                onboarding_skipped=1 if existing.get("onboarding_skipped") else 0,
            )
    else:
        guest_blob = session.get(GUEST_ONBOARDING_SESSION_KEY)
        if isinstance(guest_blob, dict) and isinstance(guest_blob.get("prefs"), dict):
            guest_blob["prefs"]["city"] = city
            session[GUEST_ONBOARDING_SESSION_KEY] = guest_blob
            session.modified = True
    return jsonify(ok=True, city=city), 200


@onboarding_bp.get("/api/recommendations")
def api_recommendations():
    limit = min(20, max(1, request.args.get("limit", default=8, type=int)))
    state, prefs = resolve_user_onboarding()

    if state == "completed" and prefs:
        recs = recommend_movies(
            liked_movie_ids=prefs.get("liked_movie_ids"),
            favorite_genres=prefs.get("favorite_genres"),
            age=prefs.get("age"),
            limit=limit,
        )
        return jsonify(
            ok=True,
            state=state,
            personalized=True,
            city=prefs.get("city"),
            recommendations=recs,
        )

    fallback_recs = recommend_movies(liked_movie_ids=[], favorite_genres=[], age=None, limit=limit)
    return jsonify(
        ok=True,
        state=state,
        personalized=False,
        city=prefs.get("city") if prefs else None,
        recommendations=fallback_recs,
    )
