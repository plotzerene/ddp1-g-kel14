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
from typing import Any, MutableMapping
import secrets
import threading
import time

from flask import current_app, session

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
        )


class Cart:
    """Pembungkus keranjang di session. Pakai: `Cart().add(item)` / `Cart().items()`."""

    def __init__(self, store: MutableMapping[str, Any] | None = None) -> None:
        self._store = session if store is None else store

    def _raw(self) -> list[dict[str, Any]]:
        raw = self._store.get(CART_SESSION_KEY, [])
        return raw if isinstance(raw, list) else []

    def _save(self, items: list[CartItem]) -> None:
        self._store[CART_SESSION_KEY] = [item.to_dict() for item in items]
        if hasattr(self._store, "modified"):
            self._store.modified = True     # type: ignore[attr-defined]

    def items(self) -> list[CartItem]:
        return [CartItem.from_dict(entry) for entry in self._raw() if isinstance(entry, dict)]

    def add(self, item: CartItem) -> str:
        """Mengembalikan 'added', 'exists' (kursi sudah ada), atau 'full'."""
        items = self.items()
        if any(existing.key == item.key for existing in items):
            return "exists"
        if len(items) >= MAX_CART_ITEMS:
            return "full"
        self._save(items + [item])
        return "added"

    def remove(self, index: int) -> bool:
        items = self.items()
        if not 0 <= index < len(items):
            return False
        del items[index]
        self._save(items)
        return True

    def clear(self) -> None:
        self._save([])

    @property
    def count(self) -> int:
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


DEFAULT_CINEMA_NAME = "AGORA MALL XXI"
DEFAULT_CINEMA_DATE = "Sabtu, 14 Nov 2026"
DEFAULT_CINEMA_TIME = "19:00 WIB"


def make_booking_seat_key(
    venue_id: str,
    seat_id: str,
    event_id: str = "",
    cinema: str = "",
    show_date: str = "",
    show_time: str = "",
) -> str:
    """Kunci komposit booking kursi (anti double-booking per film+bioskop+tanggal+jam)."""
    vid = str(venue_id or "").strip()
    sid = str(seat_id or "").strip()
    if vid.startswith("gbk"):
        return f"{vid}|{sid}"
    ev = str(event_id or "").strip().lower()
    cin = str(cinema or DEFAULT_CINEMA_NAME).strip().lower()
    dt = str(show_date or DEFAULT_CINEMA_DATE).strip().lower()
    tm = str(show_time or DEFAULT_CINEMA_TIME).strip().lower()
    if tm.endswith(" wib"):
        tm = tm[:-4].strip()
    return f"{vid}|{sid}|{ev}|{cin}|{dt}|{tm}"


def booking_key_for_item(item: dict[str, Any] | CartItem) -> str:
    """Bangun kunci komposit booking kursi dari objek CartItem atau dict item."""
    if isinstance(item, CartItem):
        pov = item.pov if isinstance(item.pov, dict) else {}
        return make_booking_seat_key(
            item.venue_id,
            item.seat_id,
            event_id=item.event_id,
            cinema=str(pov.get("cinema_name") or ""),
            show_date=str(pov.get("show_date") or ""),
            show_time=str(pov.get("show_time") or ""),
        )
    pov = item.get("pov") if isinstance(item.get("pov"), dict) else {}
    return make_booking_seat_key(
        str(item.get("venue_id") or ""),
        str(item.get("seat_id") or ""),
        event_id=str(item.get("event_id") or ""),
        cinema=str(pov.get("cinema_name") or ""),
        show_date=str(pov.get("show_date") or ""),
        show_time=str(pov.get("show_time") or ""),
    )


class SeatAlreadyBookedError(Exception):
    """Dilempar saat kursi sudah terpesan (PAID) oleh pesanan lain."""

    def __init__(self, seat_keys: list[str]) -> None:
        self.seat_keys = list(seat_keys)
        super().__init__("Kursi yang dipilih sudah dipesan oleh pembeli lain.")


