"""Extract: full read-only pull from Odoo 19 via JSON-2 search_read with paging.

Field names below were verified with fields_get on the team server:
  x.sales.line ("Penjualan Semua Kanal"), stock.quant, stock.move,
  product.product, product.supplierinfo, res.company.
No buyer/customer fields are requested.
"""

from __future__ import annotations

from typing import Any

from src.odoo_client import OdooClient, OdooError

PAGE_SIZE = 5000
DEFAULT_Z = 1.65
# res.company has no standard service-level field; a custom one is read when present.
Z_FIELD_CANDIDATES = ("x_service_level_z", "x_z_value", "x_studio_z_value")

MODELS: dict[str, dict[str, Any]] = {
    "x.sales.line": {
        "fields": ["kanal", "no_pesanan", "no_item", "tanggal", "sku_kanal", "product_id",
                   "qty", "harga_satuan", "subtotal", "status", "sumber"],
        "domain": [],
    },
    "stock.quant": {
        "fields": ["product_id", "quantity"],
        "domain": [["location_id.usage", "=", "internal"]],
    },
    "stock.move": {
        "fields": ["product_id", "quantity", "date", "location_usage", "location_dest_usage"],
        "domain": [["state", "=", "done"]],
    },
    "product.product": {
        "fields": ["default_code", "name", "categ_id", "product_tmpl_id", "active"],
        "domain": [],
        "context": {"active_test": False},  # archived variants still appear in old sales
    },
    "product.supplierinfo": {
        "fields": ["product_id", "product_tmpl_id", "delay", "sequence"],
        "domain": [],
    },
}


def fetch_all(client: OdooClient, model: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        batch = client.search_read(
            model, domain=spec["domain"], fields=spec["fields"], limit=PAGE_SIZE,
            offset=offset, order="id asc", context=spec.get("context"),
        )
        out.extend(batch)
        if len(batch) < PAGE_SIZE:
            return out
        offset += PAGE_SIZE


def extract_z(client: OdooClient) -> tuple[float, str]:
    """z from a custom res.company field if it exists, else the default 1.65."""
    try:
        fields = client.fields_get("res.company", ["type"])
        name = next((f for f in Z_FIELD_CANDIDATES if f in fields), None)
        if name:
            rows = client.search_read("res.company", fields=[name], limit=1, order="id asc")
            val = rows[0].get(name) if rows else None
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                return float(val), f"res.company.{name}"
    except OdooError:
        pass
    return DEFAULT_Z, "default"


def extract_all(client: OdooClient | None = None) -> dict[str, Any]:
    client = client or OdooClient()
    data: dict[str, Any] = {m: fetch_all(client, m, s) for m, s in MODELS.items()}
    data["z"], data["z_source"] = extract_z(client)
    return data
