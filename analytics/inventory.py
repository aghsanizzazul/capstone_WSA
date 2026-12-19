"""Dynamic inventory analytics: daily SKU demand, Safety Stock, ROP, and stock status."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from etl.db import DEFAULT_DB_PATH, get_connection, get_settings, init_db

STATUS_ORDER = [
    "Stok negatif",
    "Habis",
    "Di bawah ROP",
    "Mendekati ROP",
    "Aman",
    "Data kurang",
]

MIN_DAYS_WITH_SALES_FOR_ROP = 7


def load_base_tables(db_path: Path | None = None) -> dict[str, Any]:
    """Load core tables from local SQLite for dynamic analytics."""
    target_db = init_db(db_path or DEFAULT_DB_PATH)
    with get_connection(target_db) as conn:
        products_df = pd.read_sql_query(
            "SELECT product_id, sku, nama, kategori, harga_jual, hpp FROM products ORDER BY sku",
            conn,
        )
        latest_stock_df = pd.read_sql_query(
            """
            SELECT s.snapshot_ts, s.product_id, s.qty_fisik, s.qty_dipesan,
                   s.qty_tersedia, s.qty_incoming
            FROM stock_snapshot s
            INNER JOIN (
                SELECT product_id, MAX(snapshot_ts) AS max_ts
                FROM stock_snapshot
                GROUP BY product_id
            ) latest
                ON s.product_id = latest.product_id
               AND s.snapshot_ts = latest.max_ts
            """,
            conn,
        )
        sales_lines_df = pd.read_sql_query(
            """
            SELECT line_id, order_id, tanggal, product_id, qty, revenue, kanal, pesanan_count
            FROM sales_lines
            ORDER BY tanggal ASC, line_id ASC
            """,
            conn,
        )
        sales_daily_csv_df = pd.read_sql_query(
            """
            SELECT tanggal, pesanan, pesanan_dibatalkan, produk_terjual,
                   pengembalian, omzet, rata_rata_nilai_pesanan
            FROM sales_daily_csv
            ORDER BY tanggal ASC
            """,
            conn,
        )
        overrides_df = pd.read_sql_query(
            """
            SELECT product_id, lead_time_days, z_value, min_stock_manual,
                   catatan, updated_at, updated_by
            FROM param_override
            """,
            conn,
        )
        settings_dict = get_settings(conn)

    return {
        "products": products_df,
        "latest_stock": latest_stock_df,
        "sales_lines": sales_lines_df,
        "sales_daily_csv": sales_daily_csv_df,
        "overrides": overrides_df,
        "settings": settings_dict,
    }


def compute_daily_sku_demand(
    sales_lines_df: pd.DataFrame,
    history_days: int = 30,
    end_date: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Compute per-SKU daily demand stats over [end_date - history_days + 1, end_date].

    Days without sales within the window are treated as 0 demand.
    """
    cols = [
        "product_id",
        "days_with_sales",
        "total_qty_window",
        "total_rev_window",
        "avg_daily_demand",
        "std_daily_demand",
    ]
    if sales_lines_df.empty or history_days <= 0:
        return pd.DataFrame(columns=cols)

    df = sales_lines_df.copy()
    df["tanggal_dt"] = pd.to_datetime(df["tanggal"], errors="coerce")
    df = df.dropna(subset=["tanggal_dt", "product_id"])
    if df.empty:
        return pd.DataFrame(columns=cols)

    ref_end = pd.Timestamp(end_date).normalize() if end_date is not None else df["tanggal_dt"].max().normalize()
    ref_start = ref_end - pd.Timedelta(days=int(history_days) - 1)

    window_df = df[(df["tanggal_dt"] >= ref_start) & (df["tanggal_dt"] <= ref_end)]
    if window_df.empty:
        return pd.DataFrame(columns=cols)

    daily = (
        window_df.groupby(["product_id", "tanggal_dt"], as_index=False)
        .agg(qty=("qty", "sum"), revenue=("revenue", "sum"))
    )

    n_days = int(history_days)
    records: list[dict[str, Any]] = []
    for pid, grp in daily.groupby("product_id"):
        qtys = grp["qty"].astype(float).to_numpy()
        days_with_sales = int((qtys > 0).sum())
        total_qty = float(qtys.sum())
        total_rev = float(grp["revenue"].astype(float).sum())

        # Mean and sample std across all n_days (including 0-sales days)
        mean_d = total_qty / n_days
        if n_days > 1:
            n_zeros = max(0, n_days - len(qtys))
            sum_sq_diff = float(np.sum((qtys - mean_d) ** 2)) + n_zeros * (mean_d ** 2)
            std_d = math.sqrt(sum_sq_diff / (n_days - 1))
        else:
            std_d = 0.0

        records.append(
            {
                "product_id": int(pid),
                "days_with_sales": days_with_sales,
                "total_qty_window": total_qty,
                "total_rev_window": total_rev,
                "avg_daily_demand": mean_d,
                "std_daily_demand": std_d,
            }
        )

    return pd.DataFrame(records, columns=cols)


