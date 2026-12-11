
"""Once-only FreshRetailNet evaluation with frozen fitting and per-origin release gates."""

import argparse
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from time import perf_counter

import lightgbm as lgb
import numpy as np
import polars as pl

from final_calibration import P, apply_shifts, snapshot
from fresh_acquire import MANIFEST, ROOT, fresh_paths, sha256, training_source
from fresh_experiment import peak_working_set_mib
from fresh_features import ATTR, AWARE, BASE, DAY, KEYS, SALE, STAT, STOCK, features
from locked_scoring import MODELS, load_locked_offsets, roster_digest
from retail_ledger import atomic_file, digest, encode, eval_origin, exclusive, summarize_days

FOLDER = ROOT / "runs/013-b/official"
FIT = date.fromisoformat(P["fit_last"])
FIRST = date.fromisoformat(P["evaluation_first"])
DAYS = tuple(FIRST + timedelta(days=i) for i in range(7))
STUDY = Path(__file__).resolve().parent
TREE_FEATURES = dict(zip(MODELS[3:], (BASE, AWARE, AWARE), strict=True))
LIVE_BUDGET = 600
PINNED_VERSION = {"python": "3.13.7", "numpy": "2.5.5", "polars": "2.2.0", "lightgbm": "4.7.0"}


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def execution_identity(commit):
    if git("rev-parse", "HEAD") != commit or git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Execute the frozen commit from an unmodified worktree")
    protocol_path = (STUDY / "final-protocol.json").relative_to(ROOT).as_posix()
    if P != json.loads(git("show", f"10c87bc099c54f270c5556191fbd86cd0fe82999:{protocol_path}")):
        raise ValueError("Official statistical protocol differs from 013-A")
    if (P["source_revision"] != MANIFEST["revision"] or DAYS[-1].isoformat() != P["evaluation_last"]
            or int(os.environ.get("POLARS_MAX_THREADS", "0")) != P["threads"]):
        raise ValueError("Source, days or thread budget differs from the frozen protocol")
    versions = {"python": platform.python_version(), "numpy": np.__version__,
                "polars": pl.__version__, "lightgbm": lgb.__version__}
    if versions != PINNED_VERSION:
        raise ValueError(f"Execution environment is outside the lock: {versions}")
    hashes = {e["name"]: e["sha256"] for e in MANIFEST["files"]}
    if (hashes["train.parquet"], hashes["eval.parquet"]) != (P["train_sha256"], P["sealed_eval_sha256"]):
        raise ValueError("Partition hashes differ from 013-A")
    return {"protocol_sha256_canonical": digest(P), "commit": commit, "versions": versions,
            "platform": platform.system(), "source_revision": P["source_revision"],
            "train_sha256": P["train_sha256"], "eval_sha256": P["sealed_eval_sha256"],
            "cohort_sha256": P["cohort_sha256"], "offsets_sha256_lf": P["locked_offsets_source_sha256_lf"]}


def memory_guard():
    value = peak_working_set_mib()
    if value is None or value > P["max_working_set_mib"]:
        raise MemoryError(f"Peak working set unavailable or exceeds frozen budget: {value}")
    return value


