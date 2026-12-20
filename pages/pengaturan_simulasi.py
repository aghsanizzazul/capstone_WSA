"""Page 3: Pengaturan & simulasi z / lead time (session_state only, never saved)."""

from __future__ import annotations

import streamlit as st

from analytics.inventory import STATUS_ORDER
from src.dw import STATUS_EMOJI, STATUS_TEXT, etl_meta, format_float, format_int, inventory_view, render_formula_expander, require_dw

require_dw()


def _pct(z: float) -> str:
    """Service level for z (normal CDF), e.g. 1.65 -> '95%'."""
    from statistics import NormalDist
    return f"{NormalDist().cdf(z):.0%}"


meta = etl_meta()
z0 = float(meta.get("z", 1.65))

st.title("Coba atur stok cadangan", icon=":material/tune:")
st.markdown("Coba-coba pengaturan untuk melihat **berapa produk yang perlu direstock** jika aturan diubah. Perubahan di sini **hanya percobaan**: tidak mengubah data di Odoo dan hilang saat browser ditutup.")

with st.container(border=True):
    st.subheader("Pengaturan yang berlaku sekarang")
    c = st.columns(2)
    c[0].metric("Tingkat keamanan stok", f"≈{_pct(z0)} aman", help=f"Nilai z = {format_float(z0)}. Sumber: {meta.get('z_source', 'default')}")
    c[1].metric("Waktu kirim supplier", "3 hari", help="Perkiraan lama barang datang setelah dipesan ke supplier.")

sim = st.session_state.get("sim_params", {})
with st.container(border=True):
    st.subheader("Coba pengaturan lain")
    a, b = st.columns(2)
    sim_z = a.slider("Seberapa aman dari kehabisan stok", 0.0, 3.5, float(sim.get("z", z0)), 0.05,
                  help="Geser ke kanan = stok cadangan lebih banyak, risiko kehabisan lebih kecil, tapi modal tertahan lebih besar.")
    a.caption(f"≈ {_pct(sim_z)} hari aman dari kehabisan stok (nilai teknis z = {format_float(sim_z)})")
    override = b.toggle("Samakan waktu kirim supplier untuk semua produk", value=sim.get("lead_time") is not None)
    sim_l = b.slider("Waktu kirim supplier (hari)", 1, 60, int(sim.get("lead_time") or 3), disabled=not override)
    new = {"z": sim_z, "lead_time": float(sim_l) if override else None}
    b1, b2 = st.columns(2)
    if b1.button("Pakai di halaman Barang yang perlu dibeli", type="primary", icon=":material/science:", width="stretch"):
        st.session_state["sim_params"] = {} if (sim_z == z0 and not override) else new
        st.rerun()
    if b2.button("Kembali ke pengaturan awal", icon=":material/restart_alt:", width="stretch"):
        st.session_state.pop("sim_params", None)
        st.rerun()

base = inventory_view()
trial = inventory_view(z=sim_z, lead_time=new["lead_time"])
with st.container(border=True):
    st.subheader("Kalau pakai pengaturan ini, jumlah produk per status jadi:")
    cols = st.columns(len(STATUS_ORDER))
    bc, tc = base["status"].value_counts(), trial["status"].value_counts()
    for col, s in zip(cols, STATUS_ORDER):
        col.metric(f"{STATUS_EMOJI[s]} {STATUS_TEXT[s]}", f"{format_int(tc.get(s, 0))} produk",
                   delta=int(tc.get(s, 0) - bc.get(s, 0)),
                   delta_color="inverse" if s in ("MERAH", "KUNING") else "off")
    st.caption(f"Total stok cadangan yang disarankan: {format_int(trial['safety_stock'].sum())} pcs "
               f"(sekarang: {format_int(base['safety_stock'].sum())} pcs). Angka kecil di bawah = selisih jumlah produk.")

render_formula_expander()
