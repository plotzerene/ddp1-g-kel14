<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/media/logo-light.png" />
  <img src="docs/media/logo-light.png" alt="titiket.com" width="300" />
</picture>

<br /><br />

<p>Aplikasi web pemesanan tiket Cinema XXI dan konser Stadion Utama GBK dengan simulasi sudut pandang kursi 3D, rekomendasi film personal, autentikasi SSO UI CAS 2.0 &amp; Google OAuth, konverter QRIS dinamis EMVCo, dan persistensi Turso.tech (libSQL).</p>

<p>
  <a href="https://ddp1-g-kel14.vercel.app"><img src="https://img.shields.io/badge/Live_Demo-Vercel-0d9488?style=for-the-badge&logo=vercel&logoColor=white" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python_3.10+-Flask_3-1e293b?style=for-the-badge&logo=flask&logoColor=white" alt="Python 3 Flask" />
  <img src="https://img.shields.io/badge/Database-Turso_libSQL-4FF8D2?style=for-the-badge&logo=turso&logoColor=0f172a" alt="Turso libSQL" />
  <img src="https://img.shields.io/badge/Deploy-Vercel_Serverless-000000?style=for-the-badge&logo=vercel&logoColor=white" alt="Vercel Serverless" />
  <img src="https://img.shields.io/badge/Auth-SSO_UI_%2B_Google_OAuth-2563eb?style=for-the-badge" alt="SSO UI and Google OAuth" />
</p>

<p>
  <a href="https://ddp1-g-kel14.vercel.app">Live Demo</a> &middot;
  <a href="#arsitektur-sistem-dan-alur-data">Arsitektur</a> &middot;
  <a href="#menjalankan-secara-lokal">Menjalankan Lokal</a> &middot;
  <a href="#setup-database-tursotech">Setup Turso.tech</a>
</p>

<br />

<img src="docs/media/hero-demo.gif" alt="Simulasi 3D POV Stadion Utama GBK dengan Timelapse 4 fase cahaya di titiket.com" width="100%" />

</div>

## Latar belakang masalah

Saat membeli tiket bioskop atau konser secara daring, pengguna biasanya hanya melihat denah kursi 2D yang datar. Pembeli tidak bisa memperkirakan jarak layar, sudut dongak leher, atau risiko pandangan terhalang penonton di depan (*blind seat buying*). Selain itu, katalog film yang panjang tanpa penyaringan selera sering membuat pengguna bingung memilih tontonan, sementara alur checkout yang sederhana rentan terhadap *double-booking*, manipulasi harga, celah CSRF, dan klaim diskon palsu.

`titiket.com` menjawab seluruh masalah tersebut secara end-to-end:

- **Simulasi POV 3D sebelum bayar:** cek tampilan layar Cinema XXI dan panggung Stadion Utama GBK langsung dari posisi kursi, lengkap dengan metrik cakupan layar, sudut leher, halangan kepala, dan akustik yang dihitung di backend Python.
- **Rekomendasi film personal:** mesin *content-based filtering* (TF-IDF, one-hot genre, dan *cosine similarity*) ditulis murni dengan Python standar untuk menyusun rak *Rekomendasi Untukmu* sesuai usia, kota, dan selera pengguna.
- **Katalog live tervalidasi:** 83 film region Indonesia dari TMDB API dipetakan ke 21 cabang Cinema XXI di 6 kota, dengan penyembunyian otomatis rating kosong dan jadwal fiktif untuk film `coming_soon`.
- **Autentikasi terverifikasi & diskon Mahasiswa UI 15%:** mendukung akun lokal, **SSO UI (CAS 2.0)** asli ke `sso.ui.ac.id` (lengkap dengan kebijakan `localhost` / `*.ui.ac.id` & relay opsional `deploy/sso_ui_relay.py`), serta **Google OAuth 2.0 / OIDC + PKCE (S256)**. Diskon 15% hanya aktif bila terverifikasi melalui SSO UI atau Google `@ui.ac.id`.
- **Konverter QRIS statis → dinamis (EMVCo CRC16):** payload QRIS dinamis dengan nominal terkunci otomatis dibuat saat checkout (SVG + PNG siap unduh) dan tersedia pula di halaman `/qris`.
- **Transaksi atomik & hardened:** kunci kursi komposit per jadwal (`screening_key`), *atomic settlement* (`BEGIN IMMEDIATE` pada `orders` + `sold_seats`), *server-side repricing*, identitas pembeli ketat dari sesi server, proteksi CSRF dengan rotasi token, rate limiting berbasis DB, CSP + HSTS, serta persistensi **Turso.tech (libSQL)** & SQLite WAL lokal.

