"""Fortunesong dashboard (Streamlit). Odoo 19 (OLTP, read-only API) -> DuckDB (temporary OLAP cache)."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

st.set_page_config(
    page_title="Fortunesong: Stok & Penjualan",
    page_icon=":material/analytics:",
    layout="wide",
    initial_sidebar_state="expanded",
)

pages = [
    st.Page("pages/ringkasan.py", title="Penjualan toko", icon=":material/show_chart:", default=True),
    st.Page("pages/cek_stok.py", title="Barang yang perlu dibeli", icon=":material/inventory_2:"),
    st.Page("pages/pengaturan_simulasi.py", title="Coba atur stok cadangan", icon=":material/tune:"),
    st.Page("pages/prediksi.py", title="Perkiraan minggu depan", icon=":material/insights:"),
    st.Page("pages/status_data.py", title="Perbarui data", icon=":material/fact_check:"),
]

with st.sidebar:
    st.markdown("**:material/analytics: Fortunesong**")
    st.caption("Mulai dari **Barang yang perlu dibeli** untuk tahu apa yang harus dipesan hari ini.")
    st.caption("Dashboard ini hanya membaca data Odoo, tidak mengubah apa pun.")

st.navigation(pages).run()
