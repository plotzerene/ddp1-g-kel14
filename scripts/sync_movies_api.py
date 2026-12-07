#!/usr/bin/env python3
"""sync_movies_api.py: tarik 50-60 film beragam dari TMDB API v3 + perkaya rating dari OMDb API.

Menyimpan cache lokal ke app/data/movies_catalog.json agar runtime aplikasi dan pytest
berjalan cepat (0 latency, tanpa menembak jaringan).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
BASELINE_CATALOG_PATH = ROOT / "movies_catalog.json"
OUTPUT_CATALOG_PATH = ROOT / "app" / "data" / "movies_catalog.json"

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_POSTER_PREFIX = "https://image.tmdb.org/t/p/w500"
TMDB_BACKDROP_PREFIX = "https://image.tmdb.org/t/p/w1280"
OMDB_BASE_URL = "https://www.omdbapi.com/"

# TMDB ID untuk memperkaya 12 film baseline (jika tersedia di TMDB)
BASELINE_TMDB_IDS: dict[str, int] = {
    "jatuh-cinta-seperti-di-film-film": 1152014,
    "boboiboy-the-movie": 384626,
    "la-la-land": 313369,
    "avengers-endgame": 299534,
    "how-to-lose-a-guy-in-10-days": 9919,
    "the-nun": 439079,
    "the-hunger-games": 70160,
    "spiderman-no-way-home": 634649,
    "zootopia-2": 1084242,
}

# 48 film kurasi beragam: Klasik/Jadul, Sci-Fi, Thriller, Romcom/Drama, Horor, Animasi, Indonesia Populer
CURATED_TMDB_IDS: tuple[int, ...] = (
    # Klasik / Jadul Ikonik
    238,      # The Godfather (1972)
    278,      # The Shawshank Redemption (1994)
    680,      # Pulp Fiction (1994)
    550,      # Fight Club (1999)
    105,      # Back to the Future (1985)
    329,      # Jurassic Park (1993)
    597,      # Titanic (1997)
    603,      # The Matrix (1999)
    13,       # Forrest Gump (1994)
    37165,    # The Truman Show (1998)
    129,      # Spirited Away (2001)
    489,      # Good Will Hunting (1997)
    # Sci-Fi
    157336,   # Interstellar (2014)
    27205,    # Inception (2010)
    438631,   # Dune (2021)
    693134,   # Dune: Part Two (2024)
    335984,   # Blade Runner 2049 (2017)
    329865,   # Arrival (2016)
    545611,   # Everything Everywhere All at Once (2022)
    286217,   # The Martian (2015)
    # Thriller / Crime / Drama Intens
    496243,   # Parasite (2019)
    807,      # Se7en (1995)
    11324,    # Shutter Island (2010)
    872585,   # Oppenheimer (2023)
    546554,   # Knives Out (2019)
    155,      # The Dark Knight (2008)
    475557,   # Joker (2019)
    244786,   # Whiplash (2014)
    210577,   # Gone Girl (2014)
    # Romance / Comedy / Drama
    666277,   # Past Lives (2023)
    19913,    # (500) Days of Summer (2009)
    38,       # Eternal Sunshine of the Spotless Mind (2004)
    509,      # Notting Hill (1999)
    455207,   # Crazy Rich Asians (2018)
    122906,   # About Time (2013)
    # Horror
    419430,   # Get Out (2017)
    447332,   # A Quiet Place (2018)
    493922,   # Hereditary (2018)
    138843,   # The Conjuring (2013)
    396535,   # Train to Busan (2016)
    # Animation
    324857,   # Spider-Man: Into the Spider-Verse (2018)
    354912,   # Coco (2017)
    372058,   # Your Name (2016)
    1022789,  # Inside Out 2 (2024)
    10681,    # WALL-E (2008)
    14160,    # Up (2009)
    # Film Indonesia Populer
    476161,   # Pengabdi Setan (2017)
    1151039,  # Agak Laen (2024)
    662708,   # KKN di Desa Penari (2022)
    937013,   # Mencuri Raden Saleh (2022)
    42033,    # Laskar Pelangi (2008)
    21401,    # Ada Apa dengan Cinta? (2002)
    1042158,  # 13 Bom di Jakarta (2023)
    965481,   # Ngeri-Ngeri Sedap (2022)
)

TMDB_GENRE_NORMALIZE: dict[str, str] = {
    "Science Fiction": "Sci-Fi",
    "Music": "Musical",
    "Family": "Animation",
}


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned or "film"


def clean_text(text: str | None) -> str:
    """Pastikan tidak ada double hyphen '--' yang melanggar test_new_movies."""
    if not text:
        return ""
    return re.sub(r"\s*--\s*", " - ", str(text)).strip()


def map_age_rating(raw: str | None) -> str:
    if not raw:
        return "13+"
    val = str(raw).strip().upper()
    if val in ("G", "TV-G", "SU", "ALL", "U", "PG", "TV-Y", "TV-Y7"):
        return "SU"
    if val in ("PG-13", "TV-PG", "TV-14", "12", "12A", "13", "13+", "R13+"):
        return "13+"
    if val in ("R", "TV-MA", "15", "16", "17", "17+", "D17+", "M", "MA15+"):
        return "17+"
    if val in ("NC-17", "18", "18+", "21", "21+", "D21+"):
        return "21+"
    return "13+"


def extract_tmdb_certification(release_dates: dict[str, Any] | None) -> str | None:
    if not isinstance(release_dates, dict):
        return None
    results = release_dates.get("results") or []
    for country in ("ID", "US", "GB"):
        for item in results:
            if item.get("iso_3166_1") == country:
                for rd in item.get("release_dates") or []:
                    cert = (rd.get("certification") or "").strip()
                    if cert:
                        return cert
    return None


def extract_youtube_trailer(videos: dict[str, Any] | None) -> str:
    if not isinstance(videos, dict):
        return ""
    results = videos.get("results") or []
    for preferred in ("Trailer", "Teaser"):
        for v in results:
            if v.get("site") == "YouTube" and v.get("type") == preferred and v.get("key"):
                return str(v["key"])
    for v in results:
        if v.get("site") == "YouTube" and v.get("key"):
            return str(v["key"])
    return ""


def format_duration(runtime_minutes: int | None) -> str:
    if not runtime_minutes or runtime_minutes <= 0:
        return "115 Menit"
    return f"{int(runtime_minutes)} Menit"


def fetch_tmdb_movie(session: requests.Session, tmdb_id: int, headers: dict[str, str]) -> dict[str, Any] | None:
    url = f"{TMDB_BASE_URL}/movie/{tmdb_id}"
    params = {"append_to_response": "credits,keywords,external_ids,release_dates,videos"}
    try:
        resp = session.get(url, headers=headers, params=params, timeout=12)
        if resp.status_code != 200:
            print(f"  [TMDB WARN] id={tmdb_id} status={resp.status_code}")
            return None
        return resp.json()
    except requests.RequestException as exc:
        print(f"  [TMDB ERR] id={tmdb_id}: {exc}")
        return None


def fetch_omdb(session: requests.Session, imdb_id: str, omdb_key: str) -> dict[str, Any] | None:
    if not imdb_id or not omdb_key:
        return None
    try:
        resp = session.get(OMDB_BASE_URL, params={"i": imdb_id, "apikey": omdb_key}, timeout=8)
        if resp.status_code != 200:
            return None
        data = resp.json()
        if data.get("Response") != "True":
            return None
        return data
    except requests.RequestException:
        return None


def studios_for_movie(genres: list[str], year: int) -> list[str]:
    gset = set(genres)
    if gset & {"Sci-Fi", "Action", "Adventure"}:
        return ["xxi-regular", "xxi-imax", "xxi-premiere"]
    if year and year < 2005:
        return ["xxi-regular", "xxi-premiere"]
    return ["xxi-regular", "xxi-premiere", "xxi-imax"]


def main() -> int:
    load_dotenv(ROOT / ".env")
    tmdb_token = os.environ.get("TMDB_READ_ACCESS_TOKEN", "").strip()
    omdb_key = os.environ.get("OMDB_API_KEY", "").strip()
    if not tmdb_token:
        print("ERROR: TMDB_READ_ACCESS_TOKEN belum diatur di .env", file=sys.stderr)
        return 1

    headers = {
        "Authorization": f"Bearer {tmdb_token}",
        "Accept": "application/json",
    }
    session = requests.Session()

    baseline_data = json.loads(BASELINE_CATALOG_PATH.read_text(encoding="utf-8"))
    movies: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    omdb_ok = 0
    tmdb_fallback = 0

    print("1/2 Memperkaya 12 film baseline agar 0 regresi test lama...")
    for base in baseline_data.get("movies", []):
        entry = dict(base)
        slug = entry["id"]
        seen_ids.add(slug)
        tmdb_id = BASELINE_TMDB_IDS.get(slug)
        tmdb = fetch_tmdb_movie(session, tmdb_id, headers) if tmdb_id else None

        if tmdb:
            release_date = str(tmdb.get("release_date") or "")
            year = int(release_date[:4]) if len(release_date) >= 4 and release_date[:4].isdigit() else 2024
            credits = tmdb.get("credits") or {}
            director = next((c.get("name") for c in credits.get("crew") or [] if c.get("job") == "Director"), "")
            cast = [c.get("name") for c in (credits.get("cast") or [])[:5] if c.get("name")]
            keywords = [k.get("name") for k in (tmdb.get("keywords") or {}).get("keywords") or [] if k.get("name")]
            imdb_id = (tmdb.get("external_ids") or {}).get("imdb_id") or ""
            poster_path = tmdb.get("poster_path") or ""
            backdrop_path = tmdb.get("backdrop_path") or ""

            omdb = fetch_omdb(session, imdb_id, omdb_key)
            if omdb and omdb.get("imdbRating") not in (None, "", "N/A"):
                omdb_ok += 1
                entry["imdb_rating"] = float(omdb["imdbRating"])
                entry["imdb_votes"] = str(omdb.get("imdbVotes") or "")
                entry["rating_source"] = "omdb"
            else:
                tmdb_fallback += 1
                entry["imdb_rating"] = round(float(entry.get("rating") or tmdb.get("vote_average") or 7.5), 1)
                entry["imdb_votes"] = ""
                entry["rating_source"] = "tmdb_fallback"

            entry.update({
                "tmdb_id": tmdb_id,
                "imdb_id": imdb_id,
                "release_date": release_date,
                "year": year,
                "runtime_minutes": int(tmdb.get("runtime") or 115),
                "director": clean_text(director),
                "cast": [clean_text(a) for a in cast],
                "keywords": [clean_text(k) for k in keywords[:12]],
                "poster_url": f"{TMDB_POSTER_PREFIX}{poster_path}" if poster_path else "",
                "backdrop_url": f"{TMDB_BACKDROP_PREFIX}{backdrop_path}" if backdrop_path else "",
            })
        else:
            tmdb_fallback += 1
            entry.setdefault("year", 2024)
            entry.setdefault("imdb_rating", float(entry.get("rating") or 7.5))
            entry.setdefault("imdb_votes", "")
            entry.setdefault("rating_source", "baseline")
            entry.setdefault("director", "")
            entry.setdefault("cast", [])
            entry.setdefault("keywords", [])
            entry.setdefault("poster_url", "")
            entry.setdefault("backdrop_url", "")

        movies.append(entry)

    print(f"2/2 Menarik {len(CURATED_TMDB_IDS)} film kurasi beragam dari TMDB + OMDb...")
    for idx, tmdb_id in enumerate(CURATED_TMDB_IDS, start=1):
        tmdb = fetch_tmdb_movie(session, tmdb_id, headers)
        if not tmdb:
            continue
        poster_path = tmdb.get("poster_path") or ""
        if not poster_path:
            continue

        title = clean_text(tmdb.get("title") or tmdb.get("original_title") or "")
        slug = slugify(title)
        if slug in seen_ids:
            continue
        seen_ids.add(slug)

        release_date = str(tmdb.get("release_date") or "")
        year = int(release_date[:4]) if len(release_date) >= 4 and release_date[:4].isdigit() else 2020
        raw_genres = [g.get("name") for g in tmdb.get("genres") or [] if g.get("name")]
        genres: list[str] = []
        for g in raw_genres:
            norm = TMDB_GENRE_NORMALIZE.get(g, g)
            if norm not in genres:
                genres.append(norm)
        if not genres:
            genres = ["Drama"]

        credits = tmdb.get("credits") or {}
        director = next((c.get("name") for c in credits.get("crew") or [] if c.get("job") == "Director"), "Sutradara Resmi")
        cast = [clean_text(c.get("name")) for c in (credits.get("cast") or [])[:5] if c.get("name")]
        keywords = [clean_text(k.get("name")) for k in (tmdb.get("keywords") or {}).get("keywords") or [] if k.get("name")][:12]
        imdb_id = (tmdb.get("external_ids") or {}).get("imdb_id") or ""
        backdrop_path = tmdb.get("backdrop_path") or ""
        runtime = int(tmdb.get("runtime") or 115)
        embed_id = extract_youtube_trailer(tmdb.get("videos"))

        omdb = fetch_omdb(session, imdb_id, omdb_key)
        if omdb and omdb.get("imdbRating") not in (None, "", "N/A"):
            omdb_ok += 1
            imdb_rating = float(omdb["imdbRating"])
            imdb_votes = str(omdb.get("imdbVotes") or "")
            age_rating = map_age_rating(omdb.get("Rated"))
            rating_source = "omdb"
        else:
            tmdb_fallback += 1
            imdb_rating = round(float(tmdb.get("vote_average") or 7.5), 1)
            imdb_votes = ""
            age_rating = map_age_rating(extract_tmdb_certification(tmdb.get("release_dates")))
            rating_source = "tmdb_fallback"

        is_classic = year < 2005
        status_badge = "Sedang Tayang (Special Classic Screening)" if is_classic else "Sedang Tayang"

        movies.append({
            "id": slug,
            "tmdb_id": tmdb_id,
            "imdb_id": imdb_id,
            "title": title,
            "tagline": clean_text(tmdb.get("tagline")) or f"Tayang di Cinema XXI · {year}",
            "synopsis": clean_text(tmdb.get("overview")) or f"Film {title} ({year}) karya {director}.",
            "rating": imdb_rating,
            "imdb_rating": imdb_rating,
            "imdb_votes": imdb_votes,
            "rating_source": rating_source,
            "year": year,
            "release_date": release_date,
            "runtime_minutes": runtime,
            "duration": format_duration(runtime),
            "age_rating": age_rating,
            "genres": genres[:3],
            "director": clean_text(director),
            "cast": cast,
            "keywords": keywords,
            "status": "now_playing",
            "status_badge": status_badge,
            "poster_url": f"{TMDB_POSTER_PREFIX}{poster_path}",
            "backdrop_url": f"{TMDB_BACKDROP_PREFIX}{backdrop_path}" if backdrop_path else "",
            "embed_id": embed_id,
            "studios": studios_for_movie(genres, year),
            "origin": ", ".join(c.get("name", "") for c in (tmdb.get("production_countries") or [])[:2]) or "Internasional",
            "studio_name": ", ".join(c.get("name", "") for c in (tmdb.get("production_companies") or [])[:2]) or "Studio Produksi Resmi",
        })

        if idx % 15 == 0:
            print(f"  ... {idx}/{len(CURATED_TMDB_IDS)} selesai")

    OUTPUT_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "catalog_source": "tmdb_omdb_hybrid",
        "synced_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_movies": len(movies),
        "omdb_enriched": omdb_ok,
        "tmdb_fallback": tmdb_fallback,
        "movies": movies,
    }
    OUTPUT_CATALOG_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SELESAI: {len(movies)} film tersimpan di {OUTPUT_CATALOG_PATH}")
    print(f"Ringkasan enrichment: OMDb={omdb_ok}, TMDB/Baseline fallback={tmdb_fallback}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
