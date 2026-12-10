<div align="center">

<h1>titiket.com</h1>

<p>Platform reservasi tiket Cinema XXI dan konser Stadion Utama GBK dengan simulasi sudut pandang kursi 3D, rekomendasi film berbasis konten, dan proteksi transaksi berlapis.</p>

<p>
  <a href="https://ddp1-g-kel14.vercel.app"><img src="https://img.shields.io/badge/Live_Demo-ddp1--g--kel14.vercel.app-0d9488?style=for-the-badge&logo=vercel&logoColor=white" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python_3.10+-Flask_3-1e293b?style=for-the-badge&logo=flask&logoColor=white" alt="Python 3 Flask" />
  <img src="https://img.shields.io/badge/PostgreSQL-Supabase-3ecf8e?style=for-the-badge&logo=supabase&logoColor=white" alt="Supabase PostgreSQL" />
  <img src="https://img.shields.io/badge/Deploy-Vercel_Serverless-000000?style=for-the-badge&logo=vercel&logoColor=white" alt="Vercel Serverless" />
  <img src="https://img.shields.io/badge/Tests-239_passed-16a34a?style=for-the-badge&logo=pytest&logoColor=white" alt="239 Tests Passed" />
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

## Ringkasan proyek dan latar belakang masalah

Pembelian tiket bioskop dan konser daring di Indonesia masih bergantung pada denah kursi 2D yang statis. Pembeli sering memilih kursi tanpa tahu sudut elevasi leher, jarak pandang ke layar, atau risiko pandangan terhalang penonton di baris depan (*blind seat buying*). Di sisi lain, katalog film yang panjang tanpa penyaringan selera membuat pengguna menghabiskan waktu menggulir daftar judul, sementara sistem transaksi sederhana rawan mengalami *double-booking* dan manipulasi harga dari sisi klien.

`titiket.com` dibangun sebagai tugas Proyek Kelompok mata kuliah Dasar-Dasar Pemrograman 1 (DDP 1) Fasilkom UI untuk menyelesaikan ketiga masalah tersebut dalam satu aplikasi web full-stack berbasis Flask, Three.js, dan Supabase PostgreSQL:

- **Simulasi POV 3D sebelum bayar:** pengguna memeriksa tampilan layar bioskop XXI maupun panggung konser GBK langsung dari koordinat kursi yang dipilih, lengkap dengan metrik cakupan layar, sudut leher, halangan kepala, dan akustik yang dihitung di backend Python.
- **Personalisasi katalog tanpa dependensi berat:** mesin rekomendasi *content-based filtering* (TF-IDF 1-2 n-gram, one-hot genre, dan *cosine similarity*) ditulis murni dengan Python standar agar langsung menyusun rak *Rekomendasi Untukmu* sesuai usia dan selera pengguna.
- **Katalog live tervalidasi:** 83 film region Indonesia dari TMDB API dipetakan ke 21 cabang Cinema XXI di 6 kota, dengan penyembunyian otomatis rating kosong dan jadwal fiktif untuk film berstatus `coming_soon`.
- **Integritas transaksi server-side:** kunci kursi komposit 6-atribut (`HTTP 409`), hitung ulang harga resmi di server, proteksi kepemilikan pesanan anti-IDOR (`HTTP 403`), serta diskon otomatis 15% untuk akun terverifikasi SSO UI.

