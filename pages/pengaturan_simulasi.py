"""Page 3: Pengaturan & Simulasi Dinamis + Override Parameter per SKU."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from analytics.forecast import METHOD_LABELS, get_daily_series, run_forecast
from analytics.inventory import STATUS_ORDER
from etl.db import (
    DEFAULT_DB_PATH,
    DEFAULT_SETTINGS,
    get_connection,
    update_setting,
    upsert_param_override,
)
from src.dashboard_utils import (
    clear_all_caches,
    compute_current_inventory,
    format_float,
    format_int,
    format_rp,
    get_cached_base_tables,
    render_formula_expander,
)

base = get_cached_base_tables()
saved_settings = base["settings"]

saved_l = int(float(saved_settings.get("lead_time_days", 3)))
saved_z = float(saved_settings.get("z_value", 1.65))
saved_hist = int(float(saved_settings.get("history_days", 30)))
saved_fcast = int(float(saved_settings.get("forecast_days", 14)))
saved_cover = int(float(saved_settings.get("cover_days", 7)))
saved_method = str(saved_settings.get("forecast_method", "exp_smoothing"))
if saved_method not in METHOD_LABELS:
    saved_method = "exp_smoothing"

# Page Header
st.title("Pengaturan & simulasi parameter", icon=":material/tune:")
st.caption(
    "Uji dampak perubahan parameter ROP dan prediksi secara langsung di sesi ini sebelum menyimpan ke default SQLite."
)

# 2:1 Grid matching Stitch: Left = Sliders Card, Right = Live Impact Card
left_col, right_col = st.columns([2, 1], vertical_alignment="top")

with left_col:
    with st.container(border=True):
        st.subheader("Parameter global (simulasi dinamis)")
        sc1, sc2 = st.columns(2)
        with sc1:
            sim_l = st.slider(
                "Lead time (L, hari)",
                min_value=1,
                max_value=60,
                value=saved_l,
                step=1,
                help="Rentang valid: 1–60 hari",
            )
            sim_hist = st.slider(
                "Jendela riwayat (history_days)",
                min_value=7,
                max_value=180,
                value=saved_hist,
                step=1,
                help="Hari tanpa penjualan dihitung 0",
            )
            sim_fcast = st.slider(
                "Horizon prediksi (forecast_days)",
                min_value=7,
                max_value=60,
                value=saved_fcast,
                step=1,
            )
        with sc2:
            sim_z = st.slider(
                "Service factor (z)",
                min_value=0.0,
                max_value=3.5,
                value=saved_z,
                step=0.05,
                help="Rentang valid: 0–3,5 (1,65 ≈ 95%)",
            )
            sim_cover = st.slider(
                "Cover days (hari)",
                min_value=1,
                max_value=30,
                value=saved_cover,
                step=1,
                help="Target kecukupan stok setelah pemesanan",
            )
            method_keys = list(METHOD_LABELS.keys())
            sim_method = st.selectbox(
                "Metode prediksi default",
                options=method_keys,
                index=method_keys.index(saved_method),
                format_func=lambda k: METHOD_LABELS[k],
            )

sim_settings = {
    "lead_time_days": str(sim_l),
    "z_value": f"{sim_z:.2f}",
    "history_days": str(sim_hist),
    "forecast_days": str(sim_fcast),
    "cover_days": str(sim_cover),
    "forecast_method": sim_method,
}

is_sim_modified = any(
    str(saved_settings.get(k)) != str(v) for k, v in sim_settings.items()
)

# Compute live simulation preview
sim_inv = compute_current_inventory(settings_override=sim_settings)
daily_rev, src_rev = get_daily_series(
    base["sales_lines"], base["sales_daily_csv"], level="total", metric="revenue"
)
fcast_out = run_forecast(
    daily_rev, method=sim_method, horizon=sim_fcast, holdout_days=7, source_label=src_rev
)

need_count = (
    int(sim_inv["status"].isin(["Stok negatif", "Habis", "Di bawah ROP", "Mendekati ROP"]).sum())
    if not sim_inv.empty
    else 0
)
total_saran = int(sim_inv["saran_pesan"].sum()) if not sim_inv.empty else 0
total_pred_rev = float(fcast_out.future_df["prediksi"].sum()) if not fcast_out.future_df.empty else 0.0

with right_col:
    with st.container(border=True):
        st.subheader("Dampak simulasi langsung")
        if is_sim_modified:
            st.badge("Mode simulasi aktif", icon=":material/science:", color="blue")
        else:
            st.badge("Sesuai default tersimpan", icon=":material/check_circle:", color="green")

        st.metric("SKU perlu perhatian", format_int(need_count))
        st.metric("Total saran pesan (unit)", format_int(total_saran))
        st.metric(f"Prediksi omzet ({sim_fcast} hari)", format_rp(total_pred_rev))
        st.metric(
            "WAPE backtest (7 hari)",
            f"{format_float(fcast_out.wape)}%" if fcast_out.wape is not None else "-",
        )

if is_sim_modified:
    st.info(
        "Perubahan parameter saat ini hanya berlaku di sesi ini. "
        "Isi **Nama pengubah** lalu klik **Simpan sebagai default** untuk menyimpan permanen ke `settings`.",
        title="Mode simulasi aktif",
        icon=":material/science:",
    )

if not sim_inv.empty:
    st_counts = sim_inv["status"].value_counts().reindex(STATUS_ORDER, fill_value=0)
    st.caption(
        "Distribusi status simulasi: "
        + " | ".join(f"**{k}**: {int(v):,}" for k, v in st_counts.items())
    )

# Save / Reset Bar
with st.container(border=True):
    act1, act2, act3 = st.columns([2, 1.2, 1.2], vertical_alignment="bottom")
    with act1:
        editor_name = st.text_input(
            "Nama pengubah (wajib diisi sebelum menyimpan)",
            placeholder="Contoh: Imam / Admin Gudang",
            key="param_editor_name",
        )
    with act2:
        save_global_clicked = st.button(
            "Simpan sebagai default",
            icon=":material/save:",
            type="primary",
            width="stretch",
        )
    with act3:
        reset_global_clicked = st.button(
            "Kembalikan ke default",
            icon=":material/restart_alt:",
            width="stretch",
        )

    if save_global_clicked:
        if not editor_name.strip():
            st.error("Isi kolom **Nama pengubah** terlebih dahulu.", icon=":material/error:")
        elif not (1 <= sim_l <= 60) or not (0.0 <= sim_z <= 3.5):
            st.error("Validasi gagal: Lead time harus 1–60 dan z harus 0–3,5.", icon=":material/error:")
        else:
            changed_n = 0
            with get_connection(DEFAULT_DB_PATH) as conn:
                for k, v in sim_settings.items():
                    if update_setting(conn, k, v, changed_by=editor_name.strip(), target="global"):
                        changed_n += 1
                conn.commit()
            clear_all_caches()
            if changed_n > 0:
                st.success(
                    f"Berhasil menyimpan {changed_n} perubahan parameter global dan mencatat ke log.",
                    icon=":material/check_circle:",
                )
                st.rerun()
            else:
                st.info("Tidak ada perubahan dibandingkan default yang sudah tersimpan.", icon=":material/info:")

    if reset_global_clicked:
        if not editor_name.strip():
            st.error("Isi kolom **Nama pengubah** terlebih dahulu.", icon=":material/error:")
        else:
            changed_n = 0
            with get_connection(DEFAULT_DB_PATH) as conn:
                for k, v in DEFAULT_SETTINGS.items():
                    if update_setting(conn, k, v, changed_by=editor_name.strip(), target="global"):
                        changed_n += 1
                conn.commit()
            clear_all_caches()
            if changed_n > 0:
                st.success(
                    f"Berhasil mengembalikan {changed_n} parameter ke nilai default sistem.",
                    icon=":material/check_circle:",
                )
                st.rerun()
            else:
                st.info("Semua parameter global sudah berada pada nilai default sistem.", icon=":material/info:")

render_formula_expander()

# Per-SKU Override Editor Card
with st.container(border=True):
    st.subheader("Override parameter per SKU")
    st.caption(
        "Hanya baris yang berubah yang akan disimpan dan dicatat ke `param_change_log` "
        "(maksimal 200 baris ditampilkan sekaligus agar editor responsif)."
    )

    if sim_inv.empty:
        st.info("Belum ada data SKU di tabel `products`.", icon=":material/info:")
        st.stop()

    ef1, ef2, ef3 = st.columns([2, 1.5, 1], vertical_alignment="bottom")
    with ef1:
        sku_q = st.text_input("Cari SKU atau nama untuk diedit", key="override_search")
    with ef2:
        kat_opts = sorted([str(k) for k in sim_inv["kategori"].dropna().unique() if str(k).strip()])
        sku_kat = st.multiselect("Filter kategori", options=kat_opts, key="override_kat")
    with ef3:
        only_overridden = st.checkbox("Hanya yang dioverride", value=False)

    ov_raw = base["overrides"]
    prod_ov = base["products"][["product_id", "sku", "nama", "kategori"]].merge(
        ov_raw[["product_id", "lead_time_days", "z_value", "min_stock_manual", "catatan"]],
        on="product_id",
        how="left",
    )

    if sku_q.strip():
        ql = sku_q.strip().lower()
        prod_ov = prod_ov[
            prod_ov["sku"].fillna("").str.lower().str.contains(ql, regex=False)
            | prod_ov["nama"].fillna("").str.lower().str.contains(ql, regex=False)
        ]
    if sku_kat:
        prod_ov = prod_ov[prod_ov["kategori"].isin(sku_kat)]
    if only_overridden:
        prod_ov = prod_ov[
            prod_ov[["lead_time_days", "z_value", "min_stock_manual", "catatan"]].notna().any(axis=1)
        ]

    prod_ov_view = prod_ov.head(200).reset_index(drop=True)
    st.caption(f"Menampilkan {len(prod_ov_view):,} dari {len(prod_ov):,} SKU yang cocok.")

    edited_df = st.data_editor(
        prod_ov_view,
        key="sku_override_editor",
        width="stretch",
        hide_index=True,
        disabled=["product_id", "sku", "nama", "kategori"],
        column_config={
            "product_id": None,
            "sku": st.column_config.TextColumn("SKU", width="medium"),
            "nama": st.column_config.TextColumn("Nama produk", width="large"),
            "kategori": st.column_config.TextColumn("Kategori", width="medium"),
            "lead_time_days": st.column_config.NumberColumn(
                "Lead time (1–60)", min_value=1, max_value=60, step=1
            ),
            "z_value": st.column_config.NumberColumn(
                "z (0–3,5)", min_value=0.0, max_value=3.5, step=0.05, format="%.2f"
            ),
            "min_stock_manual": st.column_config.NumberColumn(
                "Min stok manual (>=0)", min_value=0, step=1
            ),
            "catatan": st.column_config.TextColumn("Catatan", width="medium"),
        },
    )

    if st.button("Simpan perubahan per SKU", icon=":material/save:", type="primary"):
        if not editor_name.strip():
            st.error("Isi kolom **Nama pengubah** di atas terlebih dahulu.", icon=":material/error:")
        else:
            errors: list[str] = []
            to_save: list[tuple[int, str, int | None, float | None, int | None, str | None]] = []

            for idx in range(len(edited_df)):
                orig = prod_ov_view.iloc[idx]
                new_r = edited_df.iloc[idx]

                def _norm_int(v):
                    return None if pd.isna(v) or str(v).strip() == "" else int(round(float(v)))

                def _norm_float(v):
                    return None if pd.isna(v) or str(v).strip() == "" else round(float(v), 4)

                def _norm_str(v):
                    if pd.isna(v) or v is None:
                        return None
                    s = str(v).strip()
                    return s if s else None

                old_tuple = (
                    _norm_int(orig["lead_time_days"]),
                    _norm_float(orig["z_value"]),
                    _norm_int(orig["min_stock_manual"]),
                    _norm_str(orig["catatan"]),
                )
                new_l = _norm_int(new_r["lead_time_days"])
                new_z = _norm_float(new_r["z_value"])
                new_min = _norm_int(new_r["min_stock_manual"])
                new_cat = _norm_str(new_r["catatan"])
                new_tuple = (new_l, new_z, new_min, new_cat)

                if old_tuple == new_tuple:
                    continue

                sku_code = str(new_r["sku"])
                if new_l is not None and not (1 <= new_l <= 60):
                    errors.append(f"{sku_code}: lead_time_days harus antara 1 dan 60.")
                if new_z is not None and not (0.0 <= new_z <= 3.5):
                    errors.append(f"{sku_code}: z_value harus antara 0 dan 3,5.")
                if new_min is not None and new_min < 0:
                    errors.append(f"{sku_code}: min_stock_manual harus >= 0.")

                to_save.append(
                    (int(new_r["product_id"]), sku_code, new_l, new_z, new_min, new_cat)
                )

            if errors:
                for err in errors:
                    st.error(err, icon=":material/error:")
            elif not to_save:
                st.info("Tidak ada baris yang berubah untuk disimpan.", icon=":material/info:")
            else:
                total_fields_changed = 0
                with get_connection(DEFAULT_DB_PATH) as conn:
                    for pid, sku_code, nl, nz, nmin, ncat in to_save:
                        total_fields_changed += upsert_param_override(
                            conn,
                            product_id=pid,
                            target_label=sku_code,
                            lead_time_days=nl,
                            z_value=nz,
                            min_stock_manual=nmin,
                            catatan=ncat,
                            changed_by=editor_name.strip(),
                        )
                    conn.commit()
                clear_all_caches()
                st.success(
                    f"Berhasil menyimpan {len(to_save)} SKU ({total_fields_changed} perubahan field tercatat di log).",
                    icon=":material/check_circle:",
                )
                st.rerun()
