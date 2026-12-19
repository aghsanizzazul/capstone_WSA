"""Page 1: Ringkasan Penjualan & Tarik Data Odoo."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from etl.run_etl import run_etl
from src.dashboard_utils import (
    COLOR_CHART_LINE,
    apply_stitch_plotly_layout,
    clear_all_caches,
    days_since_date,
    format_int,
    format_rp,
    get_cached_base_tables,
    get_cached_etl_log,
)

# Header + Sync Action
etl_log = get_cached_etl_log(limit=5)
last_pull_ts = None
if not etl_log.empty:
    ok_runs = etl_log[etl_log["status"].isin(["success", "success_csv"])]
    if not ok_runs.empty:
        last_pull_ts = str(ok_runs.iloc[0]["finished_at"] or ok_runs.iloc[0]["started_at"])

base = get_cached_base_tables()
sales_lines = base["sales_lines"]
sales_daily_csv = base["sales_daily_csv"]
products_df = base["products"]

latest_sales_date = None
if not sales_lines.empty:
    latest_sales_date = str(sales_lines["tanggal"].max())
elif not sales_daily_csv.empty:
    latest_sales_date = str(sales_daily_csv["tanggal"].max())

age_days = days_since_date(latest_sales_date)
age_text = f"{age_days} hari lalu" if age_days is not None else "-"

hdr_left, hdr_right = st.columns([3, 1.2], vertical_alignment="center")
with hdr_left:
    st.title("Ringkasan penjualan", icon=":material/trending_up:")
    st.caption(
        f"`Data terakhir ditarik: {last_pull_ts or 'belum pernah'} | "
        f"Penjualan terakhir: {latest_sales_date or '-'} ({age_text})`"
    )
with hdr_right:
    if st.button(
        "Tarik data terbaru dari Odoo",
        icon=":material/sync:",
        type="primary",
        width="stretch",
        key="sync_odoo_btn",
    ):
        with st.spinner("Menarik data dari Odoo ke SQLite lokal..."):
            res = run_etl()
        clear_all_caches()
        if res.status == "success":
            st.success(
                f"Berhasil menarik data: {res.rows_products:,} produk, "
                f"{res.rows_sales:,} baris penjualan, {res.rows_stock:,} snapshot stok "
                f"({res.products_without_sku} produk tanpa SKU dilewati).",
                icon=":material/check_circle:",
            )
            st.rerun()
        else:
            st.info(
                f"Odoo tidak terjangkau ({res.error_message}). "
                "Dashboard tetap menampilkan snapshot SQLite lokal terakhir (`data/fortunesong.db`).",
                title="Mode offline aktif",
                icon=":material/cloud_off:",
            )

if sales_lines.empty and sales_daily_csv.empty:
    st.error(
        "Belum ada data penjualan di SQLite lokal (`sales_lines` dan `sales_daily_csv` kosong). "
        "Klik **Tarik data terbaru dari Odoo** di atas atau impor CSV cadangan terlebih dahulu.",
        icon=":material/error:",
    )
    st.stop()

if age_days is not None and age_days > 7:
    st.warning(
        f"Data penjualan terakhir tercatat **{age_days} hari lalu ({latest_sales_date})**. "
        "Pertimbangkan menarik data terbaru dari Odoo.",
        icon=":material/warning:",
    )

# Filter section
st.subheader("Filter")
f_col1, f_col2 = st.columns(2)

if not sales_lines.empty:
    min_d = pd.to_datetime(sales_lines["tanggal"]).min().date()
    max_d = pd.to_datetime(sales_lines["tanggal"]).max().date()
    kanals = sorted([str(k) for k in sales_lines["kanal"].dropna().unique() if str(k).strip()])
else:
    min_d = pd.to_datetime(sales_daily_csv["tanggal"]).min().date()
    max_d = pd.to_datetime(sales_daily_csv["tanggal"]).max().date()
    kanals = []

with f_col1:
    date_range = st.date_input(
        "Rentang tanggal",
        value=(min_d, max_d),
        min_value=min_d,
        max_value=max_d,
    )

with f_col2:
    selected_kanals = st.multiselect(
        "Kanal penjualan",
        options=kanals,
        default=kanals,
        disabled=(len(kanals) == 0),
        help="Dari kolom kanal di SQLite (sumber/tim penjualan Odoo).",
    )

if isinstance(date_range, tuple) and len(date_range) == 2:
    start_str, end_str = date_range[0].isoformat(), date_range[1].isoformat()
else:
    start_str, end_str = min_d.isoformat(), max_d.isoformat()

# Check SKU-level sales match
has_sku_sales = False
if not sales_lines.empty and not products_df.empty:
    matched_pids = set(sales_lines["product_id"].dropna().astype(int)) & set(
        products_df["product_id"].dropna().astype(int)
    )
    has_sku_sales = len(matched_pids) > 0

sl_filtered = sales_lines.copy()
if not sl_filtered.empty:
    sl_filtered = sl_filtered[
        (sl_filtered["tanggal"] >= start_str) & (sl_filtered["tanggal"] <= end_str)
    ]
    if selected_kanals:
        sl_filtered = sl_filtered[sl_filtered["kanal"].isin(selected_kanals)]

csv_filtered = sales_daily_csv.copy()
if not csv_filtered.empty:
    csv_filtered = csv_filtered[
        (csv_filtered["tanggal"] >= start_str) & (csv_filtered["tanggal"] <= end_str)
    ]

sl_days = int(sl_filtered["tanggal"].nunique()) if not sl_filtered.empty else 0
csv_days = int(csv_filtered["tanggal"].nunique()) if not csv_filtered.empty else 0

# Prefer Odoo sales_lines whenever it has newer/more days than CSV or has SKU-level rows.
# Only enrich from sales_daily_csv when Odoo has no extra days beyond CSV and no SKU rows.
use_csv_metrics = (
    (not has_sku_sales)
    and (not csv_filtered.empty)
    and (sl_days <= csv_days)
)
if use_csv_metrics:
    st.info(
        "Penjualan di Odoo saat ini berbentuk rekap harian agregat (belum per SKU). "
        "KPI jumlah pesanan, batal, dan unit terjual diperkaya dari `sales_daily_csv` (CSV) untuk periode yang sama.",
        icon=":material/info:",
    )
    total_orders = int(csv_filtered["pesanan"].sum())
    total_cancelled = int(csv_filtered["pesanan_dibatalkan"].sum())
    cancel_rate = (
        (total_cancelled / (total_orders + total_cancelled) * 100.0)
        if (total_orders + total_cancelled) > 0
        else 0.0
    )
    total_units = int(csv_filtered["produk_terjual"].sum())
    total_revenue = float(csv_filtered["omzet"].sum())
    aov = total_revenue / total_orders if total_orders > 0 else 0.0
    daily_trend = csv_filtered[["tanggal", "omzet", "produk_terjual", "pesanan"]].rename(
        columns={"omzet": "Omzet (Rp)", "produk_terjual": "Unit Terjual", "pesanan": "Pesanan"}
    )
else:
    if not has_sku_sales and not sl_filtered.empty:
        st.info(
            f"Menampilkan data penjualan terbaru dari **Odoo (`sales_lines`, {sl_days} hari)** — "
            "jumlah pesanan dan unit terjual diekstrak dari rekap harian Odoo.",
            icon=":material/info:",
        )
    has_pesanan_col = (
        not sl_filtered.empty
        and "pesanan_count" in sl_filtered.columns
        and sl_filtered["pesanan_count"].notna().any()
    )
    if has_pesanan_col:
        total_orders = int(sl_filtered["pesanan_count"].fillna(1).sum())
    else:
        total_orders = int(sl_filtered["order_id"].nunique()) if not sl_filtered.empty else 0
    total_cancelled = None
    cancel_rate = None
    total_units = float(sl_filtered["qty"].sum()) if not sl_filtered.empty else 0.0
    total_revenue = float(sl_filtered["revenue"].sum()) if not sl_filtered.empty else 0.0
    aov = total_revenue / total_orders if total_orders > 0 else 0.0
    if not sl_filtered.empty:
        if has_pesanan_col:
            sl_tmp = sl_filtered.copy()
            sl_tmp["_pesanan"] = sl_tmp["pesanan_count"].fillna(1)
            daily_trend = (
                sl_tmp.groupby("tanggal", as_index=False)
                .agg(
                    **{
                        "Omzet (Rp)": ("revenue", "sum"),
                        "Unit Terjual": ("qty", "sum"),
                        "Pesanan": ("_pesanan", "sum"),
                    }
                )
                .sort_values("tanggal")
            )
        else:
            daily_trend = (
                sl_filtered.groupby("tanggal", as_index=False)
                .agg(
                    **{
                        "Omzet (Rp)": ("revenue", "sum"),
                        "Unit Terjual": ("qty", "sum"),
                        "Pesanan": ("order_id", "nunique"),
                    }
                )
                .sort_values("tanggal")
            )
    else:
        daily_trend = pd.DataFrame(columns=["tanggal", "Omzet (Rp)", "Unit Terjual", "Pesanan"])

active_skus = int(len(products_df))

# KPI Summary Grid (4-column bordered cards — prevents Rp truncation!)
r1c1, r1c2, r1c3, r1c4 = st.columns(4)
with r1c1:
    with st.container(border=True):
        st.metric("Jumlah pesanan", format_int(total_orders))
with r1c2:
    with st.container(border=True):
        st.metric("Unit terjual", format_int(total_units))
with r1c3:
    with st.container(border=True):
        st.metric("Total omzet", format_rp(total_revenue))
with r1c4:
    with st.container(border=True):
        st.metric("Rata-rata nilai pesanan", format_rp(aov))

r2c1, r2c2, r2c3, r2c4 = st.columns(4)
with r2c1:
    with st.container(border=True):
        st.metric("SKU aktif / terdaftar", format_int(active_skus))
if total_cancelled is not None and cancel_rate is not None:
    with r2c2:
        with st.container(border=True):
            st.metric("Pesanan dibatalkan (CSV)", format_int(total_cancelled))
    with r2c3:
        with st.container(border=True):
            st.metric("Tingkat pembatalan", f"{cancel_rate:.1f}%".replace(".", ","))

# Daily Trend Chart Card
with st.container(border=True):
    ch_left, ch_right = st.columns([2, 2], vertical_alignment="center")
    with ch_left:
        st.subheader("Tren penjualan harian")
    with ch_right:
        metric_choice = st.segmented_control(
            "Tampilkan grafik",
            options=["Omzet (Rp)", "Unit Terjual", "Pesanan"],
            default="Omzet (Rp)",
            label_visibility="collapsed",
        ) or "Omzet (Rp)"

    if daily_trend.empty:
        st.warning("Tidak ada transaksi pada rentang filter yang dipilih.", icon=":material/warning:")
    else:
        st.caption(f"Tren harian — {metric_choice}")
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=daily_trend["tanggal"],
                y=daily_trend[metric_choice],
                mode="lines+markers",
                name=metric_choice,
                line=dict(color=COLOR_CHART_LINE, width=2.2),
                marker=dict(color=COLOR_CHART_LINE, size=6),
            )
        )
        apply_stitch_plotly_layout(fig, xaxis_title="Tanggal", yaxis_title=metric_choice)
        st.plotly_chart(fig, width="stretch")

# Expandable Daily Table
with st.expander("Lihat tabel data harian", icon=":material/table_chart:"):
    st.dataframe(daily_trend, hide_index=True, width="stretch")
