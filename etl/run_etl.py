"""Idempotent, single-transaction ETL from Odoo (read-only) to local SQLite."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from etl.db import (
    DEFAULT_DB_PATH,
    WIB_TZ,
    get_connection,
    init_db,
    now_jakarta_iso,
)
from src.odoo_client import (
    OdooAuthError,
    OdooClient,
    OdooConfigError,
    OdooConnectionError,
    OdooError,
    OdooQueryError,
)


@dataclass
class ETLResult:
    """Summary returned by run_etl()."""

    status: str
    started_at: str
    finished_at: str
    rows_products: int = 0
    rows_sales: int = 0
    rows_stock: int = 0
    products_without_sku: int = 0
    sales_skipped_no_product: int = 0
    error_message: str | None = None


def _extract_m2o_id(val: Any) -> int | None:
    if isinstance(val, (list, tuple)) and len(val) >= 1 and val[0]:
        return int(val[0])
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    return None


def _extract_m2o_name(val: Any) -> str | None:
    if isinstance(val, (list, tuple)) and len(val) >= 2 and val[1]:
        return str(val[1]).strip()
    return None


def _parse_odoo_datetime_to_wib_date(dt_str: Any) -> str | None:
    """Convert Odoo UTC datetime string ('YYYY-MM-DD HH:MM:SS') to Asia/Jakarta YYYY-MM-DD."""
    if not dt_str:
        return None
    raw = str(dt_str).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw[:19], fmt)
            if fmt == "%Y-%m-%d":
                return dt.strftime("%Y-%m-%d")
            dt_utc = dt.replace(tzinfo=timezone.utc)
            return dt_utc.astimezone(WIB_TZ).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw[:10] if len(raw) >= 10 else None


def _fetch_all(
    client: OdooClient,
    model: str,
    domain: list[Any],
    fields: list[str],
    batch_size: int = 500,
    order: str = "id asc",
) -> list[dict[str, Any]]:
    """Fetch all matching records from Odoo in paginated limit/offset batches."""
    records: list[dict[str, Any]] = []
    offset = 0
    while True:
        batch = client.search_read(
            model,
            domain=domain,
            fields=fields,
            limit=batch_size,
            offset=offset,
            order=order,
        )
        if not batch:
            break
        records.extend(batch)
        if len(batch) < batch_size:
            break
        offset += batch_size
    return records


def _sanitize_error(exc: Exception) -> str:
    """Create a concise error message without leaking secrets or URLs."""
    if isinstance(exc, OdooConfigError):
        return "Konfigurasi Odoo belum lengkap di .env."
    if isinstance(exc, OdooConnectionError):
        return "Server Odoo tidak dapat dijangkau (koneksi gagal atau timeout)."
    if isinstance(exc, OdooAuthError):
        return "Autentikasi Odoo gagal. Periksa kredensial di .env."
    if isinstance(exc, OdooQueryError):
        return f"Kesalahan query Odoo: {str(exc)[:180]}"
    return f"Kesalahan ETL: {type(exc).__name__}: {str(exc)[:180]}"


def run_etl(db_path: Path | None = None, batch_size: int = 500) -> ETLResult:
    """Pull products, valid sales lines, and current stock from Odoo into SQLite."""
    target_db = init_db(db_path or DEFAULT_DB_PATH)
    started_at = now_jakarta_iso()

    # Phase 1: Fetch all data from Odoo in memory (read-only) before modifying SQLite.
    try:
        client = OdooClient()
        client.authenticate()

        # 1a. Products (including stock summary fields)
        raw_products = _fetch_all(
            client,
            "product.product",
            domain=[],
            fields=[
                "id",
                "default_code",
                "name",
                "categ_id",
                "list_price",
                "standard_price",
                "qty_available",
                "free_qty",
                "incoming_qty",
            ],
            batch_size=batch_size,
        )

        # 1b. Valid sale orders (state in sale, done)
        raw_orders = _fetch_all(
            client,
            "sale.order",
            domain=[["state", "in", ["sale", "done"]]],
            fields=["id", "date_order", "team_id", "source_id", "origin"],
            batch_size=batch_size,
        )

        # 1c. Sale order lines for valid orders
        raw_lines = _fetch_all(
            client,
            "sale.order.line",
            domain=[["order_id.state", "in", ["sale", "done"]]],
            fields=["id", "order_id", "product_id", "name", "product_uom_qty", "price_subtotal"],
            batch_size=batch_size,
        )

        # 1d. Internal stock quants
        raw_quants = _fetch_all(
            client,
            "stock.quant",
            domain=[["location_id.usage", "=", "internal"]],
            fields=["product_id", "quantity", "reserved_quantity"],
            batch_size=batch_size,
        )
    except (OdooError, Exception) as exc:
        finished_at = now_jakarta_iso()
        err_msg = _sanitize_error(exc)
        with get_connection(target_db) as conn:
            conn.execute(
                """
                INSERT INTO etl_log (
                    started_at, finished_at, status,
                    rows_products, rows_sales, rows_stock, pesan_error
                )
                VALUES (?, ?, 'failed', 0, 0, 0, ?)
                """,
                (started_at, finished_at, err_msg),
            )
            conn.commit()
        return ETLResult(
            status="failed",
            started_at=started_at,
            finished_at=finished_at,
            error_message=err_msg,
        )

    # Phase 2: Transform in memory
    product_rows: list[tuple[Any, ...]] = []
    product_stock_fallback: dict[int, tuple[float, float, float, float]] = {}
    seen_skus: set[str] = set()
    products_without_sku = 0

    for p in raw_products:
        raw_sku = p.get("default_code")
        sku = str(raw_sku).strip() if raw_sku and raw_sku is not False else ""
        if not sku:
            products_without_sku += 1
            continue
        if sku in seen_skus:
            continue
        seen_skus.add(sku)

        pid = int(p["id"])
        nama = str(p.get("name") or "").strip() or sku
        kategori = _extract_m2o_name(p.get("categ_id"))
        harga_jual = float(p["list_price"]) if p.get("list_price") is not None else None
        hpp = float(p["standard_price"]) if p.get("standard_price") is not None else None

        product_rows.append((pid, sku, nama, kategori, harga_jual, hpp))

        qty_avail = float(p.get("qty_available") or 0.0)
        free_qty = float(p.get("free_qty") or 0.0)
        incoming_qty = float(p.get("incoming_qty") or 0.0)
        reserved_est = max(0.0, qty_avail - free_qty)
        product_stock_fallback[pid] = (qty_avail, reserved_est, free_qty, incoming_qty)

    # Order metadata lookup
    order_meta: dict[int, tuple[str | None, str | None]] = {}
    for o in raw_orders:
        oid = int(o["id"])
        tanggal = _parse_odoo_datetime_to_wib_date(o.get("date_order"))
        kanal = (
            _extract_m2o_name(o.get("source_id"))
            or _extract_m2o_name(o.get("team_id"))
            or (str(o["origin"]).strip() if o.get("origin") else None)
        )
        order_meta[oid] = (tanggal, kanal)

    # Sales lines
    rekap_pattern = re.compile(r"\((\d+)\s+pesanan,\s*(\d+)\s+produk terjual\)", re.IGNORECASE)
    sales_rows: list[tuple[Any, ...]] = []
    sales_skipped_no_product = 0
    for line in raw_lines:
        pid = _extract_m2o_id(line.get("product_id"))
        oid = _extract_m2o_id(line.get("order_id"))
        if pid is None or oid is None:
            sales_skipped_no_product += 1
            continue
        tanggal, kanal = order_meta.get(oid, (None, None))
        if not tanggal:
            continue

        qty_val = float(line.get("product_uom_qty") or 0.0)
        pesanan_cnt: int | None = None
        desc = str(line.get("name") or "")
        m = rekap_pattern.search(desc)
        if m and qty_val == 1.0:
            pesanan_cnt = int(m.group(1))
            qty_val = float(int(m.group(2)))

        sales_rows.append(
            (
                int(line["id"]),
                oid,
                tanggal,
                pid,
                qty_val,
                float(line.get("price_subtotal") or 0.0),
                kanal,
                pesanan_cnt,
            )
        )

    # Aggregate internal stock quants by product_id
    quant_agg: dict[int, list[float]] = {}
    for q in raw_quants:
        pid = _extract_m2o_id(q.get("product_id"))
        if pid is None:
            continue
        qty = float(q.get("quantity") or 0.0)
        res = float(q.get("reserved_quantity") or 0.0)
        if pid not in quant_agg:
            quant_agg[pid] = [0.0, 0.0]
        quant_agg[pid][0] += qty
        quant_agg[pid][1] += res

    snapshot_ts = started_at
    stock_rows: list[tuple[Any, ...]] = []
    for pid, (q_avail, q_res_fb, q_free_fb, q_inc) in product_stock_fallback.items():
        if pid in quant_agg:
            q_fisik = quant_agg[pid][0]
            q_dipesan = quant_agg[pid][1]
            q_tersedia = q_fisik - q_dipesan
        else:
            q_fisik = q_avail
            q_dipesan = q_res_fb
            q_tersedia = q_free_fb
        stock_rows.append((snapshot_ts, pid, q_fisik, q_dipesan, q_tersedia, q_inc))

    # Phase 3: Write to SQLite in a single atomic transaction
    finished_at = now_jakarta_iso()
    try:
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
                INSERT INTO sales_lines (
                    line_id, order_id, tanggal, product_id, qty, revenue, kanal, pesanan_count
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(line_id) DO UPDATE SET
                    order_id = excluded.order_id,
                    tanggal = excluded.tanggal,
                    product_id = excluded.product_id,
                    qty = excluded.qty,
                    revenue = excluded.revenue,
                    kanal = excluded.kanal,
                    pesanan_count = excluded.pesanan_count
                """,
                sales_rows,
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
            conn.execute(
                """
                INSERT INTO etl_log (
                    started_at, finished_at, status,
                    rows_products, rows_sales, rows_stock, pesan_error
                )
                VALUES (?, ?, 'success', ?, ?, ?, NULL)
                """,
                (
                    started_at,
                    finished_at,
                    len(product_rows),
                    len(sales_rows),
                    len(stock_rows),
                ),
            )
            conn.commit()
    except Exception as exc:
        err_msg = _sanitize_error(exc)
        with get_connection(target_db) as conn:
            conn.execute(
                """
                INSERT INTO etl_log (
                    started_at, finished_at, status,
                    rows_products, rows_sales, rows_stock, pesan_error
                )
                VALUES (?, ?, 'failed', 0, 0, 0, ?)
                """,
                (started_at, now_jakarta_iso(), err_msg),
            )
            conn.commit()
        return ETLResult(
            status="failed",
            started_at=started_at,
            finished_at=now_jakarta_iso(),
            error_message=err_msg,
        )

    return ETLResult(
        status="success",
        started_at=started_at,
        finished_at=finished_at,
        rows_products=len(product_rows),
        rows_sales=len(sales_rows),
        rows_stock=len(stock_rows),
        products_without_sku=products_without_sku,
        sales_skipped_no_product=sales_skipped_no_product,
    )


