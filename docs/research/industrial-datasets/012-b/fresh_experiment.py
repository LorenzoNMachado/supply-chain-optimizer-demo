
"""Run the frozen one-day development study; only official train is read."""

import argparse
from collections import Counter
import csv
import ctypes
import hashlib
import json
from pathlib import Path
import platform
import time

import lightgbm as lgb
import numpy as np
import polars as pl
import scipy

from fresh_acquire import PROTOCOL as P, training_source, write_json
from fresh_features import (
    ATTR, AWARE, BASE, DAY, FIRST, KEYS, SALE, STAT, STOCK, TRAIN_LAST, VALID_FIRST, VALID_LAST,
    features, metrics, normalized_quantiles, select_pairs,
)


def prepare(path):
    frame = (pl.scan_parquet(path).select(*KEYS, *ATTR, DAY, SALE, STOCK, "hours_sale")
             .with_columns(pl.col(DAY).str.to_date()).filter(pl.col(DAY).is_between(FIRST, VALID_LAST)))
    cohort = select_pairs(frame).collect()
    # Descriptors for forecasting are taken from training and frozen across the validation dates.
    descriptors = (frame.filter(pl.col(DAY) <= TRAIN_LAST).drop(SALE, STOCK, DAY, "hours_sale")
                   .unique().join(cohort.lazy().select(KEYS), on=KEYS))
    if descriptors.select(pl.len()).collect().item() != cohort.height:
        raise ValueError("Training descriptors vary within a selected series")
    product_bands = (cohort.group_by("product_id").agg(pl.col("pretest_sales").mean())
                     .with_columns(pl.col("pretest_sales").qcut(
                         [0.25, 0.75], labels=["low", "middle", "high"], allow_duplicates=True)
                         .cast(pl.String).alias("product_band")).drop("pretest_sales"))
    cohort = cohort.join(product_bands, on="product_id")
    subset = (frame.drop(ATTR).join(cohort.lazy(), on=KEYS).join(descriptors, on=KEYS).collect())
    numeric = subset.select(SALE, STOCK)
    if numeric.null_count().row(0) != (0, 0) or subset.select(
        (~pl.col(SALE).is_finite() | (pl.col(SALE) < 0) | ~pl.col(STOCK).is_between(0, 16)).any()
    ).item():
        raise ValueError("Invalid sale or stock data on development cohort")
    return cohort, features(subset).drop_nulls(BASE + AWARE + STAT)


def tree_fit(train, val, names, budget_end):
    target = train.get_column(SALE).to_numpy()
    x = train.select(names).to_numpy()
    prediction_x = val.select(names).to_numpy()
    categories = [name for name in (*KEYS, *ATTR) if name in names]
    data = lgb.Dataset(x, label=target, feature_name=names, categorical_feature=categories)
    pred, timings = [], []

    def deadline(_):
        if time.perf_counter() > budget_end:
            raise TimeoutError("Frozen model budget exhausted")

    for q in P["quantiles"]:
        started = time.perf_counter()
        model = lgb.train(
            {"objective": "quantile", "alpha": q, "learning_rate": P["learning_rate"],
             "num_leaves": P["leaves"], "min_data_in_leaf": P["min_data_leaf"], "verbosity": -1,
             "seed": P["selection_seed"], "num_threads": P["threads"], "deterministic": True,
             "force_col_wise": True},
            data, num_boost_round=P["trees"], callbacks=[deadline],
        )
        timings.append(round(time.perf_counter() - started, 3))
        pred.append(model.predict(prediction_x, num_threads=P["threads"]))
    array = np.column_stack(pred)
    raw_crossing = float(np.mean(np.any(np.diff(array, axis=1) < 0, axis=1)))
    return normalized_quantiles(array), {"train_n": len(target), "fit_seconds": timings,
                                          "raw_crossing_fraction": raw_crossing}


def censored_probe(train, val):
    actual = "full_hours_sales"
    early = "early_hours_sales"

    def available_hours(frame):
        return (frame.filter(pl.col(STOCK) == 0).with_columns(
            pl.col("hours_sale").list.slice(6, 16).list.sum().alias(actual),
            pl.col("hours_sale").list.slice(6, 12).list.sum().alias(early),
        ))

    past = available_hours(train)
    observed = available_hours(val)
    global_share = past.get_column(early).sum() / past.get_column(actual).sum()
    shares = (past.group_by("first_category_id").agg((pl.col(early).sum() / pl.col(actual).sum()).alias("share"))
              .with_columns(pl.when(pl.col("share").is_finite() & (pl.col("share") > 0))
                            .then(pl.col("share")).otherwise(global_share).alias("share")))
    scored = observed.join(shares, on="first_category_id", how="left").with_columns(
        pl.col("share").fill_null(global_share))
    truth = scored.get_column(actual).to_numpy()
    partial = scored.get_column(early).to_numpy()
    estimate = partial / scored.get_column("share").to_numpy()
    return {
        "frozen_mask_hours": "18:00-21:59",
        "global_train_share": global_share,
        "validation_n": len(truth),
        "validation_actual_normalized_total": float(truth.sum()),
        "partial_mae": float(np.abs(partial - truth).mean()),
        "estimate_mae": float(np.abs(estimate - truth).mean()),
        "partial_wape_pct": float(100 * np.abs(partial - truth).sum() / truth.sum()),
        "estimate_wape_pct": float(100 * np.abs(estimate - truth).sum() / truth.sum()),
    }