def fit_models(path, folder):
    begin = perf_counter()
    deadline = begin + P["max_fit_seconds"]
    roster, panel = snapshot(path)
    identity = roster_digest(roster.select(KEYS).iter_rows())
    if (len(roster), identity) != (P["cohort_size"], P["cohort_sha256"]):
        raise ValueError("The fit-only cohort differs from the frozen roster")
    frame = panel.filter(pl.col(DAY) <= FIT)
    del panel
    if frame.height != 2_750_000 or frame[DAY].max() != FIT:
        raise ValueError("Unexpected fit window or number of fitted observations")
    actual = frame[SALE].to_numpy()
    residuals = {kind: np.quantile(actual - frame[kind].to_numpy(), P["quantiles"]).tolist() for kind in STAT}
    available = frame[STOCK].to_numpy() == 0
    fit_counts = {}
    file_hashes = {}

    def guard(_):
        if perf_counter() >= deadline:
            raise TimeoutError("Frozen fit budget exhausted")

    for model, columns in TREE_FEATURES.items():
        chosen = available if model == "lgb_available_labels" else np.ones(frame.height, bool)
        matrix = frame.select(columns).to_numpy()[chosen]
        labels = actual[chosen]
        fit_counts[model] = len(labels)
        data = lgb.Dataset(matrix, label=labels, feature_name=columns, categorical_feature=columns[:4])
        for i, q in enumerate(P["quantiles"]):
            estimator = lgb.train({
                "objective": "quantile", "alpha": q, "learning_rate": P["learning_rate"],
                "num_leaves": P["num_leaves"], "min_data_in_leaf": P["min_data_in_leaf"],
                "verbosity": -1, "seed": P["seed"], "num_threads": P["threads"],
                "deterministic": P["deterministic"], "force_col_wise": P["force_col_wise"],
            }, data, num_boost_round=P["rounds"], callbacks=[guard])
            model_file = folder / f"{model}-{i}.txt"
            estimator.save_model(str(model_file))
            file_hashes[model_file.name] = sha256(model_file)
            memory_guard()
        del matrix, labels, data, estimator
    if fit_counts["lgb_available_labels"] != 1_570_003:
        raise ValueError("Available-label estimator fit count differs from 013-A")
    desc = folder / "roster.parquet"
    roster.write_parquet(desc)
    file_hashes[desc.name] = sha256(desc)
    return {"residual_quantiles": residuals, "file_hashes": file_hashes, "fit_rows": fit_counts,
            "fit_through": FIT.isoformat(), "fit_elapsed_seconds": round(perf_counter() - begin, 3),
            "fit_peak_working_set_mib": memory_guard()}


def load_models(folder, metadata):
    if metadata["fit_through"] != FIT.isoformat():
        raise ValueError("Preflight training cutoff mismatch")
    expected_files = {"roster.parquet", *(f"{method}-{i}.txt" for method in TREE_FEATURES for i in range(3))}
    if set(metadata["file_hashes"]) != expected_files:
        raise ValueError("The preflight model roster is incomplete")
    for name, checksum in metadata["file_hashes"].items():
        if sha256(folder / name) != checksum:
            raise ValueError(f"Frozen preflight model artifact mismatch: {name}")
    cohort = pl.read_parquet(folder / "roster.parquet")
    if (len(cohort), roster_digest(cohort.select(KEYS).iter_rows())) != (P["cohort_size"], P["cohort_sha256"]):
        raise ValueError("Loaded model cohort does not match planning keys")
    names = list(TREE_FEATURES)
    models = {method: [lgb.Booster(model_file=str(folder / f"{method}-{i}.txt")) for i in range(3)]
              for method in names}
    for method, boosters in models.items():
        if any(model.feature_name() != TREE_FEATURES[method] for model in boosters):
            raise ValueError("Model feature ordering differs from fit contract")
    return cohort, models


def day_features(history, roster, target):
    """Build exactly one day's feature frame with an unobserved placeholder row."""
    prev = target - timedelta(days=1)
    if history[DAY].max() != prev or history[DAY].min() != date.fromisoformat(P["first"]):
        raise ValueError("Only history through the previous day's close is admissible")
    skeleton = roster.select(KEYS).with_columns(pl.lit(target).alias(DAY),
                                                pl.lit(None, dtype=pl.Float64).alias(SALE),
                                                pl.lit(None, dtype=pl.Int32).alias(STOCK))
    panel = pl.concat((history, skeleton)).join(roster, on=KEYS, how="left")
    computed = features(panel)
    prior = pl.all_horizontal(pl.col(SALE).is_not_null(), pl.col(STOCK).is_not_null())
    valid = prior.cast(pl.Int8).shift(1).rolling_min(14).over(KEYS).alias("history_valid")
    return computed.with_columns(valid).filter(pl.col(DAY) == target).sort(KEYS)


