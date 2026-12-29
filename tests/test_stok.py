"""Assert-based tests for SS / ROP and stock status. Run: python tests/test_stok.py"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analytics.inventory import (  # noqa: E402
    ABU, HIJAU, KUNING, MERAH, compute_policy, demand_stats, reorder_point, safety_stock, sort_by_status, stock_status,
)


def test_formulas():
    ss = safety_stock(1.65, 2.0, 4.0)
    assert math.isclose(ss, 1.65 * 2.0 * 2.0)
    assert math.isclose(reorder_point(3.0, 4.0, ss), 12.0 + 6.6)
    assert safety_stock(1.65, 2.0, 0.0) == 0.0


def test_status_boundaries():
    # SS = 5, ROP = 10
    got = stock_status([5, 5.01, 10, 10.01, 0], [5] * 5, [10] * 5, [False] * 5)
    assert list(got) == [MERAH, KUNING, KUNING, HIJAU, MERAH]
    assert list(stock_status([100], [np.nan], [np.nan], [True])) == [ABU]


def _daily(pid: int, selling_days: int, qty: float, end: pd.Timestamp) -> pd.DataFrame:
    days = pd.date_range(end - pd.Timedelta(days=89), end, freq="D")[-selling_days:]
    return pd.DataFrame({"tanggal": days, "product_id": pid, "qty": qty})


def test_demand_stats_and_grey():
    end = pd.Timestamp("2026-12-01")
    daily = pd.concat([_daily(1, 90, 2.0, end), _daily(2, 9, 5.0, end), _daily(3, 60, 1.0, end)])
    st = demand_stats(daily, end).set_index("product_id")
    assert math.isclose(st.loc[1, "d_bar"], 2.0) and math.isclose(st.loc[1, "sigma_d"], 0.0, abs_tol=1e-9)
    assert st.loc[1, "adi"] == 1.0
    assert st.loc[2, "days_with_sales"] == 9                    # < 10 selling days -> intermittent
    assert math.isclose(st.loc[3, "adi"], 1.5)                  # ADI > 1.32 -> intermittent
    # sigma with zero days included: 60 ones, 30 zeros
    assert math.isclose(st.loc[3, "sigma_d"], np.std([1] * 60 + [0] * 30, ddof=1))

    products = pd.DataFrame({"product_id": [1, 2, 3, 4], "sku": list("ABCD"), "nama": list("abcd"),
                             "kategori": [None] * 4, "lead_time_days": [4, 3, 3, 3]})
    inv = compute_policy(products, st.reset_index(), pd.Series({1: 8.0, 2: 0.0, 3: 50.0, 4: 5.0}), z=1.65)
    inv = inv.set_index("product_id")
    assert math.isclose(inv.loc[1, "safety_stock"], 0.0) and math.isclose(inv.loc[1, "rop"], 8.0)
    assert inv.loc[1, "status"] == KUNING                       # SS(0) < 8 <= ROP(8)
    assert inv.loc[2, "status"] == MERAH                        # intermittent, stock 0 -> restock
    assert inv.loc[2, "keterangan"] == "pantau manual (intermiten)"
    assert inv.loc[3, "status"] == HIJAU and inv.loc[3, "rop"] > 0
    assert inv.loc[4, "status"] == ABU and pd.isna(inv.loc[4, "rop"])  # no sales in 90 days

    sim = compute_policy(products, st.reset_index(), {1: 8.0}, z=1.65, lead_time_override=2).set_index("product_id")
    assert math.isclose(sim.loc[1, "rop"], 4.0) and sim.loc[1, "status"] == HIJAU


def test_sort_order():
    df = pd.DataFrame({"status": [HIJAU, ABU, KUNING, MERAH], "stok": [1, 2, 3, 4], "sku": list("abcd")})
    assert list(sort_by_status(df)["status"]) == [MERAH, KUNING, ABU, HIJAU]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"OK  {name}")


def test_file_sama_dua_kali_tidak_jadi_order_ganda():
    from etl.transform import build_fact_order_daily, normalize_sales
    row = {"tanggal": "2026-12-01 03:00:00", "kanal": "lazada", "no_pesanan": "A1", "no_item": "1",
           "product_id": [7, "X"], "qty": 2, "subtotal": 100.0, "status": "selesai"}
    lines = normalize_sales([row, dict(row)])  # file yang sama terimpor dua kali
    assert len(lines) == 1 and lines["qty"].sum() == 2
    assert build_fact_order_daily(lines)["n_pesanan"].sum() == 1
