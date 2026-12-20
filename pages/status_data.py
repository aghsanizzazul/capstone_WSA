"""Page 5: Status data: ETL terakhir, kesegaran per kanal, jumlah baris, SKU abu-abu."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from etl.run_etl import rebuild
from src.dw import etl_meta, format_int, inventory_view, q, require_dw
from src.odoo_client import OdooError

require_dw()

hl, hr = st.columns([3, 1], vertical_alignment="center")
hl.title("Perbarui data", icon=":material/fact_check:")
hl.markdown("Cek apakah data di dashboard sudah **terbaru**. Data diambil otomatis dari Odoo setiap 6 jam.")
if hr.button("Ambil data terbaru", icon=":material/refresh:", type="primary", width="stretch"):
    try:
        with st.spinner("Mengambil data terbaru dari Odoo (±1 menit)..."):
            rebuild()
    except OdooError as exc:
        st.error(f"Gagal mengambil data dari Odoo: {exc}", icon=":material/error:")
        st.stop()
    st.rerun()

meta = etl_meta()
inv = inventory_view()
c = st.columns(2)
c[0].metric("Data terakhir diambil (WIB)", str(meta.get("run_finished", "-"))[:16])
c[1].metric("Produk tidak laku 3 bulan", format_int((inv["status"] == "ABU-ABU").sum() if not inv.empty else 0))
st.caption("Jika ada penjualan baru di Odoo yang belum muncul, tekan **Ambil data terbaru**.")

with st.container(border=True):
    st.subheader("Kapan terakhir ada pesanan di tiap marketplace")
    last = q("SELECT c.label AS kanal, MAX(o.tanggal) AS tanggal_terakhir, SUM(o.n_pesanan_total) AS pesanan "
             "FROM dim_channel c LEFT JOIN fact_order_daily o USING (kanal) GROUP BY c.label ORDER BY 1")
    last["tanggal_terakhir"] = pd.to_datetime(last["tanggal_terakhir"]).dt.date
    last["hari_lalu"] = [(pd.Timestamp.today().date() - d).days if pd.notna(d) else None
                         for d in last["tanggal_terakhir"]]
    last = last.rename(columns={"kanal": "Marketplace", "tanggal_terakhir": "Pesanan terakhir",
                                "pesanan": "Total pesanan", "hari_lalu": "Berapa hari lalu"})
    # Marketplace tanpa pesanan sama sekali ditampilkan sebagai teks, bukan "None".
    for col in ("Total pesanan", "Berapa hari lalu"):
        last[col] = [format_int(v) if pd.notna(v) else None for v in last[col]]
    last = last.astype(object).where(last.notna(), "Belum ada data")
    st.dataframe(last, hide_index=True, width="stretch")
    st.caption("\"Belum ada data\" artinya belum ada satu pun penjualan marketplace itu di menu *Penjualan Semua Kanal* Odoo. Angka \"Berapa hari lalu\" yang besar artinya data terbaru belum diimpor.")

with st.expander("Detail teknis: jumlah baris per tabel", icon=":material/table_rows:"):
    counts = meta.get("counts", {})
    st.dataframe(pd.DataFrame({"tabel": list(counts), "baris": list(counts.values())}),
                 hide_index=True, width="stretch")
