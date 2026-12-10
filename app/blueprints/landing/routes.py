"""
routes.py (landing) untuk halaman utama titiket.com (Light & Dark Mode).

Menampilkan hero spotlight, carousel promo, katalog 6 film resmi dari
movies_catalog.json, spotlight konser Coldplay GBK, promo SSO UI,
kartu studio Cinema XXI, dan pratinjau titiket.food.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request, url_for

from ...shared_state import EVENTS, OFFICIAL_MERCH_CATALOG, Cart, MerchCart, get_event, price_for_film_venue
from engines.catalog_engine import catalog_by_id as load_catalog_by_id, display_rating, movies_by_status, resolve_poster_url
from engines.recommender_engine import recommend_movies, score_movies
from app.blueprints.onboarding.routes import reset_user_onboarding, resolve_user_onboarding

landing_bp = Blueprint("landing", __name__, template_folder="templates")
CATALOG_PATH = Path(__file__).resolve().parents[3] / "movies_catalog.json"

STUDIOS = (
    ("regular", "Studio Deluxe", "Nikmati tontonan dengan kursi yang nyaman dan harga terjangkau.",
     "images/xxi_regular_studio.jpg"),
    ("premiere", "The Premiere",
     "Rasakan kemewahan kursi premium serta makanan ala restoran dengan servis terbaik.",
     "images/xxi_the_premiere.jpg"),
    ("imax", "Studio IMAX", "Rasakan bedanya nonton film high definition dengan sistem proyeksi laser 4K.",
     "images/xxi_imax_studio.jpg"),
)

FOOD_HIGHLIGHTS = (
    ("Combo Caramel Large", "1 Popcorn Caramel Jumbo + 2 Minuman Dingin", 68_000),
    ("Truffle Fries Cinema", "Kentang goreng renyah dengan saus keju truffle", 42_000),
    ("Concert Hydration Pack", "2 Air Mineral + Tumbler Edisi Coldplay GBK", 55_000),
)


def _catalog_by_id() -> dict[str, dict]:
    return load_catalog_by_id()


def _card_from_event(event, catalog: dict[str, dict], *, is_extra: bool = False) -> dict:
    is_concert = event.kind == "concert"
    if is_concert:
        return {
            "event": event,
            "kind": "concert",
            "is_concert": True,
            "is_extra": is_extra,
            "badge": "LIVE",
            "badge_variant": "gold",
            "meta_line": "Stadion Utama GBK \u2022 Konser Musik",
            "detail_endpoint": "events.coldplay_overview",
            "detail_slug": None,
            "rating": 9.4,
            "min_price": 800_000,
            "status_badge": "Konser Musik",
            "trailer_embed": "",
            "is_coming_soon": False,
            "formats": "concert",
            "days": "tomorrow",
            "is_nearby": False,
        }
    meta = catalog.get(event.event_id, {})
    raw_age = str(meta.get("age_rating", "R13+"))
    badge = "SU" if raw_age == "SU" else (raw_age if raw_age.startswith(("R", "D")) else f"R{raw_age}")
    genres_list = list(meta.get("genres", []))
    genres = "/".join(genres_list[:2])
    duration = meta.get("duration", "115 Menit")
    min_price = min(
        (price_for_film_venue(event.event_id, v) for v in event.venues),
        default=50_000,
    )
    embed_id = meta.get("trailer_youtube_id") or meta.get("embed_id")
    trailer_embed = f"https://www.youtube-nocookie.com/embed/{embed_id}" if embed_id else ""
    is_coming_soon = meta.get("status") == "coming_soon"
    formats = " ".join(event.venues)
    days = "tomorrow" if is_coming_soon else "today tomorrow"
    return {
        "event": event,
        "kind": "film",
        "is_concert": False,
        "is_extra": is_extra,
        "badge": badge,
        "badge_variant": "teal" if badge == "SU" else "gold",
        "meta_line": f"2D \u2022 {duration} \u2022 {genres}" if genres else f"2D \u2022 {duration}",
        "detail_endpoint": "events.movie",
        "detail_slug": event.event_id,
        "rating": display_rating(meta),
        "popularity": float(meta.get("popularity") or 0.0),
        "release_date": str(meta.get("release_date") or ""),
        "year": meta.get("year") or "",
        "genres_list": genres_list,
        "genres_str": " ".join(g.lower() for g in genres_list),
        "poster_src": resolve_poster_url(meta) if meta else "",
        "min_price": min_price,
        "status_badge": meta.get("status_badge", "Sedang Tayang"),
        "trailer_embed": trailer_embed,
        "is_coming_soon": is_coming_soon,
        "formats": formats,
        "days": days,
        "is_nearby": not is_coming_soon,
        "match_score": 0,
        "default_order": 0,
    }


QUICK_FILTER_CHIPS: tuple[tuple[str, str], ...] = (
    ("all", "Semua"),
    ("film", "Film Bioskop"),
    ("imax", "IMAX"),
    ("concert", "Konser"),
)


@landing_bp.get("/home")
def index():
    catalog = _catalog_by_id()
    if request.args.get("demo_reset") == "1":
        reset_user_onboarding()
    onboarding_state, user_prefs = resolve_user_onboarding()
    has_ml_recs = onboarding_state == "completed" and bool(user_prefs)

    # 1. Pool Lagi Tayang (100% dari API status=now_playing) + Konser Coldplay GBK (event terpisah)
    api_now_playing = sorted(
        movies_by_status("now_playing"),
        key=lambda m: (float(m.get("popularity") or 0.0), str(m.get("release_date") or "")),
        reverse=True,
    )
    now_playing_cards: list[dict] = []
    now_playing_ids: set[str] = set()

    for idx, movie in enumerate(api_now_playing):
        mid = movie.get("id")
        if not mid or mid in now_playing_ids:
            continue
        ev = get_event(mid)
        if ev is None:
            continue
        card = _card_from_event(ev, catalog, is_extra=False)
        card["default_order"] = idx
        now_playing_cards.append(card)
        now_playing_ids.add(mid)

    # Auto-sorting Lagi Tayang saat onboarding completed (hormati batas usia & simpan default_order)
    if has_ml_recs and user_prefs:
        scores = score_movies(
            list(now_playing_ids),
            liked_movie_ids=user_prefs.get("liked_movie_ids"),
            favorite_genres=user_prefs.get("favorite_genres"),
            age=user_prefs.get("age"),
        )
        filtered_cards: list[dict] = []
        for card in now_playing_cards:
            sc = scores.get(card["event"].event_id)
            if sc and not sc["age_allowed"]:
                continue
            card["match_score"] = sc["match_score"] if sc else 0
            filtered_cards.append(card)
        if filtered_cards:
            filtered_cards.sort(
                key=lambda c: (c["match_score"], c.get("popularity", 0.0)),
                reverse=True,
            )
            now_playing_cards = filtered_cards

    # Tambahkan Konser Coldplay GBK sebagai event terpisah di urutan yang wajar
    concert_ev = EVENTS.get("coldplay-gbk")
    if concert_ev is not None:
        concert_card = _card_from_event(concert_ev, catalog, is_extra=False)
        concert_card["default_order"] = len(now_playing_cards)
        concert_card["match_score"] = 50
        insert_pos = min(9, len(now_playing_cards))
        now_playing_cards.insert(insert_pos, concert_card)

    # Tandai 10 kartu pertama sebagai visible awal, sisanya muncul via "Lihat semua" / filter / cari
    for i, card in enumerate(now_playing_cards):
        card["is_extra"] = i >= 10

    # Kumpulkan daftar genre unik untuk dropdown "Genre"
    genre_counts: dict[str, int] = {}
    for card in now_playing_cards:
        for g in card.get("genres_list") or []:
            genre_counts[g] = genre_counts.get(g, 0) + 1
    all_genres_list = [g for g, _ in sorted(genre_counts.items(), key=lambda x: (-x[1], x[0]))]

    # 2. Carousel Promo Utama (Coldplay GBK + 8 film teratas Lagi Tayang API)
    featured_slides: list[dict] = []
    if concert_ev is not None:
        featured_slides.append({**_card_from_event(concert_ev, catalog), "carousel_tag": "KONSER MUSIK"})
    promo_tags = (
        "SEDANG TAYANG",
        "POPULER DI XXI",
        "IMAX READY",
        "PILIHAN PENONTON",
        "SEDANG TAYANG",
        "REKOMENDASI",
        "SEDANG TAYANG",
        "BARU RILIS",
    )
    for idx, card in enumerate([c for c in now_playing_cards if not c["is_concert"]][:8]):
        featured_slides.append({**card, "carousel_tag": promo_tags[idx % len(promo_tags)]})

    # 3. Rekomendasi Untukmu (hanya saat completed)
    recommended_movies = (
        recommend_movies(
            liked_movie_ids=user_prefs.get("liked_movie_ids"),
            favorite_genres=user_prefs.get("favorite_genres"),
            age=user_prefs.get("age"),
            limit=8,
        )
        if has_ml_recs and user_prefs
        else []
    )
    for rec in recommended_movies:
        meta = catalog.get(rec["id"], {})
        yt_id = meta.get("trailer_youtube_id") or meta.get("embed_id")
        rec["trailer_embed"] = f"https://www.youtube-nocookie.com/embed/{yt_id}" if yt_id else ""
        rec["viz_url"] = url_for("visualizer.index", type="cinema", film=rec["id"])
        rec["is_coming_soon"] = meta.get("status") == "coming_soon"
        rec["display_rating"] = display_rating(meta) if meta else display_rating(rec)

    # 4. Coming Soon (100% dari API status=coming_soon, deduplikasi ketat terhadap now_playing)
    api_coming_soon = sorted(
        movies_by_status("coming_soon"),
        key=lambda m: (str(m.get("release_date") or ""), float(m.get("popularity") or 0.0)),
        reverse=False,
    )
    coming_soon_cards: list[dict] = []
    seen_soon: set[str] = set()
    for movie in api_coming_soon:
        mid = movie.get("id")
        if not mid or mid in now_playing_ids or mid in seen_soon:
            continue
        ev = get_event(mid)
        if ev is None:
            continue
        coming_soon_cards.append(_card_from_event(ev, catalog, is_extra=False))
        seen_soon.add(mid)
        if len(coming_soon_cards) >= 10:
            break

    return render_template(
        "landing/index.html",
        events=list(EVENTS.values()),
        featured_slides=featured_slides,
        now_playing_cards=now_playing_cards,
        coming_soon_cards=coming_soon_cards,
        quick_filter_chips=QUICK_FILTER_CHIPS,
        all_genres_list=all_genres_list,
        concert_event=concert_ev,
        studios=STUDIOS,
        food_items=FOOD_HIGHLIGHTS,
        merch_catalog=OFFICIAL_MERCH_CATALOG,
        recommended_movies=recommended_movies,
        has_ml_recs=has_ml_recs,
        onboarding_state=onboarding_state,
    )


@landing_bp.post("/api/merch-cart/add")
def api_merch_add():
    data = request.get_json(silent=True) or dict(request.form)
    item_id = str(data.get("item_id", "")).strip()
    delta = int(data.get("delta", 1) or 1)
    merch = MerchCart()
    if not merch.add(item_id, delta):
        return jsonify(ok=False, error="Produk merchandise tidak ditemukan."), 404
    return jsonify(
        ok=True,
        merch_count=merch.count,
        cart_count=Cart().count + merch.count,
        items=merch.items(),
        subtotal=merch.subtotal,
        shipping_fee=merch.shipping_fee,
        total=merch.subtotal + merch.shipping_fee,
    )


@landing_bp.post("/api/merch-cart/update")
def api_merch_update():
    data = request.get_json(silent=True) or dict(request.form)
    item_id = str(data.get("item_id", "")).strip()
    qty = int(data.get("qty", 0) or 0)
    merch = MerchCart()
    if not merch.set_qty(item_id, qty):
        return jsonify(ok=False, error="Produk merchandise tidak ditemukan."), 404
    return jsonify(
        ok=True,
        merch_count=merch.count,
        cart_count=Cart().count + merch.count,
        items=merch.items(),
        subtotal=merch.subtotal,
        shipping_fee=merch.shipping_fee,
        total=merch.subtotal + merch.shipping_fee,
    )


@landing_bp.post("/api/merch-cart/clear")
def api_merch_clear():
    merch = MerchCart()
    merch.clear()
    return jsonify(ok=True, merch_count=0, cart_count=Cart().count)


PROMO_OFFERS: list[dict] = [
    {
        "id": "sso-ui-15",
        "category": "mahasiswa",
        "category_label": "Mahasiswa UI",
        "badge": "DISKON 15%",
        "accent": "teal",
        "period": "Berlaku hingga 31 Desember 2026",
        "code": "Otomatis via SSO UI (@ui.ac.id)",
        "title": "Diskon Sivitas Akademika Universitas Indonesia 15%",
        "highlight": "Hemat 15% Tiket Bioskop & Konser",
        "summary": (
            "Potongan langsung 15% untuk mahasiswa, dosen, dan tenaga kependidikan Universitas "
            "Indonesia yang terverifikasi melalui gerbang resmi SSO UI."
        ),
        "terms": [
            "Wajib masuk menggunakan akun resmi SSO UI (sso.ui.ac.id) berakhiran @ui.ac.id yang masih berstatus aktif.",
            "Berlaku untuk pembelian tiket film bioskop mitra (Regular 2D, The Premiere, IMAX Laser, dan 4DX Motion) serta tiket konser pilihan termasuk Coldplay: Music of the Spheres di Stadion Utama GBK.",
            "Potongan 15% dihitung dari subtotal harga tiket sebelum biaya admin bioskop (Rp 3.000/tiket) atau pajak hiburan daerah 15% dan convenience fee 5% pada tiket konser.",
            "Kuota promo berlaku maksimal 2 transaksi per pekan untuk setiap akun UI, dengan batas maksimal 6 tiket dalam satu keranjang.",
            "Tidak dapat digabungkan dengan kode voucher promo atau program cashback dompet digital lain dalam transaksi yang sama.",
        ],
        "cta_label": "Masuk dengan SSO UI",
        "cta_kind": "sso",
    },
    {
        "id": "qris-ewallet-cashback",
        "category": "pembayaran",
        "category_label": "Pembayaran Digital",
        "badge": "CASHBACK S.D. RP 25.000",
        "accent": "amber",
        "period": "Berlaku setiap hari • Kuota harian terbatas",
        "code": "Otomatis di Checkout (QRIS / Dompet Digital)",
        "title": "Cashback Instan QRIS & Dompet Digital 10%",
        "highlight": "Maksimal Cashback Rp 25.000 per Transaksi",
        "summary": (
            "Dapatkan potongan langsung atau cashback instan saat membayar tiket menggunakan QRIS Instan, "
            "GoPay, OVO, DANA, maupun ShopeePay sebelum batas kunci kursi berakhir."
        ),
        "terms": [
            "Berlaku dengan minimum subtotal transaksi Rp 85.000 sebelum biaya admin bioskop atau biaya layanan konser.",
            "Kanal pembayaran yang berlaku meliputi QRIS Instan, GoPay, OVO, DANA, dan ShopeePay yang tertera di halaman Checkout.",
            "Besaran cashback adalah 10% hingga maksimal Rp 25.000 per transaksi dan dibatasi 1 kali klaim per akun per minggu.",
            "Pembayaran wajib diselesaikan dalam rentang batas waktu kunci kursi 10 menit (10:00) agar kursi tidak dilepas otomatis oleh sistem.",
            "Pesanan yang dibatalkan atau kedaluwarsa sebelum status pembayaran LUNAS tidak memperoleh cashback maupun pengembalian kuota promo.",
        ],
        "cta_label": "Pilih Film & Kursi",
        "cta_kind": "cinema",
    },
    {
        "id": "imax-4dx-hemat",
        "category": "bioskop",
        "category_label": "Bioskop",
        "badge": "POTONGAN RP 15.000",
        "accent": "teal",
        "period": "Setiap Selasa & Kamis • Jam tayang Reguler & Malam",
        "code": "TITIKETIMAX",
        "title": "Hemat Studio IMAX Laser & 4DX Motion",
        "highlight": "Potongan Rp 15.000 untuk Minimal 2 Tiket Imersif",
        "summary": (
            "Nikmati pengalaman layar raksasa IMAX Laser (Rp 85.000) atau efek gerak 4DX Motion (Rp 110.000) "
            "setelah memeriksa jarak pandang dan sudut layar kursi lewat Visualizer 3D POV."
        ),
        "terms": [
            "Berlaku khusus pembelian minimal 2 tiket dalam satu pesanan untuk studio tipe IMAX Laser atau 4DX Motion di bioskop mitra.",
            "Pemilihan kursi dilakukan melalui halaman Visualizer 3D POV; promo hanya berlaku pada kursi yang berstatus tersedia.",
            "Potongan Rp 15.000 diberikan per transaksi dan tetap dikenakan biaya admin bioskop Rp 3.000 per tiket.",
            "E-tiket diterbitkan lengkap dengan QR Code resmi dan wajib dipindai di pintu masuk studio maksimal 15 menit sebelum film dimulai.",
        ],
        "cta_label": "Coba 3D POV IMAX Laser",
        "cta_kind": "imax",
    },
    {
        "id": "gbk-3d-priority",
        "category": "konser",
        "category_label": "Konser Musik",
        "badge": "BEBAS ADMIN VA",
        "accent": "amber",
        "period": "Selama ketersediaan zona tiket konser masih dibuka",
        "code": "Tanpa Kode • Pembayaran Virtual Account",
        "title": "Prioritas Zona Konser & Bebas Biaya Admin VA",
        "highlight": "Nol Biaya Transfer Virtual Account BCA, Mandiri, BNI, BRI",
        "summary": (
            "Amankan kategori zona terbaik Coldplay: Music of the Spheres di Stadion Utama GBK lengkap "
            "dengan pratinjau jarak panggung 3D POV serta pembebasan biaya administrasi Virtual Account."
        ),
        "terms": [
            "Berlaku untuk pembelian seluruh kategori zona resmi Stadion Utama GBK (Festival, CAT 1 s.d. CAT 8, My Universe, dan Ultimate Experience).",
            "Bebas biaya administrasi transfer antarbank berlaku khusus kanal Virtual Account BCA, Mandiri, BNI, dan BRI yang diselesaikan dalam 10 menit.",
            "Total pembayaran tetap memperhitungkan Pajak Hiburan Daerah 15% dan Convenience Fee 5% sesuai ketentuan promotor resmi PK Entertainment.",
            "E-tiket konser diterbitkan menggunakan Barcode Code128 unik, bersifat final (tidak dapat dijadwal ulang), dan wajib disertai kartu identitas asli saat penukaran.",
        ],
        "cta_label": "Lihat Denah & 3D Konser",
        "cta_kind": "concert",
    },
    {
        "id": "food-combo-hemat",
        "category": "kuliner",
        "category_label": "titiket.food",
        "badge": "HEMAT 20%",
        "accent": "teal",
        "period": "Berlaku sepanjang tahun 2026 di konter mitra",
        "code": "FOOD20",
        "title": "Bundling Camilan Bioskop & Stadion titiket.food",
        "highlight": "Diskon 20% Combo Caramel Large & Hydration Pack",
        "summary": (
            "Lengkapi pengalaman menonton dengan potongan 20% untuk Combo Caramel Large (Rp 68.000), "
            "Truffle Fries Cinema (Rp 42.000), atau Concert Hydration Pack (Rp 55.000)."
        ),
        "terms": [
            "Berlaku untuk paket Combo Caramel Large, Truffle Fries Cinema, dan Concert Hydration Pack di konter resmi bertanda titiket.food.",
            "Penukaran promo di konter mewajibkan pembeli menunjukkan E-Tiket aktif pada tanggal penayangan atau tanggal konser yang sama.",
            "Diskon 20% berlaku maksimal untuk 2 paket kuliner per satu E-Tiket aktif dan tidak dapat diuangkan sebagian maupun penuh.",
            "Penggunaan Concert Hydration Pack di Stadion Utama GBK wajib mematuhi standar pemeriksaan keamanan pintu masuk promotor tanpa membawa botol berkemasan keras.",
        ],
        "cta_label": "Jelajahi Film & Acara",
        "cta_kind": "food",
    },
]

PROMO_GENERAL_TERMS: list[str] = [
    "Seluruh program promo hanya berlaku pada situs resmi titiket.com dengan metode pembayaran sah yang tersedia pada halaman Checkout.",
    "Satu keranjang belanja dapat memuat maksimal 6 tiket dalam periode penguncian kursi 10 menit; kursi terlepas otomatis apabila pembayaran belum terkonfirmasi.",
    "Promo potongan persentase atau nominal hanya memotong subtotal harga tiket dasar dan tidak membebaskan kewajiban pajak hiburan daerah maupun biaya administrasi resmi penyelenggara.",
    "Penyalahgunaan akun ganda, manipulasi status SSO UI, atau penggunaan skrip otomatis akan mengakibatkan pembatalan transaksi secara sepihak.",
    "E-Tiket resmi (QR Code untuk bioskop dan Barcode Code128 untuk konser) bersifat pribadi dan tidak boleh dibagikan ke pihak lain sebelum proses pindai gerbang.",
    "titiket.com berhak menyesuaikan kuota, periode berlaku, maupun syarat promo sewaktu-waktu tanpa pemberitahuan sebelumnya apabila kuota harian atau bulanan telah terpenuhi.",
]


@landing_bp.get("/promo")
def promo():
    """Halaman khusus daftar seluruh promo beserta syarat dan ketentuan lengkap."""
    target_urls = {
        "cinema": url_for("visualizer.studio", venue_id="xxi-regular"),
        "imax": url_for("visualizer.studio", venue_id="xxi-imax"),
        "concert": url_for("events.coldplay_tickets"),
        "food": url_for("landing.index") + "#lagi-tayang",
    }
    enriched_offers = []
    for offer in PROMO_OFFERS:
        kind = offer["cta_kind"]
        enriched_offers.append(
            {
                **offer,
                "cta_href": None if kind == "sso" else target_urls.get(kind, url_for("landing.index")),
            }
        )
    return render_template(
        "landing/promo.html",
        offers=enriched_offers,
        general_terms=PROMO_GENERAL_TERMS,
    )
