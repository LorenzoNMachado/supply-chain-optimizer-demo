
"""Run full-cohort scaling and interval diagnostics using official train only.

This module has no official evaluation reader, mode, or command-line argument.
"""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
from time import perf_counter

import lightgbm as lgb
import numpy as np
import polars as pl

from fresh_acquire import training_source, write_json
from fresh_experiment import peak_working_set_mib
from fresh_features import AWARE, BASE, DAY, KEYS, SALE, STAT, STOCK, features
from independent_development import score_independent

P = json.loads(Path(__file__).with_name("final-protocol.json").read_bytes())
Q = P["quantiles"]
FIT_END = date.fromisoformat(P["fit_last"])


def calibrate(actual, intervals):
    """Quantile residual shifts with finite support; median is unadjusted."""
    return [float(np.quantile(actual - intervals[:, i], Q[i])) for i in (0, 2)]


def apply_shifts(intervals, shifts):
    updated = intervals.copy()
    updated[:, 0] = np.clip(intervals[:, 0] + shifts[0], 0, intervals[:, 1])
    updated[:, 2] = np.maximum(intervals[:, 1], intervals[:, 2] + shifts[1])
    return updated


def snapshot(path):
    att = ["city_id", "first_category_id"]
    source = (pl.scan_parquet(path).select(*KEYS, *att, DAY, SALE, STOCK)
              .with_columns(pl.col(DAY).str.to_date())
              .filter(pl.col(DAY).is_between(date.fromisoformat(P["first"]),
                                             date.fromisoformat(P["calibration_diagnostic_last"]))))
    bad = (~pl.col(SALE).is_finite() | (pl.col(SALE) < 0) | ~pl.col(STOCK).is_between(0, 16)
           | pl.any_horizontal(pl.col(SALE, STOCK, *att).is_null()))
    fit = source.filter(pl.col(DAY) <= FIT_END)
    cohort = (fit.group_by(KEYS).agg(pl.len().alias("row_count"), pl.col(DAY).n_unique().alias("distinct"),
                                  pl.col(SALE).sum().alias("fit_sales"), bad.any().alias("bad"),
                                  pl.struct(att).n_unique().alias("descriptors"),
                                  pl.col(att).first()).filter(
        (pl.col("row_count") == 69) & (pl.col("distinct") == 69) & (pl.col("fit_sales") > 0)
        & ~pl.col("bad") & (pl.col("descriptors") == 1)
    ).select(*KEYS, *att).sort(KEYS).collect())
    panel = source.drop(att).join(cohort.lazy(), on=KEYS).collect()
    if panel.select(bad.any()).item() or panel.height != cohort.height * 90:
        raise ValueError("Development/calibration panel is missing observations or contains invalid data")
    return cohort, features(panel).drop_nulls(AWARE + STAT)


def bounded_fit(matrix, label, targets, columns, deadline):
    dataset = lgb.Dataset(matrix, label=label, feature_name=columns, categorical_feature=columns[:4])
    pred, elapsed, memory = [], [], []

    def budget(_):
        if perf_counter() > deadline:
            raise TimeoutError("Pre-registered fitting budget exceeded")

    for alpha in Q:
        started = perf_counter()
        model = lgb.train(dict(objective="quantile", alpha=alpha, learning_rate=P["learning_rate"],
                               num_leaves=P["num_leaves"], min_data_in_leaf=P["min_data_in_leaf"],
                               verbosity=-1, seed=P["seed"], num_threads=P["threads"],
                               deterministic=P["deterministic"], force_col_wise=P["force_col_wise"]),
                          dataset, num_boost_round=P["rounds"], callbacks=[budget])
        pred.append(model.predict(targets, num_threads=P["threads"]))
        elapsed.append(round(perf_counter() - started, 3))
        used = peak_working_set_mib()
        memory.append(used)
        if used is not None and used > P["max_working_set_mib"]:
            raise MemoryError("Full-cohort fitting exceeded the recorded memory budget")
    array = np.column_stack(pred)
    return array, elapsed, memory


def diagnostic():
    started = perf_counter()
    deadline = started + P["max_fit_seconds"]
    path = training_source()
    if P["train_sha256"] != training_source_manifest_hash():
        raise ValueError("Final protocol is incompatible with the train provenance")
    roster, panel = snapshot(path)
    cohort_hash = hashlib.sha256(roster.select(KEYS).write_csv().encode()).hexdigest()
    if (roster.height, cohort_hash) != (P["cohort_size"], P["cohort_sha256"]):
        raise ValueError("The complete pre-holdout roster differs from its lock")
    fit = panel.filter(pl.col(DAY) <= FIT_END)
    hold = panel.filter(pl.col(DAY) > FIT_END)
    del panel
    yfit, yhold = fit[SALE].to_numpy(), hold[SALE].to_numpy()
    available_train, available_hold = fit[STOCK].to_numpy() == 0, hold[STOCK].to_numpy() == 0
    cal_end = np.datetime64(P["calibration_last"])
    cal = hold[DAY].to_numpy() <= cal_end
    arrays, runtime = {}, {}
    for name in STAT:
        residuals = yfit - fit[name].to_numpy()
        arrays[name] = hold[name].to_numpy()[:, None] + np.quantile(residuals, Q)
    for name, cols, use in (("lgb_sales", BASE, np.ones(len(yfit), bool)),
                            ("lgb_sales_stock_history", AWARE, np.ones(len(yfit), bool)),
                            ("lgb_available_labels", AWARE, available_train)):
        x, y, target = fit.select(cols).to_numpy()[use], yfit[use], hold.select(cols).to_numpy()
        arrays[name], elapsed, memory = bounded_fit(x, y, target, cols, deadline)
        runtime[name] = {"rows": len(y), "fit_seconds": elapsed, "peak_mib": memory}
        del x, y, target
    models = {}
    for name, raw in arrays.items():
        prediction = np.sort(np.maximum(raw, 0), axis=1)
        label_cohort = available_hold if name == "lgb_available_labels" else np.ones(len(yhold), bool)
        calibration = cal & label_cohort
        shifts = calibrate(yhold[calibration], prediction[calibration])
        adjusted = apply_shifts(prediction, shifts)
        check = ~cal & label_cohort
        models[name] = {"offsets": shifts, "calibration_rows": int(calibration.sum()),
                        "uncalibrated": score_independent(yhold[check], prediction[check]),
                        "calibrated": score_independent(yhold[check], adjusted[check])}
    return {"cohort_sha256": cohort_hash, "eligible_series": roster.height,
            "planned_official_targets": roster.height * 7, "fit_rows": len(yfit),
            "held_official_train_rows": len(yhold), "official_eval_outcomes_opened": False,
            "seconds": round(perf_counter() - started, 3),
            "peak_working_set_mib": peak_working_set_mib(), "tree_runtime": runtime,
            "week_three_interval_diagnostic": models}


def training_source_manifest_hash():
    from fresh_acquire import PROTOCOL
    return PROTOCOL["official_train_sha256"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = diagnostic()
    write_json(args.output, report)
    print(report["cohort_sha256"], report["eligible_series"], report["fit_rows"],
          report["seconds"], report["peak_working_set_mib"])
