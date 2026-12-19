"""Demand forecasting (Moving Average, Exponential Smoothing, Linear Regression) + backtest."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from statsmodels.tsa.holtwinters import SimpleExpSmoothing

METHOD_LABELS: dict[str, str] = {
    "moving_average": "Moving Average (7 hari)",
    "exp_smoothing": "Exponential Smoothing",
    "linear_regression": "Regresi Linear",
}


@dataclass
class ForecastOutput:
    """Forecast result including historical series, hold-out backtest, and future horizon."""

    method: str
    horizon: int
    holdout_days: int
    history_days_count: int
    source_label: str
    history_df: pd.DataFrame
    backtest_df: pd.DataFrame
    future_df: pd.DataFrame
    mae: float | None
    wape: float | None
    note: str


def get_top_skus(
    sales_lines_df: pd.DataFrame,
    products_df: pd.DataFrame,
    top_n: int = 10,
) -> pd.DataFrame:
    """Return top N SKUs present in both sales_lines and products, ranked by revenue."""
    cols = ["product_id", "sku", "nama", "total_qty", "total_revenue", "days_with_sales"]
    if sales_lines_df.empty or products_df.empty:
        return pd.DataFrame(columns=cols)

    agg = (
        sales_lines_df.groupby("product_id", as_index=False)
        .agg(
            total_qty=("qty", "sum"),
            total_revenue=("revenue", "sum"),
            days_with_sales=("tanggal", "nunique"),
        )
    )
    merged = agg.merge(products_df[["product_id", "sku", "nama"]], on="product_id", how="inner")
    if merged.empty:
        return pd.DataFrame(columns=cols)

    return (
        merged.sort_values(["total_revenue", "total_qty"], ascending=False)
        .head(top_n)[cols]
        .reset_index(drop=True)
    )


def get_daily_series(
    sales_lines_df: pd.DataFrame,
    sales_daily_csv_df: pd.DataFrame,
    level: str = "total",
    product_id: int | None = None,
    metric: str = "revenue",
) -> tuple[pd.DataFrame, str]:
    """Build a contiguous daily time series (missing dates filled with 0.0).

    Returns (df[['tanggal', 'nilai']], source_label).
    """
    empty = pd.DataFrame(columns=["tanggal", "nilai"])

    if level == "sku" and product_id is not None:
        if sales_lines_df.empty:
            return empty, "sales_lines (kosong)"
        sub = sales_lines_df[sales_lines_df["product_id"] == product_id].copy()
        if sub.empty:
            return empty, "sales_lines (SKU belum terjual)"
        val_col = "revenue" if metric == "revenue" else "qty"
        daily = sub.groupby("tanggal", as_index=False)[val_col].sum().rename(columns={val_col: "nilai"})
        source = "sales_lines (Odoo)"
    else:
        # Level total: prefer sales_lines (Odoo) when populated, fallback to sales_daily_csv
        if not sales_lines_df.empty:
            val_col = "revenue" if metric == "revenue" else "qty"
            daily = (
                sales_lines_df.groupby("tanggal", as_index=False)[val_col]
                .sum()
                .rename(columns={val_col: "nilai"})
            )
            source = "sales_lines (Odoo)"
        elif not sales_daily_csv_df.empty:
            val_col = "omzet" if metric == "revenue" else "produk_terjual"
            daily = sales_daily_csv_df[["tanggal", val_col]].rename(columns={val_col: "nilai"}).copy()
            source = "sales_daily_csv (CSV)"
        else:
            return empty, "kosong"

    daily["tanggal"] = pd.to_datetime(daily["tanggal"], errors="coerce")
    daily = daily.dropna(subset=["tanggal"]).sort_values("tanggal")
    if daily.empty:
        return empty, source

    full_idx = pd.date_range(daily["tanggal"].min(), daily["tanggal"].max(), freq="D")
    daily = (
        daily.set_index("tanggal")
        .reindex(full_idx, fill_value=0.0)
        .rename_axis("tanggal")
        .reset_index()
    )
    daily["nilai"] = pd.to_numeric(daily["nilai"], errors="coerce").fillna(0.0)
    return daily, source


def _predict_array(train: np.ndarray, horizon: int, method: str) -> np.ndarray:
    """Fit a forecasting model on 1D numpy array `train` and forecast `horizon` steps."""
    n = len(train)
    if n == 0 or horizon <= 0:
        return np.zeros(max(0, horizon), dtype=float)

    if method == "moving_average":
        window = min(7, n)
        avg = float(np.mean(train[-window:]))
        preds = np.full(horizon, avg, dtype=float)

    elif method == "exp_smoothing":
        if n < 2 or float(np.std(train)) == 0.0:
            preds = np.full(horizon, float(train[-1]), dtype=float)
        else:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    model = SimpleExpSmoothing(train, initialization_method="estimated")
                    fit = model.fit(optimized=True)
                    preds = np.asarray(fit.forecast(horizon), dtype=float)
            except Exception:
                # Safe fallback: manual alpha=0.3
                alpha = 0.3
                level = float(train[0])
                for val in train[1:]:
                    level = alpha * float(val) + (1.0 - alpha) * level
                preds = np.full(horizon, level, dtype=float)

    elif method == "linear_regression":
        if n < 2:
            preds = np.full(horizon, float(train[-1]), dtype=float)
        else:
            x_train = np.arange(n, dtype=float).reshape(-1, 1)
            lr = LinearRegression()
            lr.fit(x_train, train)
            x_future = np.arange(n, n + horizon, dtype=float).reshape(-1, 1)
            preds = lr.predict(x_future).astype(float)
    else:
        raise ValueError(f"Metode prediksi tidak dikenal: {method}")

    return np.maximum(0.0, preds)


def run_forecast(
    daily_df: pd.DataFrame,
    method: str = "exp_smoothing",
    horizon: int = 14,
    holdout_days: int = 7,
    source_label: str = "",
) -> ForecastOutput:
    """Run hold-out backtest (last `holdout_days`) and future forecast for `horizon` days."""
    if daily_df.empty:
        return ForecastOutput(
            method=method,
            horizon=horizon,
            holdout_days=holdout_days,
            history_days_count=0,
            source_label=source_label,
            history_df=pd.DataFrame(columns=["tanggal", "aktual"]),
            backtest_df=pd.DataFrame(columns=["tanggal", "aktual", "prediksi"]),
            future_df=pd.DataFrame(columns=["tanggal", "prediksi"]),
            mae=None,
            wape=None,
            note="Data penjualan kosong sehingga prediksi tidak dapat dihitung.",
        )

    df = daily_df.sort_values("tanggal").reset_index(drop=True).copy()
    values = df["nilai"].astype(float).to_numpy()
    n = len(values)

    history_df = pd.DataFrame({"tanggal": df["tanggal"], "aktual": values})

    # Hold-out backtest on last `holdout_days` if enough history (at least holdout_days + 3)
    mae: float | None = None
    wape: float | None = None
    if n >= holdout_days + 3:
        train_vals = values[:-holdout_days]
        test_vals = values[-holdout_days:]
        test_dates = df["tanggal"].iloc[-holdout_days:].reset_index(drop=True)
        bt_preds = _predict_array(train_vals, holdout_days, method)
        backtest_df = pd.DataFrame(
            {"tanggal": test_dates, "aktual": test_vals, "prediksi": bt_preds}
        )
        abs_err = np.abs(test_vals - bt_preds)
        mae = float(np.mean(abs_err))
        denom = float(np.sum(np.abs(test_vals)))
        wape = float(np.sum(abs_err) / denom * 100.0) if denom > 0 else None
    else:
        backtest_df = pd.DataFrame(columns=["tanggal", "aktual", "prediksi"])

    # Fit on full history for future horizon
    future_preds = _predict_array(values, horizon, method)
    last_date = pd.Timestamp(df["tanggal"].iloc[-1])
    future_dates = pd.date_range(last_date + pd.Timedelta(days=1), periods=horizon, freq="D")
    future_df = pd.DataFrame({"tanggal": future_dates, "prediksi": future_preds})

    notes: list[str] = []
    if n < 60:
        notes.append(
            f"Riwayat baru {n} hari (< 60 hari), sehingga belum cukup untuk menangkap pola musiman tahunan/bulanan."
        )
    if n < holdout_days + 3:
        notes.append(
            f"Riwayat terlalu pendek ({n} hari) untuk backtest hold-out {holdout_days} hari."
        )

    return ForecastOutput(
        method=method,
        horizon=horizon,
        holdout_days=holdout_days,
        history_days_count=n,
        source_label=source_label,
        history_df=history_df,
        backtest_df=backtest_df,
        future_df=future_df,
        mae=mae,
        wape=wape,
        note=" ".join(notes) if notes else "Riwayat cukup untuk evaluasi backtest.",
    )


def compare_methods(
    daily_df: pd.DataFrame,
    horizon: int = 14,
    holdout_days: int = 7,
) -> pd.DataFrame:
    """Compare MAE and WAPE across all 3 forecasting methods."""
    rows: list[dict[str, Any]] = []
    for method_key, label in METHOD_LABELS.items():
        res = run_forecast(daily_df, method=method_key, horizon=horizon, holdout_days=holdout_days)
        rows.append(
            {
                "method_key": method_key,
                "Metode": label,
                "MAE": None if res.mae is None else round(res.mae, 2),
                "WAPE (%)": None if res.wape is None else round(res.wape, 2),
                "Total Prediksi": round(float(res.future_df["prediksi"].sum()), 2)
                if not res.future_df.empty
                else 0.0,
            }
        )
    return pd.DataFrame(rows)
