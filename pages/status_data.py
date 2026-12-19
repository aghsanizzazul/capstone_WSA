"""Page 5: Status Data, Kualitas Data, Riwayat ETL, dan Log Perubahan Parameter."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.dashboard_utils import (
    clear_all_caches,
    days_since_date,
    format_int,
    get_cached_base_tables,
    get_cached_change_log,
    get_cached_etl_log,
    get_cached_table_counts,
)
from src.odoo_client import OdooClient, OdooError

base = get_cached_base_tables()
table_counts = get_cached_table_counts()
etl_log = get_cached_etl_log(limit=20)
change_log = get_cached_change_log(limit=100)

products_df = base["products"]
latest_stock_df = base["latest_stock"]
sales_lines = base["sales_lines"]
sales_daily_csv = base["sales_daily_csv"]

last_etl_row = etl_log.iloc[0] if not etl_log.empty else None
last_etl_ts = (
    str(last_etl_row["finished_at"] or last_etl_row["started_at"])
    if last_etl_row is not None
    else "-"
)
last_etl_status = str(last_etl_row["status"]).upper() if last_etl_row is not None else "BELUM ADA"

# Page Header
hdr_l, hdr_r = st.columns([3.2, 1], vertical_alignment="center")
with hdr_l:
    st.title("Status data & riwayat perubahan", icon=":material/fact_check:")
    st.caption(
        f"`Basis data lokal: data/fortunesong.db | ETL terakhir: {last_etl_ts} ({last_etl_status})`"
    )
with hdr_r:
    if st.button("Muat ulang", icon=":material/refresh:", width="stretch"):
        clear_all_caches()
        st.rerun()

# 6-Column SQLite Row Count Cards (matching Stitch layout)
key_tables = [
    "products",
    "sales_lines",
    "stock_snapshot",
    "param_override",
    "param_change_log",
    "etl_log",
]
tcols = st.columns(6)
for col, tbl in zip(tcols, key_tables):
    with col:
        with st.container(border=True):
            st.metric(tbl, format_int(table_counts.get(tbl, 0)))

st.caption(
    f"Tabel tambahan: `sales_daily_csv` = **{format_int(table_counts.get('sales_daily_csv', 0))}** baris, "
    f"`settings` = **{format_int(table_counts.get('settings', 0))}** baris."
)

# 2-Column Section: Left = Data Quality Warnings, Right = Last ETL Run & Freshness
q_col, e_col = st.columns(2, vertical_alignment="top")

neg_stock_count = (
    int(((latest_stock_df["qty_fisik"] < 0) | (latest_stock_df["qty_tersedia"] < 0)).sum())
    if not latest_stock_df.empty
    else 0
)
if not products_df.empty:
    no_cat_count = int(products_df["kategori"].fillna("").str.strip().eq("").sum())
    no_hpp_count = int((products_df["hpp"].isna() | (products_df["hpp"] <= 0)).sum())
else:
    no_cat_count = 0
    no_hpp_count = 0

with q_col:
    with st.container(border=True):
        st.subheader("Peringatan kualitas data")
        if neg_stock_count > 0:
            st.error(
                f"Stok tersedia / fisik bernilai negatif: **{format_int(neg_stock_count)} SKU**",
                icon=":material/error:",
            )
        else:
            st.success("Tidak ada SKU dengan stok negatif.", icon=":material/check_circle:")

        if no_cat_count > 0:
            st.warning(
                f"Produk tanpa kategori: **{format_int(no_cat_count)} SKU**",
                icon=":material/warning:",
            )
        if no_hpp_count > 0:
            st.info(
                f"HPP kosong atau bernilai Rp 0: **{format_int(no_hpp_count)} SKU**",
                icon=":material/info:",
            )

        if st.button(
            "Cek produk Odoo tanpa default_code (read-only)",
            icon=":material/manage_search:",
            width="stretch",
        ):
            try:
                client = OdooClient()
                total_odoo = client.search_count("product.product")
                with_code = client.search_count(
                    "product.product", [["default_code", "!=", False], ["default_code", "!=", ""]]
                )
                no_code = total_odoo - with_code
                st.session_state["odoo_no_code_check"] = (total_odoo, with_code, no_code)
            except (OdooError, Exception):
                st.warning("Odoo tidak terjangkau saat ini (mode offline).", icon=":material/cloud_off:")

        if "odoo_no_code_check" in st.session_state:
            tot, wcode, ncode = st.session_state["odoo_no_code_check"]
            st.warning(
                f"Produk Odoo tanpa `default_code` (dilewati ETL): **{format_int(ncode)}** dari **{format_int(tot)}** produk "
                f"(hanya {format_int(wcode)} yang memiliki SKU).",
                icon=":material/warning:",
            )

with e_col:
    with st.container(border=True):
        st.subheader("Log ETL terakhir & usia data")

        last_sales_date = (
            str(sales_lines["tanggal"].max())
            if not sales_lines.empty
            else (str(sales_daily_csv["tanggal"].max()) if not sales_daily_csv.empty else None)
        )
        last_stock_ts = str(latest_stock_df["snapshot_ts"].max()) if not latest_stock_df.empty else None
        sales_age = days_since_date(last_sales_date)
        stock_age = days_since_date(last_stock_ts[:10] if last_stock_ts else None)

        m1, m2 = st.columns(2)
        m1.metric(
            "Penjualan terakhir",
            last_sales_date or "-",
            delta=f"{sales_age} hari lalu" if sales_age is not None else None,
            delta_color="inverse",
        )
        m2.metric(
            "Snapshot stok terakhir",
            last_stock_ts[:10] if last_stock_ts else "-",
            delta=f"{stock_age} hari lalu" if stock_age is not None else None,
            delta_color="inverse",
        )

        if last_etl_row is not None:
            st.caption(
                f"`Run #{int(last_etl_row['run_id'])}` • Status: **{last_etl_status}** • "
                f"Produk: **{format_int(last_etl_row['rows_products'])}** • "
                f"Penjualan: **{format_int(last_etl_row['rows_sales'])}** • "
                f"Stok: **{format_int(last_etl_row['rows_stock'])}**"
            )
            if pd.notna(last_etl_row["pesan_error"]) and str(last_etl_row["pesan_error"]).strip():
                st.caption(f"Pesan terakhir: {last_etl_row['pesan_error']}")

        with st.expander("Lihat semua riwayat etl_log", icon=":material/history:"):
            if etl_log.empty:
                st.info("Belum ada riwayat ETL.")
            else:
                st.dataframe(etl_log, hide_index=True, width="stretch")

# Parameter Change Log Card
with st.container(border=True):
    st.subheader("Riwayat perubahan parameter (param_change_log)")
    if change_log.empty:
        st.info("Belum ada perubahan parameter yang dicatat.", icon=":material/info:")
    else:
        st.dataframe(change_log, hide_index=True, width="stretch")
