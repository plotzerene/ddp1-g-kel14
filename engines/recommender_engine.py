"""recommender_engine.py: Content-Based Filtering Movie Recommender (Pure Python).

Implementasi ringan tanpa numpy/scipy/scikit-learn agar bundle Vercel Serverless
jauh di bawah batas 250 MB, tetap 100% matematis ekuivalen dengan:
- Genre (MultiLabelBinarizer one-hot, bobot dominan 2.6)
- Sinopsis + Keywords + Sutradara + Cast (TF-IDF 1-2 ngram L2-normalized, bobot 1.35)
- Era/Dekade rilis & Rating IMDb (MinMaxScaler [0, 1], bobot 0.65)
- Cosine similarity
"""
from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from engines.catalog_engine import active_catalog_path, load_catalog, resolve_poster_url

WEIGHT_GENRE = 2.6
WEIGHT_TEXT = 1.35
WEIGHT_META = 0.65

_TOKEN_RE = re.compile(r"(?u)\b\w\w+\b")

# Ringkasan English stop words setara sklearn.feature_extraction.text.ENGLISH_STOP_WORDS
_ENGLISH_STOP_WORDS: frozenset[str] = frozenset({
    "a", "about", "above", "across", "after", "afterwards", "again", "against", "all",
    "almost", "alone", "along", "already", "also", "although", "always", "am", "among",
    "amongst", "amoungst", "amount", "an", "and", "another", "any", "anyhow", "anyone",
    "anything", "anyway", "anywhere", "are", "around", "as", "at", "back", "be", "became",
    "because", "become", "becomes", "becoming", "been", "before", "beforehand", "behind",
    "being", "below", "beside", "besides", "between", "beyond", "bill", "both", "bottom",
    "but", "by", "call", "can", "cannot", "cant", "co", "con", "could", "couldnt", "cry",
    "de", "describe", "detail", "do", "done", "down", "due", "during", "each", "eg", "eight",
    "either", "eleven", "else", "elsewhere", "empty", "enough", "etc", "even", "ever",
    "every", "everyone", "everything", "everywhere", "except", "few", "fifteen", "fifty",
    "fill", "find", "fire", "first", "five", "for", "former", "formerly", "forty", "found",
    "four", "from", "front", "full", "further", "get", "give", "go", "had", "has", "hasnt",
    "have", "he", "hence", "her", "here", "hereafter", "hereby", "herein", "hereupon",
    "hers", "herself", "him", "himself", "his", "how", "however", "hundred", "i", "ie", "if",
    "in", "inc", "indeed", "interest", "into", "is", "it", "its", "itself", "keep", "last",
    "latter", "latterly", "least", "less", "ltd", "made", "many", "may", "me", "meanwhile",
    "might", "mill", "mine", "more", "moreover", "most", "mostly", "move", "much", "must",
    "my", "myself", "name", "namely", "neither", "never", "nevertheless", "next", "nine",
    "no", "nobody", "none", "noone", "nor", "not", "nothing", "now", "nowhere", "of", "off",
    "often", "on", "once", "one", "only", "onto", "or", "other", "others", "otherwise",
    "our", "ours", "ourselves", "out", "over", "own", "part", "per", "perhaps", "please",
    "put", "rather", "re", "same", "see", "seem", "seemed", "seeming", "seems", "serious",
    "several", "she", "should", "show", "side", "since", "sincere", "six", "sixty", "so",
    "some", "somehow", "someone", "something", "sometime", "sometimes", "somewhere", "still",
    "such", "system", "take", "ten", "than", "that", "the", "their", "them", "themselves",
    "then", "thence", "there", "thereafter", "thereby", "therefore", "therein", "thereupon",
    "these", "they", "thick", "thin", "third", "this", "those", "though", "three", "through",
    "throughout", "thru", "thus", "to", "together", "too", "top", "toward", "towards",
    "twelve", "twenty", "two", "un", "under", "until", "up", "upon", "us", "very", "via",
    "was", "we", "well", "were", "what", "whatever", "when", "whence", "whenever", "where",
    "whereafter", "whereas", "whereby", "wherein", "whereupon", "wherever", "whether",
    "which", "while", "whither", "who", "whoever", "whole", "whom", "whose", "why", "will",
    "with", "within", "without", "would", "yet", "you", "your", "yours", "yourself",
    "yourselves",
})


