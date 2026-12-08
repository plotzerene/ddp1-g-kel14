"""preferences_store.py: penyimpanan preferensi onboarding user (Supabase PostgreSQL + SQLite)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from engines.db import get_connection, init_db


def init_preferences_table(db_path: str | None = None) -> None:
    init_db(db_path)


def _row_to_dict(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    try:
        genres = json.loads(row["favorite_genres"] or "[]")
    except (TypeError, ValueError):
        genres = []
    try:
        liked = json.loads(row["liked_movie_ids"] or "[]")
    except (TypeError, ValueError):
        liked = []
    return {
        "user_id": int(row["user_id"]),
        "age": int(row["age"]) if row["age"] is not None else None,
        "city": str(row["city"] or "") or None,
        "favorite_genres": [str(g) for g in genres if g],
        "liked_movie_ids": [str(m) for m in liked if m],
        "onboarding_skipped": bool(row["onboarding_skipped"]),
        "updated_at": str(row["updated_at"]),
    }


def get_preferences(user_id: int | str | None, db_path: str | None = None) -> dict[str, Any] | None:
    if user_id is None:
        return None
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with get_connection(db_path) as db:
        row = db.fetchone(
            "SELECT user_id, age, city, favorite_genres, liked_movie_ids, onboarding_skipped, updated_at "
            "FROM user_preferences WHERE user_id = ?",
            (uid,),
        )
        return _row_to_dict(row)


def save_preferences(
    user_id: int | str,
    *,
    age: int | None,
    city: str,
    favorite_genres: list[str],
    liked_movie_ids: list[str],
    onboarding_skipped: int = 0,
    db_path: str | None = None,
) -> dict[str, Any]:
    uid = int(user_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    genres_json = json.dumps(list(favorite_genres), ensure_ascii=False)
    liked_json = json.dumps(list(liked_movie_ids), ensure_ascii=False)

    with get_connection(db_path) as db:
        db.execute(
            """
            INSERT INTO user_preferences (user_id, age, city, favorite_genres, liked_movie_ids, onboarding_skipped, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                age = EXCLUDED.age,
                city = EXCLUDED.city,
                favorite_genres = EXCLUDED.favorite_genres,
                liked_movie_ids = EXCLUDED.liked_movie_ids,
                onboarding_skipped = EXCLUDED.onboarding_skipped,
                updated_at = EXCLUDED.updated_at
            """,
            (uid, age, city.strip().upper(), genres_json, liked_json, int(onboarding_skipped), now_iso),
        )
        db.commit()

    return get_preferences(uid, db_path=db_path) or {
        "user_id": uid,
        "age": age,
        "city": city.strip().upper(),
        "favorite_genres": list(favorite_genres),
        "liked_movie_ids": list(liked_movie_ids),
        "onboarding_skipped": bool(onboarding_skipped),
        "updated_at": now_iso,
    }


def skip_onboarding(user_id: int | str, db_path: str | None = None) -> dict[str, Any]:
    existing = get_preferences(user_id, db_path=db_path)
    return save_preferences(
        user_id,
        age=existing.get("age") if existing else None,
        city=(existing.get("city") or "JABODETABEK") if existing else "JABODETABEK",
        favorite_genres=existing.get("favorite_genres", []) if existing else [],
        liked_movie_ids=existing.get("liked_movie_ids", []) if existing else [],
        onboarding_skipped=1,
        db_path=db_path,
    )


def get_onboarding_state(prefs: dict[str, Any] | None) -> str:
    """Kembalikan state onboarding: 'unset' | 'skipped' | 'completed'."""
    if not prefs:
        return "unset"
    if prefs.get("onboarding_skipped"):
        return "skipped"
    if prefs.get("liked_movie_ids") or prefs.get("favorite_genres"):
        return "completed"
    return "unset"


def needs_onboarding(user_id: int | str | None, db_path: str | None = None) -> bool:
    if user_id is None:
        return False
    return get_onboarding_state(get_preferences(user_id, db_path=db_path)) == "unset"


def delete_preferences(user_id: int | str | None, db_path: str | None = None) -> bool:
    if user_id is None:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    with get_connection(db_path) as db:
        cur = db.execute("DELETE FROM user_preferences WHERE user_id = ?", (uid,))
        deleted = (cur.rowcount or 0) > 0
        if db.dialect == "postgres":
            cur.close()
        db.commit()
        return deleted
