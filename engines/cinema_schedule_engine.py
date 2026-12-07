"""cinema_schedule_engine.py: dataset bioskop Cinema XXI asli & generator jadwal deterministik."""
from __future__ import annotations

import hashlib
import json
import random
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.shared_state import DEFAULT_VENUE_PRICES, price_for_film_venue

XXI_CINEMAS_PATH = Path(__file__).resolve().parents[1] / "app" / "data" / "xxi_cinemas.json"

XXI_CITIES: tuple[str, ...] = (
    "JABODETABEK",
    "BANDUNG",
    "SURABAYA",
    "MALANG",
    "YOGYAKARTA",
    "MAKASSAR",
)

STUDIO_META: dict[str, dict[str, Any]] = {
    "xxi-regular": {
        "type": "Regular 2D",
        "rooms": ("Studio 1", "Studio 2", "Studio 3", "Studio 4", "Studio 5"),
        "audio": "Dolby 7.1",
        "vip": False,
    },
    "xxi-imax": {
        "type": "IMAX",
        "rooms": ("IMAX Hall",),
        "audio": "12-Ch Laser Audio",
        "vip": False,
    },
    "xxi-premiere": {
        "type": "The Premiere",
        "rooms": ("Premiere Suite 1", "Premiere Suite 2"),
        "audio": "Dolby Atmos · Recliner",
        "vip": True,
    },
    "xxi-4dx": {
        "type": "4DX Motion",
        "rooms": ("4DX Hall",),
        "audio": "Kursi Gerak · Dolby Atmos",
        "vip": False,
    },
}

SHOWTIME_SLOTS: tuple[str, ...] = (
    "11:45",
    "12:15",
    "13:00",
    "14:05",
    "14:40",
    "15:30",
    "16:15",
    "17:10",
    "18:20",
    "19:35",
    "20:15",
    "21:00",
    "21:45",
)


@lru_cache(maxsize=1)
def load_xxi_cinemas() -> list[dict[str, Any]]:
    data = json.loads(XXI_CINEMAS_PATH.read_text(encoding="utf-8"))
    return list(data.get("cinemas", []))


def cinemas_by_city() -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {city: [] for city in XXI_CITIES}
    for cinema in load_xxi_cinemas():
        city = str(cinema.get("city_group", "JABODETABEK")).upper()
        grouped.setdefault(city, []).append(cinema)
    return grouped


def _seed_rng(movie_slug: str, cinema_id: str, date_str: str) -> random.Random:
    digest = hashlib.sha256(f"{movie_slug}|{cinema_id}|{date_str}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def generate_cinema_schedules(
    movie_slug: str,
    date_str: str,
    *,
    allowed_venues: tuple[str, ...] | list[str] | None = None,
    city_group: str | None = None,
    format_labels: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Bangun jadwal tayang XXI deterministik berdasarkan hash(movie_slug + cinema_id + date)."""
    allowed = tuple(allowed_venues) if allowed_venues else ("xxi-regular", "xxi-imax", "xxi-premiere")
    labels = format_labels or {}
    target_city = city_group.strip().upper() if city_group else None
    schedules: list[dict[str, Any]] = []

    for cinema in load_xxi_cinemas():
        if target_city and target_city != "ALL" and cinema.get("city_group") != target_city:
            continue

        supported = [v for v in cinema.get("supported_studios", ["xxi-regular"]) if v in allowed]
        if not supported:
            continue

        rng = _seed_rng(movie_slug, cinema["id"], date_str)
        # Pilih kombinasi studio deterministik: pastikan studio utama tetap muncul dan variasi tetap realistis
        if len(supported) <= 2:
            chosen_venues = list(supported)
        else:
            count = rng.choice([2, 3])
            chosen_venues = [supported[0]] + rng.sample(supported[1:], k=min(count - 1, len(supported) - 1))

        studios: list[dict[str, Any]] = []
        for vid in chosen_venues:
            meta = STUDIO_META.get(vid, STUDIO_META["xxi-regular"])
            price = price_for_film_venue(movie_slug, vid, DEFAULT_VENUE_PRICES.get(vid, 50_000))
            label = labels.get(vid, meta["type"])
            audio = "Dolby Atmos" if "Dolby Atmos" in label else meta["audio"]
            room = rng.choice(meta["rooms"])

            slot_count = 3 if vid in ("xxi-premiere", "xxi-4dx") else rng.choice([4, 5])
            times = sorted(rng.sample(SHOWTIME_SLOTS, k=min(slot_count, len(SHOWTIME_SLOTS))))
            limited_time = times[-2] if (len(times) >= 3 and rng.random() < 0.35) else ""

            studios.append({
                "venue_id": vid,
                "type": label,
                "room": room,
                "audio": audio,
                "price": price,
                "vip": bool(meta["vip"]),
                "times": times,
                "limited_time": limited_time,
            })

        schedules.append({
            "id": cinema["id"],
            "name": cinema["name"],
            "city_group": cinema["city_group"],
            "city": cinema["city"],
            "address": cinema["address"],
            "distance": cinema.get("distance", ""),
            "formats_label": " • ".join(st["type"] for st in studios),
            "studios": studios,
        })

    return schedules
