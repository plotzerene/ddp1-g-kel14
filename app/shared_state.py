"""
shared_state.py — KONTRAK BERSAMA antara 3 modul (landing, visualizer, checkout).

Tiga hal yang dibagi di sini, dan hanya di sini:

1. `TICKET_PRICES` — satu-satunya sumber harga tiket.
2. `EVENTS`        — katalog film & konser: poster, trailer, dan venue-nya.
3. `Cart`          — keranjang di session Flask: Visualizer MENULIS, Checkout MEMBACA.

Aturan tim: ubah file ini lewat Pull Request yang disetujui ketiga anggota,
karena perubahan di sini memengaruhi semua modul.

Bentuk satu item keranjang di session (lihat `CartItem`):

    {
      "event_id": "coldplay-gbk",
      "venue_id": "gbk-coldplay",
      "venue_name": "Coldplay · Music of the Spheres — GBK Jakarta",
      "seat_id": "cat3:R14:S207",
      "seat_label": "CAT 3 · Baris 14 · Kursi 207",
      "category": "CAT 3",
      "price": 3250000,
      "pov": {"score": 71.4, "grade": "Bagus", "distance_m": 168.2, "h_fov_deg": 5.4,
              "neck_pitch_deg": -2.1, "neck_yaw_deg": 0.4, "obstruction_pct": 0.0,
              "visible_pct": 100.0, "audio_delay_ms": 481.0, "spl_db": 95.2,
              "body_height_cm": 170.0, "front_height_cm": 170.0}
    }
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, MutableMapping, Sequence
import json
import secrets
import threading
import time

from flask import current_app, has_app_context, has_request_context, session

from .db import SoldSeatStore, get_connection, init_db, resolve_db_path, transaction

CART_SESSION_KEY = "tiketpov_cart"
MAX_CART_ITEMS = 6          # cookie session Flask dibatasi ±4 KB; pindah ke DB bila perlu lebih

# =========================================================================== #
# 1. Harga tiket (Rupiah)
# =========================================================================== #
TICKET_PRICES: dict[str, int] = {
    # Cinema XXI — per kursi
    "regular": 50_000,
    "premiere": 150_000,
    "imax": 85_000,
    "4dx": 110_000,
    # Coldplay GBK — sesuai peta kategori resmi
    "gbk:ultimate": 11_000_000,
    "gbk:my_universe": 5_700_000,
    "gbk:cat1": 5_000_000,
    "gbk:cat2": 4_000_000,
    "gbk:festival": 3_500_000,
    "gbk:cat3": 3_250_000,
    "gbk:cat4": 2_500_000,
    "gbk:cat5": 1_750_000,
    "gbk:cat6": 1_250_000,
    "gbk:cat7": 1_250_000,
    "gbk:cat8": 800_000,
}


def format_rupiah(amount: float | int | None) -> str:
    """50000 → 'Rp 50.000' (dipakai juga sebagai filter Jinja `|rupiah`)."""
    if amount is None:
        return "Rp 0"
    return "Rp " + f"{int(round(amount)):,}".replace(",", ".")


def format_rupiah_short(amount: float | int | None) -> str:
    """50000 → 'Rp 50 rb', 45000 → 'Rp 45 rb' (filter Jinja `|rupiah_short`)."""
    if amount is None:
        return "Rp 0"
    rounded = int(round(amount))
    if 1_000 <= rounded < 1_000_000 and rounded % 1_000 == 0:
        return f"Rp {rounded // 1_000} rb"
    return format_rupiah(rounded)


# =========================================================================== #
# 2. Katalog acara
# =========================================================================== #
CINEMA_STUDIOS: tuple[str, ...] = ("xxi-regular", "xxi-premiere", "xxi-imax", "xxi-4dx")


@dataclass(frozen=True)
class Event:
    """Satu judul di katalog. `poster`/`trailer` = path relatif di static/reference_assets/
    (nama file hasil normalisasi `assets_sync.normalize_name`)."""

    event_id: str               # slug, dipakai di URL: /visualizer?type=cinema&film=<event_id>
    title: str
    kind: str                   # "film" | "concert"
    meta: str                   # "2D · 1h 48m · Drama / Romance · R13+"
    poster: str
    trailer: str
    venues: tuple[str, ...]     # venue_id di modul visualizer


def _film(
    event_id: str,
    title: str,
    meta: str,
    poster: str,
    trailer: str,
    venues: tuple[str, ...] = CINEMA_STUDIOS,
) -> Event:
    poster_path = poster if poster.startswith("images/") else f"images/{poster}"
    trailer_path = (
        f"videos/{trailer}" if trailer and not trailer.startswith("videos/") else trailer
    )
    return Event(event_id, title, "film", meta, poster_path, trailer_path, venues)


FILM_STUDIO_PRICES: dict[str, dict[str, int]] = {
    "how-to-lose-a-guy-in-10-days": {
        "xxi-regular": 50_000,
        "xxi-premiere": 100_000,
    },
    "the-nun": {
        "xxi-regular": 45_000,
    },
    "the-hunger-games": {
        "xxi-regular": 50_000,
        "xxi-imax": 75_000,
    },
    "spiderman-no-way-home": {
        "xxi-imax": 80_000,
        "xxi-4dx": 75_000,
    },
    "chiikawa-movie": {
        "xxi-regular": 45_000,
    },
    "zootopia-2": {
        "xxi-regular": 50_000,
        "xxi-imax": 75_000,
    },
}

DEFAULT_VENUE_PRICES: dict[str, int] = {
    "xxi-regular": TICKET_PRICES["regular"],
    "xxi-premiere": TICKET_PRICES["premiere"],
    "xxi-imax": TICKET_PRICES["imax"],
    "xxi-4dx": TICKET_PRICES["4dx"],
}


def price_for_film_venue(
    film_id: str | None,
    venue_id: str,
    fallback: int | None = None,
) -> int:
    """Harga kursi aktual untuk kombinasi film dan studio (override per film bila tersedia)."""
    if film_id and film_id in FILM_STUDIO_PRICES:
        override = FILM_STUDIO_PRICES[film_id].get(venue_id)
        if override is not None:
            return override
    if fallback is not None:
        return fallback
    return DEFAULT_VENUE_PRICES.get(venue_id, TICKET_PRICES["regular"])


EVENTS: dict[str, Event] = {
    event.event_id: event for event in (
        _film("sore", "SORE: Istri dari Masa Depan", "2D · 1h 48m · Drama / Romance · R13+",
              "poster_film_sore_ini_yang_rekomendasi_ya.jpg",
              "sore_istri_dari_masa_depan_official_trailer.mp4",
              ("xxi-regular", "xxi-premiere", "xxi-imax", "xxi-4dx")),
        _film("jatuh-cinta-seperti-di-film-film", "Jatuh Cinta Seperti di Film Film",
              "2D · 1h 58m · Romance / Comedy · R13+",
              "jatuh_cinta_seperti_di_film_film_poster.jpg",
              "jatuh_cinta_seperti_di_film_film_official_trailer.mp4",
              ("xxi-regular", "xxi-premiere")),
        _film("boboiboy-the-movie", "BoBoiBoy The Movie", "2D · 1h 40m · Animation / Action · SU",
              "poster_boboiby_movie.jpg", "boboiboy_the_movie_official_trailer.mp4",
              ("xxi-regular", "xxi-4dx")),
        _film("ejen-ali-the-movie-2", "Ejen Ali: The Movie 2", "2D · 1h 45m · Animation / Action · SU",
              "ejen_ali_movie_2_poster.jpg", "ejen_ali_the_movie_2_misi_satria_official_trailer_2.mp4",
              ("xxi-regular", "xxi-imax")),
        _film("la-la-land", "La La Land", "2D · 2h 8m · Musical / Romance · R13+",
              "poster_la_la_land.jpg", "la_la_land_2016_movie_official_trailer_dreamers.mp4",
              ("xxi-regular", "xxi-premiere", "xxi-imax")),
        _film("avengers-endgame", "Avengers: Endgame", "2D / IMAX / 4DX · 3h 2m · Action / Sci-Fi · R13+",
              "poster_avengers_endgame.jpg", "trailer_cinema.mp4",
              ("xxi-regular", "xxi-imax", "xxi-4dx")),
        _film("how-to-lose-a-guy-in-10-days", "How to Lose a Guy in 10 Days",
              "2D / The Premiere XXI · 116 Menit · Romance, Comedy · 13+",
              "images/posters/how_to_lose_a_guy_in_10_days.webp", "",
              ("xxi-regular", "xxi-premiere")),
        _film("the-nun", "The Nun",
              "Regular 2D (Dolby Atmos) · 96 Menit · Horror, Mystery · 17+",
              "images/posters/the_nun.webp", "",
              ("xxi-regular",)),
        _film("the-hunger-games", "The Hunger Games",
              "Regular 2D / IMAX · 142 Menit · Sci-Fi, Action, Dystopia · 13+",
              "images/posters/hunger_games.webp", "",
              ("xxi-regular", "xxi-imax")),
        _film("spiderman-no-way-home", "Spider-Man: No Way Home",
              "IMAX with Laser / 4DX · 148 Menit · Action, Sci-Fi, Adventure · 13+",
              "images/posters/spiderman_no_way_home.webp", "",
              ("xxi-imax", "xxi-4dx")),
        _film("chiikawa-movie", "Chiikawa Movie",
              "Regular 2D · 75 Menit · Anime, Comedy, Slice of Life · SU",
              "images/posters/chiikawa_movie.webp", "",
              ("xxi-regular",)),
        _film("zootopia-2", "Zootopia 2",
              "Regular 2D / IMAX 3D · 105 Menit · Animation, Adventure, Comedy · SU",
              "images/posters/zootopia_2.webp", "",
              ("xxi-regular", "xxi-imax")),
        Event("coldplay-gbk", "Coldplay: Music of the Spheres", "concert",
              "Stadion Utama Gelora Bung Karno · Jakarta · Live Concert",
              "images/poster_coldplay_konser.jpg", "videos/coldplay_live.mp4", ("gbk-coldplay",)),
    )
}


def get_event(event_id: str | None) -> Event | None:
    if not event_id:
        return None
    static_event = EVENTS.get(event_id)
    if static_event is not None:
        return static_event
    try:
        from engines.catalog_engine import get_movie
        movie = get_movie(event_id)
        if movie:
            genres = " / ".join((movie.get("genres") or [])[:2])
            duration = movie.get("duration") or "115 Menit"
            age = movie.get("age_rating") or "13+"
            venues = tuple(movie.get("studios") or ("xxi-regular", "xxi-imax", "xxi-premiere"))
            meta = f"2D · {duration} · {genres} · {age}" if genres else f"2D · {duration} · {age}"
            return Event(
                event_id=movie["id"],
                title=movie["title"],
                kind="film",
                meta=meta,
                poster=str(movie.get("poster_url") or ""),
                trailer="",
                venues=venues,
            )
    except Exception:
        pass
    return None


def event_for_venue(venue_id: str, preferred: str | None = None) -> Event | None:
    """Acara untuk sebuah venue. `preferred` (slug film dari URL) dipakai bila memang tayang di sana;
    selain itu judul pertama di katalog yang memakai venue tersebut."""
    chosen = get_event(preferred)
    if chosen is not None and venue_id in chosen.venues:
        return chosen
    return next((event for event in EVENTS.values() if venue_id in event.venues), None)


# =========================================================================== #
# 3. Keranjang
# =========================================================================== #
@dataclass
class CartItem:
    event_id: str
    venue_id: str
    venue_name: str
    seat_id: str
    seat_label: str
    category: str
    price: int
    pov: dict[str, Any] = field(default_factory=dict)
    screening_key: str = ""

    @property
    def key(self) -> str:
        return f"{self.venue_id}|{self.seat_id}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CartItem":
        return cls(
            event_id=str(data.get("event_id", "")),
            venue_id=str(data.get("venue_id", "")),
            venue_name=str(data.get("venue_name", "")),
            seat_id=str(data.get("seat_id", "")),
            seat_label=str(data.get("seat_label", "")),
            category=str(data.get("category", "")),
            price=int(data.get("price", 0)),
            pov=dict(data.get("pov") or {}),
            screening_key=str(data.get("screening_key", "")),
        )


def _active_db_path() -> str | None:
    """Kembalikan path DB bila berada di dalam Flask app context yang terkonfigurasi."""
    if not has_app_context():
        return None
    return resolve_db_path(current_app)


class Cart:
    """Pembungkus keranjang (persisten di SQLite saat app context aktif, fallback ke dict/session)."""

    def __init__(self, store: MutableMapping[str, Any] | None = None, db_path: str | None = None) -> None:
        self._explicit_store = store is not None
        self._store = session if store is None else store
        self._db_path = db_path if db_path is not None else (None if self._explicit_store else _active_db_path())
        if self._db_path and not self._explicit_store and has_request_context():
            init_db(self._db_path)

    def _use_db(self) -> bool:
        return bool(self._db_path and not self._explicit_store and has_request_context())

    def _raw(self) -> list[dict[str, Any]]:
        raw = self._store.get(CART_SESSION_KEY, [])
        return raw if isinstance(raw, list) else []

    def _save(self, items: list[CartItem]) -> None:
        self._store[CART_SESSION_KEY] = [item.to_dict() for item in items]
        if hasattr(self._store, "modified"):
            self._store.modified = True     # type: ignore[attr-defined]

    def items(self) -> list[CartItem]:
        if self._use_db():
            owner = active_order_owner()
            with get_connection(self._db_path) as conn:
                rows = conn.execute(
                    "SELECT payload_json FROM cart_items WHERE owner_key = ? ORDER BY position ASC",
                    (owner,),
                ).fetchall()
            return [CartItem.from_dict(json.loads(r["payload_json"])) for r in rows]
        return [CartItem.from_dict(entry) for entry in self._raw() if isinstance(entry, dict)]

    def add(self, item: CartItem) -> str:
        """Mengembalikan 'added', 'exists' (kursi sudah ada), atau 'full'."""
        if self._use_db():
            owner = active_order_owner()
            payload = json.dumps(item.to_dict(), ensure_ascii=False)
            now_ts = time.time()
            with transaction(self._db_path) as conn:
                rows = conn.execute(
                    "SELECT item_key, position FROM cart_items WHERE owner_key = ? ORDER BY position ASC",
                    (owner,),
                ).fetchall()
                if any(row["item_key"] == item.key for row in rows):
                    return "exists"
                if len(rows) >= MAX_CART_ITEMS:
                    return "full"
                next_pos = (max((int(row["position"]) for row in rows), default=-1) + 1)
                conn.execute(
                    """
                    INSERT INTO cart_items (owner_key, item_key, screening_key, payload_json, position, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (owner, item.key, item.screening_key, payload, next_pos, now_ts),
                )
            return "added"
        items = self.items()
        if any(existing.key == item.key for existing in items):
            return "exists"
        if len(items) >= MAX_CART_ITEMS:
            return "full"
        self._save(items + [item])
        return "added"

    def remove(self, index: int) -> bool:
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                rows = conn.execute(
                    "SELECT item_key FROM cart_items WHERE owner_key = ? ORDER BY position ASC",
                    (owner,),
                ).fetchall()
                if not 0 <= index < len(rows):
                    return False
                target_key = rows[index]["item_key"]
                conn.execute(
                    "DELETE FROM cart_items WHERE owner_key = ? AND item_key = ?",
                    (owner, target_key),
                )
            return True
        items = self.items()
        if not 0 <= index < len(items):
            return False
        del items[index]
        self._save(items)
        return True

    def clear(self) -> None:
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (owner,))
            return
        self._save([])

    @property
    def count(self) -> int:
        if self._use_db():
            owner = active_order_owner()
            with get_connection(self._db_path) as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM cart_items WHERE owner_key = ?",
                    (owner,),
                ).fetchone()
            return int(row["cnt"]) if row else 0
        return len(self._raw())

    @property
    def subtotal(self) -> int:
        return sum(item.price for item in self.items())

    def seat_keys(self) -> list[str]:
        return [item.key for item in self.items()]


