"""Reconcile frozen retail evidence without importing the experiment or fitting code."""

from datetime import date, timedelta
from hashlib import sha256
import json
from math import fsum, isclose, isfinite
from pathlib import Path

from industrial_evidence import STUDY, pinned, require

ARCHIVE = "0b60328d048413d3d95ccfb344247bcb580a42250ac98455066c5134b761e72a"
SCORE = "2d693f61315156c70cdca0afac2157dfacc6abc00d3e4516903c78f7d00ce753"
EXECUTOR = "994eaca8fa3deeace3603d5faed93be4e16f8692"
RUN = "2de1c94e90ea548eccf9e7103ec7088dcb208f9cacd3ede65193f72e504caf7a"
PROTOCOL = "1ddafdae4e8799e797d5c3b8de300187c994d14f2be0b6a84c039f975c8e9ac7"
METHODS = ("lag7", "mean7", "ses", "lgb_sales", "lgb_sales_stock_history", "lgb_available_labels")
COHORTS = ("all", "available", "censored_sales")
VARIANTS = ("raw", "calibrated")
FIT = dict(lgb_sales=2_750_000, lgb_sales_stock_history=2_750_000, lgb_available_labels=1_570_003)


def digest(value):
    return sha256((json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()).hexdigest()


def equal(actual, expected, path="evidence"):
    """Compare independent floating summations, keeping exact identity and count types."""
    if isinstance(expected, dict):
        require(isinstance(actual, dict) and actual.keys() == expected.keys(), f"Unexpected fields at {path}")
        for key in expected:
            equal(actual[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        require(isinstance(actual, list) and len(actual) == len(expected), f"Unexpected length at {path}")
        for i, (a, b) in enumerate(zip(actual, expected, strict=True)):
            equal(a, b, f"{path}.{i}")
    elif isinstance(expected, float):
        require(type(actual) in (int, float) and isclose(actual, expected, rel_tol=2e-12, abs_tol=1e-10),
                f"Numerical evidence differs at {path}")
    else:
        require(type(actual) is type(expected) and actual == expected, f"Evidence differs at {path}")


def protocol():
    result = json.loads((STUDY / "012-b/final-protocol.json").read_bytes())
    require(digest(result) == PROTOCOL, "Official protocol digest is incompatible")
    return result


def expected_identity(p):
    return dict(commit=EXECUTOR, protocol_sha256_canonical=PROTOCOL, source_revision=p["source_revision"],
                cohort_sha256=p["cohort_sha256"], offsets_sha256_lf=p["locked_offsets_source_sha256_lf"],
                train_sha256=p["train_sha256"], eval_sha256=p["sealed_eval_sha256"], platform="Windows",
                versions=dict(python="3.13.7", numpy="2.5.5", lightgbm="4.7.0", polars="2.2.0"))


def chronology(p):
    start = date.fromisoformat(p["evaluation_first"])
    end = date.fromisoformat(p["evaluation_last"])
    return [((day - timedelta(days=1)).isoformat(), day.isoformat())
            for day in (start + timedelta(days=i) for i in range((end - start).days + 1))]


def scoring(n, den, sums):
    return dict(n=n, actual_sum=den, mae=sums[0] / n, bias=sums[1] / n, coverage=sums[2] / n,
                width=sums[3] / n, pinball=[v / n for v in sums[4:]],
                wape_pct=100 * sums[0] / den if den else None, bias_pct=100 * sums[1] / den if den else None)


def sums(row):
    return [row["n"] * v for v in (row["mae"], row["bias"], row["coverage"], row["width"], *row["pinball"])]


def reconcile(archive, p):
    """Validate the sealed export from daily sufficient statistics, independent of its scorer."""
    equal(archive["identity"], expected_identity(p), "execution identity")
    require(archive["evidence_domain"] == "DINGDONG-FRESHRETAILNET" and archive["run"] == RUN
            and archive["local_canonical_result_sha256"] == SCORE, "Official run identity differs")
    equal(archive["preflight_fit_rows"], FIT, "fit samples")
    result = archive["scores"]
    ledger = result["days"]
    equal([(r["origin"] + "/" + r["target"]) for r in ledger], ["/".join(x) for x in chronology(p)], "origins")
    parent = p["train_sha256"]
    seals = set()
    for row in ledger:
        equal(row["previous_observation_seal_sha256"], parent, "linked origin")
        for field in ("forecast_seal_sha256", "observation_seal_sha256"):
            token = row[field]
            require(isinstance(token, str) and len(token) == 64 and all(c in "0123456789abcdef" for c in token)
                    and token not in seals, "Invalid or repeated seal")
            seals.add(token)
        parent = row["observation_seal_sha256"]
        for field in ("planned", "issued_all_methods", "released_keys", "observed_sales_targets", "observed_stock_targets"):
            equal(row[field], p["cohort_size"], field)
        equal(row["issued_by_method"], dict.fromkeys(METHODS, p["cohort_size"]), "method issuance")
        counts = row["cohorts"]
        require(set(counts) == set(COHORTS) and set(row["metrics"]) == set(COHORTS), "Wrong scoring cohorts")
        equal(counts["all"]["scored"], p["cohort_size"], "common scoring count")
        equal(row["observed_sales_sum_all_present"], counts["all"]["observed_sales_sum"], "common sales denominator")
        for field in ("scored", "observed_sales_sum"):
            equal(counts["all"][field], sum(counts[c][field] for c in COHORTS[1:]), f"cohort split {field}")
        for cohort in COHORTS:
            n, den = (counts[cohort][k] for k in ("scored", "observed_sales_sum"))
            require(type(n) is int and n > 0 and isfinite(den) and den > 0, "Invalid cohort exposure")
            models = row["metrics"][cohort]
            require(set(models) == set(METHODS), "Daily method set differs from lock")
            for method, variants in models.items():
                require(set(variants) == set(VARIANTS), "Incorrect interval variants")
                raw = variants["raw"]
                for key, metrics in variants.items():
                    values = sums(metrics)
                    require(all(isfinite(x) for x in values) and 0 <= values[2] <= n
                            and abs(values[1]) <= values[0] and min(values[3:]) >= 0, "Invalid interval/error statistics")
                    equal(metrics, scoring(n, den, values), f"{row['target']}.{cohort}.{method}.{key}")
                    for f in ("wape_pct", "mae", "bias", "bias_pct"):
                        equal(metrics[f], raw[f], f"unchanged calibrated median {f}")
                    equal(metrics["pinball"][1], raw["pinball"][1], "unchanged calibrated median pinball")
    equal(archive["end_observation_seal_sha256"], parent, "final origin seal")

    pooled, criteria, combined = {}, {}, {}
    for cohort in COHORTS:
        n = sum(d["cohorts"][cohort]["scored"] for d in ledger)
        den = fsum(d["cohorts"][cohort]["observed_sales_sum"] for d in ledger)
        combined[cohort] = dict(scored=n, observed_sales_sum=den)
        pooled[cohort] = {m: {v: scoring(n, den, [fsum(x) for x in zip(*(
            sums(d["metrics"][cohort][m][v]) for d in ledger), strict=True)]) for v in VARIANTS} for m in METHODS}
        criteria[cohort] = {}
        for m, block in pooled[cohort].items():
            raw, cal = (block[v] for v in VARIANTS)
            gain = abs(raw["coverage"] - .8) - abs(cal["coverage"] - .8)
            criteria[cohort][m] = (gain >= p["interval_min_coverage_distance_improvement"]
                                   and cal["width"] <= raw["width"] * p["interval_max_relative_width"]
                                   and (cal["pinball"][0]+cal["pinball"][2]) <=
                                   (raw["pinball"][0]+raw["pinball"][2]) * p["interval_max_relative_pinball"])
    equal(result["cohorts"], combined, "pooled denominators")
    equal(result["metrics"], pooled, "pooled metrics")
    equal(result["interval_criteria"], criteria, "calibration criteria")

    def contrast(models):
        return models["lgb_sales"]["raw"]["wape_pct"] - models["lgb_sales_stock_history"]["raw"]["wape_pct"]

    delta = contrast(pooled["all"])
    daily = [contrast(d["metrics"]["all"]) for d in ledger]
    paired = combined["all"]["scored"] / sum(d["planned"] for d in ledger)
    decisions = [(name, direction) for name, direction in (("positive", 1), ("negative", -1))
                 if paired >= p["min_common_coverage"] and delta * direction >= p["primary_min_wape_pp"]
                 and sum(x * direction > 0 for x in daily) >= p["primary_daily_directions"]]
    decision = decisions[0][0] if decisions else "inconclusive"
    equal(result["primary_wape_improvement_pp"], delta, "matched effect")
    equal(result["daily_primary_improvements_pp"], daily, "daily matched effects")
    equal(result["decision"], decision, "registered decision")
    equal(result["paired_coverage"], paired, "paired coverage")
    return sum(x > 0 for x in daily)


def audit_seals(run, archive, p):
    """Decode only existing private sealed arrays and reconstruct every official metric."""
    import numpy as np

    original = json.loads(pinned(run / "scores.json", SCORE))
    equal(original, {k: archive[k] for k in original}, "sealed canonical result")
    gate_bytes = pinned(run / "preflight/gate.json", RUN, text=False)
    gate = json.loads(gate_bytes)
    equal(gate["identity"], expected_identity(p), "preflight identity")
    equal(gate["official_outcomes_decoded"], False, "preflight decoding state")
    equal(gate["first_origin_issued"], p["cohort_size"], "preflight issuance")
    equal(gate["models"]["fit_rows"], FIT, "frozen fit counts")
    for name, token in gate["models"]["file_hashes"].items():
        require(Path(name).name == name, "Invalid private artifact name")
        pinned(run / "preflight" / name, token, text=False)
    equal(json.loads((run / "started.json").read_bytes()), dict(run=RUN, identity=gate["identity"]), "run identity")
    calibrator = json.loads(pinned(STUDY.parents[2] / p["locked_offsets_source"], p["locked_offsets_source_sha256_lf"]))
    offsets = np.array([calibrator["week_three_interval_diagnostic"][m]["offsets"] for m in METHODS])
    roster = None
    def sealed(folder, seal, identity, names):
        meta = json.loads(pinned(folder / "metadata.json", seal, text=False))
        equal(meta["identity"], identity, "origin seal identity")
        file = folder / "payload.npz"
        pinned(file, meta["payload_sha256"], text=False)
        with np.load(file, allow_pickle=False) as payload:
            require(len(payload.files) == len(names) and set(payload.files) == set(names), "Unexpected sealed arrays")
            return {k: payload[k] for k in names}

    for row in archive["scores"]["days"]:
        target = row["target"]
        equal(json.loads((run / f"{target}-ledger.json").read_bytes()), row, "sealed daily ledger")
        identity = dict(run=RUN, origin=row["origin"], target=target, methods=list(METHODS),
                        parent=row["previous_observation_seal_sha256"])
        predictions = sealed(run / f"{target}-forecast", row["forecast_seal_sha256"],
                             identity, ("keys", "raw", "calibrated"))
        observations = sealed(run / f"{target}-released", row["observation_seal_sha256"],
                              identity | {"forecast_seal": row["forecast_seal_sha256"]},
                              ("keys", "y", "stock", "present"))
        n = p["cohort_size"]
        if roster is None:
            roster = predictions["keys"]
            require(roster.shape == (n, 2) and roster.dtype == np.int64, "Unexpected roster tensor")
            pairs = list(map(tuple, roster.tolist()))
            require(pairs == sorted(set(pairs)), "Noncanonical roster order")
            key_digest = sha256(("store_id,product_id\n" + "".join(f"{s},{v}\n" for s, v in pairs)).encode()).hexdigest()
            equal(key_digest, p["cohort_sha256"], "reconstructed frozen roster")
        require(all(frame["keys"].dtype == np.int64 and np.array_equal(frame["keys"], roster)
                    for frame in (predictions, observations)), "Forecast and target keys disagree")
        y, stock, seen = (observations[k] for k in ("y", "stock", "present"))
        require(all(a.shape == (n,) for a in (y, stock, seen)) and y.dtype == stock.dtype == np.float64
                and seen.dtype == np.bool_ and seen.all() and np.isfinite(y).all() and min(y) >= 0
                and np.isfinite(stock).all() and min(stock) >= 0 and max(stock) <= 16
                and np.all(stock == np.floor(stock)), "Malformed or incomplete sealed observations")
        raw, adjusted = (predictions[k] for k in VARIANTS)
        require(raw.dtype == adjusted.dtype == np.float64 and raw.shape == (len(METHODS), n, 3)
                and np.isfinite(raw).all() and np.all(raw >= 0) and np.all(np.diff(raw, axis=2) >= 0),
                "Malformed or incomplete prediction array")
        reconstructed = raw.copy()
        reconstructed[:, :, 0] = np.clip(raw[:, :, 0] + offsets[:, 0, None], 0, raw[:, :, 1])
        reconstructed[:, :, 2] = np.maximum(raw[:, :, 2] + offsets[:, 1, None], raw[:, :, 1])
        require(np.array_equal(adjusted, reconstructed), "Calibrated forecasts differ from the locked offsets")
        for cohort, mask in zip(COHORTS, (seen, stock == 0, stock > 0), strict=True):
            labels = y[mask]
            count, den = len(labels), float(labels.sum())
            equal(row["cohorts"][cohort], dict(scored=count, observed_sales_sum=den), "independent outcome total")
            for index, m in enumerate(METHODS):
                for v, data in zip(VARIANTS, (raw, adjusted), strict=True):
                    lo, mid, hi = data[index, mask, :].T
                    err = mid - labels
                    residual = labels[:, None] - data[index, mask, :]
                    q = np.array(p["quantiles"])
                    pin = np.where(residual >= 0, q * residual, (q - 1) * residual).sum(axis=0)
                    suff = [float(a) for a in (np.abs(err).sum(), err.sum(), ((lo <= labels) & (labels <= hi)).sum(),
                                               (hi - lo).sum(), *pin)]
                    equal(row["metrics"][cohort][m][v], scoring(count, den, suff), "independent sealed metrics")


def projection(run=None):
    p = protocol()
    archive = json.loads(pinned(STUDY / "013-b/freshretailnet-official.json", ARCHIVE))
    favorable = reconcile(archive, p)
    if run is not None:
        audit_seals(run, archive, p)
    scores = archive["scores"]
    daily = [{k: d[k] for k in ("origin", "target", "planned", "issued_all_methods", "observed_sales_targets", "cohorts")}
             | {"wape": {m: d["metrics"]["all"][m]["raw"]["wape_pct"] for m in METHODS}} for d in scores["days"]]
    timeline = {k: p[k] for k in ("first", "fit_last", "calibration_first", "calibration_last",
                                  "calibration_diagnostic_first", "calibration_diagnostic_last",
                                  "evaluation_first", "evaluation_last")}
    return dict(schema=1, domain=archive["evidence_domain"], source_revision=p["source_revision"], executor=EXECUTOR,
                protocol_sha256=PROTOCOL, score_sha256=SCORE, source_partition_sha256={"train": p["train_sha256"],
                "evaluation": p["sealed_eval_sha256"]}, cohort_sha256=p["cohort_sha256"], calibration_sha256=p["locked_offsets_source_sha256_lf"],
                series=p["cohort_size"], fit_rows=FIT, timeline=timeline, methods=list(METHODS), daily=daily,
                result={k: scores[k] for k in ("cohorts", "metrics", "interval_criteria", "paired_coverage",
                                                "daily_primary_improvements_pp", "primary_wape_improvement_pp", "decision")},
                favorable_days=favorable)
