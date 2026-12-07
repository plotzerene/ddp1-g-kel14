"""routes.py (onboarding): /onboarding, /api/onboarding/*, dan /api/recommendations."""
from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request

from app.shared_state import current_user
from engines.catalog_engine import catalog_by_id, load_catalog, resolve_poster_url
from engines.cinema_schedule_engine import XXI_CITIES, cinemas_by_city
from engines.preferences_store import (
    get_preferences,
    needs_onboarding,
    save_preferences,
    skip_onboarding,
)
from engines.recommender_engine import recommend_movies

onboarding_bp = Blueprint("onboarding", __name__)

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


def _curated_wall_movies(limit: int = 28) -> list[dict]:
    """Pilih 24-30 film beragam dengan poster valid untuk dinding museum 2.5D."""
    catalog = load_catalog()
    picked: list[dict] = []
    # Prioritaskan film TMDB dengan poster HD yang kaya warna & genre beragam
    for movie in catalog:
        poster = resolve_poster_url(movie)
        if not poster or "poster_fallback" in poster:
            continue
        if movie.get("tmdb_id") or movie.get("poster_url"):
            picked.append({
                "id": movie["id"],
                "title": movie["title"],
                "year": movie.get("year") or 2024,
                "imdb_rating": round(float(movie.get("imdb_rating") or movie.get("rating") or 7.5), 1),
                "genres": list(movie.get("genres") or [])[:2],
                "age_rating": movie.get("age_rating") or "13+",
                "poster_url": poster,
            })
    # Utamakan film kurasi TMDB terlebih dulu agar ragam klasik/sci-fi/thriller/Indonesia menonjol
    tmdb_first = [m for m in picked if m["poster_url"].startswith("http")]
    local_rest = [m for m in picked if not m["poster_url"].startswith("http")]
    return (tmdb_first + local_rest)[:limit]


@onboarding_bp.get("/onboarding")
def onboarding_page():
    user = current_user()
    prefs = get_preferences(user.get("user_id") or user.get("id")) if user else None
    grouped = cinemas_by_city()
    cities = [
        {
            "code": code,
            "desc": CITY_DESCRIPTIONS.get(code, ""),
            "count": len(grouped.get(code, [])),
        }
        for code in XXI_CITIES
    ]
    return render_template(
        "onboarding/index.html",
        cities=cities,
        genres=ONBOARDING_GENRES,
        wall_movies=_curated_wall_movies(28),
        existing_prefs=prefs,
    )


@onboarding_bp.get("/api/onboarding/status")
def api_onboarding_status():
    user = current_user()
    if not user:
        return jsonify(
            authenticated=False,
            needs_onboarding=False,
            has_preferences=False,
            city=None,
        )
    uid = user.get("user_id") or user.get("id")
    prefs = get_preferences(uid)
    return jsonify(
        authenticated=True,
        needs_onboarding=needs_onboarding(uid),
        has_preferences=bool(prefs and not prefs.get("onboarding_skipped")),
        city=prefs.get("city") if prefs else None,
    )


@onboarding_bp.post("/api/onboarding/preferences")
def api_save_preferences():
    user = current_user()
    if not user:
        return jsonify(ok=False, error="Silakan masuk terlebih dahulu untuk menyimpan preferensi."), 401

    data = request.get_json(silent=True) or {}
    try:
        age = int(data.get("age"))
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
    favorite_genres = [str(g).strip() for g in raw_genres if str(g).strip()][:6]
    if not favorite_genres:
        return jsonify(ok=False, error="Pilih minimal 1 genre favorit."), 400

    raw_movies = data.get("liked_movie_ids") or []
    if not isinstance(raw_movies, list):
        return jsonify(ok=False, error="Format film favorit tidak valid."), 400
    valid_ids = catalog_by_id()
    liked_movie_ids = [str(mid).strip() for mid in raw_movies if str(mid).strip() in valid_ids][:5]
    if len(liked_movie_ids) < 3:
        return jsonify(ok=False, error="Pilih minimal 3 film favorit di dinding film."), 400

    uid = user.get("user_id") or user.get("id")
    prefs = save_preferences(
        uid,
        age=age,
        city=city,
        favorite_genres=favorite_genres,
        liked_movie_ids=liked_movie_ids,
        onboarding_skipped=0,
    )
    return jsonify(ok=True, preferences=prefs, redirect="/home"), 200


@onboarding_bp.post("/api/onboarding/skip")
def api_skip_onboarding():
    user = current_user()
    if not user:
        return jsonify(ok=False, error="Silakan masuk terlebih dahulu."), 401
    uid = user.get("user_id") or user.get("id")
    skip_onboarding(uid)
    return jsonify(ok=True, redirect="/home"), 200


@onboarding_bp.get("/api/recommendations")
def api_recommendations():
    limit = min(20, max(1, request.args.get("limit", default=8, type=int)))
    user = current_user()
    uid = (user.get("user_id") or user.get("id")) if user else None
    prefs = get_preferences(uid) if uid is not None else None

    if prefs and not prefs.get("onboarding_skipped") and (prefs.get("liked_movie_ids") or prefs.get("favorite_genres")):
        recs = recommend_movies(
            liked_movie_ids=prefs.get("liked_movie_ids"),
            favorite_genres=prefs.get("favorite_genres"),
            age=prefs.get("age"),
            limit=limit,
        )
        return jsonify(
            ok=True,
            personalized=True,
            city=prefs.get("city"),
            recommendations=recs,
        )

    fallback_recs = recommend_movies(liked_movie_ids=[], favorite_genres=[], age=None, limit=limit)
    return jsonify(
        ok=True,
        personalized=False,
        city=prefs.get("city") if prefs else None,
        recommendations=fallback_recs,
    )
