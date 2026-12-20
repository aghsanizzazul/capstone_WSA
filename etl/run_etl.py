"""ETL Odoo 19 (read-only JSON-2) -> DuckDB analytic cache data/dw.duckdb.

    extract (cached 6 h) -> transform -> forecast -> load

The DW is temporary: it is fully rebuilt on every run (idempotent). It is
written to a temporary file first and then atomically swapped in with
os.replace, so the dashboard never reads a half-built DW.

Odoo stays the OLTP system; DuckDB is only the OLAP copy. Nothing is ever
written back to Odoo.

CLI (local): python -m etl.run_etl
"""

from __future__ import annotations

import os
import sys
import threading
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analytics.forecast import build_forecasts  # noqa: E402
from etl.extract_odoo import extract_all  # noqa: E402
from etl.transform import WIB, transform_all  # noqa: E402

DATA_DIR = PROJECT_ROOT / "data"
DW_PATH = DATA_DIR / "dw.duckdb"
CACHE_TTL_SECONDS = 6 * 60 * 60
TABLES = (
    "dim_product", "dim_channel", "dim_date",
    "fact_sales", "fact_order_daily", "fact_stock_daily",
    "forecast", "forecast_eval", "etl_log",
)
_lock = threading.RLock()


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner="Menarik data dari Odoo (read-only)...")
def cached_extract() -> dict:
    return extract_all()


def _load(tables: dict[str, pd.DataFrame], path: Path) -> None:
    con = duckdb.connect(str(path))
    try:
        for name, df in tables.items():
            con.register("_src", df)
            con.execute(f"CREATE TABLE {name} AS SELECT * FROM _src")
            con.unregister("_src")
    finally:
        con.close()


def run_etl(raw: dict | None = None) -> dict[str, int]:
    """Full rebuild. Returns row counts per table."""
    with _lock:
        started = datetime.now(WIB).replace(microsecond=0, tzinfo=None)
        raw = raw if raw is not None else cached_extract()
        tables = transform_all(raw)

        demand = tables["fact_sales"].groupby(["tanggal", "product_id"], as_index=False)["qty"].sum()
        tables["forecast"], tables["forecast_eval"] = build_forecasts(demand, started)

        finished = datetime.now(WIB).replace(microsecond=0, tzinfo=None)
        counts = {k: len(v) for k, v in tables.items()}
        tables["etl_log"] = pd.DataFrame(
            [{"run_started": started, "run_finished": finished, "tabel": k, "baris": n,
              "z": float(raw["z"]), "z_source": raw["z_source"]} for k, n in counts.items()]
        )

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = DATA_DIR / f"dw.{os.getpid()}.{threading.get_ident()}.tmp.duckdb"
        tmp.unlink(missing_ok=True)
        try:
            _load(tables, tmp)
            os.replace(tmp, DW_PATH)
        finally:
            tmp.unlink(missing_ok=True)
        return counts


def dw_age_seconds() -> float | None:
    if not DW_PATH.exists():
        return None
    return datetime.now().timestamp() - DW_PATH.stat().st_mtime


def ensure_dw() -> None:
    """Build the DW on first start or when it is older than the cache TTL."""
    def stale() -> bool:
        age = dw_age_seconds()
        return age is None or age > CACHE_TTL_SECONDS

    if stale():
        with _lock:  # another session may have rebuilt it while we waited
            if stale():
                run_etl()


def rebuild() -> dict[str, int]:
    """'Bangun ulang cache': drop every st.cache_data entry, then re-run the ETL."""
    st.cache_data.clear()
    return run_etl()


if __name__ == "__main__":
    for t, n in run_etl().items():
        print(f"  {t:<18} {n:>10,}")
    print(f"DW: {DW_PATH.relative_to(PROJECT_ROOT)}")