# =========================================================================== #
# 4. Sesi Autentikasi & Penyimpan Pesanan (Profile & Riwayat Transaksi)
# =========================================================================== #
AUTH_SESSION_KEY = "tiketpov_user"
ORDER_OWNER_KEY = "tiketpov_seat_owner"


def current_user() -> dict[str, Any] | None:
    """Data pengguna yang sedang masuk pada sesi Flask, atau None untuk tamu."""
    raw = session.get(AUTH_SESSION_KEY)
    return dict(raw) if isinstance(raw, dict) and raw.get("email") else None


def set_current_user(user: dict[str, Any] | None) -> None:
    if user is None:
        session.pop(AUTH_SESSION_KEY, None)
    else:
        session[AUTH_SESSION_KEY] = dict(user)
    session.modified = True


def active_order_owner() -> str:
    """Kunci pemilik pesanan di store: email akun bila sudah masuk, atau token sesi."""
    user = current_user()
    if user and user.get("email"):
        return f"user:{str(user['email']).strip().lower()}"
    owner = session.get(ORDER_OWNER_KEY)
    if not owner:
        owner = secrets.token_hex(16)
        session[ORDER_OWNER_KEY] = owner
    return f"sess:{owner}"


class OrderStore:
    """Penyimpan daftar pesanan persisten di SQLite (dengan fallback memori bila `db_path=None`)."""

    def __init__(self, db_path: str | None = None, *, defer_init: bool = False) -> None:
        self.db_path = db_path
        self._guard = threading.Lock()
        self._orders: dict[str, list[dict[str, Any]]] = {}
        if self.db_path and not defer_init:
            init_db(self.db_path)

    @staticmethod
    def _expire_if_needed(entry: dict[str, Any], now_ts: float) -> bool:
        if entry.get("status") == "PENDING" and float(entry.get("expires_ts", 0)) <= now_ts:
            entry["status"] = "EXPIRED"
            entry.setdefault("cancelled_at", time.strftime("%d %b %Y · %H.%M WIB"))
            entry.setdefault("cancel_reason", "Batas waktu pembayaran berakhir")
            return True
        return False

    @staticmethod
    def _row_to_order(row) -> dict[str, Any]:
        order: dict[str, Any] = {
            "code": row["code"],
            "status": row["status"],
            "mode": row["mode"],
            "created_at": row["created_at"],
            "buyer": json.loads(row["buyer_json"]),
            "attendees": json.loads(row["attendees_json"]),
            "method_key": row["method_key"],
            "method": row["method"],
            "payment_kind": row["payment_kind"],
            "payment_code": row["payment_code"],
            "deeplink": row["deeplink"],
            "items": json.loads(row["items_json"]),
            "addons": json.loads(row["addons_json"]),
            "merch_items": json.loads(row["merch_items_json"]),
            "shipping_address": json.loads(row["shipping_address_json"]) if row["shipping_address_json"] else None,
            "totals": json.loads(row["totals_json"]),
            "viz_href": row["viz_href"],
        }
        if row["expires_ts"] is not None:
            order["expires_ts"] = float(row["expires_ts"])
        if row["paid_at"]:
            order["paid_at"] = row["paid_at"]
        if row["cancelled_at"]:
            order["cancelled_at"] = row["cancelled_at"]
        if row["cancel_reason"]:
            order["cancel_reason"] = row["cancel_reason"]
        return order

    def _expire_db_rows(self, conn, owner: str, now_ts: float) -> None:
        conn.execute(
            """
            UPDATE orders
            SET status = 'EXPIRED',
                cancelled_at = COALESCE(cancelled_at, ?),
                cancel_reason = COALESCE(cancel_reason, 'Batas waktu pembayaran berakhir')
            WHERE owner_key = ? AND status = 'PENDING' AND expires_ts IS NOT NULL AND expires_ts <= ?
            """,
            (time.strftime("%d %b %Y · %H.%M WIB"), owner, now_ts),
        )

    def _upsert_with_conn(self, conn, owner: str, copy: dict[str, Any]) -> None:
        now_ts = time.time()
        existing = conn.execute(
            "SELECT created_ts FROM orders WHERE code = ?",
            (str(copy.get("code", "")),),
        ).fetchone()
        created_ts = float(existing["created_ts"]) if existing else now_ts
        conn.execute(
            """
            INSERT INTO orders (
                code, owner_key, status, mode, created_at, created_ts, expires_ts,
                paid_at, cancelled_at, cancel_reason, buyer_json, attendees_json,
                method_key, method, payment_kind, payment_code, deeplink,
                items_json, addons_json, merch_items_json, shipping_address_json,
                totals_json, viz_href
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                owner_key = excluded.owner_key,
                status = excluded.status,
                mode = excluded.mode,
                created_at = excluded.created_at,
                expires_ts = excluded.expires_ts,
                paid_at = excluded.paid_at,
                cancelled_at = excluded.cancelled_at,
                cancel_reason = excluded.cancel_reason,
                buyer_json = excluded.buyer_json,
                attendees_json = excluded.attendees_json,
                method_key = excluded.method_key,
                method = excluded.method,
                payment_kind = excluded.payment_kind,
                payment_code = excluded.payment_code,
                deeplink = excluded.deeplink,
                items_json = excluded.items_json,
                addons_json = excluded.addons_json,
                merch_items_json = excluded.merch_items_json,
                shipping_address_json = excluded.shipping_address_json,
                totals_json = excluded.totals_json,
                viz_href = excluded.viz_href
            """,
            (
                str(copy.get("code", "")),
                owner,
                str(copy.get("status", "PENDING")),
                str(copy.get("mode", "ticket")),
                str(copy.get("created_at", "")),
                created_ts,
                float(copy["expires_ts"]) if copy.get("expires_ts") is not None else None,
                copy.get("paid_at"),
                copy.get("cancelled_at"),
                copy.get("cancel_reason"),
                json.dumps(copy.get("buyer") or {}, ensure_ascii=False),
                json.dumps(copy.get("attendees") or [], ensure_ascii=False),
                str(copy.get("method_key", "")),
                str(copy.get("method", "")),
                str(copy.get("payment_kind", "")),
                str(copy.get("payment_code", "")),
                str(copy.get("deeplink", "")),
                json.dumps(copy.get("items") or [], ensure_ascii=False),
                json.dumps(copy.get("addons") or [], ensure_ascii=False),
                json.dumps(copy.get("merch_items") or [], ensure_ascii=False),
                json.dumps(copy["shipping_address"], ensure_ascii=False)
                if copy.get("shipping_address") is not None
                else None,
                json.dumps(copy.get("totals") or {}, ensure_ascii=False),
                str(copy.get("viz_href", "")),
            ),
        )

    def upsert(self, owner: str, order: dict[str, Any], *, conn=None) -> dict[str, Any]:
        copy = dict(order)
        if self.db_path:
            if conn is not None:
                self._upsert_with_conn(conn, owner, copy)
            else:
                with transaction(self.db_path) as tx_conn:
                    self._upsert_with_conn(tx_conn, owner, copy)
            return dict(copy)
        with self._guard:
            bucket = self._orders.setdefault(owner, [])
            for idx, existing in enumerate(bucket):
                if existing.get("code") == copy.get("code"):
                    bucket[idx] = copy
                    return dict(copy)
            bucket.insert(0, copy)
            del bucket[50:]
            return dict(copy)

    def finalize_paid_order(
        self,
        owner: str,
        order: dict[str, Any],
        *,
        sold_entries: Sequence[tuple[str, str, str]] = (),
        sold_store: SoldSeatStore | None = None,
    ) -> dict[str, Any]:
        """Tandai kursi terjual dan simpan pesanan berstatus PAID dalam SATU transaksi SQLite atomik.

        Idempoten berdasarkan `order['code']`: bila pesanan sudah berstatus PAID untuk pemilik yang sama
        (misalnya klik ganda atau retry webhook), kembalikan pesanan PAID yang sudah tersimpan tanpa
        melempar SeatAlreadySoldError.
        """
        copy = dict(order)
        copy["status"] = "PAID"
        order_code = str(copy.get("code") or "")
        paid_at = str(copy.get("paid_at") or copy.get("created_at") or "")
        entries = list(sold_entries)

        if self.db_path and (sold_store is None or sold_store.db_path == self.db_path):
            seats = sold_store if sold_store is not None else SoldSeatStore(self.db_path)
            with transaction(self.db_path) as conn:
                existing = conn.execute(
                    "SELECT * FROM orders WHERE code = ?",
                    (order_code,),
                ).fetchone()
                if existing is not None and str(existing["status"]) == "PAID":
                    if str(existing["owner_key"]) != owner:
                        raise ValueError("Kode pesanan sudah digunakan oleh akun lain.")
                    return self._row_to_order(existing)
                if entries:
                    seats.mark_sold_many(entries, order_code, owner, paid_at, conn=conn)
                self._upsert_with_conn(conn, owner, copy)
            return dict(copy)

        existing_mem = self.find(owner, order_code)
        if existing_mem is not None and existing_mem.get("status") == "PAID":
            return existing_mem
        if entries and sold_store is not None:
            sold_store.mark_sold_many(entries, order_code, owner, paid_at)
        return self.upsert(owner, copy)

    def list_for(self, owner: str) -> list[dict[str, Any]]:
        now_ts = time.time()
        if self.db_path:
            with transaction(self.db_path) as conn:
                self._expire_db_rows(conn, owner, now_ts)
                rows = conn.execute(
                    "SELECT * FROM orders WHERE owner_key = ? ORDER BY created_ts DESC",
                    (owner,),
                ).fetchall()
            return [self._row_to_order(r) for r in rows]
        with self._guard:
            bucket = self._orders.get(owner, [])
            for entry in bucket:
                self._expire_if_needed(entry, now_ts)
            return [dict(entry) for entry in bucket]

    def find(self, owner: str, code: str) -> dict[str, Any] | None:
        now_ts = time.time()
        if self.db_path:
            with transaction(self.db_path) as conn:
                self._expire_db_rows(conn, owner, now_ts)
                row = conn.execute(
                    "SELECT * FROM orders WHERE owner_key = ? AND code = ?",
                    (owner, code),
                ).fetchone()
            return self._row_to_order(row) if row else None
        with self._guard:
            for entry in self._orders.get(owner, []):
                if entry.get("code") == code:
                    self._expire_if_needed(entry, now_ts)
                    return dict(entry)
        return None

    def find_latest_pending(self, owner: str) -> dict[str, Any] | None:
        for entry in self.list_for(owner):
            if entry.get("status") == "PENDING":
                return entry
        return None

    def update_status(self, owner: str, code: str, status: str, **fields: Any) -> dict[str, Any] | None:
        if self.db_path:
            with transaction(self.db_path) as conn:
                row = conn.execute(
                    "SELECT * FROM orders WHERE owner_key = ? AND code = ?",
                    (owner, code),
                ).fetchone()
                if not row:
                    return None
                order = self._row_to_order(row)
                order["status"] = status
                order.update(fields)
                conn.execute(
                    """
                    UPDATE orders
                    SET status = ?, paid_at = ?, cancelled_at = ?, cancel_reason = ?
                    WHERE owner_key = ? AND code = ?
                    """,
                    (
                        status,
                        order.get("paid_at"),
                        order.get("cancelled_at"),
                        order.get("cancel_reason"),
                        owner,
                        code,
                    ),
                )
            return order
        with self._guard:
            for entry in self._orders.get(owner, []):
                if entry.get("code") == code:
                    entry["status"] = status
                    entry.update(fields)
                    return dict(entry)
        return None


