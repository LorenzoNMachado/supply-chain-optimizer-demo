
"""Forecast-before-observation ledger and independently reconstructed scores."""

from contextlib import contextmanager
from datetime import timedelta
import hashlib
import json
from math import isclose
import os
from pathlib import Path
import tempfile

import numpy as np

from fresh_acquire import sha256
from independent_development import score_independent
from locked_scoring import MODELS, interval_decision, primary_decision


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def atomic_file(path, data):
    """An immutable single-file seal; mutating operations hold the run lock."""
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"Immutable record already exists: {path.name}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def exclusive(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if not lock.tell():
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        if os.name == "nt":
            from msvcrt import LK_NBLCK, LK_UNLCK, locking

            locking(lock.fileno(), LK_NBLCK, 1)
        else:
            from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock

            flock(lock, LOCK_EX | LOCK_NB)
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                locking(lock.fileno(), LK_UNLCK, 1)
            else:
                flock(lock, LOCK_UN)


def store_bundle(folder, identity, arrays):
    """Store payload and semantic metadata in one atomically renamed directory."""
    if folder.exists():
        raise ValueError(f"Cannot overwrite sealed {folder.name}")
    with tempfile.TemporaryDirectory(dir=folder.parent) as directory:
        staged = Path(directory) / "sealed"
        staged.mkdir()
        payload = staged / "payload.npz"
        with payload.open("wb") as stream:
            np.savez_compressed(stream, **arrays)
            stream.flush()
            os.fsync(stream.fileno())
        metadata = {"identity": identity, "payload_sha256": sha256(payload)}
        atomic_file(staged / "metadata.json", encode(metadata))
        staged.rename(folder)
    return digest(metadata)


def read_bundle(folder, identity, names):
    file = folder / "payload.npz"
    metadata = json.loads((folder / "metadata.json").read_bytes())
    if set(metadata) != {"identity", "payload_sha256"} or metadata["identity"] != identity:
        raise ValueError(f"Checkpoint does not identify the expected {folder.name}")
    if metadata["payload_sha256"] != sha256(file):
        raise ValueError(f"Checkpoint digest mismatch: {folder.name}")
    with np.load(file, allow_pickle=False) as payload:
        if set(payload.files) != set(names) or len(payload.files) != len(names):
            raise ValueError("Checkpoint array names disagree")
        return {name: payload[name] for name in names}, digest(metadata)


def alignment(keys, roster):
    if keys.dtype != np.dtype("int64") or not np.array_equal(keys, roster):
        raise ValueError("Keys do not match the frozen store-product roster in order")


def rebuild_calibrated(raw, offsets):
    """Reconstruct sealed calibrated bounds independently of the predictor path."""
    result = np.full_like(raw, np.nan)
    for n, method in enumerate(MODELS):
        low, high = offsets[method]
        q10, q50, q90 = raw[n].T
        result[n] = np.stack((np.minimum(np.maximum(q10 + low, 0), q50),
                              q50, np.maximum(q90 + high, q50)), axis=1)
    return result


def check_predictions(arrays, roster, offsets):
    alignment(arrays["keys"], roster)
    raw, calibrated = arrays["raw"], arrays["calibrated"]
    if raw.dtype != np.float64 or calibrated.dtype != np.float64 or raw.shape != (len(MODELS), len(roster), 3):
        raise ValueError("Prediction tensor does not match frozen methods, keys and quantiles")
    all_valid = np.isfinite(raw).all(axis=2)
    whole_missing = np.isnan(raw).all(axis=2)
    if np.any(~all_valid & ~whole_missing) or np.any(all_valid & ((raw[:, :, 0] < 0) |
                                                                (np.diff(raw, axis=2) < 0).any(axis=2))):
        raise ValueError("Malformed raw interval")
    if not np.array_equal(calibrated, rebuild_calibrated(raw, offsets), equal_nan=True):
        raise ValueError("Calibrated interval does not reconstruct from locked offsets")
    return all_valid


