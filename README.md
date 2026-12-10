<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/media/logo-light.png" />
  <img src="docs/media/logo-light.png" alt="titiket.com" width="300" />
</picture>

<br /><br />

<p>Aplikasi web pemesanan tiket Cinema XXI dan konser Stadion Utama GBK dengan simulasi sudut pandang kursi 3D, rekomendasi film personal, dan proteksi transaksi server-side.</p>

<p>
  <a href="https://ddp1-g-kel14.vercel.app"><img src="https://img.shields.io/badge/Live_Demo-Vercel-0d9488?style=for-the-badge&logo=vercel&logoColor=white" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python_3.10+-Flask_3-1e293b?style=for-the-badge&logo=flask&logoColor=white" alt="Python 3 Flask" />
  <img src="https://img.shields.io/badge/PostgreSQL-Supabase-3ecf8e?style=for-the-badge&logo=supabase&logoColor=white" alt="Supabase PostgreSQL" />
  <img src="https://img.shields.io/badge/Deploy-Vercel_Serverless-000000?style=for-the-badge&logo=vercel&logoColor=white" alt="Vercel Serverless" />
  <img src="https://img.shields.io/badge/Tests-240_passed-16a34a?style=for-the-badge&logo=pytest&logoColor=white" alt="240 Tests Passed" />
</p>

<p>
  <a href="https://ddp1-g-kel14.vercel.app">Live Demo</a> &middot;
  <a href="https://youtu.be/VIDEO_DEMO_PLACEHOLDER">Video Demonstrasi (YouTube)</a> &middot;
  <a href="#arsitektur-sistem-dan-alur-data">Arsitektur</a> &middot;
  <a href="#menjalankan-secara-lokal">Menjalankan Lokal</a>
</p>

<br />

<img src="docs/media/hero-demo.gif" alt="Simulasi 3D POV Stadion Utama GBK dengan Timelapse 4 fase cahaya di titiket.com" width="100%" />

</div>

## Latar belakang masalah

Saat membeli tiket bioskop atau konser secara daring, pengguna biasanya hanya melihat denah kursi 2D yang datar. Pembeli tidak bisa memperkirakan jarak layar, sudut dongak leher, atau risiko pandangan terhalang penonton di depan (*blind seat buying*). Selain itu, katalog film yang panjang tanpa penyaringan selera sering membuat pengguna bingung memilih tontonan, sementara alur checkout yang sederhana rentan terhadap *double-booking* dan manipulasi harga dari sisi klien.

`titiket.com` dibangun sebagai proyek kelompok mata kuliah Dasar-Dasar Pemrograman 1 (DDP 1) Fasilkom UI untuk menjawab tiga masalah tersebut:

- **Simulasi POV 3D sebelum bayar:** pengguna bisa mengecek tampilan layar Cinema XXI dan panggung Stadion Utama GBK langsung dari posisi kursi, lengkap dengan metrik cakupan layar, sudut leher, halangan kepala, dan akustik yang dihitung di backend Python.
- **Rekomendasi film personal:** mesin *content-based filtering* (TF-IDF, one-hot genre, dan *cosine similarity*) ditulis murni dengan Python standar untuk menyusun rak *Rekomendasi Untukmu* sesuai usia, kota, dan selera pengguna.
- **Katalog live tervalidasi:** 83 film region Indonesia dari TMDB API dipetakan ke 21 cabang Cinema XXI di 6 kota, dengan penyembunyian otomatis rating kosong dan jadwal fiktif untuk film `coming_soon`.
- **Transaksi aman di server:** kunci kursi komposit 6 atribut (`HTTP 409`), hitung ulang harga resmi di server (*server-side repricing*), proteksi anti-IDOR (`HTTP 403`), serta login SSO UI persisten di database dengan diskon otomatis 15%.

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
      <p><strong>Mobile UI (360-430px), Checkout, Tema Instan, dan TikBuddy</strong><br />Tata letak mobile tanpa overflow horizontal, perpindahan Light/Dark mode instan (0s snap), checkout dengan 12 logo kanal pembayaran (VA, QRIS, E-Wallet, Ritel), E-Ticket QR, dan asisten AI TikBuddy (Gemini).</p>
    </td>
  </tr>
</table>

## Arsitektur sistem dan alur data

```mermaid
flowchart TD
    A["Pre-Landing Nusantara (/)"] --> B["Wizard Onboarding 2.5D (/onboarding)"]
    B -->|"POST /api/onboarding/preferences"| C["Beranda & Filter Katalog (/home)"]
    C --> D["Detail Film / Konser (/movie, /event)"]
    D --> E["3D POV Visualizer XXI / GBK (/visualizer/studio/&lt;venue_id&gt;)"]
    E -->|"GET /api/venues/&lt;id&gt;/layout (1 batch query)"| F["Composite Seat Lock (6 atribut)"]
    F -->|"POST /visualizer/api/cart"| G["Auth / SSO UI & Checkout (/checkout/)"]
    G -->|"Server-side Repricing + Anti-IDOR"| H[("Supabase PostgreSQL\nPgBouncer :6543")]
    H --> I["E-Ticket QR & Wayfinding (/pesanan, /profile)"]
    C -.->|"Konteks katalog"| J["TikBuddy AI (Gemini API)"]
```

