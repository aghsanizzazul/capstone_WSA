"""Shared cached data loaders, formatters, chart styling, and UI helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analytics.inventory import compute_inventory_metrics, load_base_tables
from etl.db import (
    DEFAULT_DB_PATH,
    WIB_TZ,
    get_connection,
    get_table_counts,
    init_db,
)

# Fortunesong DW Stitch palette tokens
COLOR_CHART_LINE = "#6EAEFF"
COLOR_PRIMARY = "#F48067"
COLOR_WARNING = "#F7D070"
COLOR_SUCCESS = "#4ADE80"
COLOR_GRID = "#282A2B"
COLOR_TEXT = "#E2E2E3"
COLOR_MUTED = "#C6C6C7"


@st.cache_data(ttl=300, show_spinner=False)
def get_cached_base_tables() -> dict[str, Any]:
    """Load all core SQLite tables with Streamlit caching."""
    return load_base_tables(DEFAULT_DB_PATH)


@st.cache_data(ttl=300, show_spinner=False)
def get_cached_etl_log(limit: int = 20) -> pd.DataFrame:
    """Load latest ETL runs from etl_log."""
    init_db(DEFAULT_DB_PATH)
    with get_connection(DEFAULT_DB_PATH) as conn:
        return pd.read_sql_query(
            """
            SELECT run_id, started_at, finished_at, status,
                   rows_products, rows_sales, rows_stock, pesan_error
            FROM etl_log
            ORDER BY run_id DESC
            LIMIT ?
            """,
            conn,
            params=(limit,),
        )


@st.cache_data(ttl=300, show_spinner=False)
def get_cached_change_log(limit: int = 100) -> pd.DataFrame:
    """Load latest parameter change audit trail."""
    init_db(DEFAULT_DB_PATH)
    with get_connection(DEFAULT_DB_PATH) as conn:
        return pd.read_sql_query(
            """
            SELECT log_id, changed_at, changed_by, target, field, old_value, new_value
            FROM param_change_log
            ORDER BY log_id DESC
            LIMIT ?
            """,
            conn,
            params=(limit,),
        )


@st.cache_data(ttl=300, show_spinner=False)
def get_cached_table_counts() -> dict[str, int]:
    """Return row count of every SQLite table."""
    init_db(DEFAULT_DB_PATH)
    with get_connection(DEFAULT_DB_PATH) as conn:
        return get_table_counts(conn)


def compute_current_inventory(settings_override: dict[str, Any] | None = None) -> pd.DataFrame:
    """Compute inventory metrics using either saved settings or simulation overrides."""
    base = get_cached_base_tables()
    effective_settings = dict(base["settings"])
    if settings_override:
        effective_settings.update(settings_override)
    return compute_inventory_metrics(
        base["products"],
        base["latest_stock"],
        base["sales_lines"],
        base["overrides"],
        effective_settings,
    )


def clear_all_caches() -> None:
    """Clear Streamlit data caches after DB writes or ETL runs."""
    st.cache_data.clear()


def format_rp(value: float | int | None) -> str:
    """Format numeric value as Indonesian Rupiah."""
    if value is None or pd.isna(value):
        return "-"
    return f"Rp {value:,.0f}".replace(",", ".")


def format_int(value: float | int | None) -> str:
    """Format integer with Indonesian thousand separator."""
    if value is None or pd.isna(value):
        return "-"
    return f"{int(round(float(value))):,}".replace(",", ".")


def format_float(value: float | int | None, digits: int = 2) -> str:
    """Format float with comma decimal separator."""
    if value is None or pd.isna(value):
        return "-"
    return f"{float(value):,.{digits}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def days_since_date(date_str: str | None) -> int | None:
    """Return whole days elapsed since YYYY-MM-DD in Asia/Jakarta."""
    if not date_str:
        return None
    try:
        dt = pd.to_datetime(date_str).date()
        today_wib = datetime.now(WIB_TZ).date()
        return (today_wib - dt).days
    except Exception:
        return None


def status_badge_markdown(status: str) -> str:
    """Return a Streamlit native colored badge string for a stock status."""
    mapping = {
        "Stok negatif": ":red-badge[Stok negatif]",
        "Habis": ":red-badge[Habis]",
        "Di bawah ROP": ":orange-badge[Di bawah ROP]",
        "Mendekati ROP": ":blue-badge[Mendekati ROP]",
        "Aman": ":green-badge[Aman]",
        "Data kurang": ":gray-badge[Data kurang]",
    }
    return mapping.get(status, f":gray-badge[{status}]")


def apply_stitch_plotly_layout(
    fig: go.Figure,
    title: str = "",
    xaxis_title: str = "",
    yaxis_title: str = "",
) -> go.Figure:
    """Apply Fortunesong DW dark charcoal styling to a Plotly figure."""
    fig.update_layout(
        title=dict(text=title, font=dict(family="Sora, sans-serif", size=16, color=COLOR_TEXT))
        if title
        else None,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Encode Sans, sans-serif", size=12, color=COLOR_MUTED),
        xaxis=dict(
            title=xaxis_title,
            showgrid=False,
            linecolor=COLOR_GRID,
            tickfont=dict(color=COLOR_MUTED),
        ),
        yaxis=dict(
            title=yaxis_title,
            showgrid=True,
            gridcolor=COLOR_GRID,
            zerolinecolor=COLOR_GRID,
            tickfont=dict(color=COLOR_MUTED),
        ),
        hovermode="x unified",
        hoverlabel=dict(
            bgcolor="#333536",
            bordercolor="#454748",
            font=dict(family="Source Code Pro, monospace", size=12, color=COLOR_TEXT),
        ),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1,
            font=dict(color=COLOR_TEXT),
        ),
        margin=dict(l=12, r=12, t=44 if title else 24, b=12),
    )
    return fig


def render_formula_expander() -> None:
    """Display the inventory SS/ROP/reorder formulas inside an expander."""
    with st.expander(
        "Lihat rumus Safety Stock, ROP, dan Saran Jumlah Pesan",
        icon=":material/functions:",
    ):
        st.markdown(
            """
            - **Permintaan harian rata-rata ($d$)** dan **simpangan baku ($\\sigma_d$)**: dihitung dari penjualan harian per SKU dalam jendela `history_days` (hari tanpa penjualan bernilai `0`).
            - **Safety Stock ($SS$):** $SS = z \\times \\sigma_d \\times \\sqrt{L}$
            - **Reorder Point ($ROP$):** $ROP = d \\times L + SS$
            - **ROP Efektif:** $ROP_{\\text{efektif}} = \\max(ROP,\\ \\text{min\\_stock\\_manual})$ *(jika `min_stock_manual` diisi)*
            - **Saran Jumlah Pesan:** $\\max(0,\\ ROP_{\\text{efektif}} + d \\times \\text{cover\\_days} - \\text{tersedia} - \\text{incoming})$
            - **Aturan Status:**
              - `Stok negatif`: stok fisik atau tersedia `< 0`
              - `Habis`: stok tersedia `= 0`
              - `Data kurang`: SKU dengan `< 7` hari berpenjualan *(tidak dihitung ROP palsu)*
              - `Di bawah ROP`: stok tersedia $\\le ROP_{\\text{efektif}}$
              - `Mendekati ROP`: stok tersedia $\\le 1{,}2 \\times ROP_{\\text{efektif}}$
              - `Aman`: stok tersedia $> 1{,}2 \\times ROP_{\\text{efektif}}$
            """
        )
