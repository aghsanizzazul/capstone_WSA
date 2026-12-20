"""Page 2: Cek stok: which products need restocking, in plain language."""

from __future__ import annotations

import streamlit as st

from analytics.inventory import STATUS_ORDER
from src.dw import (
    COVER_DAYS, STATUS_COLORS, STATUS_EMOJI, STATUS_HELP, STATUS_TEXT,
    format_int, inventory_view, render_formula_expander, require_dw,
)

require_dw()

sim = st.session_state.get("sim_params", {})
st.title("Barang yang perlu dibeli", icon=":material/inventory_2:")
st.markdown("Daftar produk yang **perlu dipesan ulang ke supplier**. Paling atas = paling mendesak.")

inv = inventory_view(z=sim.get("z"), lead_time=sim.get("lead_time"), include_inactive=False)
if inv.empty:
    st.warning("Belum ada produk. Buka halaman *Perbarui data* lalu tekan **Ambil data terbaru**.", icon=":material/warning:")
    st.stop()
if sim:
    st.info("Sedang menampilkan **hasil percobaan** dari halaman *Coba atur stok cadangan* (tidak disimpan).",
            icon=":material/science:")

# Kotak ringkasan: jumlah produk per warna status.
counts = inv["status"].value_counts()
for col, s in zip(st.columns(4), STATUS_ORDER):
    with col, st.container(border=True):
        st.markdown(f":{STATUS_COLORS[s]}-badge[{STATUS_EMOJI[s]} {STATUS_TEXT[s]}]")
        st.metric(STATUS_TEXT[s], f"{format_int(counts.get(s, 0))} produk", label_visibility="collapsed")
        st.caption(STATUS_HELP[s])

n_urgent = int(counts.get("MERAH", 0))
if n_urgent:
    st.error(f"**{format_int(n_urgent)} produk perlu segera dipesan.** Lihat kolom *Saran beli* di tabel.",
             icon=":material/priority_high:")

# Kolom pencarian dan pilihan status.
f1, f2 = st.columns([2, 2])
query = f1.text_input("Cari produk", placeholder="Ketik nama atau kode produk, mis. SINGLET")
default = [s for s in ("MERAH", "KUNING") if counts.get(s, 0)] or STATUS_ORDER
sel_status = f2.multiselect("Tampilkan status", STATUS_ORDER, default=default,
                            format_func=lambda s: f"{STATUS_EMOJI[s]} {STATUS_TEXT[s]}")

view = inv[inv["status"].isin(sel_status or STATUS_ORDER)]
if query.strip():
    ql = query.strip().lower()
    view = view[view["sku"].fillna("").str.lower().str.contains(ql, regex=False)
                | view["nama"].fillna("").str.lower().str.contains(ql, regex=False)]

detail = st.toggle("Tampilkan kolom detail (untuk analis)", value=False,
                   help="Menampilkan angka perhitungan: rata-rata jual, batas aman, titik pesan ulang, dst.")

# Tabel daftar produk.
simple = view.assign(
    Status=view["status"].map(lambda s: f"{STATUS_EMOJI[s]} {STATUS_TEXT[s]}"),
    jual_per_minggu=view["d_bar"] * 7,
)
cols = {
    "Status": "Status",
    "nama": "Produk",
    "sku": "Kode",
    "stok": "Stok sekarang",
    "saran_beli": "Saran beli",
    "jual_per_minggu": "Rata-rata terjual / minggu",
    "days_with_sales": "Hari ada penjualan (3 bln)",
}
if detail:
    cols |= {"safety_stock": "Batas aman (SS)", "rop": "Titik pesan ulang (ROP)",
             "lead_time_days": "Waktu kirim supplier (hari)", "keterangan": "Catatan"}
table = simple[list(cols)].rename(columns=cols)

st.caption(f"{format_int(len(view))} produk · urut: paling mendesak, lalu paling laris")
st.dataframe(
    table, hide_index=True, width="stretch",
    column_config={
        "Stok sekarang": st.column_config.NumberColumn(format="%d"),
        "Saran beli": st.column_config.NumberColumn(
            format="%d", help=f"Perkiraan jumlah yang perlu dipesan agar stok cukup ±{COVER_DAYS} hari ke depan."),
        "Rata-rata terjual / minggu": st.column_config.NumberColumn(format="%.1f"),
        "Batas aman (SS)": st.column_config.NumberColumn(format="%.1f"),
        "Titik pesan ulang (ROP)": st.column_config.NumberColumn(format="%.1f"),
    },
)
st.download_button("Unduh daftar (Excel/CSV)", icon=":material/download:",
                   data=table.to_csv(index=False).encode("utf-8-sig"),
                   file_name="fortunesong_cek_stok.csv", mime="text/csv")

with st.expander("Bagaimana warna ditentukan?", icon=":material/help:"):
    st.markdown(
        f"""
        - Sistem melihat **penjualan 3 bulan terakhir** setiap produk dan **lama supplier mengirim barang**
          (default 3 hari).
        - Dari situ dihitung **batas aman**: stok cadangan supaya tidak kehabisan saat penjualan sedang ramai.
        - 🔴 **Segera restock**: stok ≤ batas aman. 🟡 **Siapkan restock**: stok cukup sampai barang
          supplier datang, tapi tipis. 🟢 **Aman**: stok masih banyak. ⚪ **Tidak laku**: tidak ada penjualan 3 bulan.
        - **Saran beli** = jumlah agar stok kembali aman dan cukup ±{COVER_DAYS} hari penjualan.
        - Produk dengan stok 0 dan tanpa penjualan 3 bulan disembunyikan (dianggap tidak dijual lagi).
        """
    )
render_formula_expander()
