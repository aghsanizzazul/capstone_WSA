"""Idempotent CSV backup importer (inventory.csv + Sales_Over_Time*.csv) into SQLite."""

from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from etl.db import DEFAULT_DB_PATH, get_connection, init_db, now_jakarta_iso

CSV_STOCK_SNAPSHOT_TS = "2026-10-09T23:57:56+07:00"


def _parse_id_currency(val: Any) -> float | None:
    """Parse Indonesian/marketplace price string like '28.900' or '7,581,888 ' into float."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip().replace("\xa0", "").replace(" ", "")
    if not s or s.lower() == "nan":
        return None
    # Remove thousands separators (dots when followed by 3 digits, or commas)
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    elif re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _parse_number(val: Any, default: float = 0.0) -> float:
    parsed = _parse_id_currency(val)
    return default if parsed is None else parsed


def _clean_text(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).replace("\xa0", " ").strip()
    if not s or s.lower() == "nan":
        return None
    return s


def _find_sales_csv(data_dir: Path) -> Path | None:
    candidates = sorted(data_dir.glob("Sales_Over_Time*.csv"))
    return candidates[0] if candidates else None


def import_csv_backups(
    db_path: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Import inventory.csv and Sales_Over_Time*.csv into SQLite idempotently."""
    target_db = init_db(db_path or DEFAULT_DB_PATH)
    src_dir = data_dir or (PROJECT_ROOT / "data")
    started_at = now_jakarta_iso()

    inv_path = src_dir / "inventory.csv"
    sales_path = _find_sales_csv(src_dir)

    product_rows: list[tuple[Any, ...]] = []
    stock_rows: list[tuple[Any, ...]] = []
    sales_daily_rows: list[tuple[Any, ...]] = []

    # 1. Parse inventory.csv
    if inv_path.exists():
        inv_df = pd.read_csv(inv_path, encoding="latin-1", skiprows=[1], dtype=str)
        # Preserve existing SKU -> product_id mappings if any
        with get_connection(target_db) as conn:
            existing_sku_map = {
                str(r["sku"]): int(r["product_id"])
                for r in conn.execute("SELECT product_id, sku FROM products").fetchall()
            }

        next_neg_id = min(existing_sku_map.values(), default=0)
        if next_neg_id >= 0:
            next_neg_id = -1
        else:
            next_neg_id -= 1

        seen_skus: set[str] = set()
        for _, row in inv_df.iterrows():
            sku = _clean_text(row.get("SKU Master"))
            if not sku or sku in seen_skus:
                continue
            seen_skus.add(sku)

            if sku in existing_sku_map:
                pid = existing_sku_map[sku]
            else:
                pid = next_neg_id
                next_neg_id -= 1

            nama_produk = _clean_text(row.get("Nama Produk")) or sku
            nama_varian = _clean_text(row.get("Nama Varian"))
            nama = f"{nama_produk} - {nama_varian}" if nama_varian else nama_produk
            kategori = _clean_text(row.get("Kategori Produk"))
            harga_jual = _parse_id_currency(row.get("Harga Produk"))
            hpp = _parse_id_currency(row.get("HPP rata-rata"))

            product_rows.append((pid, sku, nama, kategori, harga_jual, hpp))

            q_fisik = _parse_number(row.get("Fisik"), 0.0)
            q_dipesan = _parse_number(row.get("Pesanan"), 0.0)
            q_tersedia = _parse_number(row.get("Tersedia"), 0.0)
            q_incoming = _parse_number(row.get("Incoming"), 0.0)
            stock_rows.append(
                (CSV_STOCK_SNAPSHOT_TS, pid, q_fisik, q_dipesan, q_tersedia, q_incoming)
            )

    # 2. Parse Sales_Over_Time*.csv
    if sales_path is not None and sales_path.exists():
        sales_df = pd.read_csv(sales_path, encoding="utf-8-sig", dtype=str)
        for _, row in sales_df.iterrows():
            tgl_raw = _clean_text(row.get("Tanggal"))
            if not tgl_raw:
                continue
            try:
                tgl_iso = datetime.strptime(tgl_raw, "%d/%m/%Y").strftime("%Y-%m-%d")
            except ValueError:
                continue
            pesanan = int(round(_parse_number(row.get("Pesanan"), 0.0)))
            batal = int(round(_parse_number(row.get("Pesanan Dibatalkan"), 0.0)))
            terjual = int(round(_parse_number(row.get("Produk Terjual"), 0.0)))
            kembali = int(round(_parse_number(row.get("Pengembalian"), 0.0)))
            omzet = _parse_number(row.get("Total Potensi Penjualan"), 0.0)
            avg_col = next(
                (c for c in sales_df.columns if "Rata-rata" in c),
                None,
            )
            aov = _parse_number(row.get(avg_col), 0.0) if avg_col else 0.0
            sales_daily_rows.append(
                (tgl_iso, pesanan, batal, terjual, kembali, omzet, aov)
            )

    finished_at = now_jakarta_iso()
    with get_connection(target_db) as conn:
        conn.executemany(
            """
            INSERT INTO products (product_id, sku, nama, kategori, harga_jual, hpp)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_id) DO UPDATE SET
                sku = excluded.sku,
                nama = excluded.nama,
                kategori = excluded.kategori,
                harga_jual = excluded.harga_jual,
                hpp = excluded.hpp
            """,
            product_rows,
        )
        conn.executemany(
            """
            INSERT INTO stock_snapshot (
                snapshot_ts, product_id, qty_fisik, qty_dipesan, qty_tersedia, qty_incoming
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(snapshot_ts, product_id) DO UPDATE SET
                qty_fisik = excluded.qty_fisik,
                qty_dipesan = excluded.qty_dipesan,
                qty_tersedia = excluded.qty_tersedia,
                qty_incoming = excluded.qty_incoming
            """,
            stock_rows,
        )
        conn.executemany(
            """
            INSERT INTO sales_daily_csv (
                tanggal, pesanan, pesanan_dibatalkan, produk_terjual,
                pengembalian, omzet, rata_rata_nilai_pesanan
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tanggal) DO UPDATE SET
                pesanan = excluded.pesanan,
                pesanan_dibatalkan = excluded.pesanan_dibatalkan,
                produk_terjual = excluded.produk_terjual,
                pengembalian = excluded.pengembalian,
                omzet = excluded.omzet,
                rata_rata_nilai_pesanan = excluded.rata_rata_nilai_pesanan
            """,
            sales_daily_rows,
        )
        conn.execute(
            """
            INSERT INTO etl_log (
                started_at, finished_at, status,
                rows_products, rows_sales, rows_stock, pesan_error
            )
            VALUES (?, ?, 'success_csv', ?, ?, ?, NULL)
            """,
            (
                started_at,
                finished_at,
                len(product_rows),
                len(sales_daily_rows),
                len(stock_rows),
            ),
        )
        conn.commit()

    return {
        "inventory_file": inv_path.name if inv_path.exists() else None,
        "sales_file": sales_path.name if sales_path else None,
        "rows_products": len(product_rows),
        "rows_stock": len(stock_rows),
        "rows_sales_daily_csv": len(sales_daily_rows),
    }


def main() -> int:
    print("=== Impor CSV Cadangan -> SQLite (Fortunesong) ===")
    summary = import_csv_backups()
    for k, v in summary.items():
        print(f"  {k:<22}: {v}")

    with get_connection(DEFAULT_DB_PATH) as conn:
        for table, order_col in (
            ("products", "product_id DESC"),
            ("stock_snapshot", "product_id DESC"),
            ("sales_daily_csv", "tanggal DESC"),
        ):
            rows = conn.execute(
                f"SELECT * FROM {table} ORDER BY {order_col} LIMIT 5"
            ).fetchall()
            print(f"\n--- Contoh 5 Baris: {table} ---")
            for r in rows:
                print(" ", dict(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