## Galeri fitur utama

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/preview-3d-xxi.png" alt="3D POV Visualizer Cinema XXI dengan proyeksi trailer YouTube matrix3d dan HUD skor kursi" width="100%" />
      <p><strong>3D POV Visualizer Cinema XXI</strong><br />Peta kursi 2D terhubung langsung ke kamera Three.js, proyeksi trailer YouTube (<code>matrix3d</code> homography), dan panel skor kursi (cakupan layar, kenyamanan leher, posisi tengah, sudut elevasi).</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/preview-3d-gbk.png" alt="Stadion Utama GBK 3D pada fase Golden Hour dengan kontrol Timelapse 4 fase" width="100%" />
      <p><strong>Stadion Utama GBK 3D dan Timelapse</strong><br />Model <code>gbk_exterior_prod.glb</code> (2,91 MiB, 30.247 kursi fisik) dengan 4 fase pencahayaan dan cuaca (Open Gate, Golden Hour, Transition Rain, Showtime) serta panduan wayfinding dari e-tiket.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/preview-onboarding-home.png" alt="Beranda titiket.com dengan banner SSO UI, katalog live TMDB, dan rak Rekomendasi Untukmu" width="100%" />
      <p><strong>Pre-Landing Nusantara, Onboarding 2.5D, dan Katalog Live</strong><br />Halaman pembuka dengan 14 siluet baju adat Nusantara, wizard preferensi 3 langkah, katalog 83 film TMDB API di 21 Cinema XXI (6 kota), dan rak <em>Rekomendasi Untukmu</em> secara real-time.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/preview-mobile-checkout.png" alt="Tampilan mobile responsif 390x844 untuk Beranda, 3D Visualizer, dan Checkout 12 logo pembayaran" width="100%" />
      <p><strong>Mobile UI, Checkout QRIS Dinamis, Tema Instan, &amp; TikBuddy</strong><br />Tata letak responsif 360-430px, perpindahan Light/Dark mode instan (0s snap), checkout dengan QRIS dinamis EMVCo &amp; 12 kanal pembayaran, Buku Alamat Pengiriman, E-Ticket penuh, dan asisten AI TikBuddy (Gemini).</p>
    </td>
  </tr>
</table>

## Arsitektur sistem dan alur data

```mermaid
flowchart TD
    A["Pre-Landing Nusantara (/)"] --> B["Wizard Onboarding 2.5D (/onboarding)"]
    B -->|"POST /api/onboarding/preferences (CSRF)"| C["Beranda & Filter Katalog (/home)"]
    C --> D["Detail Film / Konser (/movie, /event)"]
    D --> E["3D POV Visualizer XXI / GBK (/visualizer/studio/&lt;venue_id&gt;)"]
    E -->|"GET /api/venues/&lt;id&gt;/layout (1 batch query)"| F["Screening Seat Lock & SoldSeatStore"]
    F -->|"POST /visualizer/api/cart"| G["Auth (SSO UI CAS / Google OAuth / Email) & Checkout (/checkout/)"]
    G -->|"Atomic Settlement + Dynamic QRIS + Anti-IDOR"| H[("Turso.tech libSQL\nHrana HTTP v2 / Embedded Replica\n(Fallback: SQLite WAL lokal)")]
```

## Menjalankan secara lokal

### Prasyarat
- Python 3.10+ (teruji di Python 3.10–3.14)
- `pip` atau `uv`