def get_order_store() -> OrderStore:
    db_path = _active_db_path()
    existing = current_app.config.get("ORDERS_STORE")
    if existing is None:
        existing = OrderStore(db_path=db_path)
        current_app.config["ORDERS_STORE"] = existing
    return existing


# =========================================================================== #
# 5. Add-on Venue (Ambil di Tempat), Merch Kirim ke Rumah, Buku Alamat & Tamu
# =========================================================================== #
ADDON_SESSION_KEY = "tiketpov_addons"
MERCH_SESSION_KEY = "tiketpov_merch_delivery"
ADDRESS_SESSION_KEY = "tiketpov_addresses"
ADDRESS_DEFAULT_SESSION_KEY = "tiketpov_default_addr"
GUEST_SESSION_KEY = "tiketpov_guest"
MERCH_SHIPPING_FEE = 18_000

VENUE_ADDONS: tuple[dict[str, Any], ...] = (
    {
        "item_id": "combo-popcorn",
        "name": "Combo Popcorn + Minuman",
        "category": "fnb",
        "category_label": "Makanan",
        "price": 45_000,
        "desc": "1 Popcorn Caramel Jumbo + 1 Minuman Dingin ukuran Large",
        "placeholder": "Contoh: Less sugar, es sedikit, pisah saus",
        "fulfillment": "Ambil di Venue",
        "tone": "amber",
    },
    {
        "item_id": "iced-lemon-tea",
        "name": "Iced Lemon Tea",
        "category": "minuman",
        "category_label": "Minuman",
        "price": 22_000,
        "desc": "Teh lemon segar 500 ml dalam cup eksklusif venue",
        "placeholder": "Contoh: Less sugar, es sedikit, pisah saus",
        "fulfillment": "Ambil di Venue",
        "tone": "teal",
    },
    {
        "item_id": "xxi-tumbler-addon",
        "name": "XXI Tumbler Official",
        "category": "merch",
        "category_label": "Merchandise Resmi",
        "price": 85_000,
        "desc": "Tumbler edisi spesial ambil langsung di booth lounge",
        "placeholder": "Contoh: Ukuran L, kemas terpisah",
        "fulfillment": "Ambil di Venue",
        "tone": "indigo",
    },
    {
        "item_id": "tour-tshirt-addon",
        "name": "Official Tour T-Shirt",
        "category": "merch",
        "category_label": "Merchandise Resmi",
        "price": 250_000,
        "desc": "Kaos resmi Coldplay World Tour (ambil di Gate Booth SUGBK)",
        "placeholder": "Contoh: Ukuran L, kemas terpisah",
        "fulfillment": "Ambil di Venue",
        "tone": "purple",
    },
    {
        "item_id": "tour-totebag-addon",
        "name": "Official Tour Tote Bag",
        "category": "merch",
        "category_label": "Merchandise Resmi",
        "price": 150_000,
        "desc": "Tote bag kanvas resmi tur dunia (ambil di Gate Booth)",
        "placeholder": "Contoh: Ukuran L, kemas terpisah",
        "fulfillment": "Ambil di Venue",
        "tone": "cyan",
    },
)

