
"""Pure scoring contract for a future authorized seven-day release.

This module accepts already-issued forecast envelopes and aligned observed
outcomes. It has no source paths, download hooks or evaluation entry point.
"""

from datetime import date, timedelta
import hashlib
import json
from pathlib import Path

import numpy as np

from independent_development import score_independent

P = json.loads(Path(__file__).with_name("final-protocol.json").read_bytes())
MODELS = ("lag7", "mean7", "ses", "lgb_sales", "lgb_sales_stock_history", "lgb_available_labels")


def load_locked_offsets():
    repository = Path(__file__).resolve().parents[4]
    path = repository / P["locked_offsets_source"]
    payload = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(payload).hexdigest() != P["locked_offsets_source_sha256_lf"]:
        raise ValueError("Interval calibration artifact differs from its frozen hash")
    diagnostic = json.loads(payload)["week_three_interval_diagnostic"]
    if set(diagnostic) != set(MODELS):
        raise ValueError("Calibrated variants differ from the scoring lock")
    return {method: diagnostic[method]["offsets"] for method in MODELS}


def roster_digest(roster):
    keys = tuple(sorted(roster))
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate roster key")
    return hashlib.sha256(("store_id,product_id\n" + "".join(f"{s},{p}\n" for s, p in keys)).encode()).hexdigest()


def primary_decision(coverage, improvement, daily):
    if (coverage < P["min_common_coverage"] or improvement is None or len(daily) != 7
            or any(value is None for value in daily)):
        return "inconclusive"
    need = P["primary_daily_directions"]
    minimum = P["primary_min_wape_pp"]
    if improvement >= minimum and sum(delta > 0 for delta in daily) >= need:
        return "positive"
    if improvement <= -minimum and sum(delta < 0 for delta in daily) >= need:
        return "negative"
    return "inconclusive"


def interval_decision(raw, adjusted):
    gain = abs(raw["coverage"] - .8) - abs(adjusted["coverage"] - .8)
    old_loss = raw["pinball"][0] + raw["pinball"][2]
    new_loss = adjusted["pinball"][0] + adjusted["pinball"][2]
    return (gain >= P["interval_min_coverage_distance_improvement"]
            and adjusted["width"] <= P["interval_max_relative_width"] * raw["width"]
            and new_loss <= P["interval_max_relative_pinball"] * old_loss)


def score_locked(roster, keys, y, stock, predictions):
    """Score only the frozen 50,000-pair roster against the configured dates."""
    roster = tuple(roster)
    if len(roster) != P["cohort_size"]:
        raise ValueError("Wrong roster size for official evaluation")
    return score_envelopes(roster, keys, y, stock, predictions, P["cohort_sha256"])


def score_envelopes(roster, keys, y, stock, predictions, expected_digest):
    """Use one identical mask for every arm; a missing or unavailable row stays outside all scores."""
    roster = tuple(roster)
    if not roster or roster_digest(roster) != expected_digest:
        raise ValueError("Candidate roster differs from the frozen cohort")
    start = date.fromisoformat(P["evaluation_first"])
    expected_days = tuple(start + timedelta(days=i) for i in range(7))
    if expected_days[-1].isoformat() != P["evaluation_last"]:
        raise ValueError("Locked evaluation window is not seven consecutive days")
    members = set(roster)
    if (len(set(keys)) != len(keys) or
            any((s, p) not in members or day not in expected_days for day, s, p in keys)):
        raise ValueError("Unexpected or duplicate scoring key")
    if set(predictions) != set(MODELS):
        raise ValueError("Exact coverage of frozen estimators is required")
    y, stock = np.asarray(y, dtype=float), np.asarray(stock, dtype=float)
    if not (y.shape == stock.shape == (len(keys),)):
        raise ValueError("Target and stock arrays must be one-dimensional and aligned")
    if np.isinf(y).any() or np.isinf(stock).any():
        raise ValueError("Nonfinite infinity is not a missing observation")
    known = np.isfinite(y) & np.isfinite(stock)
    if np.any(known & ((y < 0) | (stock < 0) | (stock > 16) | (stock % 1 != 0))):
        raise ValueError("Invalid observed outcome")
    for raw, calibrated in predictions.values():
        for interval in (raw, calibrated):
            if interval.shape != (len(keys), 3):
                raise ValueError("Prediction quantiles do not align")
            if np.isinf(interval).any():
                raise ValueError("Nonfinite infinity is not a missing forecast")
            valid = np.isfinite(interval).all(axis=1)
            if np.any(valid & ((interval[:, 0] < 0) | np.any(np.diff(interval, axis=1) < 0, axis=1))):
                raise ValueError("Invalid or crossed submitted interval")
            known &= valid
        has_point = np.isfinite(raw[:, 1]) & np.isfinite(calibrated[:, 1])
        if np.any(has_point & (raw[:, 1] != calibrated[:, 1])):
            raise ValueError("Calibration cannot change the point forecast")
    coverage = float(known.sum()) / (7 * len(members))
    dates = np.array([key[0] for key in keys], dtype="datetime64[D]")
    masks = {"all": known, "available": known & (stock == 0), "censored_sales": known & (stock > 0)}
    output = {}
    for name, pair in predictions.items():
        output[name] = {}
        for label, mask in masks.items():
            if np.any(mask):
                raw, updated = (score_independent(y[mask], v[mask]) for v in pair)
                output[name][label] = {"uncalibrated": raw, "calibrated": updated,
                                       "calibration_criterion_met": interval_decision(raw, updated)}

    def wape_delta(mask):
        if not np.any(mask) or y[mask].sum() == 0:
            return None
        old, new = [score_independent(y[mask], predictions[m][0][mask])["wape_pct"]
                    for m in ("lgb_sales", "lgb_sales_stock_history")]
        return old - new

    weekly = wape_delta(known)
    daily = [wape_delta(known & (dates == np.datetime64(day))) for day in expected_days]
    verdict = primary_decision(coverage, weekly, daily)
    return {"estimates": output, "common_coverage": coverage, "common_n": int(known.sum()),
            "primary_wape_improvement_pp": weekly, "daily_primary_improvements_pp": daily,
            "decision": verdict}
