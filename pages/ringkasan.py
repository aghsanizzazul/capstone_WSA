"""Page 1: Ringkasan penjualan (fact_order_daily + fact_sales)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.dw import format_int, format_pct, format_rp, inventory_view, q, require_dw

require_dw()

st.title("Penjualan toko", icon=":material/trending_up:")
st.markdown("Gambaran penjualan toko di semua marketplace. Pilih tanggal dan kanal untuk melihat periode tertentu.")

channels = q("SELECT kanal, label FROM dim_channel")
orders = q("SELECT * FROM fact_order_daily")
sales = q("SELECT tanggal, kanal, SUM(qty) AS qty, SUM(omzet) AS omzet FROM fact_sales GROUP BY 1, 2")
if orders.empty:
    st.error("Belum ada data penjualan. Buka halaman *Perbarui data* lalu tekan **Ambil data terbaru**.", icon=":material/error:")
    st.stop()
inv = inventory_view(include_inactive=False)
n_urgent = int((inv["status"] == "MERAH").sum()) if not inv.empty else 0
if n_urgent:
    st.warning(f"**{format_int(n_urgent)} produk hampir habis.** Buka halaman *Barang yang perlu dibeli* untuk daftar dan jumlah yang disarankan.",
               icon=":material/priority_high:")
    st.page_link("pages/cek_stok.py", label="Lihat barang yang perlu dibeli", icon=":material/inventory_2:")
orders["tanggal"] = pd.to_datetime(orders["tanggal"])
sales["tanggal"] = pd.to_datetime(sales["tanggal"])
label = dict(zip(channels["kanal"], channels["label"]))

min_d, max_d = orders["tanggal"].min().date(), orders["tanggal"].max().date()
f1, f2 = st.columns([1, 2])
with f1:
    rng = st.date_input("Rentang tanggal", value=(max(min_d, max_d - pd.Timedelta(days=89)), max_d),
                        min_value=min_d, max_value=max_d)
with f2:
    sel = st.pills("Kanal", options=list(label), default=list(label), format_func=label.get, selection_mode="multi")
start, end = rng if isinstance(rng, tuple) and len(rng) == 2 else (min_d, max_d)


def _filter(df: pd.DataFrame) -> pd.DataFrame:
    m = (df["tanggal"].dt.date >= start) & (df["tanggal"].dt.date <= end) & df["kanal"].isin(sel or [])
    return df[m]


o, s = _filter(orders), _filter(sales)
n_order = int(o["n_pesanan"].sum())
n_total = int(o["n_pesanan_total"].sum())
omzet = float(s["omzet"].sum())
units = float(s["qty"].sum())
kpis = [
    ("Jumlah pesanan", format_int(n_order)),
    ("Barang terjual (pcs)", format_int(units)),
    ("Total penjualan", format_rp(omzet)),
    ("Rata-rata belanja / pesanan", format_rp(omzet / n_order if n_order else None)),
    ("Pesanan dibatalkan", format_pct(o["n_pesanan_batal"].sum() / n_total if n_total else None)),
]
for col, (k, v) in zip(st.columns(5), kpis):
    with col, st.container(border=True):
        st.metric(k, v)
st.caption("Pesanan yang dibatalkan tidak dihitung sebagai penjualan; barang retur sudah dikurangkan. \"Pesanan dibatalkan\" = persentase pesanan yang batal dari semua pesanan masuk.")

with st.container(border=True):
    left, right = st.columns([2, 1], vertical_alignment="center")
    left.subheader("Penjualan per hari di tiap marketplace")
    metric = right.segmented_control("Metrik", ["Rupiah", "Pcs", "Pesanan"], default="Rupiah",
                                     label_visibility="collapsed") or "Rupiah"
    if metric == "Pesanan":
        src, col = o, "n_pesanan"
    else:
        src, col = s, ("omzet" if metric == "Rupiah" else "qty")
    if src.empty:
        st.info("Tidak ada penjualan pada tanggal atau marketplace yang dipilih. Coba perlebar rentang tanggal.", icon=":material/info:")
    else:
        wide = src.pivot_table(index="tanggal", columns="kanal", values=col, aggfunc="sum").fillna(0.0)
        wide.columns = [label.get(c, c) for c in wide.columns]
        st.line_chart(wide, x_label="Tanggal", y_label=metric)
