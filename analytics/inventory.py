"""Safety stock, reorder point and stock status per SKU (pure functions, no I/O).

    SS  = z · σd · √L
    ROP = d̄ · L + SS                      (Silver, Pyke & Thomas; Chopra & Meindl)

d̄ and σd are the mean and sample standard deviation of daily demand over the
last 90 days (days without sales = 0). L = lead time in days.

Status (colour = restock signal)
    MERAH    stok <= SS          -> restock segera
    KUNING   SS < stok <= ROP    -> siapkan restock
    HIJAU    stok > ROP          -> aman
    ABU-ABU  no sales at all in the 90-day window (no demand basis)
Intermittent SKUs (fewer than 10 selling days in 90, or ADI > 1.32) still get
SS/ROP and a colour, flagged "pantau manual (intermiten)" because normal-based
SS is less reliable for them. ADI = window days / selling days
(Syntetos, Boylan & Croston 2005 cut-off 1.32).
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

WINDOW_DAYS = 90
MIN_SELLING_DAYS = 10
ADI_CUTOFF = 1.32

MERAH, KUNING, HIJAU, ABU = "MERAH", "KUNING", "HIJAU", "ABU-ABU"
STATUS_ORDER = [MERAH, KUNING, ABU, HIJAU]


def safety_stock(z, sigma_d, lead_time):
    return z * sigma_d * np.sqrt(np.maximum(lead_time, 0.0))


def reorder_point(d_bar, lead_time, ss):
    return d_bar * lead_time + ss


def is_intermittent(days_with_sales, adi):
    return (np.asarray(days_with_sales) < MIN_SELLING_DAYS) | (np.asarray(adi, dtype=float) > ADI_CUTOFF)


def stock_status(stok, ss, rop, grey):
    """Vectorised status label; grey wins over the stock comparison."""
    stok = np.asarray(stok, dtype=float)
    ss = np.asarray(ss, dtype=float)
    rop = np.asarray(rop, dtype=float)
    return np.select(
        [np.asarray(grey, dtype=bool), stok <= ss, stok <= rop],
        [ABU, MERAH, KUNING],
        default=HIJAU,
    )


def demand_stats(daily: pd.DataFrame, end_date: date | pd.Timestamp, window: int = WINDOW_DAYS) -> pd.DataFrame:
    """daily[tanggal, product_id, qty] -> d_bar, sigma_d, days_with_sales, adi per product.

    Window = [end_date - window + 1, end_date]; missing days count as 0.
    Negative daily net demand (returns > sales) is floored at 0.
    """
    cols = ["product_id", "d_bar", "sigma_d", "days_with_sales", "adi"]
    end = pd.Timestamp(end_date)
    start = end - pd.Timedelta(days=window - 1)
    df = daily.assign(tanggal=pd.to_datetime(daily["tanggal"]))
    df = df[(df["tanggal"] >= start) & (df["tanggal"] <= end)]
    if df.empty:
        return pd.DataFrame(columns=cols)
    per_day = df.groupby(["product_id", "tanggal"])["qty"].sum().clip(lower=0.0)
    g = per_day.groupby(level="product_id")
    n = window
    d_bar = g.sum() / n
    var = ((per_day**2).groupby(level="product_id").sum() - n * d_bar**2) / (n - 1)
    days = (per_day > 0).groupby(level="product_id").sum().astype(int)
    out = pd.DataFrame(
        {
            "d_bar": d_bar,
            "sigma_d": np.sqrt(var.clip(lower=0.0)),
            "days_with_sales": days,
            "adi": np.where(days > 0, n / days.replace(0, np.nan), np.inf),
        }
    ).reset_index()
    out["product_id"] = out["product_id"].astype("int64")
    return out[cols]


def compute_policy(
    products: pd.DataFrame,
    stats: pd.DataFrame,
    stock: pd.Series | pd.DataFrame,
    z: float,
    lead_time_override: float | None = None,
) -> pd.DataFrame:
    """products[product_id, sku, nama, kategori, lead_time_days] + stats + stock -> status table.

    lead_time_override replaces every SKU's L (session simulation only).
    """
    inv = products.merge(stats, on="product_id", how="left")
    inv["d_bar"] = inv["d_bar"].astype(float).fillna(0.0)
    inv["sigma_d"] = inv["sigma_d"].astype(float).fillna(0.0)
    inv["days_with_sales"] = inv["days_with_sales"].fillna(0).astype(int)
    inv["adi"] = inv["adi"].astype(float).fillna(np.inf)
    if lead_time_override is not None:
        inv["lead_time_days"] = float(lead_time_override)
    inv["lead_time_days"] = inv["lead_time_days"].astype(float)
    if isinstance(stock, pd.DataFrame):
        stock = stock.set_index("product_id")["stok"]
    inv["stok"] = inv["product_id"].map(stock).fillna(0.0)
    inv["z"] = float(z)

    grey = (inv["days_with_sales"] == 0).to_numpy()
    intermittent = is_intermittent(inv["days_with_sales"], inv["adi"])
    ss = safety_stock(inv["z"], inv["sigma_d"], inv["lead_time_days"])
    rop = reorder_point(inv["d_bar"], inv["lead_time_days"], ss)
    inv["safety_stock"] = ss.where(~grey)
    inv["rop"] = rop.where(~grey)
    inv["status"] = stock_status(inv["stok"], inv["safety_stock"], inv["rop"], grey)
    inv["keterangan"] = np.where(grey, "tidak ada penjualan 90 hari",
                                 np.where(intermittent, "pantau manual (intermiten)", ""))
    return inv


def sort_by_status(inv: pd.DataFrame) -> pd.DataFrame:
    """Status (MERAH -> KUNING -> ABU-ABU -> HIJAU), then the most frequently
    sold SKUs first (selling days in 90, then d̄), so fast movers at risk lead."""
    rank = {s: i for i, s in enumerate(STATUS_ORDER)}
    keys = [k for k in ("days_with_sales", "d_bar") if k in inv.columns]
    return (
        inv.assign(_r=inv["status"].map(rank))
        .sort_values(["_r", *keys, "stok", "sku"], ascending=[True, *[False] * len(keys), True, True],
                     na_position="last")
        .drop(columns="_r")
        .reset_index(drop=True)
    )