def observations(rows, roster):
    """Validate the two target fields separately, including when the other field is absent."""
    index = {tuple(key): index for index, key in enumerate(roster.tolist())}
    y, stock = np.full(len(roster), np.nan), np.full(len(roster), np.nan)
    present = np.zeros(len(roster), dtype=bool)
    for store, product, sale, out in rows:
        if type(store) is not int or type(product) is not int or (store, product) not in index:
            raise ValueError("Unexpected or malformed observation key")
        i = index[store, product]
        if present[i]:
            raise ValueError("Duplicate observation key")
        present[i] = True
        if sale is not None:
            if type(sale) not in (int, float) or not np.isfinite(sale) or sale < 0:
                raise ValueError("Invalid observed sales")
            y[i] = sale
        if out is not None:
            if type(out) is not int or not 0 <= out <= 16:
                raise ValueError("Invalid observed stockout hours")
            stock[i] = out
    return {"keys": roster, "present": present, "y": y, "stock": stock}


def check_outcomes(arrays, roster):
    alignment(arrays["keys"], roster)
    y, stock, present = arrays["y"], arrays["stock"], arrays["present"]
    if (y.dtype != np.float64 or stock.dtype != np.float64 or present.dtype != np.bool_
            or not (y.shape == stock.shape == present.shape == (len(roster),))):
        raise ValueError("Malformed observation tensor")
    if (np.isinf(y).any() or np.isinf(stock).any() or np.any(np.isfinite(y) & (y < 0))
            or np.any(np.isfinite(stock) & ((stock < 0) | (stock > 16) | (stock != np.floor(stock))))
            or np.any(~present & (np.isfinite(y) | np.isfinite(stock)))):
        raise ValueError("Invalid observed sales, stock hours or presence")


def score_block(raw, calibrated, y, stock, ready):
    usable = np.isfinite(y) & np.isfinite(stock) & ready.all(axis=0)
    cohorts = {"all": usable, "available": usable & (stock == 0), "censored_sales": usable & (stock > 0)}
    metrics = {}
    counts = {}
    for label, mask in cohorts.items():
        n = int(mask.sum())
        counts[label] = {"scored": n, "observed_sales_sum": float(y[mask].sum())}
        if not n:
            metrics[label] = {}
            continue
        metrics[label] = {
            m: {version: score_independent(y[mask], pred[i, mask])
                for version, pred in (("raw", raw), ("calibrated", calibrated))}
            for i, m in enumerate(MODELS)
        }
    return counts, metrics


def eval_origin(folder, day, roster, offsets, run_id, parent, predict, release, fault=None):
    """Seal one origin before passing its day to the only observation-release adapter."""
    origin = (day - timedelta(days=1)).isoformat()
    target = day.isoformat()
    envelope = {"run": run_id, "origin": origin, "target": target, "parent": parent, "methods": list(MODELS)}
    pred_path = folder / f"{target}-forecast"
    pred_names = ("keys", "raw", "calibrated")
    prediction = predict(day)
    check_predictions(prediction, roster, offsets)
    if not pred_path.exists():
        store_bundle(pred_path, envelope, prediction)
    recorded, pred_digest = read_bundle(pred_path, envelope, pred_names)
    if any(not np.array_equal(prediction[name], recorded[name], equal_nan=True) for name in pred_names):
        raise ValueError("Sealed prediction differs from frozen causal replay")
    prediction = recorded
    ready = check_predictions(prediction, roster, offsets)
    if fault:
        fault("forecast_sealed", day)
    observation_signature = envelope | {"forecast_seal": pred_digest}
    obs_path = folder / f"{target}-released"
    obs_names = ("keys", "present", "y", "stock")
    if not obs_path.exists():
        seen = observations(release(day), roster)
        check_outcomes(seen, roster)
        store_bundle(obs_path, observation_signature, seen)
    seen, result_digest = read_bundle(obs_path, observation_signature, obs_names)
    check_outcomes(seen, roster)
    counts, scores = score_block(prediction["raw"], prediction["calibrated"], seen["y"], seen["stock"], ready)
    partial = {
        "origin": origin, "target": target, "forecast_seal_sha256": pred_digest,
        "observation_seal_sha256": result_digest, "previous_observation_seal_sha256": parent,
        "planned": len(roster), "issued_all_methods": int(ready.all(axis=0).sum()),
        "issued_by_method": {m: int(row.sum()) for m, row in zip(MODELS, ready, strict=True)},
        "released_keys": int(seen["present"].sum()),
        "observed_sales_targets": int(np.isfinite(seen["y"]).sum()),
        "observed_stock_targets": int(np.isfinite(seen["stock"]).sum()),
        "observed_sales_sum_all_present": float(np.nansum(seen["y"])),
        "cohorts": counts, "metrics": scores,
    }
    atomic_file(folder / f"{target}-ledger.json", encode(partial))
    return partial, prediction, seen