class Predictor:
    def __init__(self, train, roster, models, residuals, offsets):
        self.roster, self.models, self.residuals, self.offsets = roster, models, residuals, offsets
        self.keys = roster.select(KEYS).to_numpy().astype(np.int64, copy=False)
        self.history = (pl.scan_parquet(train).select(*KEYS, DAY, SALE, STOCK)
                        .with_columns(pl.col(DAY).str.to_date())
                        .filter(pl.col(DAY) < FIRST).collect())
        if len(self.history) != len(roster) * 90:
            raise ValueError("Pinned history has unexpected coverage")
        memory_guard()

    def forecast(self, day):
        features_now = day_features(self.history, self.roster, day)
        if not np.array_equal(features_now.select(KEYS).to_numpy(), self.keys):
            raise ValueError("Origin feature keys are not aligned")
        ready = (features_now["history_valid"].fill_null(0).to_numpy() == 1)
        matrix = np.full((len(MODELS), len(self.keys), 3), np.nan)
        if ready.any():
            subset = features_now.filter(pl.Series(ready))
            for i, base in enumerate(STAT):
                matrix[i, ready] = subset[base].to_numpy()[:, None] + self.residuals[base]
            for i, (method, columns) in enumerate(TREE_FEATURES.items(), start=len(STAT)):
                x = subset.select(columns).to_numpy()
                matrix[i, ready] = np.column_stack([model.predict(x, num_threads=P["threads"])
                                                    for model in self.models[method]])
            if not np.isfinite(matrix[:, ready]).all():
                raise ValueError("Nonfinite prediction for complete history")
        raw = np.sort(np.maximum(matrix, 0), axis=2)
        adjusted = np.stack([apply_shifts(raw[i], self.offsets[method]) for i, method in enumerate(MODELS)])
        memory_guard()
        return {"keys": self.keys, "raw": raw, "calibrated": adjusted}

    def install(self, day, observations):
        y, out = observations["y"], observations["stock"]
        history = self.roster.select(KEYS).with_columns(
            pl.lit(day).alias(DAY), pl.Series(SALE, y, nan_to_null=True),
            pl.Series(STOCK, out, nan_to_null=True).cast(pl.Int32),
        )
        self.history = pl.concat((self.history, history))


def decoded_day(path, day):
    # Predicate and explicit projection are the only observation ingress. The
    # Parquet codec may unpack a physical page shared by dates. Future rows are
    # never emitted to Python or prediction code.
    rows = (pl.scan_parquet(path).filter(pl.col(DAY) == pl.lit(day.isoformat()))
            .select(*KEYS, SALE, STOCK).collect())
    return rows.iter_rows()


def preflight(folder, identity, train, offsets):
    prepared = folder / "preflight"
    if prepared.exists():
        metadata = json.loads((prepared / "gate.json").read_bytes())
        if metadata["identity"] != identity:
            raise ValueError("An immutable preflight already exists for a different execution identity")
        load_models(prepared, metadata["models"])
        print("Pinned preflight already complete. Official outcomes have not been decoded by this command.")
        return
    test = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(STUDY), "-p", "test_*.py"],
                          cwd=ROOT, check=True, capture_output=True, text=True)
    print(test.stdout + test.stderr)
    with tempfile.TemporaryDirectory(dir=folder) as directory:
        staged = Path(directory) / "preflight"
        staged.mkdir()
        bundle = fit_models(train, staged)
        roster, models = load_models(staged, bundle)
        predictor = Predictor(train, roster, models, bundle["residual_quantiles"], offsets)
        start = perf_counter()
        prediction = predictor.forecast(FIRST)
        from retail_ledger import check_predictions

        ready = check_predictions(prediction, predictor.keys, offsets)
        gate = {"identity": identity, "models": bundle, "tests": "data-free research suite passed",
                "test_output_sha256": hashlib.sha256((test.stdout + test.stderr).encode()).hexdigest(),
                "first_origin_preflight_seconds": round(perf_counter() - start, 3),
                "first_origin_issued": int(ready.all(axis=0).sum()),
                "peak_working_set_mib": memory_guard(), "official_outcomes_decoded": False}
        if gate["first_origin_issued"] != P["cohort_size"]:
            raise ValueError("Preflight did not issue all rows at the first origin")
        atomic_file(staged / "gate.json", encode(gate))
        staged.rename(prepared)
    print("Preflight passed", digest(gate), gate["first_origin_issued"], bundle["fit_elapsed_seconds"])


