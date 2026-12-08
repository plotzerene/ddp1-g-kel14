# titiket.com

Aplikasi web pemesanan tiket bioskop (Cinema XXI) dan konser (Stadion Utama GBK) dengan simulasi sudut pandang kursi 3D sebelum bayar.

## Fitur utama

- **Pre-Landing Nusantara (`/`):** halaman pembuka interaktif dengan ilustrasi penonton berpakaian adat.
- **Katalog & Rekomendasi Film (`/home`, `/onboarding`):** katalog film live dari TMDB API, jadwal Cinema XXI per kota, dan mesin rekomendasi berbasis konten (TF-IDF + cosine similarity) dengan filter batas usia.
- **Visualizer Kursi & POV 3D (`/visualizer/studio/<venue_id>`):**
  - Studio XXI: peta kursi 2D, perhitungan halangan kepala & akustik di Python, serta layar bioskop 3D dengan trailer YouTube.
  - Konser Coldplay GBK: model stadion 3D (`gbk_exterior_prod.glb`, 30.247 kursi fisik), Timelapse 4 fase cuaca/cahaya, dan panduan jalan ke kursi (wayfinding) dari e-tiket.
- **Autentikasi, Checkout & E-Ticket (`/auth/*`, `/checkout/`, `/profile`, `/pesanan`):** daftar/masuk akun, SSO UI (diskon 15%), ganti kata sandi, keranjang, pembayaran, dan e-tiket tersimpan permanen di Supabase PostgreSQL.

## Stack

- **Backend:** Python 3.10+, Flask, `psycopg2-binary` (PostgreSQL Transaction Pooler port 6543 + fallback SQLite untuk `pytest`)
- **Frontend:** Jinja2, CSS modular, Three.js (WebGL)
- **Database:** Supabase PostgreSQL
- **Hosting:** Vercel Serverless (`api/index.py` + `vercel.json`)

## Menjalankan di lokal

1. Buat virtual environment dan pasang dependensi:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Salin `.env.example` menjadi `.env` lalu isi variabel yang diperlukan:

```bash
cp .env.example .env
```

Variabel utama di `.env`:
- `DATABASE_URL`: URI Supabase PostgreSQL (Transaction Pooler port `6543`, wajib `sslmode=require`).
- `SECRET_KEY`: string hex acak minimal 64 karakter untuk menandatangani cookie sesi Flask.
- `TMDB_API_KEY`, `TMDB_READ_ACCESS_TOKEN`, `OMDB_API_KEY`: opsional untuk sinkronisasi ulang katalog film (`scripts/sync_movies_api.py`).

3. Jalankan server lokal:

```bash
PORT=5002 python run.py
```

Buka `http://127.0.0.1:5002` di browser. Tabel database akan dibuat otomatis saat aplikasi pertama kali mengakses database.

## Deploy ke Vercel

1. Hubungkan repositori ini ke proyek Vercel.
2. Tambahkan Environment Variables di dashboard Vercel: `DATABASE_URL` dan `SECRET_KEY` (serta `GEMINI_API_KEY` jika mengaktifkan asisten).
3. Deploy. Entrypoint WSGI berada di `api/index.py` dan aturan routing diatur di `vercel.json`. File uji, aset mentah, dan model 3D cadangan sudah dikecualikan lewat `.vercelignore` agar ukuran bundle tetap jauh di bawah batas 250 MB.

## Menjalankan tes

`pytest` otomatis memakai SQLite terisolasi (logika inti ada di `engines/`) dan tidak menyentuh database Supabase:

```bash
.venv/bin/python -m pytest tests/ -q
python -m unittest discover -s tests
```
