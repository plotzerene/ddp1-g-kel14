"""catalog_engine.py: pemuat katalog film lokal (app/data/movies_catalog.json) dengan cache mtime."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.assets_sync import asset_url

ROOT = Path(__file__).resolve().parents[1]
PRIMARY_CATALOG_PATH = ROOT / "app" / "data" / "movies_catalog.json"
FALLBACK_CATALOG_PATH = ROOT / "movies_catalog.json"

_CACHE: dict[str, Any] = {"path": None, "mtime": None, "movies": [], "by_id": {}}


def active_catalog_path() -> Path:
    return PRIMARY_CATALOG_PATH if PRIMARY_CATALOG_PATH.is_file() else FALLBACK_CATALOG_PATH


def load_catalog() -> list[dict[str, Any]]:
    path = active_catalog_path()
    mtime = path.stat().st_mtime if path.is_file() else None
    if _CACHE["path"] == path and _CACHE["mtime"] == mtime and _CACHE["movies"]:
        return _CACHE["movies"]

    raw = json.loads(path.read_text(encoding="utf-8"))
    movies = list(raw.get("movies", []))
    _CACHE["path"] = path
    _CACHE["mtime"] = mtime
    _CACHE["movies"] = movies
    _CACHE["by_id"] = {m["id"]: m for m in movies if m.get("id")}
    return movies


def catalog_by_id() -> dict[str, dict[str, Any]]:
    load_catalog()
    return _CACHE["by_id"]


def get_movie(slug: str | None) -> dict[str, Any] | None:
    if not slug:
        return None
    return catalog_by_id().get(slug)


def movies_by_status(status: str) -> list[dict[str, Any]]:
    return [m for m in load_catalog() if m.get("status") == status]


def all_genres() -> list[str]:
    counts: dict[str, int] = {}
    for movie in load_catalog():
        for genre in movie.get("genres") or []:
            counts[genre] = counts.get(genre, 0) + 1
    return [g for g, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]


def resolve_poster_url(movie: dict[str, Any], fallback_url: str = "/static/images/posters/poster_fallback.svg") -> str:
    """Utamakan poster HD TMDB resmi, lalu poster lokal bila tersedia."""
    tmdb_url = str(movie.get("poster_url") or "").strip()
    if tmdb_url.startswith("http"):
        return tmdb_url
    poster_file = str(movie.get("poster_file") or "").strip()
    if poster_file:
        rel = poster_file
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        elif rel.startswith("reference_assets/"):
            rel = rel[len("reference_assets/"):]
            from app.assets_sync import normalize_name
            parts = Path(rel)
            rel = f"{parts.parent.as_posix()}/{normalize_name(parts.name)}"
        local_url = asset_url(rel)
        if local_url:
            return local_url
    return fallback_url


def display_rating(movie: dict[str, Any] | None) -> float | None:
    """Kembalikan rating tampilan (> 0) untuk film tayang, atau None untuk coming_soon / tidak valid."""
    if not isinstance(movie, dict):
        return None
    if str(movie.get("status") or "").strip().lower() == "coming_soon":
        return None
    raw = movie.get("imdb_rating")
    if raw is None or raw == "":
        raw = movie.get("rating")
    if raw is None:
        return None
    if isinstance(raw, str):
        cleaned = raw.strip().upper()
        if not cleaned or cleaned in ("N/A", "NONE", "NULL", "-"):
            return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    return round(val, 1)