def compute_inventory_metrics(
    products_df: pd.DataFrame,
    latest_stock_df: pd.DataFrame,
    sales_lines_df: pd.DataFrame,
    overrides_df: pd.DataFrame,
    settings: dict[str, Any],
) -> pd.DataFrame:
    """Compute Safety Stock, ROP, effective ROP, suggested order qty, and status per SKU."""
    default_l = float(settings.get("lead_time_days", 3))
    default_z = float(settings.get("z_value", 1.65))
    history_days = int(float(settings.get("history_days", 30)))
    cover_days = float(settings.get("cover_days", 7))

    if products_df.empty:
        return pd.DataFrame(
            columns=[
                "product_id",
                "sku",
                "nama",
                "kategori",
                "harga_jual",
                "hpp",
                "snapshot_ts",
                "qty_fisik",
                "qty_dipesan",
                "qty_tersedia",
                "qty_incoming",
                "lead_time_days",
                "z_value",
                "min_stock_manual",
                "catatan",
                "has_override",
                "days_with_sales",
                "total_qty_window",
                "avg_daily_demand",
                "std_daily_demand",
                "safety_stock",
                "rop",
                "rop_efektif",
                "saran_pesan",
                "status",
            ]
        )

    merged = products_df.copy()

    if not latest_stock_df.empty:
        merged = merged.merge(latest_stock_df, on="product_id", how="left")
    else:
        merged["snapshot_ts"] = None
        merged["qty_fisik"] = 0.0
        merged["qty_dipesan"] = 0.0
        merged["qty_tersedia"] = 0.0
        merged["qty_incoming"] = 0.0

    for col in ("qty_fisik", "qty_dipesan", "qty_tersedia", "qty_incoming"):
        merged[col] = pd.to_numeric(merged[col], errors="coerce").fillna(0.0)

    # Merge per-SKU overrides
    if not overrides_df.empty:
        ov = overrides_df[
            ["product_id", "lead_time_days", "z_value", "min_stock_manual", "catatan"]
        ].copy()
        ov["has_override"] = True
        merged = merged.merge(ov, on="product_id", how="left")
    else:
        merged["lead_time_days"] = np.nan
        merged["z_value"] = np.nan
        merged["min_stock_manual"] = np.nan
        merged["catatan"] = None
        merged["has_override"] = False

    merged["has_override"] = merged["has_override"].fillna(False).astype(bool)
    merged["lead_time_days"] = pd.to_numeric(merged["lead_time_days"], errors="coerce").fillna(default_l)
    merged["z_value"] = pd.to_numeric(merged["z_value"], errors="coerce").fillna(default_z)
    merged["min_stock_manual"] = pd.to_numeric(merged["min_stock_manual"], errors="coerce")

    # Merge daily demand stats
    demand_df = compute_daily_sku_demand(sales_lines_df, history_days=history_days)
    if not demand_df.empty:
        merged = merged.merge(demand_df, on="product_id", how="left")
    else:
        merged["days_with_sales"] = 0
        merged["total_qty_window"] = 0.0
        merged["total_rev_window"] = 0.0
        merged["avg_daily_demand"] = 0.0
        merged["std_daily_demand"] = 0.0

    merged["days_with_sales"] = pd.to_numeric(merged["days_with_sales"], errors="coerce").fillna(0).astype(int)
    for col in ("total_qty_window", "avg_daily_demand", "std_daily_demand"):
        merged[col] = pd.to_numeric(merged[col], errors="coerce").fillna(0.0)

    # Row-wise SS, ROP, effective ROP, suggested order qty, and status
    ss_list: list[float | None] = []
    rop_list: list[float | None] = []
    rop_eff_list: list[float | None] = []
    saran_list: list[float] = []
    status_list: list[str] = []

    for row in merged.itertuples(index=False):
        q_fisik = float(row.qty_fisik)
        q_tersedia = float(row.qty_tersedia)
        q_incoming = float(row.qty_incoming)
        L = float(row.lead_time_days)
        z = float(row.z_value)
        d = float(row.avg_daily_demand)
        sigma_d = float(row.std_daily_demand)
        days_sales = int(row.days_with_sales)
        min_manual = None if pd.isna(row.min_stock_manual) else float(row.min_stock_manual)

        if days_sales >= MIN_DAYS_WITH_SALES_FOR_ROP:
            ss = z * sigma_d * math.sqrt(max(L, 0.0))
            rop = d * L + ss
            rop_eff = max(rop, min_manual) if min_manual is not None else rop
            saran = max(0.0, rop_eff + d * cover_days - q_tersedia - q_incoming)
        else:
            ss = None
            rop = None
            rop_eff = min_manual if min_manual is not None else None
            if rop_eff is not None:
                saran = max(0.0, rop_eff - q_tersedia - q_incoming)
            else:
                saran = 0.0

        # Status priority
        if q_tersedia < 0 or q_fisik < 0:
            status = "Stok negatif"
        elif q_tersedia == 0:
            status = "Habis"
        elif rop_eff is None:
            status = "Data kurang"
        elif q_tersedia <= rop_eff:
            status = "Di bawah ROP"
        elif q_tersedia <= 1.2 * rop_eff:
            status = "Mendekati ROP"
        else:
            status = "Aman"

        ss_list.append(None if ss is None else round(ss, 2))
        rop_list.append(None if rop is None else round(rop, 2))
        rop_eff_list.append(None if rop_eff is None else round(rop_eff, 2))
        saran_list.append(math.ceil(saran) if saran > 0 else 0)
        status_list.append(status)

    merged["safety_stock"] = ss_list
    merged["rop"] = rop_list
    merged["rop_efektif"] = rop_eff_list
    merged["saran_pesan"] = saran_list
    merged["status"] = status_list

    return merged