class OrderStore:
    """Penyimpan daftar pesanan persisten (PENDING, PAID, CANCELLED, EXPIRED) di DB (Supabase/SQLite)."""

    def __init__(self, db_path: str | None = None) -> None:
        self._guard = threading.Lock()
        self._db_path = db_path

    @staticmethod
    def _expire_if_needed(entry: dict[str, Any], now_ts: float) -> bool:
        if entry.get("status") == "PENDING" and float(entry.get("expires_ts", 0)) <= now_ts:
            entry["status"] = "EXPIRED"
            entry.setdefault("cancelled_at", time.strftime("%d %b %Y · %H.%M WIB"))
            entry.setdefault("cancel_reason", "Batas waktu pembayaran berakhir")
            return True
        return False

    def _sync_order_tables(self, db: Any, owner: str, order: dict[str, Any]) -> None:
        import json
        from datetime import datetime, timezone

        code = str(order.get("code") or "")
        status = str(order.get("status") or "PENDING")
        mode = str(order.get("mode") or "ticket")
        buyer = order.get("buyer") or {}
        totals = order.get("totals") or {}
        now_iso = datetime.now(timezone.utc).isoformat()
        created_at = str(order.get("created_at") or now_iso)
        expires_ts = float(order.get("expires_ts") or 0.0)
        payload_json = json.dumps(order, ensure_ascii=False)

        db.execute(
            """
            INSERT INTO orders (
                code, owner, status, mode, buyer_name, buyer_email,
                method_key, method_label, payment_code, total_amount,
                payload_json, created_at, updated_at, expires_ts
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                owner = EXCLUDED.owner,
                status = EXCLUDED.status,
                mode = EXCLUDED.mode,
                buyer_name = EXCLUDED.buyer_name,
                buyer_email = EXCLUDED.buyer_email,
                method_key = EXCLUDED.method_key,
                method_label = EXCLUDED.method_label,
                payment_code = EXCLUDED.payment_code,
                total_amount = EXCLUDED.total_amount,
                payload_json = EXCLUDED.payload_json,
                updated_at = EXCLUDED.updated_at,
                expires_ts = EXCLUDED.expires_ts
            """,
            (
                code,
                owner,
                status,
                mode,
                str(buyer.get("name") or ""),
                str(buyer.get("email") or ""),
                str(order.get("method_key") or ""),
                str(order.get("method") or ""),
                str(order.get("payment_code") or ""),
                int(totals.get("total") or 0),
                payload_json,
                created_at,
                now_iso,
                expires_ts,
            ),
        )

        db.execute("DELETE FROM order_items WHERE order_code = ?", (code,))
        items = order.get("items") or []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            db.execute(
                """
                INSERT INTO order_items (
                    order_code, event_id, venue_id, seat_id, seat_label, category, price, pov_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    str(entry.get("event_id") or ""),
                    str(entry.get("venue_id") or ""),
                    str(entry.get("seat_id") or ""),
                    str(entry.get("seat_label") or ""),
                    str(entry.get("category") or ""),
                    int(entry.get("price") or 0),
                    json.dumps(entry.get("pov") or {}, ensure_ascii=False),
                ),
            )

        if status in ("CANCELLED", "EXPIRED"):
            db.execute("DELETE FROM booked_seats WHERE order_code = ?", (code,))
        elif status in ("PAID", "PENDING"):
            conflicts: list[str] = []
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                venue_id = str(entry.get("venue_id") or "")
                seat_id = str(entry.get("seat_id") or "")
                if not venue_id or not seat_id:
                    continue
                seat_key = booking_key_for_item(entry)
                existing_seat = db.fetchone(
                    "SELECT order_code, status FROM booked_seats WHERE seat_key = ?",
                    (seat_key,),
                )
                if (
                    existing_seat
                    and existing_seat.get("status") == "PAID"
                    and str(existing_seat.get("order_code") or "") != code
                ):
                    conflicts.append(seat_key)
            if conflicts:
                raise SeatAlreadyBookedError(conflicts)
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                venue_id = str(entry.get("venue_id") or "")
                seat_id = str(entry.get("seat_id") or "")
                if not venue_id or not seat_id:
                    continue
                seat_key = booking_key_for_item(entry)
                db.execute(
                    """
                    INSERT INTO booked_seats (
                        seat_key, order_code, owner, event_id, venue_id, seat_id, status, expires_ts, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(seat_key) DO UPDATE SET
                        order_code = EXCLUDED.order_code,
                        owner = EXCLUDED.owner,
                        status = EXCLUDED.status,
                        expires_ts = EXCLUDED.expires_ts
                    """,
                    (
                        seat_key,
                        code,
                        owner,
                        str(entry.get("event_id") or ""),
                        venue_id,
                        seat_id,
                        status,
                        expires_ts,
                        now_iso,
                    ),
                )

    def upsert(self, owner: str, order: dict[str, Any]) -> dict[str, Any]:
        from engines.db import get_connection

        copy = dict(order)
        with self._guard:
            with get_connection(self._db_path) as db:
                self._sync_order_tables(db, owner, copy)
                db.commit()
        return dict(copy)

    def list_for(self, owner: str) -> list[dict[str, Any]]:
        import json
        from engines.db import get_connection

        now_ts = time.time()
        results: list[dict[str, Any]] = []
        with self._guard:
            with get_connection(self._db_path) as db:
                rows = db.fetchall(
                    "SELECT payload_json FROM orders WHERE owner = ? ORDER BY updated_at DESC LIMIT 50",
                    (owner,),
                )
                dirty = False
                for row in rows:
                    try:
                        entry = json.loads(row["payload_json"])
                    except (TypeError, ValueError):
                        continue
                    if self._expire_if_needed(entry, now_ts):
                        self._sync_order_tables(db, owner, entry)
                        dirty = True
                    results.append(entry)
                if dirty:
                    db.commit()
        return results

    def find(self, owner: str, code: str) -> dict[str, Any] | None:
        import json
        from engines.db import get_connection

        now_ts = time.time()
        with self._guard:
            with get_connection(self._db_path) as db:
                row = db.fetchone(
                    "SELECT payload_json FROM orders WHERE owner = ? AND code = ?",
                    (owner, code),
                )
                if not row:
                    return None
                try:
                    entry = json.loads(row["payload_json"])
                except (TypeError, ValueError):
                    return None
                if self._expire_if_needed(entry, now_ts):
                    self._sync_order_tables(db, owner, entry)
                    db.commit()
                return dict(entry)

    def find_latest_pending(self, owner: str) -> dict[str, Any] | None:
        for entry in self.list_for(owner):
            if entry.get("status") == "PENDING":
                return entry
        return None

    def update_status(self, owner: str, code: str, status: str, **fields: Any) -> dict[str, Any] | None:
        import json
        from engines.db import get_connection

        with self._guard:
            with get_connection(self._db_path) as db:
                row = db.fetchone(
                    "SELECT payload_json FROM orders WHERE owner = ? AND code = ?",
                    (owner, code),
                )
                if not row:
                    return None
                try:
                    entry = json.loads(row["payload_json"])
                except (TypeError, ValueError):
                    return None
                entry["status"] = status
                entry.update(fields)
                self._sync_order_tables(db, owner, entry)
                db.commit()
                return dict(entry)

    def find_booked_conflicts(
        self,
        seat_keys: list[str],
        *,
        exclude_order_code: str | None = None,
    ) -> list[str]:
        from engines.db import get_connection

        conflicts: list[str] = []
        if not seat_keys:
            return conflicts
        with get_connection(self._db_path) as db:
            for key in seat_keys:
                row = db.fetchone(
                    "SELECT order_code, status FROM booked_seats WHERE seat_key = ?",
                    (key,),
                )
                if (
                    row
                    and row.get("status") == "PAID"
                    and (not exclude_order_code or str(row.get("order_code") or "") != exclude_order_code)
                ):
                    conflicts.append(key)
        return conflicts

    def is_seat_booked(self, seat_key: str) -> bool:
        from engines.db import get_connection

        with get_connection(self._db_path) as db:
            row = db.fetchone(
                "SELECT status FROM booked_seats WHERE seat_key = ?",
                (seat_key,),
            )
            return bool(row and row.get("status") == "PAID")


def get_order_store() -> OrderStore:
    return current_app.config.setdefault("ORDERS_STORE", OrderStore())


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

DEFAULT_ADDRESSES: tuple[dict[str, Any], ...] = (
    {
        "id": "addr-depok",
        "tag": "Kampus",
        "label": "Kampus Universitas Indonesia, Depok (Utama)",
        "recipient": "Evans Kano",
        "phone": "+62 812 3456 7890",
        "street": "Kampus Universitas Indonesia, Depok, Jawa Barat 16424",
        "city": "Kota Depok, Jawa Barat - 16424",
        "coords": "-6.3646, 106.8287",
    },
    {
        "id": "addr-fasilkom",
        "tag": "Fakultas",
        "label": "Fasilkom Universitas Indonesia, Depok",
        "recipient": "Evans Kano",
        "phone": "+62 812 3456 7890",
        "street": "Gedung Fasilkom UI, Kampus Universitas Indonesia, Depok",
        "city": "Kota Depok, Jawa Barat - 16424",
        "coords": "-6.3646, 106.8287",
    },
)


class AddonCart:
    """Keranjang Add-on F&B dan Merch yang diambil di venue (terikat timer kursi)."""

    def __init__(self, store: MutableMapping[str, Any] | None = None) -> None:
        self._store = session if store is None else store

    def _raw(self) -> dict[str, dict[str, Any]]:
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
        raw = dict(self._raw())
        clean_qty = max(0, min(20, int(qty)))
        if clean_qty == 0:
            raw.pop(item_id, None)
        else:
            prev = raw.get(item_id) if isinstance(raw.get(item_id), dict) else {}
            clean_note = str(prev.get("note", "") if note is None else note).strip()[:120]
            raw[item_id] = {"qty": clean_qty, "note": clean_note}
        self._save(raw)
        return True

    def clear(self) -> None:
        self._save({})

    @property
    def count(self) -> int:
        return sum(item["qty"] for item in self.items())

    @property
    def subtotal(self) -> int:
        return sum(item["line_total"] for item in self.items())


class MerchCart:
    """Keranjang Merchandise Fisik (Dikirim ke Rumah, bebas countdown kursi)."""

    def __init__(self, store: MutableMapping[str, Any] | None = None) -> None:
        self._store = session if store is None else store

    def _raw(self) -> dict[str, int]:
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
        raw = dict(self._raw())
        clean_qty = max(0, min(20, int(qty)))
        if clean_qty == 0:
            raw.pop(item_id, None)
        else:
            raw[item_id] = clean_qty
        self._save(raw)
        return True

    def clear(self) -> None:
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
    """Buku alamat pengiriman fisik untuk pesanan merchandise."""

    def __init__(self, store: MutableMapping[str, Any] | None = None) -> None:
        self._store = session if store is None else store

    def list(self) -> list[dict[str, Any]]:
        custom = self._store.get(ADDRESS_SESSION_KEY, [])
        custom_list = [dict(a) for a in custom if isinstance(a, dict)] if isinstance(custom, list) else []
        combined = [dict(a) for a in DEFAULT_ADDRESSES] + custom_list
        default_id = str(self._store.get(ADDRESS_DEFAULT_SESSION_KEY) or DEFAULT_ADDRESSES[0]["id"])
        has_match = any(a["id"] == default_id for a in combined)
        if not has_match and combined:
            default_id = combined[0]["id"]
        for addr in combined:
            addr["is_default"] = addr["id"] == default_id
        return combined

    def active(self) -> dict[str, Any]:
        all_addrs = self.list()
        return next((a for a in all_addrs if a.get("is_default")), all_addrs[0])

    def set_default(self, addr_id: str) -> bool:
        if not any(a["id"] == addr_id for a in self.list()):
            return False
        self._store[ADDRESS_DEFAULT_SESSION_KEY] = addr_id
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
        custom = self._store.get(ADDRESS_SESSION_KEY, [])
        custom_list = [dict(a) for a in custom if isinstance(a, dict)] if isinstance(custom, list) else []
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
        custom_list.append(entry)
        # Keep cookie size bounded
        self._store[ADDRESS_SESSION_KEY] = custom_list[-4:]
        if make_default:
            self._store[ADDRESS_DEFAULT_SESSION_KEY] = entry["id"]
        if hasattr(self._store, "modified"):
            self._store.modified = True  # type: ignore[attr-defined]
        return entry


def is_guest_checkout() -> bool:
    return bool(session.get(GUEST_SESSION_KEY))


def set_guest_checkout(enabled: bool) -> None:
    if enabled:
        session[GUEST_SESSION_KEY] = True
    else:
        session.pop(GUEST_SESSION_KEY, None)
    session.modified = True
