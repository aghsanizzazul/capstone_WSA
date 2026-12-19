"""Populate baseline min_stock_manual in param_override from sales + inventory stats.

Does NOT fabricate SKU-level sales rows. Instead, it computes a transparent
minimum-stock floor from aggregate daily sales (sales_daily_csv) and active
inventory distribution (stock_snapshot), and writes it into param_override
only for products that do not yet have a manual override.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from etl.db import DEFAULT_DB_PATH, get_connection, get_settings, init_db, now_jakarta_iso


def compute_baseline_min_stock(db_path: Path | None = None) -> dict[str, float | int]:
    """Derive a transparent per-SKU baseline min_stock_manual from real sales + inventory."""
    target_db = init_db(db_path or DEFAULT_DB_PATH)
    with get_connection(target_db) as conn:
        settings = get_settings(conn)
        sales_df = pd.read_sql_query("SELECT produk_terjual FROM sales_daily_csv", conn)
        stock_df = pd.read_sql_query(
            """
            SELECT s.product_id, s.qty_fisik, s.qty_tersedia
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

    lead_time = float(settings.get("lead_time_days", 3))
    z_val = float(settings.get("z_value", 1.65))

    # Aggregate daily demand stats from sales_daily_csv
    if not sales_df.empty:
        d_total = float(sales_df["produk_terjual"].mean())
        sigma_total = float(sales_df["produk_terjual"].std(ddof=1)) if len(sales_df) > 1 else 0.0
    else:
        d_total = 0.0
        sigma_total = 0.0

    ss_total = z_val * sigma_total * math.sqrt(max(lead_time, 0.0))
    rop_total = d_total * lead_time + ss_total

    # Active positive stock P10 benchmark (bottom 10% of stocked SKUs)
    pos_stock = stock_df[(stock_df["qty_fisik"] >= 0) & (stock_df["qty_tersedia"] > 0)]["qty_tersedia"]
    p10_stock = float(pos_stock.quantile(0.10)) if not pos_stock.empty else 10.0

    # Round P10 up to nearest 5, bounded cleanly (at least 5, at most rop_total)
    baseline_min = int(max(5, math.ceil(p10_stock / 5.0) * 5))
    if rop_total > 0:
        baseline_min = min(baseline_min, int(math.ceil(rop_total)))

    return {
        "d_total": round(d_total, 2),
        "sigma_total": round(sigma_total, 2),
        "ss_total": round(ss_total, 2),
        "rop_total": round(rop_total, 2),
        "p10_stock": round(p10_stock, 2),
        "baseline_min_stock": baseline_min,
    }


def seed_min_stock_overrides(
    db_path: Path | None = None,
    changed_by: str = "Sistem (Baseline Sales+Inventaris)",
) -> dict[str, object]:
    """Insert baseline min_stock_manual into param_override for SKUs without overrides."""
    target_db = init_db(db_path or DEFAULT_DB_PATH)
    stats = compute_baseline_min_stock(target_db)
    min_val = int(stats["baseline_min_stock"])
    ts = now_jakarta_iso()
    note = (
        f"Baseline awal dari P10 stok aktif ({stats['p10_stock']}) & "
        f"penjualan total ({stats['d_total']} unit/hari, ROP total {stats['rop_total']})"
    )

    with get_connection(target_db) as conn:
        pids = [
            int(r["product_id"])
            for r in conn.execute(
                """
                SELECT p.product_id
                FROM products p
                LEFT JOIN param_override o ON p.product_id = o.product_id
                WHERE o.product_id IS NULL
                """
            ).fetchall()
        ]
        if pids:
            conn.executemany(
                """
                INSERT INTO param_override (
                    product_id, lead_time_days, z_value, min_stock_manual,
                    catatan, updated_at, updated_by
                )
                VALUES (?, NULL, NULL, ?, ?, ?, ?)
                """,
                [(pid, min_val, note, ts, changed_by) for pid in pids],
            )
            conn.execute(
                """
                INSERT INTO param_change_log (
                    changed_at, changed_by, target, field, old_value, new_value
                )
                VALUES (?, ?, ?, 'min_stock_manual', NULL, ?)
                """,
                (ts, changed_by, f"bulk ({len(pids)} SKU)", str(min_val)),
            )
            conn.commit()

    return {
        **stats,
        "inserted_count": len(pids),
    }


def main() -> int:
    print("=== Pengisian Baseline min_stock_manual (Sales + Inventaris) ===")
    res = seed_min_stock_overrides()
    for k, v in res.items():
        print(f"  {k:<22}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
