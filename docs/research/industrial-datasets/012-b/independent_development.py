
"""Replay 012-B with a separate cohort, time-feature and scoring implementation."""

import argparse
from collections import defaultdict
from datetime import date, timedelta
import hashlib
from math import fsum
from pathlib import Path
import json
from time import perf_counter

import lightgbm as lgb
import numpy as np
import polars as pl

from fresh_acquire import RAW, PROTOCOL as P, sha256, write_json

FIRST = date.fromisoformat(P["train_first"])
LAST = date.fromisoformat(P["train_last"])
END = date.fromisoformat(P["validation_last"])
NAMES = ["store_id", "product_id", "city_id", "first_category_id", "weekday", "weekend",
         "lag1", "lag7", "lag14", "mean7", "mean14", "stock_lag1", "stock_lag7", "stock_mean7"]
KEY = ["store_id", "product_id"]
QS = P["quantiles"]


def verified_partition():
    path = RAW / "train.parquet"
    if sha256(path) != P["official_train_sha256"]:
        raise ValueError("Development accepts only the pinned official training file")
    return pl.scan_parquet(path).select(*KEY, "city_id", "first_category_id", "dt", "sale_amount",
                                        "stock_hour6_22_cnt")


def prior_snapshot(scan):
    return (scan.filter(pl.col("dt").is_between(pl.lit(FIRST.isoformat()), pl.lit(LAST.isoformat())))
            .group_by(KEY).agg(
                pl.len().alias("rows"), pl.col("dt").n_unique().alias("days"),
                pl.col("sale_amount").sum().alias("sales"),
                pl.col("stock_hour6_22_cnt").sum().alias("stock"),
                pl.col("city_id").min().alias("city"), pl.col("city_id").n_unique().alias("cities"),
                pl.col("first_category_id").min().alias("category"),
                pl.col("first_category_id").n_unique().alias("categories"),
            ).filter((pl.col("rows") == 76) & (pl.col("days") == 76) & (pl.col("sales") > 0))
            .collect())


def select_roster(prior):
    groups = defaultdict(list)
    # Reuse the published version-pinned Polars hash primitive, not the original selector.
    for store, product, rows, _, _, stock, city, cities, cat, cats, ranking in (
        prior.with_columns(pl.struct(KEY).hash(seed=P["selection_seed"]).alias("hash")).iter_rows()
    ):
        if cities != 1 or cats != 1:
            raise ValueError("Unstable past-only descriptors")
        rate = stock / (16 * rows)
        band = 0 if rate <= .05 else 1 if rate <= .15 else 2
        groups[city, band].append((ranking, store, product, cat))
    roster = {}
    for (city, _), pairs in groups.items():
        for _, store, product, cat in sorted(pairs)[:P["per_city_exposure_cap"]]:
            roster[store, product] = (city, cat)
    return roster


def assemble(scan, roster):
    data = scan.join(pl.DataFrame(sorted(roster), schema=KEY, orient="row").lazy(), on=KEY)
    data = data.sort(*KEY, "dt").collect()
    start_dt = date.fromisoformat(data[0, "dt"])
    days = (END - FIRST).days + 1
    if start_dt != FIRST or data.height != days * len(roster):
        raise ValueError("Panel coverage changed")
    dummies = [(FIRST + timedelta(days=i)).isoformat() for i in range(days)]
    expected_dates = np.tile(dummies, len(roster))
    if not np.all(data["dt"].to_numpy() == expected_dates):
        raise ValueError("Expected a consecutive calendar in every series")
    x, stats, y, available, times = [], [], [], [], []
    for block in data.iter_slices(days):
        store, product = block.select(KEY).row(0)
        if block.select(KEY).unique().height != 1:
            raise ValueError("Unexpected daily key layout")
        city, category = roster[store, product]
        q = block["sale_amount"].to_numpy()
        stock = block["stock_hour6_22_cnt"].to_numpy()
        if not np.isfinite(q).all() or np.any(q < 0) or np.any((stock < 0) | (stock > 16)):
            raise ValueError("Unexpected sale or stock value")
        ses = q[0]
        for t in range(1, days):
            if t >= 14:
                origin_target = FIRST + timedelta(days=t)
                weekday = origin_target.isoweekday()
                trailing7 = fsum(q[t-7:t]) / 7
                x.append([store, product, city, category, weekday, int(weekday >= 6),
                          q[t-1], q[t-7], q[t-14], trailing7, fsum(q[t-14:t]) / 14,
                          stock[t-1], stock[t-7], fsum(stock[t-7:t]) / 7])
                stats.append([q[t-7], trailing7, ses])
                y.append(q[t])
                available.append(stock[t] == 0)
                times.append(t)
            ses = .30 * q[t] + .70 * ses
    arrays = tuple(map(np.array, (x, stats, y, available, times)))
    # IEEE summation paths can move repeated values across LightGBM bin ties.
    # Regenerate the library-specific rolling columns in the frozen dtype/order,
    # while keeping the independently constructed lags, date masks and scores.
    baked = (data.with_columns(
        pl.col("sale_amount").shift(1).rolling_mean(7).over(KEY).alias("mean7"),
        pl.col("sale_amount").shift(1).rolling_mean(14).over(KEY).alias("mean14"),
        pl.col("stock_hour6_22_cnt").shift(1).rolling_mean(7).over(KEY).alias("stock_mean7"),
        pl.col("sale_amount").shift(1).ewm_mean(alpha=.30, adjust=False).over(KEY).alias("ses"))
        .filter(pl.col("dt") >= pl.lit((FIRST + timedelta(days=14)).isoformat())))
    aligned_x = arrays[0].copy()
    stable_columns = [9, 10, 13]
    aligned_x[:, stable_columns] = baked.select("mean7", "mean14", "stock_mean7").to_numpy()
    aligned_stat = arrays[1].copy()
    aligned_stat[:, 1:] = baked.select("mean7", "ses").to_numpy()
    return arrays, aligned_x, aligned_stat