def segment_metrics(val, predictions):
    actual = val.get_column(SALE).to_numpy()
    available = val.get_column(STOCK).to_numpy() == 0
    cohorts = {"all": np.ones(len(actual), dtype=bool), "available": available, "censored": ~available}
    masks = dict(cohorts)
    for name in ("exposure_band", "product_band", "first_category_id"):
        values = val.get_column(name).to_numpy()
        for value in sorted(set(values)):
            masks[f"{name}:{value}"] = values == value
            masks[f"available/{name}:{value}"] = (values == value) & available
    return {
        name: {model: metrics(actual[mask], pred[mask]) for model, pred in predictions.items()}
        for name, mask in masks.items()
    }


def product_metrics(path, val, predictions):
    ids = val.get_column("product_id").to_numpy()
    y = val.get_column(SALE).to_numpy()
    in_stock = val.get_column(STOCK).to_numpy() == 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["anonymous_product", "cohort", "model", "n", "actual_sum", "mae", "wape_pct",
                         "bias_pct", "p10_loss", "p50_loss", "p90_loss", "coverage", "width"])
        for pid in sorted(set(ids)):
            for label, cohort in (("all", ids == pid), ("available", (ids == pid) & in_stock)):
                if np.count_nonzero(cohort) < 20:
                    continue
                for model, pred in predictions.items():
                    report = metrics(y[cohort], pred[cohort])
                    writer.writerow([pid, label, model, report["n"], report["actual_sum"],
                                     report["mae"], report["wape_pct"], report["bias_pct"], *report["pinball"],
                                     report["coverage"], report["width"]])


def peak_working_set_mib():
    if platform.system() == "Windows":
        from ctypes import wintypes

        size = ctypes.c_size_t
        fields = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)]
        fields += [(name, size) for name in ("peak", "working", "pool_peak_paged", "pool_paged",
                                            "pool_peak_nonpaged", "pool_nonpaged", "pagefile", "peak_pagefile")]

        class Counters(ctypes.Structure):
            _fields_ = fields

        counts = Counters(cb=ctypes.sizeof(Counters))
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        counters_fn = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        counters_fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if counters_fn(kernel.GetCurrentProcess(), ctypes.byref(counts), counts.cb):
            return round(counts.peak / (1 << 20), 2)
        return None
    import resource
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / ((1 << 20) if platform.system() == "Darwin" else 1024), 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--product-output", type=Path, help="Optional aggregate CSV for cohorts of at least 20 rows")
    args = parser.parse_args()
    started = time.perf_counter()
    cohort, panel = prepare(training_source())
    train = panel.filter(pl.col(DAY) <= TRAIN_LAST)
    val = panel.filter(pl.col(DAY).is_between(VALID_FIRST, VALID_LAST))
    available_train = train.filter(pl.col(STOCK) == 0)
    train_actual = train.get_column(SALE).to_numpy()
    preds, fit_stats = {}, {}
    for baseline in STAT:
        raw = val.get_column(baseline).to_numpy()
        errors = train_actual - train.get_column(baseline).to_numpy()
        preds[baseline] = normalized_quantiles(raw[:, None] + np.quantile(errors, P["quantiles"]))
    tree_start = time.perf_counter()
    deadline = tree_start + P["max_training_seconds"]
    for name, data, cols in (("lgb_sales", train, BASE), ("lgb_sales_stock_history", train, AWARE),
                             ("lgb_available_labels", available_train, AWARE)):
        preds[name], fit_stats[name] = tree_fit(data, val, cols, deadline)
    digest = hashlib.sha256(cohort.sort(KEYS).select(KEYS).write_csv().encode()).hexdigest()
    scope = {
        "series": cohort.height, "stores": cohort.get_column("store_id").n_unique(),
        "products": cohort.get_column("product_id").n_unique(),
        "cities": cohort.get_column("selection_city").n_unique(),
        "strata": cohort.select("selection_city", "exposure_band").unique().height,
        "series_by_exposure": dict(sorted(Counter(cohort.get_column("exposure_band")).items())),
        "cohort_sha256": digest, "training_rows": train.height,
        "available_training_rows": available_train.height, "validation_rows": val.height,
        "missing_validation_rows": cohort.height * ((VALID_LAST - VALID_FIRST).days + 1) - val.height,
    }
    result = {
        "canonical_protocol_sha256": hashlib.sha256(
            json.dumps(P, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "official_eval_payload_read": False,
        "versions": {"python": platform.python_version(), "os": platform.system(), "numpy": np.__version__,
                     "scipy": scipy.__version__, "lightgbm": lgb.__version__, "polars": pl.__version__},
        "scope": scope, "fit": fit_stats, "results": segment_metrics(val, preds),
        "artificial_censoring": censored_probe(train, val),
        "resources": {"threads": P["threads"], "fit_envelope_seconds": round(time.perf_counter() - tree_start, 3),
                      "wall_seconds": round(time.perf_counter() - started, 3),
                      "peak_working_set_mib": peak_working_set_mib()},
    }
    write_json(args.output, result)
    if args.product_output:
        product_metrics(args.product_output, val, preds)
    print(json.dumps({"scope": scope, "resources": result["resources"], "fit": fit_stats}, indent=2))


if __name__ == "__main__":
    main()
