"""recommender_engine.py: Content-Based Filtering Movie Recommender dengan Scikit-learn.

Fitur film yang digabung lewat scipy.sparse.hstack terboboti:
- Genre (MultiLabelBinarizer, bobot dominan 2.6)
- Sinopsis + Keywords + Sutradara + Cast (TfidfVectorizer, bobot 1.35)
- Era/Dekade rilis & Rating IMDb ternormalisasi (MinMaxScaler, bobot 0.65)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.preprocessing import MinMaxScaler, MultiLabelBinarizer

from engines.catalog_engine import active_catalog_path, load_catalog, resolve_poster_url

WEIGHT_GENRE = 2.6
WEIGHT_TEXT = 1.35
WEIGHT_META = 0.65


def _age_rank(age_rating: str | None) -> int:
    val = str(age_rating or "13+").upper().strip()
    if val in ("SU", "G", "PG", "ALL"):
        return 0
    if "21" in val:
        return 21
    if "17" in val:
        return 17
    return 13


def _is_age_allowed(movie_age_rating: str | None, user_age: int | None) -> bool:
    if user_age is None:
        return True
    rank = _age_rank(movie_age_rating)
    if user_age < 13:
        return rank <= 13
    if user_age < 17:
        return rank <= 13
    if user_age < 21:
        return rank <= 17
    return True


def _movie_text_corpus(movie: dict[str, Any]) -> str:
    parts = [
        str(movie.get("synopsis") or ""),
        " ".join(movie.get("keywords") or []),
        str(movie.get("director") or ""),
        " ".join(movie.get("cast") or []),
        str(movie.get("tagline") or ""),
    ]
    return " ".join(p for p in parts if p).strip()


class MovieRecommender:
    """Mesin rekomendasi film berbasis konten dengan matriks fitur pre-computed."""

    def __init__(self, movies: list[dict[str, Any]]) -> None:
        self.movies = list(movies)
        self.id_to_idx: dict[str, int] = {m["id"]: i for i, m in enumerate(self.movies)}

        genre_lists = [list(m.get("genres") or ["Drama"]) for m in self.movies]
        self.mlb = MultiLabelBinarizer()
        genre_mat = csr_matrix(self.mlb.fit_transform(genre_lists).astype(np.float64)) * WEIGHT_GENRE

        corpus = [_movie_text_corpus(m) for m in self.movies]
        self.tfidf = TfidfVectorizer(max_features=1500, ngram_range=(1, 2), stop_words="english")
        text_mat = self.tfidf.fit_transform(corpus) * WEIGHT_TEXT

        meta_raw = np.array(
            [
                [
                    float((int(m.get("year") or 2020) // 10) * 10),
                    float(m.get("imdb_rating") or m.get("rating") or 7.5),
                ]
                for m in self.movies
            ],
            dtype=np.float64,
        )
        self.scaler = MinMaxScaler()
        meta_scaled = self.scaler.fit_transform(meta_raw) * WEIGHT_META
        meta_mat = csr_matrix(meta_scaled)

        self.feature_matrix: csr_matrix = hstack([genre_mat, text_mat, meta_mat]).tocsr()
        self._genre_dim = genre_mat.shape[1]
        self._text_dim = text_mat.shape[1]
        self._meta_dim = meta_mat.shape[1]

    def _build_reason(
        self,
        movie: dict[str, Any],
        match_score: int,
        liked_movies: list[dict[str, Any]],
        favorite_genres: list[str],
    ) -> str:
        movie_genres = list(movie.get("genres") or [])
        fav_set = {g.lower() for g in favorite_genres}
        shared_fav = [g for g in movie_genres if g.lower() in fav_set]

        best_ref: str | None = None
        best_overlap = 0
        movie_gset = {g.lower() for g in movie_genres}
        for liked in liked_movies:
            liked_gset = {g.lower() for g in (liked.get("genres") or [])}
            overlap = len(movie_gset & liked_gset)
            if liked.get("director") and liked.get("director") == movie.get("director"):
                overlap += 2
            if overlap > best_overlap:
                best_overlap = overlap
                best_ref = str(liked.get("title") or "")

        if best_ref and shared_fav:
            return f"{match_score}% cocok · Mirip {best_ref} & genre {shared_fav[0]} favoritmu"
        if best_ref:
            return f"{match_score}% cocok · Satu nuansa dengan {best_ref}"
        if shared_fav:
            return f"{match_score}% cocok · Pas dengan genre {shared_fav[0]} pilihanmu"
        if movie.get("director"):
            return f"{match_score}% cocok · Karya {movie['director']} yang layak tonton"
        return f"{match_score}% cocok · Pilihan populer di katalog kami"

    def recommend(
        self,
        *,
        liked_movie_ids: list[str] | None = None,
        favorite_genres: list[str] | None = None,
        age: int | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        if not self.movies:
            return []

        liked_ids = [mid for mid in (liked_movie_ids or []) if mid in self.id_to_idx]
        fav_genres = [str(g).strip() for g in (favorite_genres or []) if str(g).strip()]
        liked_set = set(liked_ids)

        # Bangun vektor profil user
        profile_parts: list[np.ndarray] = []
        if liked_ids:
            liked_indices = [self.id_to_idx[mid] for mid in liked_ids]
            liked_mean = np.asarray(self.feature_matrix[liked_indices].mean(axis=0)).ravel()
            profile_parts.append(liked_mean * 1.0)

        if fav_genres:
            known_classes = {c.lower(): c for c in self.mlb.classes_}
            matched_genres = [known_classes[g.lower()] for g in fav_genres if g.lower() in known_classes]
            if matched_genres:
                g_vec = self.mlb.transform([matched_genres]).astype(np.float64).ravel() * WEIGHT_GENRE
                full_g_vec = np.zeros(self.feature_matrix.shape[1], dtype=np.float64)
                full_g_vec[: self._genre_dim] = g_vec
                # Beri nilai netral untuk slot meta (era & rating) agar cosine similarity tetap seimbang
                full_g_vec[self._genre_dim + self._text_dim :] = np.array([0.5, 0.75]) * WEIGHT_META
                profile_parts.append(full_g_vec * (0.75 if liked_ids else 1.0))

        if profile_parts:
            user_vec = np.sum(profile_parts, axis=0).reshape(1, -1)
            sims = cosine_similarity(user_vec, self.feature_matrix).ravel()
        else:
            # Fallback untuk user tanpa preferensi: urutkan berdasarkan rating IMDb
            sims = np.array(
                [float(m.get("imdb_rating") or m.get("rating") or 7.0) / 10.0 for m in self.movies],
                dtype=np.float64,
            )

        liked_movies = [self.movies[self.id_to_idx[mid]] for mid in liked_ids]
        scored: list[tuple[float, dict[str, Any]]] = []

        for idx, movie in enumerate(self.movies):
            if movie["id"] in liked_set:
                continue
            if not _is_age_allowed(movie.get("age_rating"), age):
                continue

            raw_sim = float(sims[idx])
            if age is not None and age < 13 and _age_rank(movie.get("age_rating")) == 0:
                raw_sim += 0.08
            scored.append((raw_sim, movie))

        scored.sort(
            key=lambda item: (item[0], float(item[1].get("imdb_rating") or item[1].get("rating") or 0.0)),
            reverse=True,
        )

        top_sim = max((s for s, _ in scored), default=1.0)
        top_sim = top_sim if top_sim > 0 else 1.0

        results: list[dict[str, Any]] = []
        for sim_val, movie in scored[: max(1, int(limit))]:
            # Kalibrasi skor persentase yang realistis (0-99%)
            normalized = max(0.0, min(1.0, sim_val / max(top_sim, 0.55)))
            match_score = int(round(58 + normalized * 40)) if (liked_ids or fav_genres) else int(round(min(96, float(movie.get("imdb_rating") or 7.5) * 10)))
            match_score = max(0, min(99, match_score))

            results.append({
                "id": movie["id"],
                "title": movie["title"],
                "year": movie.get("year") or 2024,
                "genres": list(movie.get("genres") or []),
                "age_rating": movie.get("age_rating") or "13+",
                "imdb_rating": round(float(movie.get("imdb_rating") or movie.get("rating") or 7.5), 1),
                "duration": movie.get("duration") or "115 Menit",
                "director": movie.get("director") or "",
                "poster_url": resolve_poster_url(movie),
                "match_score": match_score,
                "reason": self._build_reason(movie, match_score, liked_movies, fav_genres),
            })

        return results


_ENGINE_CACHE: dict[str, Any] = {"path": None, "mtime": None, "instance": None}


def get_recommender() -> MovieRecommender:
    path: Path = active_catalog_path()
    mtime = path.stat().st_mtime if path.is_file() else None
    if _ENGINE_CACHE["path"] == path and _ENGINE_CACHE["mtime"] == mtime and _ENGINE_CACHE["instance"] is not None:
        return _ENGINE_CACHE["instance"]
    instance = MovieRecommender(load_catalog())
    _ENGINE_CACHE["path"] = path
    _ENGINE_CACHE["mtime"] = mtime
    _ENGINE_CACHE["instance"] = instance
    return instance


def recommend_movies(
    *,
    liked_movie_ids: list[str] | None = None,
    favorite_genres: list[str] | None = None,
    age: int | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    return get_recommender().recommend(
        liked_movie_ids=liked_movie_ids,
        favorite_genres=favorite_genres,
        age=age,
        limit=limit,
    )
