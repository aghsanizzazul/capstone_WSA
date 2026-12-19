"""Page 4: Prediksi Permintaan (Total & 10 SKU Teratas) + Backtest MAE & WAPE."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from analytics.forecast import (
    METHOD_LABELS,
    compare_methods,
    get_daily_series,
    get_top_skus,
    run_forecast,
)
from src.dashboard_utils import (
    COLOR_CHART_LINE,
    COLOR_PRIMARY,
    COLOR_WARNING,
    apply_stitch_plotly_layout,
    format_float,
    format_rp,
    get_cached_base_tables,
)

st.title("Prediksi permintaan & backtest", icon=":material/insights:")
st.caption("Perbandingan aktual vs prediksi dengan evaluasi hold-out 7 hari terakhir (MAE & WAPE).")

base = get_cached_base_tables()
sales_lines = base["sales_lines"]
sales_daily_csv = base["sales_daily_csv"]
products_df = base["products"]
saved_settings = base["settings"]

if sales_lines.empty and sales_daily_csv.empty:
    st.error(
        "Belum ada data penjualan (`sales_lines` dan `sales_daily_csv` kosong). "
        "Tarik data dari Odoo atau impor CSV cadangan terlebih dahulu.",
        icon=":material/error:",
    )
    st.stop()

top_skus_df = get_top_skus(sales_lines, products_df, top_n=10)

# Controls
c1, c2, c3, c4 = st.columns(4)
with c1:
    level_choice = st.selectbox(
        "Level analisis",
        options=["Total semua SKU", "Per SKU (10 teratas)"],
    )
with c2:
    metric_choice = st.selectbox(
        "Metrik",
        options=["revenue", "qty"],
        format_func=lambda m: "Omzet (Rp)" if m == "revenue" else "Unit terjual",
    )
with c3:
    default_method = str(saved_settings.get("forecast_method", "exp_smoothing"))
    method_keys = list(METHOD_LABELS.keys())
    if default_method not in method_keys:
        default_method = "exp_smoothing"
    selected_method = st.selectbox(
        "Metode prediksi",
        options=method_keys,
        index=method_keys.index(default_method),
        format_func=lambda k: METHOD_LABELS[k],
    )
with c4:
    default_horizon = int(float(saved_settings.get("forecast_days", 14)))
    horizon = st.slider("Horizon prediksi (hari)", min_value=7, max_value=60, value=default_horizon, step=1)

selected_pid: int | None = None
selected_title = "Total penjualan"

if level_choice == "Per SKU (10 teratas)":
    if top_skus_df.empty:
        st.warning(
            "Belum ada transaksi penjualan per SKU yang cocok dengan tabel `products` "
            "(penjualan Odoo saat ini masih berbentuk rekap harian agregat). "
            "Beralih ke level **Total semua SKU** untuk melihat prediksi keseluruhan.",
            icon=":material/warning:",
        )
        st.stop()
    sku_opts = (top_skus_df["sku"] + " — " + top_skus_df["nama"]).tolist()
    chosen_sku_label = st.selectbox("Pilih SKU (10 teratas berdasarkan omzet)", options=sku_opts)
    chosen_sku = chosen_sku_label.split(" — ", 1)[0]
    row = top_skus_df[top_skus_df["sku"] == chosen_sku].iloc[0]
    selected_pid = int(row["product_id"])
    selected_title = f"SKU: {chosen_sku}"

daily_df, source_label = get_daily_series(
    sales_lines,
    sales_daily_csv,
    level="sku" if selected_pid is not None else "total",
    product_id=selected_pid,
    metric=metric_choice,
)

if daily_df.empty:
    st.warning("Data deret waktu kosong untuk pilihan ini.", icon=":material/warning:")
    st.stop()

result = run_forecast(
    daily_df,
    method=selected_method,
    horizon=horizon,
    holdout_days=7,
    source_label=source_label,
)

# Data limitation notice
if result.history_days_count < 60:
    st.warning(
        result.note + " Gunakan hasil prediksi sebagai panduan jangka pendek.",
        title="Keterbatasan data",
        icon=":material/warning:",
    )
else:
    st.info(result.note, icon=":material/info:")

st.caption(
    f"`Sumber data: {result.source_label} | "
    f"Panjang riwayat: {result.history_days_count} hari | "
    f"Hold-out backtest: {result.holdout_days} hari terakhir`"
)

# 4 Bordered KPI Cards
is_rev = metric_choice == "revenue"
fmt_val = format_rp if is_rev else (lambda x: f"{format_float(x)} unit")

k1, k2, k3, k4 = st.columns(4)
with k1:
    with st.container(border=True):
        st.metric("MAE (hold-out 7 hari)", fmt_val(result.mae) if result.mae is not None else "-")
with k2:
    with st.container(border=True):
        st.metric(
            "WAPE (hold-out 7 hari)",
            f"{format_float(result.wape)}%" if result.wape is not None else "-",
        )
with k3:
    with st.container(border=True):
        st.metric(
            f"Total prediksi ({horizon} hari)",
            fmt_val(float(result.future_df["prediksi"].sum())) if not result.future_df.empty else "-",
        )
with k4:
    with st.container(border=True):
        st.metric(
            "Rata-rata harian",
            fmt_val(float(result.future_df["prediksi"].mean())) if not result.future_df.empty else "-",
        )

# Chart Card
with st.container(border=True):
    st.subheader("Grafik aktual vs prediksi")
    st.caption(f"{selected_title} — {METHOD_LABELS[selected_method]}")

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=result.history_df["tanggal"],
            y=result.history_df["aktual"],
            mode="lines+markers",
            name="Aktual",
            line=dict(color=COLOR_CHART_LINE, width=2.2),
            marker=dict(color=COLOR_CHART_LINE, size=5),
        )
    )
    if not result.backtest_df.empty:
        fig.add_trace(
            go.Scatter(
                x=result.backtest_df["tanggal"],
                y=result.backtest_df["prediksi"],
                mode="lines+markers",
                name="Backtest (hold-out 7 hari)",
                line=dict(color=COLOR_WARNING, width=2, dash="dot"),
                marker=dict(color=COLOR_WARNING, size=5),
            )
        )
    if not result.future_df.empty:
        # Connect last actual point smoothly to future forecast
        last_dt = result.history_df["tanggal"].iloc[-1]
        last_val = result.history_df["aktual"].iloc[-1]
        fut_x = [last_dt] + result.future_df["tanggal"].tolist()
        fut_y = [last_val] + result.future_df["prediksi"].tolist()
        fig.add_trace(
            go.Scatter(
                x=fut_x,
                y=fut_y,
                mode="lines+markers",
                name=f"Prediksi ({horizon} hari)",
                line=dict(color=COLOR_PRIMARY, width=2.2, dash="dash"),
                marker=dict(color=COLOR_PRIMARY, size=5),
            )
        )

    y_label = "Omzet (Rp)" if is_rev else "Unit terjual"
    apply_stitch_plotly_layout(fig, xaxis_title="Tanggal", yaxis_title=y_label)
    st.plotly_chart(fig, width="stretch")

# Method Comparison Card
with st.container(border=True):
    st.subheader("Perbandingan ketiga metode (backtest hold-out 7 hari)")
    comp_df = compare_methods(daily_df, horizon=horizon, holdout_days=7)
    st.dataframe(
        comp_df[["Metode", "MAE", "WAPE (%)", "Total Prediksi"]],
        hide_index=True,
        width="stretch",
    )

with st.expander("Lihat detail angka prediksi masa depan", icon=":material/table_chart:"):
    fut_view = result.future_df.copy()
    fut_view["tanggal"] = fut_view["tanggal"].dt.strftime("%Y-%m-%d")
    fut_view["prediksi"] = fut_view["prediksi"].round(2)
    st.dataframe(fut_view, hide_index=True, width="stretch")