### Tech stack

| Lapisan | Teknologi | Peran di sistem |
| :--- | :--- | :--- |
| Backend | Python 3.10+, Flask 3, Jinja2 | Routing modular per blueprint, mesin rekomendasi, autentikasi SSO UI, dan kalkulasi POV/akustik |
| Database | Supabase PostgreSQL (`psycopg2-binary`), SQLite | Persistensi akun, preferensi, pesanan, dan kunci kursi produksi via PgBouncer port `6543`; SQLite lokal otomatis saat testing |
| 3D dan Frontend | Three.js (WebGL), CSS3D `matrix3d`, Vanilla JS, CSS modular | Render interior Cinema XXI, stadion `gbk_exterior_prod.glb`, peta kursi 2D, tema 0s snap, dan layout responsif 360-1440px |
| AI dan API Eksternal | Gemini API (`gemini-2.5-flash`), TMDB API, OMDb API | Asisten rekomendasi TikBuddy serta sinkronisasi katalog film, poster, rating, dan trailer YouTube |
| Deployment dan QA | Vercel Serverless (`api/index.py`), `pytest`, Chrome CDP | Hosting serverless (< 250 MB bundle), 240 tes otomatis + 149 subtests, dan audit visual lintas viewport |

### Engineering highlights

1. **Refactor mesin rekomendasi ke Pure Python (`engines/recommender_engine.py`)**
   Versi awal memakai `scikit-learn`, `scipy`, dan `numpy` (~180 MB) sehingga melewati batas bundle 250 MB di Vercel Serverless. Vektorisasi genre one-hot, TF-IDF 1-2 n-gram, MinMaxScaler dekade/rating, dan *cosine similarity* ditulis ulang memakai pustaka standar Python (`math`, `re`, `collections.Counter`). Hasil matematis tetap ekuivalen sementara dependensi produksi di `requirements.txt` menyusut menjadi 5 paket inti.
2. **Eliminasi N+1 query di visualizer (`app/blueprints/visualizer/routes.py`)**
   Endpoint `api_layout` sebelumnya mengecek status kursi satu per satu ke database (hingga 234 koneksi sekuensial ke Supabase per studio, memicu timeout >15 detik). Pengecekan kini digabung menjadi 1 batch query `SELECT seat_key FROM booked_seats WHERE status = 'PAID'` ke dalam `set` Python untuk pencocokan `O(1)` di memori.
3. **Integritas transaksi dan SSO UI real DB (`app/blueprints/checkout/routes.py`, `app/blueprints/auth/routes.py`, `app/static/js/checkout_ui.js`)**
   Kunci kursi memakai kunci komposit 6 atribut (`HTTP 409`), harga tiket/add-on dan diskon SSO UI 15% dihitung ulang di server, akses e-tiket dicek kepemilikannya (`HTTP 403` anti-IDOR), akun SSO UI disimpan permanen ke tabel `users` beserta migrasi preferensi guest, dan tombol bayar dijaga guard in-flight untuk mencegah double-tap.
4. **Dual-mode database dan keamanan disk serverless (`engines/db.py`, `app/assets_sync.py`)**
   `engines/db.py` otomatis memakai Supabase PostgreSQL (`sslmode=require`, PgBouncer port `6543`) saat `DATABASE_URL` disetel dan beralih ke SQLite terisolasi saat `pytest` berjalan. Saat `VERCEL=1` aktif di filesystem *read-only*, `app/assets_sync.py` melewati salin file ke disk agar cold start tidak gagal.

## Menjalankan secara lokal

### Prasyarat

Pastikan perangkat Anda sudah terpasang:
- **Python 3.10+**
- **Git**
- **pip**

### Langkah 1: Clone repositori

```bash
git clone https://github.com/plotzerene/ddp1-g-kel14.git
cd ddp1-g-kel14
```

### Langkah 2: Buat dan aktifkan virtual environment

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows (PowerShell / CMD):**

```powershell
python -m venv .venv
.venv\Scripts\activate
```

### Langkah 3: Install dependencies

```bash
pip install -r requirements.txt
```

### Langkah 4: Konfigurasi file `.env`

Salin `.env.example` menjadi `.env` (jangan pernah melakukan commit pada `.env`):

```bash
cp .env.example .env
```

Atau buat file `.env` secara manual dengan template aman berikut:

```env
# Database produksi Supabase PostgreSQL (opsional di lokal; kosongkan untuk mode SQLite lokal otomatis)
DATABASE_URL=

# Kunci acak minimal 64 karakter hex untuk cookie sesi Flask
SECRET_KEY=ganti-dengan-string-acak-minimal-64-karakter-hex

# Asisten AI TikBuddy (opsional, kunci gratis dari Google AI Studio)
GEMINI_MODEL=gemini-2.5-flash
GEMINI_API_KEY=

# Sinkronisasi ulang katalog film via scripts/sync_movies_api.py (opsional)
TMDB_API_KEY=
TMDB_READ_ACCESS_TOKEN=
OMDB_API_KEY=
```

