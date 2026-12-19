"""Main entrypoint for Fortunesong DW local analytics dashboard (Streamlit + SQLite)."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from etl.db import init_db

st.set_page_config(
    page_title="Fortunesong DW — Inventori & Penjualan",
    page_icon=":material/analytics:",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Ensure local SQLite schema exists on startup (offline-safe)
init_db()

pages = [
    st.Page("pages/ringkasan.py", title="1. Ringkasan", icon=":material/show_chart:", default=True),
    st.Page("pages/cek_stok.py", title="2. Cek Stok", icon=":material/inventory_2:"),
    st.Page("pages/pengaturan_simulasi.py", title="3. Pengaturan & Simulasi", icon=":material/tune:"),
    st.Page("pages/prediksi.py", title="4. Prediksi", icon=":material/insights:"),
    st.Page("pages/status_data.py", title="5. Status Data & Perubahan", icon=":material/fact_check:"),
]

with st.sidebar:
    st.markdown("**:material/analytics: Fortunesong DW**")
    st.caption("Odoo → SQLite Lokal")
    st.badge("Offline-Ready", icon=":material/check_circle:", color="green")
    st.caption("UMKM Fortunesong • Mode SQLite Lokal")

nav = st.navigation(pages)
nav.run()
