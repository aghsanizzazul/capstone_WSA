"""Page 2: Cek Stok, Reorder Point, Grid Kartu SKU, Daftar Perlu Dipesan, & Cek Odoo."""

from __future__ import annotations

import math

import pandas as pd
import streamlit as st

from analytics.inventory import STATUS_ORDER
from etl.db import DEFAULT_DB_PATH, get_connection, now_jakarta_iso
from src.dashboard_utils import (
    clear_all_caches,
    compute_current_inventory,
    format_float,
    format_int,
    render_formula_expander,
    status_badge_markdown,
)
from src.odoo_client import OdooClient, OdooError

inv_df = compute_current_inventory()

latest_snap_ts = (
    str(inv_df["snapshot_ts"].dropna().max())
    if (not inv_df.empty and inv_df["snapshot_ts"].notna().any())
    else "-"
)

# Header + Live Check Action
hdr_left, hdr_right = st.columns([3, 1.2], vertical_alignment="center")
with hdr_left:
    st.title("Cek stok & reorder point", icon=":material/inventory_2:")
    st.caption(
        f"`Snapshot lokal: {latest_snap_ts} | Total SKU dipantau: {format_int(len(inv_df))}`"
    )

if inv_df.empty:
    st.warning(
        "Belum ada data produk di SQLite lokal (`products` kosong). "
        "Tarik data dari Odoo atau impor `inventory.csv` terlebih dahulu.",
        icon=":material/warning:",
    )
    st.stop()

# Status Summary Row (4 elevated bordered cards matching Stitch)
status_counts = inv_df["status"].value_counts().to_dict()
habis_neg_cnt = status_counts.get("Habis", 0) + status_counts.get("Stok negatif", 0)
below_rop_cnt = status_counts.get("Di bawah ROP", 0)
near_rop_cnt = status_counts.get("Mendekati ROP", 0)
safe_cnt = status_counts.get("Aman", 0)
low_data_cnt = status_counts.get("Data kurang", 0)

s1, s2, s3, s4 = st.columns(4)
with s1:
    with st.container(border=True):
        st.metric("Habis / negatif", format_int(habis_neg_cnt))
with s2:
    with st.container(border=True):
        st.metric("Di bawah ROP", format_int(below_rop_cnt))
with s3:
    with st.container(border=True):
        st.metric("Mendekati ROP", format_int(near_rop_cnt))
with s4:
    with st.container(border=True):
        st.metric("Aman", format_int(safe_cnt))

st.caption(
    f"Rincian: Stok negatif **{format_int(status_counts.get('Stok negatif', 0))}** • "
    f"Habis **{format_int(status_counts.get('Habis', 0))}** • "
    f"Data kurang **{format_int(low_data_cnt)}**"
)

# Search & Filter Bar
f1, f2, f3 = st.columns([2, 1.5, 1.5])
with f1:
    query = st.text_input("Cari SKU atau nama produk", placeholder="Contoh: SINGLET, KAOS, BRA, XL...")
with f2:
    kategori_opts = sorted([str(k) for k in inv_df["kategori"].dropna().unique() if str(k).strip()])
    sel_kategori = st.multiselect("Kategori", options=kategori_opts)
with f3:
    sel_status = st.multiselect("Status stok", options=STATUS_ORDER)

filtered = inv_df.copy()
if query.strip():
    q_low = query.strip().lower()
    mask = (
        filtered["sku"].fillna("").str.lower().str.contains(q_low, regex=False)
        | filtered["nama"].fillna("").str.lower().str.contains(q_low, regex=False)
    )
    filtered = filtered[mask]
if sel_kategori:
    filtered = filtered[filtered["kategori"].isin(sel_kategori)]
if sel_status:
    filtered = filtered[filtered["status"].isin(sel_status)]

# Sort & Pagination Controls for Multi-Card Grid
st.subheader("Kartu status SKU")
ctrl1, ctrl2, ctrl3 = st.columns([1.8, 1.2, 1], vertical_alignment="bottom")
with ctrl1:
    sort_by = st.selectbox(
        "Urutkan kartu",
        options=[
            "Prioritas urgensi",
            "Stok tersedia terendah",
            "Stok tersedia tertinggi",
            "SKU (A–Z)",
        ],
    )
