"""Page 4: Prediksi penjualan 7 hari ke depan (forecast + forecast_eval)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from analytics.forecast import HORIZON, METHOD_LABELS
from src.dw import format_float, format_int, format_pct, q, require_dw

require_dw()

st.title("Perkiraan minggu depan", icon=":material/insights:")
st.markdown(f"Perkiraan **berapa pcs akan terjual {HORIZON} hari ke depan**, berdasarkan pola penjualan sebelumnya. "
            "Gunakan untuk memperkirakan kebutuhan stok minggu depan.")

ev = q("SELECT e.*, p.sku, p.nama FROM forecast_eval e LEFT JOIN dim_product p USING (product_id)")
if ev.empty:
    st.error("Belum ada perkiraan karena data penjualan masih terlalu sedikit. Coba lagi setelah ada penjualan beberapa minggu.", icon=":material/error:")
    st.stop()

keys = ev.drop_duplicates("series_key").sort_values("series_key", key=lambda k: k != "TOTAL", kind="stable")
labels = {r.series_key: "Semua produk (total toko)" if r.series_key == "TOTAL" else f"{r.nama} ({r.sku})"
          for r in keys.itertuples()}
best = ev[ev["is_best"]].set_index("series_key")["method"].to_dict()

key = st.selectbox(f"Pilih produk ({len(labels) - 1} produk terlaris 3 bulan terakhir)", list(labels),
                   format_func=labels.get)
method = best.get(key, ev.loc[ev["series_key"] == key, "method"].iloc[0])

row = ev[(ev["series_key"] == key) & (ev["method"] == method)].iloc[0]
fc = q("SELECT * FROM forecast WHERE series_key = ? AND method = ?", key, method)
fc["target_date"] = pd.to_datetime(fc["target_date"])
future, backtest = fc[fc["kind"] == "future"], fc[fc["kind"] == "backtest"]
if key == "TOTAL":
    hist = q("SELECT tanggal, SUM(qty) AS qty FROM fact_sales GROUP BY 1 ORDER BY 1")
else:
    hist = q("SELECT tanggal, SUM(qty) AS qty FROM fact_sales WHERE product_id = ? GROUP BY 1 ORDER BY 1",
             int(row["product_id"]))
hist["tanggal"] = pd.to_datetime(hist["tanggal"])

wape = row["wape"]
if pd.isna(wape):
    akurasi, nilai = "Belum bisa dinilai", "-"
else:
    acc = max(0.0, 1 - float(wape))
    akurasi = "Cukup baik" if acc >= 0.6 else ("Sedang" if acc >= 0.4 else "Rendah, pakai sebagai gambaran kasar")
    nilai = format_pct(acc, 0)

k = st.columns(3)
with k[0], st.container(border=True):
    st.metric(f"Perkiraan terjual {HORIZON} hari", f"{format_int(future['yhat'].sum())} pcs")
with k[1], st.container(border=True):
    st.metric("Rata-rata per hari", f"{format_float(future['yhat'].mean(), 1)} pcs")
with k[2], st.container(border=True):
    st.metric("Ketepatan prediksi", nilai, help="Diuji dengan menebak minggu-minggu lalu lalu dibandingkan "
              "dengan penjualan asli. 100% = tepat sempurna.")
    st.caption(akurasi)

with st.container(border=True):
    st.subheader("Penjualan asli vs perkiraan")
    recent = hist[hist["tanggal"] > hist["tanggal"].max() - pd.Timedelta(days=90)]
    chart = pd.concat([
        recent.set_index("tanggal")["qty"].rename("Penjualan asli"),
        backtest.set_index("target_date")["yhat"].rename("Uji tebakan minggu lalu"),
        future.set_index("target_date")["yhat"].rename(f"Perkiraan {HORIZON} hari ke depan"),
    ], axis=1)
    st.line_chart(chart, x_label="Tanggal", y_label="Pcs")
    st.caption("Garis \"uji tebakan\" menunjukkan seberapa dekat perkiraan sistem dengan penjualan asli minggu lalu.")

with st.expander("Angka perkiraan per hari", icon=":material/table_chart:"):
    st.dataframe(future.assign(Tanggal=future["target_date"].dt.date, **{"Perkiraan (pcs)": future["yhat"].round(1)})
                 [["Tanggal", "Perkiraan (pcs)"]], hide_index=True, width="stretch")

with st.expander("Detail metode (untuk analis)", icon=":material/science:"):
    st.markdown(f"Metode terpilih otomatis: **{METHOD_LABELS[method]}** (MASE terendah). "
                "Evaluasi rolling-origin, 8 origin tiap 7 hari. TOTAL: naive, seasonal naive (m=7), ETS; "
                "SKU: naive, seasonal naive, Croston, SBA. MASE < 1 = lebih baik dari naive.")
    if key == "TOTAL" and pd.notna(row["mase"]):
        st.write(f"Target MASE < 1 untuk TOTAL: **{'tercapai' if row['mase'] < 1 else 'belum tercapai'}** "
                 f"({format_float(row['mase'], 3)}).")
    comp = ev[ev["series_key"] == key].copy()
    comp["Metode"] = comp["method"].map(METHOD_LABELS) + comp["is_best"].map({True: " ★", False: ""})
    st.dataframe(comp.assign(MASE=comp["mase"].round(3), **{"WAPE (%)": (comp["wape"] * 100).round(1)})
                 [["Metode", "MASE", "WAPE (%)", "n_origins"]], hide_index=True, width="stretch")