def _print_sample_rows(db_path: Path) -> None:
    """Print up to 5 sample rows for products, sales_lines, stock_snapshot, and etl_log."""
    with get_connection(db_path) as conn:
        for table, order_col in (
            ("products", "product_id ASC"),
            ("sales_lines", "tanggal DESC, line_id DESC"),
            ("stock_snapshot", "snapshot_ts DESC, product_id ASC"),
            ("etl_log", "run_id DESC"),
        ):
            rows = conn.execute(
                f"SELECT * FROM {table} ORDER BY {order_col} LIMIT 5"
            ).fetchall()
            print(f"\n--- Contoh 5 Baris: {table} (ditampilkan {len(rows)}) ---")
            if not rows:
                print("  (kosong)")
                continue
            for r in rows:
                print(" ", dict(r))


def main() -> int:
    print("=== Menjalankan ETL Odoo -> SQLite (Fortunesong) ===")
    res = run_etl()
    print(f"Status          : {res.status}")
    print(f"Mulai           : {res.started_at}")
    print(f"Selesai         : {res.finished_at}")
    print(f"Produk dimuat   : {res.rows_products}")
    print(f"Produk tanpa SKU: {res.products_without_sku} (dilewati)")
    print(f"Baris penjualan : {res.rows_sales}")
    print(f"Snapshot stok   : {res.rows_stock}")
    if res.error_message:
        print(f"Pesan error     : {res.error_message}")
        return 1

    _print_sample_rows(DEFAULT_DB_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