VENUE_ADDON_MAP: dict[str, dict[str, Any]] = {a["item_id"]: a for a in VENUE_ADDONS}

OFFICIAL_MERCH_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "item_id": "xxi-tumbler-750",
        "name": "XXI Limited Stainless Tumbler 750ml",
        "category": "XXI Exclusive",
        "price": 185_000,
        "desc": "Botol minum stainless double-wall resmi Cinema XXI.",
        "tone": "blue",
        "fulfillment": "Dikirim ke Rumah",
    },
    {
        "item_id": "coldplay-official-tee",
        "name": "Coldplay Music of the Spheres Official Tee",
        "category": "Coldplay Tour Merch",
        "price": 350_000,
        "desc": "Kaos katun combed 24s resmi edisi tur Asia Jakarta.",
        "tone": "purple",
        "fulfillment": "Dikirim ke Rumah",
    },
    {
        "item_id": "xxi-popcorn-tin",
        "name": "XXI Signature Popcorn Bucket Tin Box",
        "category": "XXI Exclusive",
        "price": 120_000,
        "desc": "Kaleng kolektor edisi terbatas dengan tutup kedap udara.",
        "tone": "amber",
        "fulfillment": "Dikirim ke Rumah",
    },
    {
        "item_id": "coldplay-eco-totebag",
        "name": "Coldplay Tour Eco Canvas Tote Bag",
        "category": "Aksesoris",
        "price": 150_000,
        "desc": "Tas kanvas ramah lingkungan berbahan katun daur ulang.",
        "tone": "teal",
        "fulfillment": "Dikirim ke Rumah",
    },
)

