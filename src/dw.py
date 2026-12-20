"""Dashboard-side access to the DuckDB cache (read-only connections) + UI helpers."""

from __future__ import annotations

import duckdb
import pandas as pd
import streamlit as st

from analytics.inventory import compute_policy, demand_stats, sort_by_status
from etl.run_etl import DW_PATH, ensure_dw
from src.odoo_client import OdooError

STATUS_COLORS = {"MERAH": "red", "KUNING": "orange", "ABU-ABU": "gray", "HIJAU": "green"}
STATUS_EMOJI = {"MERAH": "🔴", "KUNING": "🟡", "ABU-ABU": "⚪", "HIJAU": "🟢"}
# Plain-language meaning shown to shop staff.
STATUS_TEXT = {
    "MERAH": "Segera restock",
    "KUNING": "Siapkan restock",
    "ABU-ABU": "Tidak laku 3 bulan",
    "HIJAU": "Stok aman",
}
STATUS_HELP = {
    "MERAH": "Stok sudah di bawah batas aman. Pesan ke supplier sekarang agar tidak kehabisan.",
    "KUNING": "Stok mendekati batas. Mulai pesan ke supplier dalam waktu dekat.",
    "ABU-ABU": "Masih ada stok tapi tidak terjual sama sekali 3 bulan terakhir. Jangan restock dulu.",
    "HIJAU": "Stok masih cukup. Belum perlu dipesan.",
}
COVER_DAYS = 7  # suggested order covers about one extra week of sales


def require_dw() -> None:
    """Build the DW if missing/expired; stop the page with a clear message on failure."""
    try:
        with st.spinner("Menyiapkan data dari Odoo, mohon tunggu (±1 menit)..."):
            ensure_dw()
    except OdooError as exc:
        st.error(f"Gagal mengambil data dari Odoo: {exc}", icon=":material/cloud_off:")
        st.stop()


def _mtime() -> float:
    return DW_PATH.stat().st_mtime if DW_PATH.exists() else 0.0


@st.cache_data(show_spinner=False)
def _query(sql: str, mtime: float, params: tuple = ()) -> pd.DataFrame:
    con = duckdb.connect(str(DW_PATH), read_only=True)
    try:
        return con.execute(sql, list(params)).df()
    finally:
        con.close()


def q(sql: str, *params) -> pd.DataFrame:
    """Cached read; the DW file mtime is part of the key, so a rebuild invalidates it."""
    return _query(sql, _mtime(), tuple(params))


def etl_meta() -> dict:
    log = q("SELECT * FROM etl_log")
    if log.empty:
        return {}
    first = log.iloc[0]
    return {"run_finished": first["run_finished"], "z": float(first["z"]), "z_source": first["z_source"],
            "counts": dict(zip(log["tabel"], log["baris"].astype(int)))}


def inventory_view(z: float | None = None, lead_time: float | None = None, include_inactive: bool = False) -> pd.DataFrame:
    """SS/ROP/status table. z / lead_time override only in memory (simulation).

    Inactive SKU = stock <= 0 and no sales in the last 90 days (no longer sold);
    hidden unless include_inactive=True.
    """
    meta = etl_meta()
    products = q("SELECT product_id, sku, nama, kategori, lead_time_days, lead_time_source FROM dim_product")
    daily = q("SELECT tanggal, product_id, SUM(qty) AS qty FROM fact_sales GROUP BY 1, 2")
    stock = q("SELECT product_id, stok FROM fact_stock_daily WHERE tanggal = (SELECT MAX(tanggal) FROM fact_stock_daily)")
    if products.empty:
        return pd.DataFrame()
    asof = pd.to_datetime(daily["tanggal"]).max() if not daily.empty else pd.Timestamp.today().normalize()
    stats = demand_stats(daily, asof) if not daily.empty else pd.DataFrame(
        columns=["product_id", "d_bar", "sigma_d", "days_with_sales", "adi"])
    inv = compute_policy(products, stats, stock, z if z is not None else meta.get("z", 1.65), lead_time)
    if lead_time is not None:
        inv["lead_time_source"] = "simulasi"
    inv["aktif"] = (inv["stok"] > 0) | (inv["days_with_sales"] > 0)
    # Suggested order: bring stock back above ROP plus ~1 week of average sales.
    need = inv["rop"] + inv["d_bar"] * COVER_DAYS - inv["stok"]
    inv["saran_beli"] = need.clip(lower=0).fillna(0).apply(lambda v: int(-(-v // 1)))
    inv.loc[inv["status"].isin(["HIJAU", "ABU-ABU"]), "saran_beli"] = 0
    if not include_inactive:
        inv = inv[inv["aktif"]]
    return sort_by_status(inv)


# Pengatur tampilan angka (Rupiah, ribuan pakai titik, persen).
def format_rp(v) -> str:
    return "-" if v is None or pd.isna(v) else f"Rp {v:,.0f}".replace(",", ".")


def format_int(v) -> str:
    return "-" if v is None or pd.isna(v) else f"{int(round(float(v))):,}".replace(",", ".")


def format_float(v, digits: int = 2) -> str:
    if v is None or pd.isna(v):
        return "-"
    return f"{float(v):,.{digits}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def format_pct(v, digits: int = 1) -> str:
    return "-" if v is None or pd.isna(v) else f"{format_float(v * 100, digits)}%"


def render_formula_expander() -> None:
    with st.expander("Rumus lengkap (untuk analis)", icon=":material/functions:"):
        st.markdown(
            """
            - $\\bar d$, $\\sigma_d$: rata-rata & simpangan baku permintaan harian **90 hari terakhir**
              (status bukan *Batal*, retur dikurangkan, hari tanpa penjualan = 0).
            - $L$: lead time dari Odoo `product.supplierinfo.delay`; default **3 hari** bila kosong.
            - $SS = z \\cdot \\sigma_d \\cdot \\sqrt{L}$ ; $ROP = \\bar d \\cdot L + SS$ (Silver et al.; Chopra & Meindl).
            - :red-badge[MERAH] stok $\\le SS$ → restock segera · :orange-badge[KUNING] $SS <$ stok $\\le ROP$ → siapkan restock · :green-badge[HIJAU] stok $> ROP$ → aman
            - :gray-badge[ABU-ABU] tidak ada penjualan dalam 90 hari (tidak ada dasar restock).
            - Keterangan *pantau manual (intermiten)*: hari berpenjualan $< 10$ atau ADI $> 1{,}32$; SS/ROP kurang andal, cek manual.
            """
        )