def validate_checkpoint_index(folder, days):
    expected = {f"{day.isoformat()}-{tail}" for day in days for tail in ("forecast", "released", "ledger.json")}
    present = {p.name for p in folder.iterdir() if p.name.startswith("2024-")}
    if not present <= expected:
        raise ValueError("Unexpected origin in the once-only ledger")
    for day in days:
        stem = day.isoformat()
        pred, observed, scored = (f"{stem}-{ext}" in present for ext in ("forecast", "released", "ledger.json"))
        if observed and not pred or scored and not observed:
            raise ValueError("Broken forecast/observation/score checkpoint ordering")
        if not scored and any(other[:10] > stem for other in present):
            raise ValueError("Nonconsecutive checkpoint ledger")


def evaluate_window(folder, predictor, release, root_seal, run_id, offsets, clock, fault=None):
    validate_checkpoint_index(folder, DAYS)
    parent = root_seal
    days, predictions, outcomes = [], [], []
    for day in DAYS:
        if perf_counter() - clock > LIVE_BUDGET:
            raise TimeoutError("Execution time reached. Resume the same frozen evaluation.")
        result, prediction, seen = eval_origin(folder, day, predictor.keys, offsets, run_id, parent,
                                               predictor.forecast, release, fault=fault)
        parent = result["observation_seal_sha256"]
        predictor.install(day, seen)
        days.append(result)
        predictions.append(prediction)
        outcomes.append(seen)
        memory_guard()
        print(day, result["issued_all_methods"], result["cohorts"]["all"]["scored"], flush=True)
    return summarize_days(days, predictions, outcomes), parent


def official(folder, identity, train, sealed, offsets):
    clock = perf_counter()
    ready_folder = folder / "preflight"
    gate = json.loads((ready_folder / "gate.json").read_bytes())
    if (gate["identity"] != identity or gate["official_outcomes_decoded"] is not False
            or gate["tests"] != "data-free research suite passed" or gate["first_origin_issued"] != P["cohort_size"]
            or gate["models"]["fit_elapsed_seconds"] > P["max_fit_seconds"]
            or gate["peak_working_set_mib"] > P["max_working_set_mib"]):
        raise ValueError("Frozen preflight gate has not passed")
    run_id = digest(gate)
    atomic_file(folder / "started.json", encode({"run": run_id, "identity": identity}))
    roster, models = load_models(ready_folder, gate["models"])
    predictor = Predictor(train, roster, models, gate["models"]["residual_quantiles"], offsets)
    scores, parent = evaluate_window(folder, predictor, lambda d: decoded_day(sealed, d),
                                     identity["train_sha256"], run_id, offsets, clock)
    # Scores and provenance must replay identically. Runtime can vary on recovery.
    report = {"evidence_domain": "DINGDONG-FRESHRETAILNET", "identity": identity, "run": run_id,
              "preflight_fit_seconds": gate["models"]["fit_elapsed_seconds"], "preflight_fit_rows": gate["models"]["fit_rows"],
              "end_observation_seal_sha256": parent, "scores": scores}
    atomic_file(folder / "scores.json", encode(report))
    if not (folder / "runtime.json").exists():
        atomic_file(folder / "runtime.json", encode({"scoring_wall_seconds": round(perf_counter() - clock, 3),
                                                       "peak_working_set_mib": memory_guard()}))
    print(scores["decision"], scores["primary_wape_improvement_pp"], scores["daily_primary_improvements_pp"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("preflight", "official"))
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    identity = execution_identity(args.commit)
    paths = fresh_paths()  # byte integrity only, never opens the holdout as Parquet
    train = training_source()
    offsets = load_locked_offsets()
    if not FOLDER.resolve().is_relative_to(ROOT / "runs"):
        raise ValueError("Private output escapes the ignored runs directory")
    with exclusive(FOLDER):
        if args.phase == "preflight":
            preflight(FOLDER, identity, train, offsets)
        else:
            official(FOLDER, identity, train, paths["eval.parquet"], offsets)


if __name__ == "__main__":
    main()
