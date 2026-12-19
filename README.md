# Fortunesong Dashboard — Analitik Inventori & Penjualan (SQLite Lokal)

Dashboard analitik inventori (Safety Stock, Reorder Point, status stok) dan prediksi penjualan untuk UMKM **Fortunesong**, berjalan sepenuhnya secara **lokal dan gratis** dengan alur:

```text
Odoo 19 (XML-RPC API, read-only) ─▶ ETL Python ─▶ SQLite Lokal (data/fortunesong.db) ─▶ Dashboard Streamlit
```

Setelah data ditarik ke SQLite lokal, dashboard tetap dapat berjalan **tanpa internet dan tanpa koneksi Odoo (mode offline)**.

---

## Struktur Folder

```text
fortunesong-dashboard/
├── app.py                     # Entry point Streamlit (navigasi 5 halaman)
├── pages/
│   ├── ringkasan.py           # 1. Ringkasan KPI, tren harian, & tombol tarik data Odoo
│   ├── cek_stok.py            # 2. Cek stok, SKU perlu dipesan + CSV, cek langsung Odoo
│   ├── pengaturan_simulasi.py # 3. Simulasi dinamis & override parameter per SKU
│   ├── prediksi.py            # 4. Prediksi (MA, Exp Smoothing, Regresi Linear) + MAE/WAPE
│   └── status_data.py         # 5. Usia data, peringatan kualitas, etl_log & param_change_log
├── analytics/
│   ├── inventory.py           # Perhitungan permintaan harian, SS, ROP, saran pesan, status
│   └── forecast.py            # Model prediksi + backtest hold-out 7 hari (MAE, WAPE)
├── etl/
│   ├── db.py                  # Inisialisasi skema SQLite lokal (idempotent) & helper
│   ├── run_etl.py             # ETL Odoo (read-only) -> SQLite (satu transaksi, upsert)
│   └── import_csv.py          # Impor cadangan CSV (inventory.csv & Sales_Over_Time*.csv)
├── src/
│   ├── odoo_client.py         # Klien XML-RPC Odoo 19 (read-only, timeout & retry)
│   └── dashboard_utils.py     # Cache Streamlit, formatter Rupiah, expander rumus
├── scripts/
│   └── test_odoo.py           # Uji koneksi & verifikasi field Odoo 19
├── data/                      # Diabaikan git (.gitignore): fortunesong.db & CSV cadangan
├── .env.example               # Template variabel lingkungan (tanpa kredensial asli)
├── requirements.txt           # Daftar dependensi Python
└── README.md
```

---

## Persiapan Awal

1. Buat virtual environment dan instal dependensi:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Salin `.env.example` menjadi `.env` lalu isi variabel berikut (jangan commit `.env`):
   - `ODOO_URL` — alamat server Odoo (contoh `http://127.0.0.1:8069` atau URL Cloudflare Tunnel)
   - `ODOO_DB` — nama database Odoo
   - `ODOO_USER` — email/username login Odoo
   - `ODOO_API_KEY` — API Key Odoo (read-only)

---

## Cara Menarik Data (ETL)

1. **Uji koneksi Odoo (opsional):**
   ```powershell
   .\.venv\Scripts\python.exe scripts\test_odoo.py
   ```
2. **Inisialisasi skema SQLite lokal (otomatis & aman dijalankan berulang):**
   ```powershell
   .\.venv\Scripts\python.exe -m etl.db
   ```
3. **Tarik data terbaru dari Odoo ke `data/fortunesong.db`:**
   ```powershell
   .\.venv\Scripts\python.exe -m etl.run_etl
   ```
   *(Anda juga bisa menekan tombol **"Tarik data terbaru dari Odoo"** langsung dari halaman Ringkasan di dashboard.)*
4. **Impor CSV cadangan (opsional, jika file `inventory.csv` dan `Sales_Over_Time*.csv` diletakkan di folder `data/`):**
   ```powershell
   .\.venv\Scripts\python.exe -m etl.import_csv
   ```

---

## Cara Menjalankan Dashboard

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Buka browser ke `http://localhost:8501`.

### Mode Offline
- Semua halaman membaca dari `data/fortunesong.db`.
- Jika Odoo mati atau tidak ada internet, dashboard tetap berjalan normal menggunakan data terakhir yang tersimpan.
- Tombol **"Tarik data terbaru dari Odoo"** dan **"Cek stok langsung dari Odoo"** akan menampilkan pesan ramah jika Odoo tidak terjangkau, tanpa merusak data lokal yang sudah ada.