### 1. Instalasi dependensi

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Konfigurasi `.env`

```bash
cp .env.example .env
```

Tanpa mengisi kredensial eksternal, aplikasi tetap berjalan mulus memakai **SQLite WAL lokal** (`instance/titiket.db`) dengan seluruh skema tabel dibuat otomatis saat startup.

Variabel utama yang didukung di `.env`:
- **Database Turso.tech**: `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `TURSO_EMBEDDED_REPLICA=0|1`, `TURSO_SYNC_INTERVAL`, `TURSO_REPLICA_PATH` (kosongkan `TURSO_DATABASE_URL` untuk SQLite WAL lokal).
- **Keamanan**: `TIKETPOV_ENV=development|production`, `TIKETPOV_SECRET_KEY` (wajib acak ≥ 24 karakter di produksi), `TIKETPOV_COOKIE_SECURE=0|1`.
- **SSO UI (CAS 2.0)**: `SSO_UI_SERVICE_URL` (kosongkan di lokal agar otomatis `http://localhost:<port>/auth/callback/ui`; di produksi domain luar `*.ui.ac.id` arahkan ke relay `deploy/sso_ui_relay.py`), `SSO_RELAY_TARGET_URL`.
- **Google OAuth 2.0 / OIDC (PKCE S256)**: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` (opsional, default `<origin>/auth/callback/google`).
- **TikBuddy AI & Katalog**: `GEMINI_API_KEY`, `GEMINI_MODEL`, `TMDB_API_KEY`, `TMDB_READ_ACCESS_TOKEN`, `OMDB_API_KEY`.
- **SMTP (opsional)**: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`, `SMTP_USE_SSL`.

### 3. Jalankan server lokal

```bash
python run.py
```

Akses aplikasi di `http://localhost:5000` (health check database di `GET /healthz`).

## Setup database Turso.tech

Aplikasi mendukung dua mode Turso melalui [`engines/turso_client.py`](engines/turso_client.py) dan [`app/db.py`](app/db.py):

1. **Direct Hrana HTTP v2 Pipeline (default, `TURSO_EMBEDDED_REPLICA=0`)** — ideal untuk Vercel Serverless, container multi-worker, dan deployment stateless (100% pure-Python lewat `requests`).
2. **Embedded Replica (`TURSO_EMBEDDED_REPLICA=1`)** — ideal untuk VPS single-node dengan pembacaan lokal sub-milidetik dan sinkronisasi latar ke Turso Cloud (pasang dependensi opsional: `pip install -r requirements-replica.txt`).

Utilitas CLI [`scripts/turso_setup.py`](scripts/turso_setup.py) tersedia untuk inisialisasi, verifikasi, dan migrasi data:

```bash
# 1. Buat database dan token di Turso CLI
turso db create titiket
turso db show titiket --url
turso db tokens create titiket

# 2. Isi TURSO_DATABASE_URL & TURSO_AUTH_TOKEN di .env, lalu inisialisasi & cek skema
python scripts/turso_setup.py init
python scripts/turso_setup.py check

# 3. (Opsional) Migrasi idempoten data SQLite lokal ke Turso
python scripts/turso_setup.py migrate-local --source instance/titiket.db
```

## Menjalankan automated tests

Seluruh pengujian otomatis terisolasi ke SQLite sementara (tidak pernah menyentuh Turso produksi meskipun env `TURSO_DATABASE_URL` terisi):

```bash
pytest tests/ -q
python -m unittest discover -s tests
```

## Struktur proyek

