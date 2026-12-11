
"""Past-only feature, selection and metric definitions for the frozen pilot."""

from datetime import date

import numpy as np
import polars as pl

from fresh_acquire import PROTOCOL as P

KEYS = ["store_id", "product_id"]
DAY = "dt"
SALE = "sale_amount"
STOCK = "stock_hour6_22_cnt"
ATTR = ["city_id", "first_category_id"]
STAT = ["lag7", "mean7", "ses"]
BASE = [*KEYS, *ATTR, "weekday", "weekend", "lag1", "lag7", "lag14", "mean7", "mean14"]
AWARE = BASE + ["stock_lag1", "stock_lag7", "stock_mean7"]
TRAIN_LAST = date.fromisoformat(P["train_last"])
FIRST = date.fromisoformat(P["train_first"])
VALID_FIRST = date.fromisoformat(P["validation_first"])
VALID_LAST = date.fromisoformat(P["validation_last"])


def exposure_bin():
    lower, upper = P["exposure_thresholds"]
    return (pl.when(pl.col("exposure") <= lower).then(pl.lit("low"))
            .when(pl.col("exposure") <= upper).then(pl.lit("medium"))
            .otherwise(pl.lit("high")).alias("exposure_band"))


def select_pairs(frame):
    joined = (frame.filter(pl.col(DAY).is_between(FIRST, TRAIN_LAST))
              .group_by(KEYS)
              .agg(pl.col("city_id").first().alias("selection_city"), pl.col(DAY).n_unique().alias("days"),
                   pl.len().alias("records"), (pl.col(STOCK).mean() / 16).alias("exposure"),
                   pl.col(SALE).sum().alias("pretest_sales"))
              .filter((pl.col("days") == (TRAIN_LAST - FIRST).days + 1)
                      & (pl.col("days") == pl.col("records")) & (pl.col("pretest_sales") > 0))
              .with_columns(exposure_bin(),
                            pl.struct(KEYS).hash(seed=P["selection_seed"]).alias("rank_hash")))
    return (joined.sort("rank_hash", *KEYS)
            .with_columns(pl.col("rank_hash").cum_count().over("selection_city", "exposure_band").alias("rank"))
            .filter(pl.col("rank") <= P["per_city_exposure_cap"])
            .drop("rank", "rank_hash", "days", "records"))


def features(frame):
    frame = frame.sort(*KEYS, DAY)
    if frame.select(pl.struct([*KEYS, DAY]).is_duplicated().any()).item():
        raise ValueError("Duplicate store-product day")
    if frame.select((pl.col(DAY).diff().over(KEYS).dt.total_days() != 1).fill_null(False).any()).item():
        raise ValueError("Lags require a contiguous calendar")
    prior = pl.col(SALE).shift(1)
    prev_stock = pl.col(STOCK).shift(1)
    return frame.with_columns(
        [pl.col(SALE).shift(n).over(KEYS).alias(f"lag{n}") for n in (1, 7, 14)]
        + [prior.rolling_mean(n).over(KEYS).alias(f"mean{n}") for n in (7, 14)]
        + [prior.ewm_mean(alpha=P["smoothing_alpha"], adjust=False).over(KEYS).alias("ses"),
           prev_stock.over(KEYS).alias("stock_lag1"),
           pl.col(STOCK).shift(7).over(KEYS).alias("stock_lag7"),
           prev_stock.rolling_mean(7).over(KEYS).alias("stock_mean7"),
           pl.col(DAY).dt.weekday().alias("weekday"),
           (pl.col(DAY).dt.weekday() >= 6).alias("weekend")]
    )


def normalized_quantiles(predictions):
    return np.sort(np.maximum(predictions, 0), axis=1)


def metrics(actual, prediction):
    if not len(actual):
        return {"n": 0}
    total = actual.sum()
    residual = prediction[:, 1] - actual
    quantiles = np.array(P["quantiles"])
    under = actual[:, None] - prediction
    pinball = np.maximum(quantiles * under, (quantiles - 1) * under).mean(axis=0)
    return {
        "n": len(actual), "actual_sum": float(total),
        "mae": float(np.mean(np.abs(residual))),
        "wape_pct": float(100 * np.abs(residual).sum() / total) if total > 0 else None,
        "bias": float(np.mean(residual)),
        "bias_pct": float(100 * residual.sum() / total) if total > 0 else None,
        "pinball": pinball.tolist(),
        "coverage": float(np.mean((actual >= prediction[:, 0]) & (actual <= prediction[:, 2]))),
        "width": float(np.mean(prediction[:, 2] - prediction[:, 0])),
    }