with ctrl2:
    cards_per_page = st.segmented_control(
        "Jumlah kartu per halaman",
        options=[6, 9, 12, 18],
        default=9,
    ) or 9

# Apply sorting
status_rank = {name: i for i, name in enumerate(STATUS_ORDER)}
if not filtered.empty:
    if sort_by == "Prioritas urgensi":
        filtered = filtered.assign(
            _rank=filtered["status"].map(status_rank).fillna(99)
        ).sort_values(["_rank", "qty_tersedia", "sku"], ascending=[True, True, True]).drop(columns=["_rank"])
    elif sort_by == "Stok tersedia terendah":
        filtered = filtered.sort_values(["qty_tersedia", "sku"], ascending=[True, True])
    elif sort_by == "Stok tersedia tertinggi":
        filtered = filtered.sort_values(["qty_tersedia", "sku"], ascending=[False, True])
    else:
        filtered = filtered.sort_values("sku", ascending=True)

total_filtered = len(filtered)
total_pages = max(1, math.ceil(total_filtered / cards_per_page))
with ctrl3:
    page_num = int(
        st.number_input(
            f"Halaman (1–{total_pages:,})",
            min_value=1,
            max_value=total_pages,
            value=1,
            step=1,
        )
    )

start_idx = (page_num - 1) * cards_per_page
end_idx = min(start_idx + cards_per_page, total_filtered)
page_df = filtered.iloc[start_idx:end_idx]

# Live Check Button in Header Right
with hdr_right:
    do_live_check = st.button(
        "Cek stok langsung dari Odoo",
        icon=":material/manage_search:",
        type="primary",
        width="stretch",
        key="live_odoo_btn",
    )

if do_live_check and not page_df.empty:
    target_skus = page_df["sku"].head(50).tolist()
    checked_at = now_jakarta_iso()
    try:
        client = OdooClient()
        client.authenticate()
        odoo_prods = client.search_read(
            "product.product",
            domain=[["default_code", "in", target_skus]],
            fields=["id", "default_code", "name", "qty_available", "free_qty", "incoming_qty"],
        )
        live_rows = []
        for p in odoo_prods:
            q_avail = float(p.get("qty_available") or 0.0)
            q_free = float(p.get("free_qty") or 0.0)
            q_inc = float(p.get("incoming_qty") or 0.0)
            live_rows.append(
                {
                    "odoo_id": int(p["id"]),
                    "sku": str(p["default_code"]),
                    "nama": str(p.get("name") or ""),
                    "qty_fisik": q_avail,
                    "qty_dipesan": max(0.0, q_avail - q_free),
                    "qty_tersedia": q_free,
                    "qty_incoming": q_inc,
                    "checked_at": checked_at,
                }
            )
        st.session_state["live_odoo_stock"] = live_rows
        st.session_state["live_odoo_checked_at"] = checked_at
        st.session_state["live_odoo_requested"] = len(target_skus)
    except (OdooError, Exception):
        st.warning(
            "Tidak dapat menghubungi server Odoo saat ini (mode offline). Data lokal tetap utuh.",
            icon=":material/cloud_off:",
        )