```text
.
├── api/
│   └── index.py                     # Entrypoint WSGI Vercel Serverless
├── app/
│   ├── __init__.py                  # Factory Flask, /healthz, registrasi blueprint
│   ├── assets_sync.py               # Resolver aset statis dengan guard VERCEL=1
│   ├── db.py                        # Layer persistensi terpadu Turso libSQL & SQLite WAL
│   ├── mailer.py                    # Pengiriman email SMTP / outbox lokal
│   ├── security.py                  # CSRF (rotasi token), rate limiter DB, CSP, HSTS
│   ├── shared_state.py              # Cart, OrderStore atomik, AddressBook, katalog event
│   ├── blueprints/
│   │   ├── assistant/               # Asisten AI TikBuddy (Gemini API)
│   │   ├── auth/                    # Email, SSO UI CAS 2.0, Google OAuth 2.0 + PKCE
│   │   ├── checkout/                # Repricing server-side, QRIS dinamis, e-tiket, pesanan
│   │   ├── events/                  # Detail film, jadwal XXI deterministik, konser GBK
│   │   ├── intro/                   # Halaman intro paralaks (/intro)
│   │   ├── landing/                 # Beranda /home, katalog live, promo
│   │   ├── onboarding/              # Wizard 3 langkah & API rekomendasi personal
│   │   ├── qris/                    # Konverter QRIS statis -> dinamis (/qris)
│   │   ├── visualizer/              # Engine POV/akustik, peta 2D, API layout batch
│   │   └── welcome/                 # Pre-landing Nusantara 2.5D (/)
│   ├── data/
│   │   ├── movies_catalog.json      # 83 film region ID hasil sinkronisasi TMDB
│   │   └── xxi_cinemas.json         # 21 cabang Cinema XXI di 6 kota
│   ├── static/
│   │   ├── css/                     # Stylesheet modular + Light/Dark 0s snap
│   │   ├── images/                  # Makara UI, 12 logo pembayaran, foto studio XXI & GBK
│   │   ├── img/                     # Favicon SVG/PNG & Apple Touch Icon
│   │   ├── js/                      # Three.js POV, CSRF helper, QRIS, checkout, city sync
│   │   └── models/                  # gbk_exterior_prod.glb, seat.glb, sofa_lod.glb
│   └── templates/                   # Template Jinja2 per halaman dan komponen
├── deploy/
│   └── sso_ui_relay.py              # Relay CAS opsional untuk domain *.ui.ac.id
├── docs/
│   └── media/                       # Aset visual README (GIF & logo PNG gelap/terang)
├── engines/
│   ├── auth_engine.py               # Akun lokal, CAS SSO, Google OIDC, conflict-free linking
│   ├── cas_sso.py                   # Klien CAS 2.0 sso.ui.ac.id + validasi service URL
│   ├── catalog_engine.py            # Loader katalog & filter status coming_soon
│   ├── cinema_schedule_engine.py    # Generator jadwal XXI deterministik (6 kota)
│   ├── google_oauth.py              # Google OAuth 2.0 + OIDC + PKCE (S256)
│   ├── preferences_store.py         # Penyimpanan preferensi onboarding (Turso/SQLite)
│   ├── qrcode_svg.py                # Generator QR SVG & PNG zero-dependency
│   ├── qris.py                      # Parser & konverter EMVCo QRIS CRC16-CCITT
│   ├── recommender_engine.py        # Mesin rekomendasi TF-IDF Pure Python
│   └── turso_client.py              # Klien Turso Hrana HTTP v2 Pipeline & Embedded Replica
├── scripts/
│   ├── sync_movies_api.py           # Sinkronisasi katalog dari TMDB & OMDb
│   └── turso_setup.py               # CLI init, check, & migrate-local ke Turso.tech
├── tests/                           # Suite pengujian otomatis end-to-end
├── requirements.txt                 # Dependensi inti ringan (< 250 MB serverless)
└── run.py                           # Runner development lokal
```

## Tim pengembang

Proyek Kelompok 14, Dasar-Dasar Pemrograman 1 (DDP 1) Kelas G, Fakultas Ilmu Komputer Universitas Indonesia:
- Evans Anthony ([@evanskano](https://github.com/evanskano) / [@xvierpalopo](https://github.com/xvierpalopo))
- Faiq Syadeno Diage ([@faiqsyadeno](https://github.com/faiqsyadeno))
- Nararya Ahsan Rajointan ([@plotzerene](https://github.com/plotzerene))