## Galeri fitur utama

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/preview-3d-xxi.png" alt="3D POV Visualizer Cinema XXI dengan proyeksi trailer YouTube matrix3d dan HUD skor kursi" width="100%" />
      <p><strong>3D POV Visualizer Cinema XXI</strong><br />Peta kursi 2D terhubung ke kamera Three.js dengan proyeksi trailer YouTube (<code>matrix3d</code> homography) dan panel skor kursi (cakupan layar, kenyamanan leher, posisi tengah, sudut elevasi).</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/preview-3d-gbk.png" alt="Stadion Utama GBK 3D pada fase Golden Hour dengan kontrol Timelapse 4 fase" width="100%" />
      <p><strong>Stadion Utama GBK 3D dan Timelapse</strong><br />Model <code>gbk_exterior_prod.glb</code> (2,91 MiB, 30.247 kursi fisik) dengan 4 fase pencahayaan dan cuaca (Open Gate, Golden Hour, Transition Rain, Showtime) serta fitur wayfinding dari e-tiket.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/media/preview-onboarding-home.png" alt="Beranda titiket.com dengan banner SSO UI, katalog live TMDB, dan rak Rekomendasi Untukmu" width="100%" />
      <p><strong>Pre-Landing Nusantara, Onboarding 2.5D, dan Katalog Live</strong><br />Halaman pembuka dengan 14 siluet baju adat Nusantara, wizard preferensi usia/kota/genre 3 langkah, katalog 83 film TMDB API di 21 Cinema XXI (6 kota), dan rak <em>Rekomendasi Untukmu</em> secara real-time.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/media/preview-mobile-checkout.png" alt="Tampilan mobile responsif 390x844 untuk Beranda, 3D Visualizer, dan Checkout 12 logo pembayaran" width="100%" />
      <p><strong>Mobile UI (360-430px), Checkout, Tema Instan, dan TikBuddy</strong><br />Antarmuka mobile bebas overflow horizontal, pergantian Light/Dark mode instan (0s snap), checkout dengan 12 logo kanal pembayaran (VA, QRIS, E-Wallet, Ritel), E-Ticket QR, dan asisten AI TikBuddy (Gemini).</p>
    </td>
  </tr>
</table>

## Arsitektur sistem dan alur data

```mermaid
flowchart TD
    A["Pre-Landing Nusantara (/)"] --> B["Wizard Onboarding 2.5D (/onboarding)"]
    B -->|"POST /api/onboarding/preferences"| C["Beranda & Filter Katalog (/home)"]
    C --> D["Detail Film / Konser (/movie, /event)"]
    D --> E["3D POV Visualizer (/visualizer/studio/&lt;venue_id&gt;)"]
    E -->|"GET /api/venues/&lt;id&gt;/layout (1 batch query)"| F["Composite Seat Lock (6 atribut)"]
    F -->|"POST /visualizer/api/cart"| G["Checkout & Auth / SSO UI (/checkout/)"]
    G -->|"Server-side Repricing + Anti-IDOR"| H[("Supabase PostgreSQL\nPgBouncer :6543")]
    H --> I["E-Ticket QR & Wayfinding (/pesanan)"]
    C -.->|"Konteks katalog"| J["TikBuddy AI (Gemini API)"]
```

### Tech stack

| Lapisan | Teknologi | Peran di sistem |
| :--- | :--- | :--- |
| Backend | Python 3.10+, Flask 3, Jinja2 | Routing modular per blueprint (`welcome`, `onboarding`, `landing`, `visualizer`, `checkout`, `auth`, `assistant`), mesin rekomendasi, dan kalkulasi POV/akustik |
| Database | Supabase PostgreSQL (`psycopg2-binary`), SQLite | Persistensi akun, preferensi, pesanan, dan kunci kursi produksi via PgBouncer port `6543`; SQLite lokal otomatis saat `pytest` |
| 3D dan Frontend | Three.js (WebGL), CSS3D `matrix3d`, Vanilla JS, CSS modular | Render interior Cinema XXI, stadion `gbk_exterior_prod.glb`, peta kursi interaktif 2D, tema 0s snap, dan tata letak responsif 360-1440px |
| AI dan API Eksternal | Gemini API (`gemini-2.5-flash`), TMDB API, OMDb API | Asisten rekomendasi TikBuddy serta sinkronisasi katalog film, poster, rating, dan trailer YouTube |
| Deployment dan QA | Vercel Serverless (`api/index.py`), `pytest`, Chrome CDP | Hosting serverless (< 250 MB bundle), 239 tes otomatis + 149 subtests, dan audit visual 27 state lintas viewport |

## Engineering highlights dan trade-offs