OFFICIAL_MERCH_MAP: dict[str, dict[str, Any]] = {m["item_id"]: m for m in OFFICIAL_MERCH_CATALOG}

DEFAULT_ADDRESSES: tuple[dict[str, Any], ...] = ()


class AddonCart:
    """Keranjang Add-on F&B dan Merch yang diambil di venue (persisten di SQLite)."""

    def __init__(self, store: MutableMapping[str, Any] | None = None, db_path: str | None = None) -> None:
        self._explicit_store = store is not None
        self._store = session if store is None else store
        self._db_path = db_path if db_path is not None else (None if self._explicit_store else _active_db_path())
        if self._db_path and not self._explicit_store and has_request_context():
            init_db(self._db_path)

    def _use_db(self) -> bool:
        return bool(self._db_path and not self._explicit_store and has_request_context())

    def _raw(self) -> dict[str, dict[str, Any]]:
        if self._use_db():
            owner = active_order_owner()
            with get_connection(self._db_path) as conn:
                rows = conn.execute(
                    "SELECT item_id, qty, note FROM addon_cart_items WHERE owner_key = ?",
                    (owner,),
                ).fetchall()
            return {row["item_id"]: {"qty": int(row["qty"]), "note": str(row["note"])} for row in rows}
        raw = self._store.get(ADDON_SESSION_KEY, {})
        return raw if isinstance(raw, dict) else {}

    def _save(self, mapping: dict[str, dict[str, Any]]) -> None:
        self._store[ADDON_SESSION_KEY] = mapping
        if hasattr(self._store, "modified"):
            self._store.modified = True  # type: ignore[attr-defined]

    def items(self) -> list[dict[str, Any]]:
        raw = self._raw()
        result: list[dict[str, Any]] = []
        for meta in VENUE_ADDONS:
            entry = raw.get(meta["item_id"])
            if not isinstance(entry, dict):
                continue
            qty = max(0, int(entry.get("qty", 0)))
            if qty <= 0:
                continue
            note = str(entry.get("note", "")).strip()[:120]
            result.append({
                **meta,
                "qty": qty,
                "note": note,
                "line_total": meta["price"] * qty,
            })
        return result

    def set_item(self, item_id: str, qty: int, note: str | None = None) -> bool:
        if item_id not in VENUE_ADDON_MAP:
            return False
        clean_qty = max(0, min(20, int(qty)))
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                if clean_qty == 0:
                    conn.execute(
                        "DELETE FROM addon_cart_items WHERE owner_key = ? AND item_id = ?",
                        (owner, item_id),
                    )
                else:
                    row = conn.execute(
                        "SELECT note FROM addon_cart_items WHERE owner_key = ? AND item_id = ?",
                        (owner, item_id),
                    ).fetchone()
                    prev_note = str(row["note"]) if row else ""
                    clean_note = str(prev_note if note is None else note).strip()[:120]
                    conn.execute(
                        """
                        INSERT INTO addon_cart_items (owner_key, item_id, qty, note)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(owner_key, item_id) DO UPDATE SET
                            qty = excluded.qty,
                            note = excluded.note
                        """,
                        (owner, item_id, clean_qty, clean_note),
                    )
            return True
        raw = dict(self._raw())
        if clean_qty == 0:
            raw.pop(item_id, None)
        else:
            prev = raw.get(item_id) if isinstance(raw.get(item_id), dict) else {}
            clean_note = str(prev.get("note", "") if note is None else note).strip()[:120]
            raw[item_id] = {"qty": clean_qty, "note": clean_note}
        self._save(raw)
        return True

    def clear(self) -> None:
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                conn.execute("DELETE FROM addon_cart_items WHERE owner_key = ?", (owner,))
            return
        self._save({})

    @property
    def count(self) -> int:
        return sum(item["qty"] for item in self.items())

    @property
    def subtotal(self) -> int:
        return sum(item["line_total"] for item in self.items())