def summarize_days(days, predictions, outcomes):
    """Recompute week-level results from records, then tie all numerators to daily sums."""
    raw = np.concatenate([p["raw"] for p in predictions], axis=1)
    cal = np.concatenate([p["calibrated"] for p in predictions], axis=1)
    y = np.concatenate([o["y"] for o in outcomes])
    stock = np.concatenate([o["stock"] for o in outcomes])
    counts, metrics = score_block(raw, cal, y, stock, np.isfinite(raw).all(axis=2))
    if counts["all"]["scored"] > sum(day["issued_all_methods"] for day in days):
        raise ValueError("Scoring count exceeds issuance")
    checks = {}
    for label, block in metrics.items():
        active = [d for d in days if d["cohorts"][label]["scored"]]
        n = counts[label]["scored"]
        den = counts[label]["observed_sales_sum"]
        if n != sum(d["cohorts"][label]["scored"] for d in active) or not isclose(
                den, sum(d["cohorts"][label]["observed_sales_sum"] for d in active), rel_tol=1e-12, abs_tol=1e-10):
            raise ValueError("Weekly and daily cohort totals disagree")
        checks[label] = {}
        for model, variants in block.items():
            for version, score in variants.items():
                rows = [d["metrics"][label][model][version] for d in active]
                if score["n"] != n or any(r["n"] != d["cohorts"][label]["scored"] for r, d in zip(rows, active)):
                    raise ValueError("Metric and cohort sample sizes disagree")
                if not isclose(score["actual_sum"], den, rel_tol=1e-12, abs_tol=1e-10):
                    raise ValueError("Metric denominator does not reconcile with observed sales")
                for key in ("mae", "bias", "coverage", "width"):
                    weighted = sum(r["n"] * r[key] for r in rows) / n
                    if not isclose(weighted, score[key], rel_tol=1e-12, abs_tol=1e-10):
                        raise ValueError(f"Non-reconciling aggregate {key}")
                for q in range(3):
                    weighted = sum(r["n"] * r["pinball"][q] for r in rows) / n
                    if not isclose(weighted, score["pinball"][q], rel_tol=1e-12, abs_tol=1e-10):
                        raise ValueError("Pinball numerators do not reconcile")
                for percentage, numerator in (("wape_pct", "mae"), ("bias_pct", "bias")):
                    expect = 100 * sum(r["n"] * r[numerator] for r in rows) / den if den else None
                    observed = score[percentage]
                    if ((expect is None) != (observed is None)
                            or expect is not None and not isclose(expect, observed, rel_tol=1e-12, abs_tol=1e-10)):
                        raise ValueError("Percentage metric does not reconcile")
            checks[label][model] = interval_decision(variants["raw"], variants["calibrated"])

    def delta(block):
        if not block or block["lgb_sales"]["raw"]["wape_pct"] is None:
            return None
        return block["lgb_sales"]["raw"]["wape_pct"] - block["lgb_sales_stock_history"]["raw"]["wape_pct"]

    weekly = delta(metrics["all"])
    daily = [delta(d["metrics"]["all"]) for d in days]
    coverage = counts["all"]["scored"] / sum(d["planned"] for d in days)
    return {"days": days, "cohorts": counts, "metrics": metrics, "interval_criteria": checks,
            "paired_coverage": coverage, "primary_wape_improvement_pp": weekly,
            "daily_primary_improvements_pp": daily, "decision": primary_decision(coverage, weekly, daily)}