1. **Refactor mesin rekomendasi ke Pure Python (`engines/recommender_engine.py`)**
   Implementasi awal memakai `scikit-learn`, `scipy`, dan `numpy` (~180 MB) yang mendorong ukuran fungsi melewati batas 250 MB Vercel Serverless. Seluruh vektorisasi (MultiLabelBinarizer one-hot genre berbobot `2.6`, TF-IDF 1-2 n-gram L2-normalized berbobot `1.35`, MinMaxScaler dekade/rating berbobot `0.65`, dan *cosine similarity*) ditulis ulang menggunakan pustaka standar Python (`math`, `re`, `collections.Counter`). Hasil skor tetap ekuivalen secara matematis sambil memangkas ukuran dependensi produksi di `requirements.txt` menjadi hanya 5 paket inti.

2. **Eliminasi N+1 query di layout visualizer (`app/blueprints/visualizer/routes.py`)**
   Sebelumnya, endpoint `api_layout` memeriksa status kursi satu per satu ke database sehingga membuka hingga 234 koneksi sekuensial ke Supabase per studio dan memicu timeout >15 detik di serverless. Pemeriksaan kursi kini digabung menjadi satu batch query `SELECT seat_key FROM booked_seats WHERE status = 'PAID'` ke dalam `set` Python, lalu pencocokan setiap kursi dilakukan di memori dalam waktu `O(1)`.

3. **Integritas transaksi dan proteksi race condition (`app/blueprints/checkout/routes.py`, `app/static/js/checkout_ui.js`)**
   Kunci kursi memakai kunci komposit 6 atribut (`venue_id`, `seat_id`, `event_id`, `cinema`, `show_date`, `show_time`) yang mengembalikan `HTTP 409` jika kursi sudah dibayar pada jadwal yang sama. Harga tiket, add-on, dan merchandise selalu dihitung ulang di server (`_reprice_cart_items`, `_reprice_addons`, `_reprice_merch`) untuk mencegah manipulasi payload klien. Akses e-tiket memverifikasi kepemilikan akun (`HTTP 403` anti-IDOR), sementara sisi frontend mengunci tombol submit dengan guard in-flight (`isSubmittingPending` dan `isSubmittingFinal`) agar ketukan ganda di layar sentuh tidak mengirim pesanan duplikat.

4. **Dual-mode database dan keamanan disk serverless (`engines/db.py`, `app/assets_sync.py`)**
   `engines/db.py` menormalisasi URI PostgreSQL dengan `sslmode=require` untuk Supabase Transaction Pooler port `6543` tanpa *server-side prepared statements*, dan otomatis beralih ke SQLite terisolasi ketika `TESTING=True` atau `PYTEST_CURRENT_TEST` aktif sehingga pengujian tidak pernah menyentuh data produksi. Saat `VERCEL=1` terdeteksi di lingkungan serverless yang *read-only*, `app/assets_sync.py` melewati operasi salin file ke disk agar cold start tidak gagal karena izin tulis.

## Struktur proyek

```text
.
├── api/
│   └── index.py                     # Entrypoint WSGI Vercel Serverless
├── app/
│   ├── __init__.py                  # Factory aplikasi Flask & registrasi blueprint
│   ├── assets_sync.py               # Resolver aset statis dengan guard VERCEL=1
│   ├── shared_state.py              # Model keranjang, kunci komposit kursi, dan harga
│   ├── blueprints/
│   │   ├── assistant/               # Endpoint asisten AI TikBuddy (Gemini)
│   │   ├── auth/                    # Registrasi, login, SSO UI (diskon 15%), ganti sandi
│   │   ├── checkout/                # Repricing server-side, 12 kanal bayar, e-tiket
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
│   │   └── models/                  # gbk_exterior_prod.glb (2,91 MiB) & interior XXI
│   └── templates/                   # Template Jinja2 terstruktur per fitur
├── docs/
│   └── media/                       # Aset visual README (GIF & PNG terkompresi)
├── engines/
│   ├── auth_engine.py               # Hashing sandi, sesi, dan akun SSO UI
│   ├── catalog_engine.py            # Loader katalog & filter status coming_soon
│   ├── db.py                        # Layer dual-mode PostgreSQL / SQLite
│   ├── payment_engine.py            # Persistensi order & tabel booked_seats
│   ├── preferences_store.py         # Penyimpanan preferensi onboarding
│   └── recommender_engine.py        # Mesin rekomendasi TF-IDF Pure Python
├── scripts/
│   └── sync_movies_api.py           # Skrip sinkronisasi katalog dari TMDB & OMDb
├── tests/                           # 17 berkas uji otomatis (239 tests, 149 subtests)
├── requirements.txt                 # 5 paket inti Python (< 250 MB serverless)
└── run.py                           # Runner development lokal
```

