"""Local SQLite database initialization and helpers for Fortunesong dashboard."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "fortunesong.db"

WIB_TZ = timezone(timedelta(hours=7))

DEFAULT_SETTINGS: dict[str, str] = {
    "lead_time_days": "3",
    "z_value": "1.65",
    "history_days": "30",
    "forecast_days": "14",
    "cover_days": "7",
    "forecast_method": "exp_smoothing",
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS products (
    product_id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    nama TEXT NOT NULL,
    kategori TEXT,
    harga_jual REAL,
    hpp REAL
);

CREATE TABLE IF NOT EXISTS sales_lines (
    line_id INTEGER PRIMARY KEY,
    order_id INTEGER,
    tanggal TEXT NOT NULL,
    product_id INTEGER,
    qty REAL NOT NULL,
    revenue REAL NOT NULL,
    kanal TEXT,
    pesanan_count INTEGER
);

CREATE INDEX IF NOT EXISTS idx_sales_lines_tanggal
    ON sales_lines (tanggal);

CREATE INDEX IF NOT EXISTS idx_sales_lines_product_id
    ON sales_lines (product_id);

CREATE TABLE IF NOT EXISTS stock_snapshot (
    snapshot_ts TEXT NOT NULL,
    product_id INTEGER NOT NULL,
    qty_fisik REAL NOT NULL DEFAULT 0,
    qty_dipesan REAL NOT NULL DEFAULT 0,
    qty_tersedia REAL NOT NULL DEFAULT 0,
    qty_incoming REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (snapshot_ts, product_id)
);

CREATE INDEX IF NOT EXISTS idx_stock_snapshot_product_ts
    ON stock_snapshot (product_id, snapshot_ts);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS param_override (
    product_id INTEGER PRIMARY KEY,
    lead_time_days INTEGER,
    z_value REAL,
    min_stock_manual INTEGER,
    catatan TEXT,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS param_change_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    changed_at TEXT NOT NULL,
    changed_by TEXT NOT NULL,
    target TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT
);

CREATE TABLE IF NOT EXISTS etl_log (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    rows_products INTEGER NOT NULL DEFAULT 0,
    rows_sales INTEGER NOT NULL DEFAULT 0,
    rows_stock INTEGER NOT NULL DEFAULT 0,
    pesan_error TEXT
);

CREATE TABLE IF NOT EXISTS sales_daily_csv (
    tanggal TEXT PRIMARY KEY,
    pesanan INTEGER NOT NULL DEFAULT 0,
    pesanan_dibatalkan INTEGER NOT NULL DEFAULT 0,
    produk_terjual INTEGER NOT NULL DEFAULT 0,
    pengembalian INTEGER NOT NULL DEFAULT 0,
    omzet REAL NOT NULL DEFAULT 0,
    rata_rata_nilai_pesanan REAL NOT NULL DEFAULT 0
);
"""

ALL_TABLES = (
    "products",
    "sales_lines",
    "sales_daily_csv",
    "stock_snapshot",
    "settings",
    "param_override",
    "param_change_log",
    "etl_log",
)


def now_jakarta_iso() -> str:
    """Return current timestamp in Asia/Jakarta (UTC+7) ISO-8601 format."""
    return datetime.now(WIB_TZ).replace(microsecond=0).isoformat()


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and WAL mode enabled."""
    target = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db(db_path: Path | None = None) -> Path:
    """Create all SQLite tables and seed default settings idempotently."""
    target = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    ts = now_jakarta_iso()
    with get_connection(target) as conn:
        conn.executescript(SCHEMA_SQL)
        # Idempotent migration for existing DBs missing pesanan_count
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(sales_lines)").fetchall()}
        if "pesanan_count" not in cols:
            conn.execute("ALTER TABLE sales_lines ADD COLUMN pesanan_count INTEGER")
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                """
                INSERT OR IGNORE INTO settings (key, value, updated_at, updated_by)
                VALUES (?, ?, ?, ?)
                """,
                (key, value, ts, "system"),
            )
        conn.commit()
    return target


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    """Read all key-value settings, merged with defaults."""
    result = dict(DEFAULT_SETTINGS)
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    for row in rows:
        result[str(row["key"])] = str(row["value"])
    return result


def get_table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Return row counts for every table in the local SQLite database."""
    counts: dict[str, int] = {}
    for table in ALL_TABLES:
        row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
        counts[table] = int(row["cnt"]) if row else 0
    return counts


