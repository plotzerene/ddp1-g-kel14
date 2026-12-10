# titiket.com: Pemesanan Tiket + Visualizer POV 3D

Proyek Authentic Assessment **Dasar-Dasar Pemrograman 1** (kelompok 14). Aplikasi Flask untuk membeli
tiket bioskop (Cinema XXI) dan konser (Coldplay di GBK), melihat pandangan dari kursi itu dalam 3D,
lalu checkout. Perhitungan geometri, halangan kepala, akustik, skor, dan rekomendasi dilakukan oleh
Python. JavaScript hanya menggambar hasilnya.

## Menjalankan

Butuh Python 3.10 atau lebih baru. Dependensi pihak ketiga hanya Flask.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

Buka alamat yang tercetak di terminal, biasanya `http://127.0.0.1:5000`. Di macOS port 5000 sering
dipakai AirPlay Receiver, jadi `run.py` otomatis pindah ke port kosong berikutnya
(atau `PORT=8000 python run.py`).

## Database (SQLite Lokal & Turso.tech)

Secara default aplikasi memakai SQLite WAL lokal (`instance/titiket.db`). Untuk produksi atau deployment multi-worker, aplikasi mendukung **Turso.tech (libSQL)** baik lewat **Hrana HTTP v2** (langsung ke Turso Cloud, default) maupun **Embedded Replica** (`libsql`):

```bash
# 1. Buat database & token di Turso CLI (https://turso.tech)
turso db create titiket
turso db show titiket --url
turso db tokens create titiket

# 2. Isi di file .env:
#    TURSO_DATABASE_URL=libsql://<nama-db>-<org>.turso.io
#    TURSO_AUTH_TOKEN=<token-jwt-turso>
#    # Opsional untuk VPS single-node (baca lokal + sinkron cloud):
#    # TURSO_EMBEDDED_REPLICA=1

# 3. Inisialisasi skema & verifikasi koneksi (dan opsional migrasi data lokal)
python scripts/turso_setup.py init
python scripts/turso_setup.py check
python scripts/turso_setup.py migrate-local --source instance/titiket.db
```

Endpoint `GET /healthz` menampilkan status koneksi database aktif (`sqlite`, `turso-http`, atau `turso-replica`) beserta latensinya tanpa membocorkan token.

## Menguji

```bash
python -m unittest discover -s tests          # tanpa dependensi tambahan
pytest tests/                                  # hasil yang sama, bila pytest terpasang
```

## Peta folder

| Folder | Isi |
|---|---|
| `app/` | aplikasi Flask: blueprint `landing`, `events`, `visualizer`, `checkout`, `auth`, `intro` |
| `app/static/css/` | `tokens.css` (token desain), `liquid_glass.css` (material Apple Liquid Glass), CSS per halaman |
| `engines/` | modul domain: autentikasi, makanan, pembayaran, dan e-tiket PDF |
| `tests/` | tes halaman, mesin POV, kunci kursi, tema, dan video promo |
| `reference_assets/` | aset desain dan media; file FigCraft `TiketPOV_Recreated.figcraft` jadi acuan tampilan |

## Halaman utama

| Alamat | Isi |
|---|---|
| `/` dan `/home` | beranda: hero dengan globe tur dunia, katalog film dan konser |
| `/intro` | pembuka sinematik dengan parallax mouse |
| `/movie/<slug>` | detail film dengan modal trailer |
| `/event/coldplay/overview` | detail konser Coldplay |
| `/visualizer/studio/<venue_id>` | peta kursi 2D dan POV 3D |
| `/checkout/` | data penonton per kursi, ringkasan biaya, metode pembayaran |
| `/profile` | pesanan saya: menunggu pembayaran, riwayat, buku alamat |
