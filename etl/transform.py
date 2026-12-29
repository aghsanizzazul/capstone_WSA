"""Transform: raw Odoo records -> star-schema DataFrames (pure pandas, no I/O).

Rules
  * Odoo datetimes are UTC; they are converted to Asia/Jakarta (WIB) dates.
  * Demand = lines whose status is NOT 'batal' (proses, selesai, retur),
    minus returned qty (status 'retur'). Net effect: proses + selesai.
  * fact_sales is dense: every day from a (product, kanal) pair's first sale
    up to the last sales date is present, days without sales = 0.
  * fact_order_daily counts unique orders per day per kanal, including
    cancelled ones (an order is 'batal' when all of its lines are batal).
  * fact_stock_daily: end-of-day on-hand stock reconstructed backwards from
    done stock.move rows, anchored to the current stock.quant total.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

WIB = timezone(timedelta(hours=7))
DEFAULT_LEAD_TIME = 3
STATUS_BATAL = "batal"
STATUS_RETUR = "retur"
KANAL_LABELS = {"lazada": "Lazada", "tiktok": "TikTok Shop", "shopee": "Shopee", "onsite": "Onsite"}
NAMA_HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]


# Fungsi bantu kecil: merapikan nilai dari Odoo (teks, id, tanggal).
def m2o_id(val: Any) -> int | None:
    """Odoo many2one -> id. JSON-2 returns [id, name], an int, or False."""
    if isinstance(val, (list, tuple)) and val and val[0]:
        return int(val[0])
    if isinstance(val, int) and not isinstance(val, bool) and val:
        return val
    return None


def m2o_name(val: Any) -> str | None:
    if isinstance(val, (list, tuple)) and len(val) >= 2 and val[1]:
        return str(val[1]).strip()
    return None


def _text(val: Any) -> str | None:
    if val is None or val is False:
        return None
    return str(val).strip() or None


def utc_to_wib_date(series: pd.Series) -> pd.Series:
    """'YYYY-MM-DD HH:MM:SS' UTC strings -> WIB calendar dates (datetime64, midnight)."""
    ts = pd.to_datetime(series.where(series.astype(bool)), errors="coerce")
    return (ts + pd.Timedelta(hours=7)).dt.normalize()


def today_wib() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(WIB).date())


# Penjualan: merapikan baris penjualan lalu menghitung total per hari.
def normalize_sales(records: list[dict[str, Any]]) -> pd.DataFrame:
    cols = ["tanggal", "kanal", "no_pesanan", "product_id", "qty", "subtotal", "status"]
    if not records:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(records)
    # Pengaman order ganda: satu baris = satu barang di satu pesanan di satu kanal.
    # Kalau file yang sama terimpor dua kali, baris kembarnya dibuang (yang terbaru dipakai).
    if "no_item" in df:
        df = df.drop_duplicates(["kanal", "no_pesanan", "no_item"], keep="last")
    out = pd.DataFrame(
        {
            "tanggal": utc_to_wib_date(df["tanggal"]),
            "kanal": df["kanal"].map(_text),
            "no_pesanan": df["no_pesanan"].map(_text),
            "product_id": df["product_id"].map(m2o_id).astype("Int64"),
            "qty": pd.to_numeric(df["qty"].where(df["qty"] != False), errors="coerce").fillna(0.0),  # noqa: E712
            "subtotal": pd.to_numeric(df["subtotal"].where(df["subtotal"] != False), errors="coerce").fillna(0.0),  # noqa: E712
            "status": df["status"].map(_text),
        }
    )
    return out.dropna(subset=["tanggal", "kanal"])[cols]


def build_fact_sales(lines: pd.DataFrame) -> pd.DataFrame:
    """Dense daily qty / omzet per product per kanal (net of returns, without batal)."""
    cols = ["tanggal", "product_id", "kanal", "qty", "omzet", "qty_retur"]
    df = lines[(lines["status"] != STATUS_BATAL) & lines["product_id"].notna()].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)
    retur = df["status"] == STATUS_RETUR
    df["qty_retur"] = df["qty"].where(retur, 0.0)
    df["qty_net"] = df["qty"] - df["qty_retur"]                      # gross (non-batal) - retur
    df["omzet_net"] = df["subtotal"] - df["subtotal"].where(retur, 0.0)
    key = ["product_id", "kanal", "tanggal"]
    agg = df.groupby(key).agg(qty=("qty_net", "sum"), omzet=("omzet_net", "sum"), qty_retur=("qty_retur", "sum"))

    # Densify: each pair from its first sale up to the last sales date overall.
    asof = df["tanggal"].max()
    first = df.groupby(["product_id", "kanal"])["tanggal"].min().reset_index()
    first["tanggal"] = [pd.date_range(d, asof, freq="D") for d in first["tanggal"]]
    grid = first.explode("tanggal").set_index(key).index
    out = agg.reindex(grid, fill_value=0.0).reset_index()
    out["tanggal"] = pd.to_datetime(out["tanggal"])
    out["product_id"] = out["product_id"].astype("int64")
    return out[cols].sort_values(["tanggal", "product_id", "kanal"], ignore_index=True)


def build_fact_order_daily(lines: pd.DataFrame) -> pd.DataFrame:
    """Unique orders per day per kanal; an order is batal if all its lines are batal."""
    cols = ["tanggal", "kanal", "n_pesanan", "n_pesanan_batal", "n_pesanan_total"]
    df = lines.dropna(subset=["no_pesanan"])
    if df.empty:
        return pd.DataFrame(columns=cols)
    orders = (
        df.assign(is_batal=df["status"] == STATUS_BATAL)
        .groupby(["kanal", "no_pesanan"])
        .agg(tanggal=("tanggal", "min"), batal=("is_batal", "all"))
        .reset_index()
    )
    out = (
        orders.groupby(["tanggal", "kanal"])
        .agg(n_pesanan_total=("no_pesanan", "size"), n_pesanan_batal=("batal", "sum"))
        .reset_index()
    )
    out["n_pesanan_batal"] = out["n_pesanan_batal"].astype("int64")
    out["n_pesanan"] = out["n_pesanan_total"] - out["n_pesanan_batal"]
    return out[cols].sort_values(["tanggal", "kanal"], ignore_index=True)


# Produk: daftar produk dan lama supplier mengirim barang.
def build_dim_product(products: list[dict[str, Any]], supplier: list[dict[str, Any]]) -> pd.DataFrame:
    cols = ["product_id", "sku", "nama", "kategori", "active", "lead_time_days", "lead_time_source"]
    if not products:
        return pd.DataFrame(columns=cols)
    p = pd.DataFrame(
        {
            "product_id": [int(r["id"]) for r in products],
            "tmpl_id": [m2o_id(r.get("product_tmpl_id")) for r in products],
            "sku": [_text(r.get("default_code")) for r in products],
            "nama": [_text(r.get("name")) for r in products],
            "kategori": [m2o_name(r.get("categ_id")) for r in products],
            "active": [bool(r.get("active", True)) for r in products],
        }
    )
    lt = lead_times(p, supplier)
    p = p.merge(lt, on="product_id", how="left")
    has = p["delay"].notna()
    p["lead_time_days"] = p["delay"].where(has, DEFAULT_LEAD_TIME).astype(int)
    p["lead_time_source"] = has.map({True: "supplierinfo", False: "default"})
    return p[cols]


def lead_times(products: pd.DataFrame, supplier: list[dict[str, Any]]) -> pd.DataFrame:
    """product.supplierinfo.delay per product: variant lines first, then
    template lines, then lowest sequence. Empty / 0 delay counts as missing."""
    empty = pd.DataFrame({"product_id": pd.Series(dtype="int64"), "delay": pd.Series(dtype=float)})
    rows = [
        {"pid": m2o_id(r.get("product_id")), "tmpl_id": m2o_id(r.get("product_tmpl_id")),
         "delay": r.get("delay") or None, "sequence": r.get("sequence") or 0}
        for r in supplier
    ]
    si = pd.DataFrame(rows, columns=["pid", "tmpl_id", "delay", "sequence"]).dropna(subset=["delay"])
    if si.empty:
        return empty
    variant = si[si["pid"].notna()].assign(product_id=lambda d: d["pid"].astype("int64"), spec=0)
    tmpl = si[si["pid"].isna()].merge(products[["product_id", "tmpl_id"]], on="tmpl_id").assign(spec=1)
    cand = pd.concat([variant, tmpl], ignore_index=True)
    if cand.empty:
        return empty
    best = cand.sort_values(["product_id", "spec", "sequence"]).drop_duplicates("product_id")
    return best[["product_id", "delay"]].astype({"product_id": "int64", "delay": float})


def build_dim_channel(kanals: set[str]) -> pd.DataFrame:
    keys = list(KANAL_LABELS) + sorted(k for k in kanals if k and k not in KANAL_LABELS)
    return pd.DataFrame({"kanal": keys, "label": [KANAL_LABELS.get(k, k.title()) for k in keys]})


def build_dim_date(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    return pd.DataFrame(
        {
            "tanggal": days,
            "tahun": days.year,
            "bulan": days.month,
            "hari": days.day,
            "iso_minggu": days.isocalendar().week.to_numpy().astype(int),
            "nama_hari": [NAMA_HARI[d] for d in days.dayofweek],
            "is_akhir_pekan": days.dayofweek >= 5,
        }
    )


# Stok: stok sekarang dan perkiraan stok di tiap hari sebelumnya.
def current_stock(quants: list[dict[str, Any]]) -> pd.Series:
    """Sum of stock.quant.quantity in internal locations per product."""
    if not quants:
        return pd.Series(dtype=float, name="stok")
    q = pd.DataFrame({"product_id": [m2o_id(r.get("product_id")) for r in quants],
                      "stok": [float(r.get("quantity") or 0.0) for r in quants]}).dropna()
    return q.groupby(q["product_id"].astype("int64"))["stok"].sum()


def build_fact_stock_daily(
    quants: list[dict[str, Any]], moves: list[dict[str, Any]], start: pd.Timestamp, end: pd.Timestamp
) -> pd.DataFrame:
    """End-of-day stock per product for every day in [start, end].

    stok(d) = stok_now - Σ net internal movement on days after d, where a
    done move into an internal location from outside is +qty and a move out
    of internal to outside is -qty (internal -> internal transfers are 0).
    """
    cols = ["tanggal", "product_id", "stok"]
    now = current_stock(quants)
    delta = pd.Series(dtype=float)
    if moves:
        m = pd.DataFrame(moves)
        src_in = m["location_usage"] == "internal"
        dst_in = m["location_dest_usage"] == "internal"
        sign = dst_in.astype(int) - src_in.astype(int)
        mv = pd.DataFrame({
            "product_id": m["product_id"].map(m2o_id),
            "tanggal": utc_to_wib_date(m["date"]),
            "d": pd.to_numeric(m["quantity"], errors="coerce").fillna(0.0) * sign,
        }).dropna()
        mv = mv[mv["d"] != 0]
        delta = mv.groupby([mv["product_id"].astype("int64"), "tanggal"])["d"].sum()

    pids = sorted(set(now.index) | set(delta.index.get_level_values(0) if len(delta) else []))
    if not pids:
        return pd.DataFrame(columns=cols)
    days = pd.date_range(start, end, freq="D")
    grid = pd.MultiIndex.from_product([pids, days], names=["product_id", "tanggal"])
    # moves after `end` (shouldn't happen) and before `start` are handled by
    # summing everything strictly later than each day, anchored at now.
    later = delta[delta.index.get_level_values(1) > end].groupby(level=0).sum() if len(delta) else pd.Series(dtype=float)
    d = delta.reindex(grid, fill_value=0.0) if len(delta) else pd.Series(0.0, index=grid)
    # sum of deltas strictly after day t (within range) per product
    rev = d.iloc[::-1]
    after = rev.groupby(level=0).cumsum().iloc[::-1] - d
    stok_now = pd.Series(grid.get_level_values(0), index=grid).map(now).fillna(0.0)
    later_v = pd.Series(grid.get_level_values(0), index=grid).map(later).fillna(0.0)
    out = (stok_now - later_v - after).rename("stok").reset_index()
    return out[cols]


# Gabungan: menjalankan semua langkah di atas sekaligus.
def transform_all(raw: dict[str, Any]) -> dict[str, pd.DataFrame]:
    lines = normalize_sales(raw["x.sales.line"])
    fact_sales = build_fact_sales(lines)
    fact_order = build_fact_order_daily(lines)
    dim_product = build_dim_product(raw["product.product"], raw["product.supplierinfo"])

    today = today_wib()
    start = lines["tanggal"].min() if not lines.empty else today - pd.Timedelta(days=90)
    start = min(start, today - pd.Timedelta(days=90))
    fact_stock = build_fact_stock_daily(raw["stock.quant"], raw["stock.move"], start, today)

    return {
        "dim_product": dim_product,
        "dim_channel": build_dim_channel(set(lines["kanal"].dropna())),
        "dim_date": build_dim_date(start, today + pd.Timedelta(days=14)),
        "fact_sales": fact_sales,
        "fact_order_daily": fact_order,
        "fact_stock_daily": fact_stock,
    }