class MerchCart:
    """Keranjang Merchandise Fisik (Dikirim ke Rumah, persisten di SQLite)."""

    def __init__(self, store: MutableMapping[str, Any] | None = None, db_path: str | None = None) -> None:
        self._explicit_store = store is not None
        self._store = session if store is None else store
        self._db_path = db_path if db_path is not None else (None if self._explicit_store else _active_db_path())
        if self._db_path and not self._explicit_store and has_request_context():
            init_db(self._db_path)

    def _use_db(self) -> bool:
        return bool(self._db_path and not self._explicit_store and has_request_context())

    def _raw(self) -> dict[str, int]:
        if self._use_db():
            owner = active_order_owner()
            with get_connection(self._db_path) as conn:
                rows = conn.execute(
                    "SELECT item_id, qty FROM merch_cart_items WHERE owner_key = ?",
                    (owner,),
                ).fetchall()
            return {row["item_id"]: int(row["qty"]) for row in rows}
        raw = self._store.get(MERCH_SESSION_KEY, {})
        return raw if isinstance(raw, dict) else {}

    def _save(self, mapping: dict[str, int]) -> None:
        self._store[MERCH_SESSION_KEY] = mapping
        if hasattr(self._store, "modified"):
            self._store.modified = True  # type: ignore[attr-defined]

    def items(self) -> list[dict[str, Any]]:
        raw = self._raw()
        out: list[dict[str, Any]] = []
        for meta in OFFICIAL_MERCH_CATALOG:
            qty = max(0, int(raw.get(meta["item_id"], 0)))
            if qty <= 0:
                continue
            out.append({**meta, "qty": qty, "line_total": meta["price"] * qty})
        return out

    def add(self, item_id: str, delta: int = 1) -> bool:
        if item_id not in OFFICIAL_MERCH_MAP:
            return False
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                row = conn.execute(
                    "SELECT qty FROM merch_cart_items WHERE owner_key = ? AND item_id = ?",
                    (owner, item_id),
                ).fetchone()
                cur_qty = int(row["qty"]) if row else 0
                next_qty = max(0, min(20, cur_qty + int(delta)))
                if next_qty == 0:
                    conn.execute(
                        "DELETE FROM merch_cart_items WHERE owner_key = ? AND item_id = ?",
                        (owner, item_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO merch_cart_items (owner_key, item_id, qty)
                        VALUES (?, ?, ?)
                        ON CONFLICT(owner_key, item_id) DO UPDATE SET qty = excluded.qty
                        """,
                        (owner, item_id, next_qty),
                    )
            return True
        raw = dict(self._raw())
        next_qty = max(0, min(20, int(raw.get(item_id, 0)) + int(delta)))
        if next_qty == 0:
            raw.pop(item_id, None)
        else:
            raw[item_id] = next_qty
        self._save(raw)
        return True

    def set_qty(self, item_id: str, qty: int) -> bool:
        if item_id not in OFFICIAL_MERCH_MAP:
            return False
        clean_qty = max(0, min(20, int(qty)))
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                if clean_qty == 0:
                    conn.execute(
                        "DELETE FROM merch_cart_items WHERE owner_key = ? AND item_id = ?",
                        (owner, item_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO merch_cart_items (owner_key, item_id, qty)
                        VALUES (?, ?, ?)
                        ON CONFLICT(owner_key, item_id) DO UPDATE SET qty = excluded.qty
                        """,
                        (owner, item_id, clean_qty),
                    )
            return True
        raw = dict(self._raw())
        if clean_qty == 0:
            raw.pop(item_id, None)
        else:
            raw[item_id] = clean_qty
        self._save(raw)
        return True

    def clear(self) -> None:
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                conn.execute("DELETE FROM merch_cart_items WHERE owner_key = ?", (owner,))
            return
        self._save({})

    @property
    def count(self) -> int:
        return sum(item["qty"] for item in self.items())

    @property
    def subtotal(self) -> int:
        return sum(item["line_total"] for item in self.items())

    @property
    def shipping_fee(self) -> int:
        return MERCH_SHIPPING_FEE if self.count > 0 else 0


class AddressBook:
    """Buku alamat pengiriman fisik (persisten di SQLite per pengguna)."""

    def __init__(self, store: MutableMapping[str, Any] | None = None, db_path: str | None = None) -> None:
        self._explicit_store = store is not None
        self._store = session if store is None else store
        self._db_path = db_path if db_path is not None else (None if self._explicit_store else _active_db_path())
        if self._db_path and not self._explicit_store and has_request_context():
            init_db(self._db_path)

    def _use_db(self) -> bool:
        return bool(self._db_path and not self._explicit_store and has_request_context())

    def list(self) -> list[dict[str, Any]]:
        if self._use_db():
            owner = active_order_owner()
            with get_connection(self._db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT id, tag, label, recipient, phone, street, city, coords, is_default
                    FROM user_addresses
                    WHERE owner_key = ?
                    ORDER BY created_at ASC
                    """,
                    (owner,),
                ).fetchall()
            custom_list = [
                {
                    "id": row["id"],
                    "tag": row["tag"],
                    "label": row["label"],
                    "recipient": row["recipient"],
                    "phone": row["phone"],
                    "street": row["street"],
                    "city": row["city"],
                    "coords": row["coords"],
                    "is_default": bool(row["is_default"]),
                }
                for row in rows
            ]
            combined = [dict(a, is_default=False) for a in DEFAULT_ADDRESSES] + custom_list
            session_default = str(self._store.get(ADDRESS_DEFAULT_SESSION_KEY) or "")
            has_db_default = any(a["is_default"] for a in custom_list)
            if not has_db_default and combined:
                target_id = session_default if any(a["id"] == session_default for a in combined) else combined[0]["id"]
                for addr in combined:
                    addr["is_default"] = addr["id"] == target_id
            return combined

        custom = self._store.get(ADDRESS_SESSION_KEY, [])
        custom_list = [dict(a) for a in custom if isinstance(a, dict)] if isinstance(custom, list) else []
        combined = [dict(a) for a in DEFAULT_ADDRESSES] + custom_list
        if not combined:
            return []
        default_id = str(self._store.get(ADDRESS_DEFAULT_SESSION_KEY) or combined[0]["id"])
        has_match = any(a["id"] == default_id for a in combined)
        if not has_match:
            default_id = combined[0]["id"]
        for addr in combined:
            addr["is_default"] = addr["id"] == default_id
        return combined

    def active(self) -> dict[str, Any] | None:
        all_addrs = self.list()
        if not all_addrs:
            return None
        return next((a for a in all_addrs if a.get("is_default")), all_addrs[0])

    def set_default(self, addr_id: str) -> bool:
        if not any(a["id"] == addr_id for a in self.list()):
            return False
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                conn.execute("UPDATE user_addresses SET is_default = 0 WHERE owner_key = ?", (owner,))
                conn.execute(
                    "UPDATE user_addresses SET is_default = 1 WHERE owner_key = ? AND id = ?",
                    (owner, addr_id),
                )
            self._store[ADDRESS_DEFAULT_SESSION_KEY] = addr_id
            if hasattr(self._store, "modified"):
                self._store.modified = True  # type: ignore[attr-defined]
            return True
        self._store[ADDRESS_DEFAULT_SESSION_KEY] = addr_id
        if hasattr(self._store, "modified"):
            self._store.modified = True  # type: ignore[attr-defined]
        return True

    def delete(self, addr_id: str) -> bool:
        clean_id = str(addr_id or "").strip()
        if not clean_id:
            return False
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                row = conn.execute(
                    "SELECT is_default FROM user_addresses WHERE owner_key = ? AND id = ?",
                    (owner, clean_id),
                ).fetchone()
                if row is None:
                    return False
                was_default = bool(row["is_default"])
                conn.execute(
                    "DELETE FROM user_addresses WHERE owner_key = ? AND id = ?",
                    (owner, clean_id),
                )
                next_default_id = ""
                if was_default:
                    nxt = conn.execute(
                        "SELECT id FROM user_addresses WHERE owner_key = ? ORDER BY created_at ASC LIMIT 1",
                        (owner,),
                    ).fetchone()
                    if nxt is not None:
                        next_default_id = str(nxt["id"])
                        conn.execute(
                            "UPDATE user_addresses SET is_default = 1 WHERE owner_key = ? AND id = ?",
                            (owner, next_default_id),
                        )
            if was_default or str(self._store.get(ADDRESS_DEFAULT_SESSION_KEY) or "") == clean_id:
                if next_default_id:
                    self._store[ADDRESS_DEFAULT_SESSION_KEY] = next_default_id
                else:
                    self._store.pop(ADDRESS_DEFAULT_SESSION_KEY, None)
                if hasattr(self._store, "modified"):
                    self._store.modified = True  # type: ignore[attr-defined]
            return True

        custom = self._store.get(ADDRESS_SESSION_KEY, [])
        custom_list = [dict(a) for a in custom if isinstance(a, dict)] if isinstance(custom, list) else []
        remaining = [a for a in custom_list if a.get("id") != clean_id]
        if len(remaining) == len(custom_list):
            return False
        self._store[ADDRESS_SESSION_KEY] = remaining
        if str(self._store.get(ADDRESS_DEFAULT_SESSION_KEY) or "") == clean_id:
            if remaining:
                self._store[ADDRESS_DEFAULT_SESSION_KEY] = remaining[0]["id"]
            else:
                self._store.pop(ADDRESS_DEFAULT_SESSION_KEY, None)
        if hasattr(self._store, "modified"):
            self._store.modified = True  # type: ignore[attr-defined]
        return True

    def add(
        self,
        *,
        tag: str,
        label: str,
        recipient: str,
        phone: str,
        street: str,
        city: str,
        make_default: bool = True,
    ) -> dict[str, Any]:
        entry = {
            "id": f"addr-{secrets.token_hex(3)}",
            "tag": (tag or "Rumah").strip()[:20],
            "label": (label or f"{tag or 'Alamat'} Baru").strip()[:50],
            "recipient": (recipient or "Penerima").strip()[:60],
            "phone": (phone or "+62 812 3456 7890").strip()[:30],
            "street": street.strip()[:160],
            "city": city.strip()[:80],
            "coords": "-6.3689, 106.8317",
        }
        if self._use_db():
            owner = active_order_owner()
            with transaction(self._db_path) as conn:
                if make_default:
                    conn.execute("UPDATE user_addresses SET is_default = 0 WHERE owner_key = ?", (owner,))
                conn.execute(
                    """
                    INSERT INTO user_addresses
                        (id, owner_key, tag, label, recipient, phone, street, city, coords, is_default, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry["id"],
                        owner,
                        entry["tag"],
                        entry["label"],
                        entry["recipient"],
                        entry["phone"],
                        entry["street"],
                        entry["city"],
                        entry["coords"],
                        1 if make_default else 0,
                        time.time(),
                    ),
                )
            if make_default:
                self._store[ADDRESS_DEFAULT_SESSION_KEY] = entry["id"]
                if hasattr(self._store, "modified"):
                    self._store.modified = True  # type: ignore[attr-defined]
            return {**entry, "is_default": bool(make_default)}

        custom = self._store.get(ADDRESS_SESSION_KEY, [])
        custom_list = [dict(a) for a in custom if isinstance(a, dict)] if isinstance(custom, list) else []
        custom_list.append(entry)
        self._store[ADDRESS_SESSION_KEY] = custom_list[-4:]
        if make_default:
            self._store[ADDRESS_DEFAULT_SESSION_KEY] = entry["id"]
        if hasattr(self._store, "modified"):
            self._store.modified = True  # type: ignore[attr-defined]
        return entry


def migrate_guest_state(sess_owner_token: str | None, user_email: str, db_path: str | None) -> None:
    """Pindahkan keranjang, add-on, merch, alamat, dan pesanan tamu ke akun user saat login."""
    if not sess_owner_token or not user_email or not db_path:
        return
    src_owner = f"sess:{sess_owner_token}"
    dst_owner = f"user:{user_email.strip().lower()}"
    if src_owner == dst_owner:
        return
    init_db(db_path)
    with transaction(db_path) as conn:
        # 1. Keranjang tiket (tetap hormati batas MAX_CART_ITEMS)
        existing_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM cart_items WHERE owner_key = ?",
            (dst_owner,),
        ).fetchone()["cnt"]
        src_items = conn.execute(
            "SELECT item_key, screening_key, payload_json, position, updated_at FROM cart_items WHERE owner_key = ? ORDER BY position ASC",
            (src_owner,),
        ).fetchall()
        max_pos_row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) AS mp FROM cart_items WHERE owner_key = ?",
            (dst_owner,),
        ).fetchone()
        next_pos = int(max_pos_row["mp"]) + 1
        for row in src_items:
            already = conn.execute(
                "SELECT 1 FROM cart_items WHERE owner_key = ? AND item_key = ?",
                (dst_owner, row["item_key"]),
            ).fetchone()
            if already or existing_count >= MAX_CART_ITEMS:
                continue
            conn.execute(
                """
                INSERT INTO cart_items (owner_key, item_key, screening_key, payload_json, position, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (dst_owner, row["item_key"], row["screening_key"], row["payload_json"], next_pos, row["updated_at"]),
            )
            next_pos += 1
            existing_count += 1
        conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (src_owner,))

        # 2. Add-on F&B
        for row in conn.execute("SELECT item_id, qty, note FROM addon_cart_items WHERE owner_key = ?", (src_owner,)).fetchall():
            conn.execute(
                """
                INSERT INTO addon_cart_items (owner_key, item_id, qty, note)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(owner_key, item_id) DO UPDATE SET
                    qty = MIN(20, addon_cart_items.qty + excluded.qty),
                    note = CASE WHEN excluded.note != '' THEN excluded.note ELSE addon_cart_items.note END
                """,
                (dst_owner, row["item_id"], row["qty"], row["note"]),
            )
        conn.execute("DELETE FROM addon_cart_items WHERE owner_key = ?", (src_owner,))

        # 3. Merchandise
        for row in conn.execute("SELECT item_id, qty FROM merch_cart_items WHERE owner_key = ?", (src_owner,)).fetchall():
            conn.execute(
                """
                INSERT INTO merch_cart_items (owner_key, item_id, qty)
                VALUES (?, ?, ?)
                ON CONFLICT(owner_key, item_id) DO UPDATE SET
                    qty = MIN(20, merch_cart_items.qty + excluded.qty)
                """,
                (dst_owner, row["item_id"], row["qty"]),
            )
        conn.execute("DELETE FROM merch_cart_items WHERE owner_key = ?", (src_owner,))

        # 4. Alamat & Pesanan
        conn.execute("UPDATE user_addresses SET owner_key = ? WHERE owner_key = ?", (dst_owner, src_owner))
        conn.execute("UPDATE orders SET owner_key = ? WHERE owner_key = ?", (dst_owner, src_owner))
        conn.execute("UPDATE sold_seats SET owner_key = ? WHERE owner_key = ?", (dst_owner, src_owner))


def is_guest_checkout() -> bool:
    return bool(session.get(GUEST_SESSION_KEY))


def set_guest_checkout(enabled: bool) -> None:
    if enabled:
        session[GUEST_SESSION_KEY] = True
    else:
        session.pop(GUEST_SESSION_KEY, None)
    session.modified = True