def update_setting(
    conn: sqlite3.Connection,
    key: str,
    new_value: str,
    changed_by: str,
    target: str = "global",
) -> bool:
    """Update a setting and log to param_change_log if the value changed."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    old_value = str(row["value"]) if row else None
    new_val_str = str(new_value)
    if old_value == new_val_str:
        return False

    ts = now_jakarta_iso()
    conn.execute(
        """
        INSERT INTO settings (key, value, updated_at, updated_by)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at,
            updated_by = excluded.updated_by
        """,
        (key, new_val_str, ts, changed_by),
    )
    conn.execute(
        """
        INSERT INTO param_change_log (changed_at, changed_by, target, field, old_value, new_value)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (ts, changed_by, target, key, old_value, new_val_str),
    )
    return True


def upsert_param_override(
    conn: sqlite3.Connection,
    product_id: int,
    target_label: str,
    lead_time_days: int | None,
    z_value: float | None,
    min_stock_manual: int | None,
    catatan: str | None,
    changed_by: str,
) -> int:
    """Insert or update per-SKU overrides and log each changed field.

    Returns the number of changed fields.
    """
    existing = conn.execute(
        """
        SELECT lead_time_days, z_value, min_stock_manual, catatan
        FROM param_override
        WHERE product_id = ?
        """,
        (product_id,),
    ).fetchone()

    new_vals: dict[str, Any] = {
        "lead_time_days": lead_time_days,
        "z_value": z_value,
        "min_stock_manual": min_stock_manual,
        "catatan": catatan if (catatan is not None and str(catatan).strip() != "") else None,
    }

    old_vals: dict[str, Any] = (
        {
            "lead_time_days": existing["lead_time_days"],
            "z_value": existing["z_value"],
            "min_stock_manual": existing["min_stock_manual"],
            "catatan": existing["catatan"],
        }
        if existing
        else {
            "lead_time_days": None,
            "z_value": None,
            "min_stock_manual": None,
            "catatan": None,
        }
    )

    changes: list[tuple[str, str | None, str | None]] = []
    for field, new_v in new_vals.items():
        old_v = old_vals[field]
        if old_v != new_v:
            changes.append(
                (
                    field,
                    None if old_v is None else str(old_v),
                    None if new_v is None else str(new_v),
                )
            )

    if not changes:
        return 0

    ts = now_jakarta_iso()
    all_empty = all(v is None for v in new_vals.values())
    if all_empty:
        conn.execute("DELETE FROM param_override WHERE product_id = ?", (product_id,))
    else:
        conn.execute(
            """
            INSERT INTO param_override (
                product_id, lead_time_days, z_value, min_stock_manual, catatan, updated_at, updated_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_id) DO UPDATE SET
                lead_time_days = excluded.lead_time_days,
                z_value = excluded.z_value,
                min_stock_manual = excluded.min_stock_manual,
                catatan = excluded.catatan,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (
                product_id,
                new_vals["lead_time_days"],
                new_vals["z_value"],
                new_vals["min_stock_manual"],
                new_vals["catatan"],
                ts,
                changed_by,
            ),
        )

    for field, old_s, new_s in changes:
        conn.execute(
            """
            INSERT INTO param_change_log (changed_at, changed_by, target, field, old_value, new_value)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ts, changed_by, target_label, field, old_s, new_s),
        )
    return len(changes)


def main() -> int:
    """Initialize SQLite schema and display table counts + default settings."""
    db_path = init_db()
    print(f"SQLite initialized: {db_path}")
    with get_connection(db_path) as conn:
        print("\n--- Tabel & Jumlah Baris ---")
        for tbl, cnt in get_table_counts(conn).items():
            print(f"  - {tbl:<20}: {cnt}")
        print("\n--- Settings Default ---")
        for k, v in get_settings(conn).items():
            print(f"  - {k:<18}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