class _SparseFeatureMatrix:
    """Matriks fitur sparse ringan dengan atribut .shape kompatibel dengan tes."""

    def __init__(self, rows: list[dict[int, float]], n_cols: int) -> None:
        self.rows = rows
        self.shape = (len(rows), n_cols)
        self.norms = [
            math.sqrt(sum(v * v for v in row.values()))
            for row in rows
        ]

    def cosine_similarities(self, user_vec: dict[int, float]) -> list[float]:
        u_norm = math.sqrt(sum(v * v for v in user_vec.values()))
        if u_norm <= 0.0:
            return [0.0] * len(self.rows)
        sims: list[float] = []
        for row, r_norm in zip(self.rows, self.norms):
            if r_norm <= 0.0:
                sims.append(0.0)
                continue
            if len(user_vec) <= len(row):
                dot = sum(val * row.get(col, 0.0) for col, val in user_vec.items())
            else:
                dot = sum(val * user_vec.get(col, 0.0) for col, val in row.items())
            sims.append(dot / (u_norm * r_norm))
        return sims


def _tokenize_ngrams(text: str) -> list[str]:
    tokens = [t for t in _TOKEN_RE.findall(text.lower()) if t not in _ENGLISH_STOP_WORDS]
    if not tokens:
        return []
    ngrams = list(tokens)
    for i in range(len(tokens) - 1):
        ngrams.append(f"{tokens[i]} {tokens[i + 1]}")
    return ngrams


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
        n_docs = len(self.movies)

        # 1. Genre one-hot (MultiLabelBinarizer)
        genre_lists = [list(m.get("genres") or ["Drama"]) for m in self.movies]
        self._genre_classes: list[str] = sorted({g for gl in genre_lists for g in gl})
        self._genre_to_col: dict[str, int] = {g: i for i, g in enumerate(self._genre_classes)}
        self._genre_dim = len(self._genre_classes)

        # 2. TF-IDF (ngram 1-2, max_features=1500, smooth_idf=True, L2 norm)
        doc_term_counts: list[Counter[str]] = [Counter(_tokenize_ngrams(_movie_text_corpus(m))) for m in self.movies]
        total_tf: Counter[str] = Counter()
        doc_freq: Counter[str] = Counter()
        for counts in doc_term_counts:
            total_tf.update(counts)
            for term in counts:
                doc_freq[term] += 1

        top_terms = sorted(total_tf.items(), key=lambda item: (-item[1], item[0]))[:1500]
        vocab_terms = sorted(term for term, _ in top_terms)
        term_to_col = {term: self._genre_dim + i for i, term in enumerate(vocab_terms)}
        idf = {term: math.log((1.0 + n_docs) / (1.0 + doc_freq[term])) + 1.0 for term in vocab_terms}
        self._text_dim = len(vocab_terms)

        # 3. Meta MinMaxScaler (decade, imdb_rating)
        decades = [float((int(m.get("year") or 2020) // 10) * 10) for m in self.movies]
        ratings = [float(m.get("imdb_rating") or m.get("rating") or 7.5) for m in self.movies]
        min_d, max_d = (min(decades), max(decades)) if decades else (2020.0, 2020.0)
        min_r, max_r = (min(ratings), max(ratings)) if ratings else (7.5, 7.5)
        span_d = (max_d - min_d) or 1.0
        span_r = (max_r - min_r) or 1.0
        self._meta_dim = 2

        meta_offset = self._genre_dim + self._text_dim
        total_cols = meta_offset + self._meta_dim

        rows: list[dict[int, float]] = []
        for idx in range(n_docs):
            vec: dict[int, float] = {}
            for g in genre_lists[idx]:
                col = self._genre_to_col.get(g)
                if col is not None:
                    vec[col] = WEIGHT_GENRE

            # L2-normalized TF-IDF
            raw_tfidf: dict[int, float] = {}
            norm_sq = 0.0
            for term, tf in doc_term_counts[idx].items():
                col = term_to_col.get(term)
                if col is not None:
                    val = float(tf) * idf[term]
                    raw_tfidf[col] = val
                    norm_sq += val * val
            if norm_sq > 0.0:
                inv_norm = WEIGHT_TEXT / math.sqrt(norm_sq)
                for col, val in raw_tfidf.items():
                    vec[col] = val * inv_norm

            # Scaled meta
            d_scaled = ((decades[idx] - min_d) / span_d) * WEIGHT_META if max_d > min_d else 0.0
            r_scaled = ((ratings[idx] - min_r) / span_r) * WEIGHT_META if max_r > min_r else 0.0
            if d_scaled:
                vec[meta_offset] = d_scaled
            if r_scaled:
                vec[meta_offset + 1] = r_scaled
            rows.append(vec)

        self.feature_matrix = _SparseFeatureMatrix(rows, total_cols)

    def _build_user_vector(
        self,
        liked_ids: list[str],
        fav_genres: list[str],
    ) -> dict[int, float] | None:
        user_vec: dict[int, float] = {}
        has_signal = False

        if liked_ids:
            has_signal = True
            inv_n = 1.0 / len(liked_ids)
            for mid in liked_ids:
                row = self.feature_matrix.rows[self.id_to_idx[mid]]
                for col, val in row.items():
                    user_vec[col] = user_vec.get(col, 0.0) + val * inv_n

        if fav_genres:
            known_classes = {c.lower(): c for c in self._genre_classes}
            matched_genres = [known_classes[g.lower()] for g in fav_genres if g.lower() in known_classes]
            if matched_genres:
                has_signal = True
                scale = 0.75 if liked_ids else 1.0
                for g in matched_genres:
                    col = self._genre_to_col[g]
                    user_vec[col] = user_vec.get(col, 0.0) + WEIGHT_GENRE * scale
                meta_offset = self._genre_dim + self._text_dim
                user_vec[meta_offset] = user_vec.get(meta_offset, 0.0) + (0.5 * WEIGHT_META * scale)
                user_vec[meta_offset + 1] = user_vec.get(meta_offset + 1, 0.0) + (0.75 * WEIGHT_META * scale)

        return user_vec if has_signal else None

    def _compute_sims(self, liked_ids: list[str], fav_genres: list[str]) -> list[float]:
        user_vec = self._build_user_vector(liked_ids, fav_genres)
        if user_vec is not None:
            return self.feature_matrix.cosine_similarities(user_vec)
        return [float(m.get("imdb_rating") or m.get("rating") or 7.0) / 10.0 for m in self.movies]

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

        sims = self._compute_sims(liked_ids, fav_genres)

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
            normalized = max(0.0, min(1.0, sim_val / max(top_sim, 0.55)))
            match_score = int(round(58 + normalized * 40)) if (liked_ids or fav_genres) else int(round(min(96, float(movie.get("imdb_rating") or 7.5) * 10)))
            match_score = max(0, min(99, match_score))

            results.append({
                "id": movie["id"],
                "title": movie["title"],
                "year": movie.get("year") or 2024,
                "genres": list(movie.get("genres") or []),
                "age_rating": movie.get("age_rating") or "R13+",
                "imdb_rating": round(float(movie.get("imdb_rating") or movie.get("rating") or 7.5), 1),
                "duration": movie.get("duration") or "115 Menit",
                "director": movie.get("director") or "",
                "status": movie.get("status") or "now_playing",
                "poster_url": resolve_poster_url(movie),
                "match_score": match_score,
                "reason": self._build_reason(movie, match_score, liked_movies, fav_genres),
            })

        return results

    def score_movies(
        self,
        movie_ids: list[str],
        *,
        liked_movie_ids: list[str] | None = None,
        favorite_genres: list[str] | None = None,
        age: int | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Hitung skor kecocokan & kelayakan usia untuk daftar slug tertentu (auto-sorting Lagi Tayang)."""
        if not self.movies:
            return {}

        liked_ids = [mid for mid in (liked_movie_ids or []) if mid in self.id_to_idx]
        fav_genres = [str(g).strip() for g in (favorite_genres or []) if str(g).strip()]
        sims = self._compute_sims(liked_ids, fav_genres)

        valid_sims = [float(sims[self.id_to_idx[mid]]) for mid in movie_ids if mid in self.id_to_idx]
        top_sim = max(valid_sims, default=1.0)
        top_sim = top_sim if top_sim > 0 else 1.0

        out: dict[str, dict[str, Any]] = {}
        for mid in movie_ids:
            idx = self.id_to_idx.get(mid)
            if idx is None:
                continue
            movie = self.movies[idx]
            allowed = _is_age_allowed(movie.get("age_rating"), age)
            raw_sim = float(sims[idx])
            if age is not None and age < 13 and _age_rank(movie.get("age_rating")) == 0:
                raw_sim += 0.08
            normalized = max(0.0, min(1.0, raw_sim / max(top_sim, 0.55)))
            score = int(round(58 + normalized * 40)) if (liked_ids or fav_genres) else int(round(min(96, float(movie.get("imdb_rating") or 7.5) * 10)))
            out[mid] = {
                "match_score": max(0, min(99, score)),
                "age_allowed": allowed,
            }
        return out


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


def score_movies(
    movie_ids: list[str],
    *,
    liked_movie_ids: list[str] | None = None,
    favorite_genres: list[str] | None = None,
    age: int | None = None,
) -> dict[str, dict[str, Any]]:
    return get_recommender().score_movies(
        movie_ids,
        liked_movie_ids=liked_movie_ids,
        favorite_genres=favorite_genres,
        age=age,
    )
