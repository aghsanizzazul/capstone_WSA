# Fortunesong: Dashboard Inventori & Prediksi Permintaan

```text
Odoo 19 (OLTP, sumber tunggal) ──JSON-2 API, read-only──▶ ETL di dalam app ──▶ DuckDB data/dw.duckdb (OLAP sementara) ──▶ Streamlit
```

- **Odoo 19** adalah satu-satunya sumber data. Aplikasi hanya memanggil `search_read`, `search_count`
  dan `fields_get` lewat `/json/2/<model>/<method>` dengan Bearer API key. Tidak ada create, write
  atau unlink.
- **DuckDB** (`data/dw.duckdb`) adalah cache analitik sementara berskema bintang. ETL membangunnya
  ulang penuh saat app start dan saat cache berumur lebih dari 6 jam. Hasil build ditulis ke file
  sementara lalu ditukar secara atomik, sehingga dashboard tidak pernah membaca DW setengah jadi.
- **Kredensial** dibaca dari `st.secrets`.

## Struktur

```text
app.py                     Entry point + navigasi 5 halaman
pages/                     1 Ringkasan · 2 Cek Stok · 3 Pengaturan & Simulasi · 4 Prediksi · 5 Status Data
src/odoo_client.py         Klien JSON-2 read-only (whitelist metode baca)
src/dw.py                  Baca DuckDB (read_only=True), tabel status stok, formatter
etl/extract_odoo.py        search_read berhalaman: x.sales.line, stock.quant, stock.move (done),
                           product.product, product.supplierinfo, z dari res.company
etl/transform.py           Permintaan (bukan batal, retur dikurangkan), agregasi harian berisi 0,
                           rekonstruksi stok harian dari stock.move dijangkarkan ke stock.quant
etl/run_etl.py             Orkestrasi + cache st.cache_data(ttl=6 jam) + swap atomik file DuckDB
analytics/inventory.py     d̄, σd (90 hari), SS = z·σd·√L, ROP = d̄·L + SS, status warna
analytics/forecast.py      naive, seasonal naive (m=7), ETS (TOTAL), Croston/SBA (SKU), rolling-origin MASE/WAPE
tests/test_stok.py         Test assert untuk SS/ROP & status
scripts/test_odoo.py       Cek fields_get/search_count (read-only)
```

Tabel DuckDB: `dim_product`, `dim_channel`, `dim_date`, `fact_sales`, `fact_order_daily`,
`fact_stock_daily`, `forecast`, `forecast_eval`, `etl_log`.

## Menjalankan secara lokal

```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # lalu isi ODOO_URL, ODOO_DB, ODOO_API_KEY
python scripts/test_odoo.py       # opsional: cek koneksi & field
python tests/test_stok.py         # opsional: test SS/ROP
streamlit run app.py
```

Pada pembukaan pertama, app menarik data dari Odoo dan membangun `data/dw.duckdb`.

## Deploy ke Streamlit Community Cloud

1. Push repo ke GitHub. `secrets.toml` dan `data/` sudah masuk `.gitignore`.
2. Di share.streamlit.io pilih **Create app**, lalu pilih repo, branch dan file utama `app.py`.
3. Buka **Advanced settings → Secrets** (atau setelah deploy: **⋮ → Settings → Secrets**), lalu tempel:
   ```toml
   ODOO_URL = "https://odoo-tim.example"
   ODOO_DB = "nama_database"
   ODOO_API_KEY = "api-key-user-read-only"
   ```
4. Atur app ke **private** dan undang anggota tim lewat **Share**.

Pakai API key milik user Odoo yang hanya punya hak baca.

## Catatan

- `res.company` belum punya field z. Bila tim menambah field `x_service_level_z`, nilainya otomatis
  dipakai. Selama belum ada, z = 1,65 (95%).
- `product.supplierinfo` masih kosong, jadi semua SKU memakai lead time default 3 hari.
- Data pribadi pembeli tidak pernah diambil dari Odoo.