def fit_quantiles(train_x, train_y, score_x, width):
    columns = NAMES[:width]
    train = lgb.Dataset(train_x[:, :width], label=train_y, feature_name=columns, categorical_feature=NAMES[:4])
    output = []
    for alpha in QS:
        booster = lgb.train(dict(objective="quantile", alpha=alpha, learning_rate=P["learning_rate"],
                                 num_leaves=P["leaves"], min_data_in_leaf=P["min_data_leaf"], verbosity=-1,
                                 seed=P["selection_seed"], num_threads=P["threads"], deterministic=True,
                                 force_col_wise=True), train, num_boost_round=P["trees"])
        output.append(booster.predict(score_x[:, :width], num_threads=P["threads"]))
    return np.column_stack(output)


def score_independent(y, forecast):
    n = len(y)
    total = fsum(y)
    errors = forecast[:, 1] - y
    absolute = fsum(abs(e) for e in errors)
    losses = [
        fsum(alpha * (a - p) if a >= p else (1 - alpha) * (p - a)
             for a, p in zip(y, forecast[:, j], strict=True)) / n for j, alpha in enumerate(QS)
    ]
    return {"n": n, "actual_sum": total, "mae": absolute / n,
            "wape_pct": 100 * absolute / total if total else None, "bias": fsum(errors) / n,
            "bias_pct": 100 * fsum(errors) / total if total else None, "pinball": losses,
            "coverage": sum(int(lo <= a <= hi) for a, lo, hi in zip(y, forecast[:, 0], forecast[:, 2], strict=True)) / n,
            "width": fsum(hi - lo for lo, hi in zip(forecast[:, 0], forecast[:, 2], strict=True)) / n}


def compare_metrics(results, reference):
    errors = defaultdict(float)
    for group, methods in results.items():
        for method, scores in methods.items():
            for k, observed in scores.items():
                expected = reference[group][method][k]
                if isinstance(expected, list):
                    difference = max(abs(a - b) for a, b in zip(expected, observed, strict=True))
                elif observed is None or expected is None:
                    if observed != expected:
                        raise ValueError("Metric denominator treatment disagrees")
                    continue
                else:
                    difference = abs(expected - observed)
                errors[k] = max(errors[k], difference)
    return dict(errors)


def run():
    start = perf_counter()
    scan = verified_partition()
    eligible = prior_snapshot(scan)
    roster = select_roster(eligible)
    serial = "store_id,product_id\n" + "".join(f"{s},{p}\n" for s, p in sorted(roster))
    digest = hashlib.sha256(serial.encode()).hexdigest()
    (x, stat, y, available, dates), aligned_x, aligned_stat = assemble(scan, roster)
    training = dates <= (LAST - FIRST).days
    validation = ~training
    actual = y[validation]

    def evaluate(fit_x, baselines):
        predictions = {}
        for j, name in enumerate(("lag7", "mean7", "ses")):
            predictions[name] = (baselines[validation, j, None]
                                 + np.quantile(y[training] - baselines[training, j], QS))
        for name, keep, width in (("lgb_sales", training, 11), ("lgb_sales_stock_history", training, 14),
                                  ("lgb_available_labels", training & available, 14)):
            predictions[name] = fit_quantiles(fit_x[keep], y[keep], fit_x[validation], width)
        crossings = {k: float(np.mean(np.any(np.diff(v, axis=1) < 0, axis=1))) for k, v in predictions.items()}
        results = {}
        for scope, mask in (("all", np.ones(len(actual), bool)), ("available", available[validation]),
                            ("censored", ~available[validation])):
            results[scope] = {k: score_independent(actual[mask], np.sort(np.maximum(v[mask], 0), axis=1))
                              for k, v in predictions.items()}
        return results, crossings

    results, raw_crossing = evaluate(aligned_x, aligned_stat)
    alternate, _ = evaluate(x, stat)
    reference = json.loads(Path(__file__).with_name("evidence-ml.json").read_bytes())
    if ((digest, int(training.sum()), int(validation.sum()), int((training & available).sum()))
            != tuple(reference["scope"][k] for k in ("cohort_sha256","training_rows","validation_rows",
                                                     "available_training_rows"))):
        raise ValueError("Locked cohort, training or evaluation counts disagree")
    errors = compare_metrics(results, reference["results"])
    return {"train_digest": P["official_train_sha256"], "cohort_sha256": digest, "cohort_size": len(roster),
            "eligible_before_stratification": eligible.height, "training_rows": int(training.sum()),
            "available_training_rows": int((training & available).sum()), "development_rows": int(validation.sum()),
            "max_absolute_deltas_from_012_b": errors, "raw_crossings": raw_crossing, "results": results,
            "alternate_numeric_reduction_max_deltas": compare_metrics(alternate, reference["results"]),
            "rolling_feature_max_drift": float(np.max(np.abs(aligned_x - x))),
            "official_eval_outcomes_opened": False, "run_seconds": perf_counter() - start}


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--output", type=Path, required=True)
    target = args.parse_args()
    report = run()
    write_json(target.output, report)
    print(report["cohort_sha256"], report["eligible_before_stratification"],
          report["max_absolute_deltas_from_012_b"], report["run_seconds"])
    if any(delta > 1e-8 for delta in report["max_absolute_deltas_from_012_b"].values()):
        raise SystemExit("Pinned numerical replay exceeded absolute tolerance 1e-8")
