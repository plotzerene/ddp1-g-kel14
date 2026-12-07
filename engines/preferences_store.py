"""preferences_store.py: penyimpanan preferensi onboarding user di SQLite (idempoten)."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

from flask import current_app


def resolve_db_path(db_path: str | None = None) -> str:
    if db_path:
        return db_path
    try:
        if current_app:
            for key in ("DATABASE_PATH", "DATABASE", "DB_PATH", "SQLITE_DB"):
                val = current_app.config.get(key)
                if val and isinstance(val, str):
                    return val
    except RuntimeError:
        pass
    return "instance/titiket.db"


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    path = resolve_db_path(db_path)
    parent = os.path.dirname(path)
    if parent and not os.path.exists(parent):
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_preferences (
            user_id INTEGER PRIMARY KEY,
            age INTEGER,
            city TEXT,
            favorite_genres TEXT,
            liked_movie_ids TEXT,
            onboarding_skipped INTEGER DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def init_preferences_table(db_path: str | None = None) -> None:
    conn = _connect(db_path)
    conn.close()


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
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
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT user_id, age, city, favorite_genres, liked_movie_ids, onboarding_skipped, updated_at "
            "FROM user_preferences WHERE user_id = ?",
            (uid,),
        ).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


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

    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO user_preferences (user_id, age, city, favorite_genres, liked_movie_ids, onboarding_skipped, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                age = excluded.age,
                city = excluded.city,
                favorite_genres = excluded.favorite_genres,
                liked_movie_ids = excluded.liked_movie_ids,
                onboarding_skipped = excluded.onboarding_skipped,
                updated_at = excluded.updated_at
            """,
            (uid, age, city.strip().upper(), genres_json, liked_json, int(onboarding_skipped), now_iso),
        )
        conn.commit()
    finally:
        conn.close()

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


def needs_onboarding(user_id: int | str | None, db_path: str | None = None) -> bool:
    if user_id is None:
        return False
    return get_preferences(user_id, db_path=db_path) is None