Catatan: tanpa mengisi `DATABASE_URL`, aplikasi dan seluruh suite pengujian tetap berjalan normal memakai SQLite lokal di `instance/titiket.db` dengan skema tabel yang dibuat otomatis saat pertama kali diakses.

### Langkah 5: Jalankan server lokal

```bash
python run.py
```

Aplikasi berjalan secara default di `http://127.0.0.1:5000`. Jika ingin memakai port lain (misalnya port `5002` di macOS agar tidak bentrok dengan AirPlay Receiver):

```bash
PORT=5002 python run.py
```

### Langkah 6: Jalankan automated tests

Pengujian otomatis memakai SQLite terisolasi sehingga tidak menyentuh database Supabase:

```bash
pytest tests/ -q
python -m unittest discover -s tests
```

Hasil terverifikasi: `240 passed, 149 subtests passed, 0 failed`.

## Struktur proyek

```text
.
├── api/
│   └── index.py                     # Entrypoint WSGI Vercel Serverless
├── app/
│   ├── __init__.py                  # Factory Flask & registrasi blueprint
│   ├── assets_sync.py               # Resolver aset statis dengan guard VERCEL=1
│   ├── shared_state.py              # Keranjang, kunci komposit kursi, harga, alamat demo UI
│   ├── blueprints/
│   │   ├── assistant/               # Asisten AI TikBuddy (Gemini API)
│   │   ├── auth/                    # Register, login, SSO UI real DB, ganti sandi
│   │   ├── checkout/                # Repricing server-side, diskon SSO UI 15%, 12 kanal bayar, e-tiket
│   │   ├── landing/                 # Beranda /home, detail film & konser
│   │   ├── onboarding/              # Wizard 3 langkah & API rekomendasi
│   │   ├── visualizer/              # Engine POV/akustik, peta 2D, API layout batch
│   │   └── welcome/                 # Pre-landing Nusantara (14 siluet baju adat)
│   ├── data/
│   │   ├── movies_catalog.json      # 83 film region ID hasil sinkronisasi TMDB
│   │   └── xxi_cinemas.json         # 21 cabang Cinema XXI di 6 kota
│   ├── static/
│   │   ├── css/                     # Stylesheet modular + theme-light.css (0s snap)
│   │   ├── images/payment_logos/    # 12 logo kanal pembayaran lokal & kartu
│   │   ├── js/                      # Three.js POV, wayfinding, checkout guard, UI
│   │   └── models/                  # gbk_exterior_prod.glb (2,91 MiB), seat.glb, sofa_lod.glb
│   └── templates/                   # Template Jinja2 per halaman dan komponen
├── docs/
│   └── media/                       # Aset visual README (GIF & PNG terkompresi)
├── engines/
│   ├── auth_engine.py               # Hashing sandi, sesi, dan upsert akun SSO UI
│   ├── catalog_engine.py            # Loader katalog & filter status coming_soon
│   ├── db.py                        # Layer dual-mode PostgreSQL / SQLite
│   ├── payment_engine.py            # Persistensi order & tabel booked_seats
│   ├── preferences_store.py         # Penyimpanan preferensi onboarding
│   └── recommender_engine.py        # Mesin rekomendasi TF-IDF Pure Python
├── scripts/
│   └── sync_movies_api.py           # Sinkronisasi katalog dari TMDB & OMDb
├── tests/                           # 17 berkas uji otomatis (240 tests, 149 subtests)
├── requirements.txt                 # 5 paket inti Python (< 250 MB serverless)
└── run.py                           # Runner development lokal
```

## Tim pengembang

Proyek Kelompok 14, Dasar-Dasar Pemrograman 1 (DDP 1) Kelas G, Fakultas Ilmu Komputer Universitas Indonesia.

| Nama | Akun GitHub | Peran |
| :--- | :--- | :--- |
| Evans Anthony | [@evanskano](https://github.com/evanskano) / [@xvierpalopo](https://github.com/xvierpalopo) | Arsitektur full-stack, 3D POV Visualizer (Cinema XXI & Stadion GBK + Timelapse), mesin rekomendasi Pure Python, integrasi TMDB/OMDb & TikBuddy Gemini AI, checkout anti-double-booking & anti-IDOR, migrasi Supabase PostgreSQL, UI/UX responsif & tema 0s snap, pengujian & QA Chrome CDP, deployment Vercel, serta pembuatan dan editing video penjelasan/demo |
| Faiq Syadeno Diage | [@faiqsyadeno](https://github.com/faiqsyadeno) | Pengembangan modul autentikasi/login dasar SQLite, logika diskon mahasiswa UI 15%, serta perekaman video penjelasan dan demo |
| Nararya Ahsan Rajointan | [@plotzerene](https://github.com/plotzerene) | Inisialisasi repositori awal (1 commit awal, tanpa kontribusi implementasi lanjutan) |
