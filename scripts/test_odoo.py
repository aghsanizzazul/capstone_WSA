"""Connectivity and schema check script for local Odoo 19 Community."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.odoo_client import (
    OdooAuthError,
    OdooClient,
    OdooConfigError,
    OdooConnectionError,
    OdooQueryError,
)

EXPECTED_MODELS: dict[str, list[str]] = {
    "sale.order": ["date_order", "state", "amount_total"],
    "sale.order.line": ["product_id", "product_uom_qty", "price_subtotal", "order_id"],
    "product.product": ["name", "default_code", "qty_available", "standard_price"],
    "stock.quant": ["product_id", "quantity", "location_id"],
    "stock.warehouse.orderpoint": ["product_id", "product_min_qty", "product_max_qty", "location_id"],
}


def main() -> int:
    """Verify Odoo server version, authentication, record counts, and Odoo 19 fields."""
    print("=== Tes Koneksi Odoo 19 Lokal (Fortunesong) ===")
    try:
        client = OdooClient()
    except OdooConfigError as exc:
        print(f"[ERROR KONFIGURASI] {exc}")
        return 1

    print(f"URL : {client.config.url}")
    print(f"DB  : {client.config.db}")
    print(f"User: {client.config.user}")
    print("-" * 48)

    try:
        version_info = client.get_version()
        server_version = version_info.get("server_version", "tidak diketahui")
        print(f"[OK] Server Odoo aktif. Versi: {server_version}")

        uid = client.authenticate()
        print(f"[OK] Autentikasi berhasil (UID: {uid}).")
    except OdooConnectionError as exc:
        print(f"[ERROR KONEKSI] {exc}")
        return 2
    except OdooAuthError as exc:
        print(f"[ERROR AUTENTIKASI] {exc}")
        return 3
    except OdooQueryError as exc:
        print(f"[ERROR QUERY] {exc}")
        return 4

    print("\n--- Jumlah Record Utama ---")
    for model in ("sale.order", "product.product", "stock.quant"):
        try:
            count = client.search_count(model)
            print(f"  - {model:<28}: {count:,} record")
        except OdooQueryError as exc:
            print(f"  - {model:<28}: [GAGAL] {exc}")

    print("\n--- Verifikasi Model & Field (fields_get) ---")
    has_missing_fields = False
    for model, required_fields in EXPECTED_MODELS.items():
        try:
            all_fields = client.fields_get(model, attributes=["type", "string"])
            present = [f for f in required_fields if f in all_fields]
            missing = [f for f in required_fields if f not in all_fields]
            status = "OK" if not missing else "PERLU CEK"
            print(f"  [{status}] {model}: ditemukan {len(present)}/{len(required_fields)} field")
            if missing:
                has_missing_fields = True
                print(f"         Field tidak ditemukan: {', '.join(missing)}")
        except OdooQueryError as exc:
            has_missing_fields = True
            print(f"  [GAGAL] {model}: model tidak bisa diakses ({exc})")

    print("\nTes koneksi selesai.")
    return 0 if not has_missing_fields else 5


if __name__ == "__main__":
    raise SystemExit(main())
