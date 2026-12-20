"""Demand forecasting models and rolling-origin evaluation.

Models (daily demand in units):
    naive           ŷ(t+h) = y(t)
    seasonal_naive  ŷ(t+h) = y(t+h-m·k), m = season length (7 = weekly)
    ets             additive Holt-Winters ETS(A,N,A) with period m (TOTAL only)
                    (falls back to simple exponential smoothing if too short)
    croston         Croston (1972) for intermittent SKU demand
    sba             Syntetos-Boylan Approximation: Croston × (1 - α/2)

Evaluation: rolling origin. For each origin T the model is fitted on y[:T]
and forecasts y[T:T+h]. Metrics over all origins:
    MASE = mean over origins of MAE_T / mean(|y_t - y_{t-1}|) on y[:T]
    WAPE = Σ|y - ŷ| / Σ|y|
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

METHOD_LABELS: dict[str, str] = {
    "naive": "Naive",
    "seasonal_naive": "Seasonal naive (mingguan)",
    "ets": "ETS (Holt-Winters aditif)",
    "croston": "Croston",
    "sba": "Croston-SBA",
}


# Cara-cara menebak penjualan. Semua menerima riwayat penjualan harian
# dan mengembalikan tebakan untuk h hari ke depan (tidak pernah minus).
def naive(y: np.ndarray, h: int, m: int = 7, alpha: float = 0.1) -> np.ndarray:
    return np.full(h, float(y[-1]) if len(y) else 0.0)


def seasonal_naive(y: np.ndarray, h: int, m: int = 7, alpha: float = 0.1) -> np.ndarray:
    if len(y) < m:
        return naive(y, h)
    last_season = y[-m:]
    return np.array([last_season[i % m] for i in range(h)], dtype=float)


def _ses(y: np.ndarray, h: int) -> np.ndarray:
    from statsmodels.tsa.holtwinters import SimpleExpSmoothing

    if len(y) < 2 or float(np.std(y)) == 0.0:
        return naive(y, h)
    fit = SimpleExpSmoothing(y, initialization_method="estimated").fit()
    return np.asarray(fit.forecast(h), dtype=float)


def ets(y: np.ndarray, h: int, m: int = 7, alpha: float = 0.1) -> np.ndarray:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            if len(y) >= 2 * m + 2 and float(np.std(y)) > 0.0:
                fit = ExponentialSmoothing(
                    y, trend=None, seasonal="add", seasonal_periods=m, initialization_method="estimated"
                ).fit()
                fc = np.asarray(fit.forecast(h), dtype=float)
            else:
                fc = _ses(y, h)
        except Exception:  # noqa: BLE001 - optimiser failure on degenerate series
            fc = np.full(h, float(np.mean(y)) if len(y) else 0.0)
    return np.where(np.isfinite(fc), fc, 0.0)


def _croston_level(y: np.ndarray, alpha: float) -> float:
    nz = np.flatnonzero(y > 0)
    if nz.size == 0:
        return 0.0
    z = float(y[nz[0]])          # smoothed demand size
    p = float(nz[0] + 1)         # smoothed inter-demand interval
    q = 1
    for t in range(nz[0] + 1, len(y)):
        if y[t] > 0:
            z += alpha * (float(y[t]) - z)
            p += alpha * (q - p)
            q = 1
        else:
            q += 1
    return z / p


def croston(y: np.ndarray, h: int, m: int = 7, alpha: float = 0.1) -> np.ndarray:
    return np.full(h, _croston_level(y, alpha))


def sba(y: np.ndarray, h: int, m: int = 7, alpha: float = 0.1) -> np.ndarray:
    return np.full(h, _croston_level(y, alpha) * (1.0 - alpha / 2.0))


MODELS: dict[str, Callable[..., np.ndarray]] = {
    "naive": naive,
    "seasonal_naive": seasonal_naive,
    "ets": ets,
    "croston": croston,
    "sba": sba,
}


def forecast(y: np.ndarray, method: str, h: int, m: int = 7, alpha: float = 0.1) -> np.ndarray:
    if h <= 0:
        return np.zeros(0)
    y = np.asarray(y, dtype=float)
    if y.size == 0:
        return np.zeros(h)
    return np.maximum(0.0, MODELS[method](y, h, m=m, alpha=alpha))


# Menguji ketepatan tebakan: pura-pura berada di minggu-minggu lalu,
# menebak, lalu dibandingkan dengan penjualan yang benar-benar terjadi.
@dataclass
class EvalResult:
    metrics: pd.DataFrame          # method, mase, wape, mae, n_origins
    last_backtest: dict[str, np.ndarray]  # method -> forecast at the last origin
    last_origin: int | None        # index T of the last origin (train = y[:T])


def rolling_origins(n: int, h: int, n_origins: int, step: int, min_train: int) -> list[int]:
    """Origins T (train = y[:T], test = y[T:T+h]), oldest first."""
    last = n - h
    origins = [last - k * step for k in range(n_origins)]
    return sorted(t for t in origins if t >= min_train)


def mase_scale(train: np.ndarray) -> float:
    return float(np.mean(np.abs(np.diff(train)))) if len(train) > 1 else 0.0


def evaluate(
    y: np.ndarray,
    methods: list[str],
    h: int,
    n_origins: int,
    step: int,
    min_train: int,
    m: int = 7,
    alpha: float = 0.1,
) -> EvalResult:
    y = np.asarray(y, dtype=float)
    origins = rolling_origins(len(y), h, n_origins, step, min_train)
    rows = []
    last_bt: dict[str, np.ndarray] = {}
    for method in methods:
        abs_err_sum = actual_sum = 0.0
        n_points = 0
        mase_vals: list[float] = []
        for t in origins:
            train, test = y[:t], y[t : t + h]
            pred = forecast(train, method, h, m=m, alpha=alpha)
            err = np.abs(test - pred)
            abs_err_sum += float(err.sum())
            actual_sum += float(np.abs(test).sum())
            n_points += len(test)
            scale = mase_scale(train)
            if scale > 0:
                mase_vals.append(float(err.mean()) / scale)
            if t == origins[-1]:
                last_bt[method] = pred
        rows.append(
            {
                "method": method,
                "mase": float(np.mean(mase_vals)) if mase_vals else None,
                "wape": abs_err_sum / actual_sum if actual_sum > 0 else None,
                "mae": abs_err_sum / n_points if n_points else None,
                "n_origins": len(origins),
            }
        )
    return EvalResult(pd.DataFrame(rows), last_bt, origins[-1] if origins else None)


def pick_best(metrics: pd.DataFrame) -> str:
    """Lowest MASE; ties/undefined MASE fall back to WAPE, then to naive."""
    if metrics.empty:
        return "naive"
    df = metrics.copy()
    df["_mase"] = pd.to_numeric(df["mase"], errors="coerce")
    df["_wape"] = pd.to_numeric(df["wape"], errors="coerce")
    if df["_mase"].notna().any():
        return str(df.sort_values(["_mase", "_wape"], na_position="last").iloc[0]["method"])
    if df["_wape"].notna().any():
        return str(df.sort_values("_wape").iloc[0]["method"])
    return "naive"


def to_daily_series(df: pd.DataFrame, end: pd.Timestamp | None = None) -> pd.Series:
    """DataFrame[tanggal, qty] -> contiguous daily Series (missing days = 0)."""
    if df.empty:
        return pd.Series(dtype=float)
    s = df.assign(tanggal=pd.to_datetime(df["tanggal"])).groupby("tanggal")["qty"].sum()
    idx = pd.date_range(s.index.min(), end or s.index.max(), freq="D")
    return s.reindex(idx, fill_value=0.0).astype(float)


# Menjalankan semuanya: total toko + 100 produk terlaris, tebakan 7 hari (satuan pcs).
HORIZON = 7
SEASON = 7
TOP_N = 100
EVAL_KW = dict(n_origins=8, step=7, min_train=28)
METHODS_TOTAL = ["naive", "seasonal_naive", "ets"]
METHODS_SKU = ["naive", "seasonal_naive", "croston", "sba"]


def top_skus(daily: pd.DataFrame, asof: pd.Timestamp, n: int = TOP_N, window: int = 90) -> list[int]:
    recent = daily[pd.to_datetime(daily["tanggal"]) > asof - pd.Timedelta(days=window)]
    qty = recent.groupby("product_id")["qty"].sum()
    return [int(p) for p in qty[qty > 0].sort_values(ascending=False).head(n).index]


def build_forecasts(daily: pd.DataFrame, generated_at) -> tuple[pd.DataFrame, pd.DataFrame]:
    """daily[tanggal, product_id, qty] -> (forecast rows, evaluation rows)."""
    fc_cols = ["series_key", "product_id", "method", "kind", "target_date", "yhat"]
    if daily.empty:
        return pd.DataFrame(columns=fc_cols), pd.DataFrame()
    daily = daily.assign(tanggal=pd.to_datetime(daily["tanggal"]), qty=daily["qty"].clip(lower=0.0))
    asof = daily["tanggal"].max()
    series = [("TOTAL", None, METHODS_TOTAL, to_daily_series(daily[["tanggal", "qty"]], end=asof))]
    for pid in top_skus(daily, asof):
        s = to_daily_series(daily.loc[daily["product_id"] == pid, ["tanggal", "qty"]], end=asof)
        series.append((f"SKU:{pid}", pid, METHODS_SKU, s))

    fc_rows, ev_rows = [], []
    future = pd.date_range(asof + pd.Timedelta(days=1), periods=HORIZON, freq="D")
    for key, pid, methods, s in series:
        y = s.to_numpy()
        res = evaluate(y, methods, h=HORIZON, m=SEASON, **EVAL_KW)
        best = pick_best(res.metrics)
        for rec in res.metrics.to_dict("records"):
            ev_rows.append({**rec, "series_key": key, "product_id": pid, "is_best": rec["method"] == best,
                            "generated_at": generated_at})
        for method in methods:
            for d, v in zip(future, forecast(y, method, HORIZON, m=SEASON)):
                fc_rows.append({"series_key": key, "product_id": pid, "method": method, "kind": "future",
                                "target_date": d, "yhat": float(v)})
            if res.last_origin is not None and method in res.last_backtest:
                t = res.last_origin
                for d, v in zip(s.index[t : t + HORIZON], res.last_backtest[method]):
                    fc_rows.append({"series_key": key, "product_id": pid, "method": method, "kind": "backtest",
                                    "target_date": d, "yhat": float(v)})
    fc = pd.DataFrame(fc_rows, columns=fc_cols)
    fc["product_id"] = fc["product_id"].astype("Int64")
    ev = pd.DataFrame(ev_rows)
    ev["product_id"] = ev["product_id"].astype("Int64")
    return fc, ev
