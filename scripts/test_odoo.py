"""Read-only check: fields_get + search_count for every model the ETL reads.

Reads .streamlit/secrets.toml (run from the project root). Never prints secrets.
    python scripts/test_odoo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from etl.extract_odoo import MODELS, Z_FIELD_CANDIDATES  # noqa: E402
from src.odoo_client import OdooClient, OdooError  # noqa: E402


def main() -> int:
    try:
        client = OdooClient()
    except OdooError as exc:
        print(f"[KONFIGURASI] {exc}")
        return 1
    bad = False
    for model, spec in MODELS.items():
        try:
            fields = client.fields_get(model, ["type"])
            n = client.search_count(model, spec["domain"])
        except OdooError as exc:
            print(f"[GAGAL] {model}: {exc}")
            bad = True
            continue
        missing = [f for f in spec["fields"] if f not in fields]
        bad |= bool(missing)
        print(f"[{'OK' if not missing else 'CEK'}] {model:<22} {n:>8,} record" + (f"  hilang: {missing}" if missing else ""))
    comp = client.fields_get("res.company", ["type"])
    z = [f for f in Z_FIELD_CANDIDATES if f in comp]
    print(f"[INFO] res.company field z: {z or 'tidak ada -> default 1.65'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