## Menjalankan secara lokal

### 1. Prasyarat dan instalasi

Pastikan Python 3.10+ sudah terpasang, lalu kloning repositori dan pasang dependensi di dalam virtual environment:

```bash
git clone https://github.com/xvierpalopo/ddp1-g-kel14.git
cd ddp1-g-kel14
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Konfigurasi variabel lingkungan

Salin `.env.example` menjadi `.env`, lalu isi nilainya sesuai kredensial lokal Anda. Jangan pernah melakukan commit pada berkas `.env`.

```bash
cp .env.example .env
```

| Variabel | Wajib | Fungsi |
| :--- | :--- | :--- |
| `DATABASE_URL` | Produksi | URI koneksi Supabase PostgreSQL (Transaction Pooler port `6543` dengan `sslmode=require`). Jika kosong di lokal, aplikasi otomatis menggunakan SQLite di `instance/titiket.db`. |
| `SECRET_KEY` | Ya | String acak minimal 64 karakter hex untuk menandatangani cookie sesi Flask. |
| `GEMINI_MODEL` | Opsional | Nama model Gemini untuk asisten TikBuddy (default `gemini-2.5-flash`). |
| `GEMINI_API_KEY` | Opsional | Kunci API Google AI Studio untuk mengaktifkan respons AI TikBuddy. |
| `TMDB_API_KEY` | Opsional | Kunci API TMDB v3 untuk menjalankan ulang sinkronisasi katalog film (`scripts/sync_movies_api.py`). |
| `TMDB_READ_ACCESS_TOKEN` | Opsional | Bearer token TMDB v4 untuk pengambilan metadata katalog film. |
| `OMDB_API_KEY` | Opsional | Kunci API OMDb untuk melengkapi rating IMDb dan klasifikasi usia film. |

### 3. Menjalankan server lokal

```bash
PORT=5002 python run.py
```

Buka `http://127.0.0.1:5002` di browser. Skema tabel akan dibuat otomatis pada akses database pertama.

## Pengujian dan jaminan kualitas

Seluruh pengujian otomatis memakai SQLite terisolasi sehingga aman dijalankan kapan saja tanpa mengubah data Supabase:

```bash
.venv/bin/python -m pytest tests/ -q
```

Hasil terverifikasi pada branch `feat/ml-onboarding-catalog`:

- **Automated test suite (`pytest`):** `239 passed`, `149 subtests passed`, `0 failed` (mencakup mesin rekomendasi, onboarding, kunci kursi komposit, checkout anti-tampering, SSO UI, ganti sandi, tema, dan kompatibilitas Supabase).
- **Audit visual dan responsivitas Chrome CDP:** diverifikasi lintas 27 state antarmuka pada Desktop `1440px` serta Mobile `360px`, `390px`, dan `430px` (0 horizontal overflow, perpindahan Light/Dark mode 0s snap, dan pemuatan aset 3D tanpa error konsol).

## Tim pengembang

Proyek Kelompok 14, Dasar-Dasar Pemrograman 1 (DDP 1) Kelas G, Fakultas Ilmu Komputer Universitas Indonesia.

| Nama | Akun GitHub | Peran |
| :--- | :--- | :--- |
| Evans Anthony | [@evanskano](https://github.com/evanskano) / [@xvierpalopo](https://github.com/xvierpalopo) | Arsitektur full-stack, 3D POV Visualizer (XXI & GBK), Mesin Rekomendasi, dan Deployment |
| Faiq Syadeno Diage | [@faiqsyadeno](https://github.com/faiqsyadeno) | Pengembangan fitur aplikasi, integrasi katalog, dan pengujian |
| Anggota Kelompok 14 | [@plotzerene](https://github.com/plotzerene) | Pengembangan frontend, modul autentikasi, dan manajemen repositori |