if "live_odoo_stock" in st.session_state:
    live_rows = st.session_state["live_odoo_stock"]
    checked_at = st.session_state.get("live_odoo_checked_at", "-")
    req_n = st.session_state.get("live_odoo_requested", 0)
    with st.container(border=True):
        st.info(
            f"Pengecekan langsung (read-only) selesai pada `{checked_at}` "
            f"({len(live_rows)}/{req_n} SKU di halaman ini cocok dengan `default_code` di Odoo). Data lokal belum ditimpa.",
            icon=":material/verified:",
        )
        if live_rows:
            live_df = pd.DataFrame(live_rows)
            st.dataframe(
                live_df[["sku", "nama", "qty_fisik", "qty_dipesan", "qty_tersedia", "qty_incoming"]],
                hide_index=True,
                width="stretch",
            )
            if st.button("Simpan ke data lokal", icon=":material/save:", type="primary"):
                sku_to_pid = dict(zip(inv_df["sku"], inv_df["product_id"]))
                to_insert = []
                for r in live_rows:
                    pid = sku_to_pid.get(r["sku"])
                    if pid is not None:
                        to_insert.append(
                            (
                                checked_at,
                                int(pid),
                                float(r["qty_fisik"]),
                                float(r["qty_dipesan"]),
                                float(r["qty_tersedia"]),
                                float(r["qty_incoming"]),
                            )
                        )
                if to_insert:
                    with get_connection(DEFAULT_DB_PATH) as conn:
                        conn.executemany(
                            """
                            INSERT OR REPLACE INTO stock_snapshot (
                                snapshot_ts, product_id, qty_fisik, qty_dipesan, qty_tersedia, qty_incoming
                            )
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            to_insert,
                        )
                        conn.commit()
                    clear_all_caches()
                    st.success(
                        f"Berhasil menyimpan {len(to_insert)} snapshot stok ke data lokal.",
                        icon=":material/check_circle:",
                    )
                    st.rerun()

# Multi-Card 3-Column Grid (matching Stitch!)
if page_df.empty:
    st.info("Tidak ada SKU yang cocok dengan kata kunci atau filter.", icon=":material/search_off:")
else:
    st.caption(
        f"Menampilkan kartu **{start_idx + 1:,}–{end_idx:,}** dari **{total_filtered:,}** SKU yang cocok."
    )
    records = page_df.to_dict("records")
    for row_start in range(0, len(records), 3):
        cols = st.columns(3)
        for col, item in zip(cols, records[row_start : row_start + 3]):
            with col:
                with st.container(border=True, height="stretch"):
                    c_top_l, c_top_r = st.columns([2, 1], vertical_alignment="center")
                    with c_top_l:
                        st.markdown(f"`{item['sku']}`")
                    with c_top_r:
                        st.markdown(
                            status_badge_markdown(str(item["status"])),
                            text_alignment="right",
                        )

                    st.markdown(f"**{item['nama']}**")

                    g1, g2, g3 = st.columns(3)
                    g1.metric("Fisik", format_int(item["qty_fisik"]))
                    g2.metric("Dipesan", format_int(item["qty_dipesan"]))
                    g3.metric("Tersedia", format_int(item["qty_tersedia"]))

                    g4, g5, g6 = st.columns(3)
                    g4.metric("Incoming", format_int(item["qty_incoming"]))
                    g5.metric(
                        "ROP efektif",
                        format_float(item["rop_efektif"], digits=0)
                        if pd.notna(item["rop_efektif"])
                        else "-",
                    )
                    g6.metric("Saran pesan", format_int(item["saran_pesan"]))

                    snap_short = str(item["snapshot_ts"])[:16].replace("T", " ") if item.get("snapshot_ts") else "-"
                    st.caption(f"{item['kategori'] or '(tanpa kategori)'} • `{snap_short}`")

render_formula_expander()

# Reorder List Table + Export CSV
with st.container(border=True):
    need_order_statuses = {"Stok negatif", "Habis", "Di bawah ROP", "Mendekati ROP"}
    need_df = filtered[
        filtered["status"].isin(need_order_statuses) | (filtered["saran_pesan"] > 0)
    ].copy()

    display_cols = [
        "sku",
        "nama",
        "kategori",
        "qty_fisik",
        "qty_dipesan",
        "qty_tersedia",
        "qty_incoming",
        "rop_efektif",
        "saran_pesan",
        "status",
        "snapshot_ts",
    ]

    rl_left, rl_right = st.columns([3, 1], vertical_alignment="center")
    with rl_left:
        st.subheader("Daftar SKU perlu dipesan")
        st.caption(
            f"Menampilkan **{len(need_df):,}** SKU yang perlu perhatian/pemesanan pada filter aktif."
        )
    with rl_right:
        if not need_df.empty:
            csv_bytes = need_df[display_cols].to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "Unduh CSV",
                icon=":material/download:",
                data=csv_bytes,
                file_name="fortunesong_sku_perlu_dipesan.csv",
                mime="text/csv",
                width="stretch",
            )

    if not need_df.empty:
        st.dataframe(need_df[display_cols], hide_index=True, width="stretch")
    else:
        st.success("Tidak ada SKU yang perlu dipesan pada filter saat ini.", icon=":material/check_circle:")
