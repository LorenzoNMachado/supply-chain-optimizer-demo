"""Budgeted, checkpointed paired experiments with separated seed namespaces."""

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from pathlib import Path
import platform
from time import perf_counter

import numpy as np
import pandas as pd
import scipy

from ..artifacts import source_revision
from ..numerics import outward
from ..solver import SolverConfig, backend_version
from .checkpoint import (
    SCHEMA_VERSION, digest, input_digest, json_bytes, peak_rss_bytes, read_json, read_result,
    source_digest, write_json, write_result,
)
from .environment import BIASES, PHYSICAL_SCENARIOS, ROOT_SEED, SCENARIOS, SPLITS, generate
from .forecasting import forecast_errors
from .policies import Settings
from .reports import breach_interval, episode_metrics, paired_summary, segment_metrics, tails, weekly_metrics
from .simulation import run_episode, run_oracle
from .validation import certify_ledger


HORIZONS = (1, 4, 8, 12)
LEGACY_FORECAST_GRID = ("naive", "seasonal_naive", "moving_average")
PRIMARY_METRICS = ("total_realized_modeled_cost", "realized_operating_cost", "lost_sales_penalty", "fill_rate")


@dataclass(frozen=True)
class Experiment:
    profile: str
    split: str
    settings: Settings
    blocks: int
    wall_seconds: float
    max_calls: int
    oracle_time_limit: float = 1.
    seed: int = ROOT_SEED
    weeks: int = 24
    scenario: str = "normal"

    def __post_init__(self):
        if self.profile not in ("pilot", "exploratory", "full", "episode") or self.split not in SPLITS:
            raise ValueError("unknown experimental profile or split")
        if self.blocks < 1 or self.weeks < 1 or self.max_calls < 1 or not np.isfinite(self.wall_seconds) or self.wall_seconds <= 0:
            raise ValueError("positive blocks, episode length and explicit compute budgets are required")
        if not np.isfinite(self.oracle_time_limit) or self.oracle_time_limit < 0:
            raise ValueError("invalid oracle time limit")
        if self.profile == "pilot" and (self.split, self.blocks, self.weeks, self.max_calls) != ("development", 1, 24, 242):
            raise ValueError("the authorized pilot is one 24-week development block with a 242-call ceiling")
        if self.scenario not in SCENARIOS:
            raise ValueError("unknown scenario")

    def cells(self):
        method, horizon = self.settings.method, self.settings.horizon
        if self.profile == "pilot":
            return [("normal", h, method) for h in HORIZONS] + [("outage", 12, method)]
        if self.profile == "episode":
            return [(self.scenario, horizon, method)]
        scenarios = SCENARIOS
        horizons = HORIZONS if self.profile == "full" else (horizon,)
        cells = [(s, h, method) for s in scenarios for h in horizons]
        extra = PHYSICAL_SCENARIOS if self.profile == "full" else ("normal",)
        return cells + [(s, horizon, m) for s in extra for m in LEGACY_FORECAST_GRID if m != method]


class BudgetExhausted(RuntimeError):
    pass


def oracle_scenario(scenario):
    return "normal" if scenario in BIASES else scenario


def clairvoyance_interval(cost, evidence):
    """Subtract directed endpoints from an exact, flexible-feasible witness."""
    lower, upper = evidence["numeric_lower"], evidence["primal_upper_bound"]
    issue = evidence["lower_unavailable_reason"]
    if lower is not None and (Fraction(lower) > cost or upper is not None and lower > upper):
        lower = None
        issue = "qualified numerical lower bound contradicts a verified flexible trajectory or upper bound"
    # The verified rolling action is feasible for D under identical physics and costs.
    # Its exact cost is itself an upper bound on D, even when D has no incumbent.
    minimum_gain = max(Fraction(), cost - Fraction(upper)) if upper is not None else Fraction()
    return {
        "clairvoyance_gap_lower": outward(minimum_gain, upper=False),
        "clairvoyance_gap_upper": outward(cost - Fraction(lower), upper=True) if lower is not None else None,
        "clairvoyance_gap_lower_reason": None,
        "clairvoyance_gap_upper_reason": issue,
        "numeric_interval": True,
    }


def _reports(directory, operational, oracles, episodes):
    rows, weekly, segments, forecasts, diagnostics, pairs, oracle_rows = [], [], [], [], [], [], []
    for (index, scenario, horizon, method), policies in operational.items():
        key = dict(realization=index, scenario=scenario, horizon=horizon, method=method)
        evidence = dict(policies)
        d = oracles.get((index, oracle_scenario(scenario)))
        if d is not None:
            evidence["D"] = d
            oracle_rows.append(key | d.oracle)
        for name, result in evidence.items():
            row = key | episode_metrics(result)
            if name == "D":
                row["oracle_incumbent_source"] = d.oracle["incumbent_source"]
                row["information"] = d.oracle["information"]
            rows.append(row)
            weekly.extend(key | {"policy": name} | item for item in weekly_metrics(result))
            segments.extend(key | {"policy": name} | item for item in
                            segment_metrics(episodes[index, scenario].network, result))
            diagnostics.extend(key | {"policy": name} | item for item in result.trace)
            forecasts.extend(key | {"policy": name, "lead": int(lead)} | value for lead, value in
                             forecast_errors(result.forecasts, result.outcomes).items())
        for a, b in (("A", "B"), ("B", "C")):
            if a in policies and b in policies:
                left, right = map(episode_metrics, (policies[a], policies[b]))
                diff = {metric: (right[metric] - left[metric] if metric == "fill_rate" else left[metric] - right[metric])
                        for metric in PRIMARY_METRICS}
                pairs.append(key | {"contrast": f"{a}-{b}"} | diff)
        if "C" in policies and d is not None:
            exact_cost = certify_ledger(episodes[index, scenario], policies["C"].outcomes, fixed=False)
            pairs.append(key | {"contrast": "C-D"} | clairvoyance_interval(exact_cost, d.oracle))
    by_pair, risk_groups = defaultdict(list), defaultdict(list)
    for row in pairs:
        by_pair[row["scenario"], row["horizon"], row["method"], row["contrast"]].append(row)
    stats = []
    for (s, h, m, contrast), items in by_pair.items():
        if contrast == "C-D":
            joint = [r for r in items if r["clairvoyance_gap_lower"] is not None and r["clairvoyance_gap_upper"] is not None]
            stats.append({"scenario": s, "horizon": h, "method": m, "contrast": contrast,
                          "pairs": len(items), "joint_endpoints": len(joint),
                          "mean_lower": np.mean([r["clairvoyance_gap_lower"] for r in joint]) if joint else None,
                          "mean_upper": np.mean([r["clairvoyance_gap_upper"] for r in joint]) if joint else None})
        else:
            stats.extend({"scenario": s, "horizon": h, "method": m, "contrast": contrast, "metric": name} |
                         paired_summary([r[name] for r in items]) for name in PRIMARY_METRICS)
    for row in rows:
        if row.get("fill_rate") is not None:
            risk_groups[row["scenario"], row["horizon"], row["method"], row["policy"]].append(row)
    risk = [{"scenario": s, "horizon": h, "method": m, "policy": p,
             "cost": tails([r["total_realized_modeled_cost"] for r in rs]),
             "lost_sales": tails([r["lost_sales_units"] for r in rs]),
             "fill_breach": breach_interval([r["fill_rate"] for r in rs])}
            for (s, h, m, p), rs in risk_groups.items()]
    for filename, data in (("episodes.csv", rows), ("weekly.csv", weekly), ("segments.csv", segments),
                           ("forecast_errors.csv", forecasts), ("paired.csv", pairs), ("paired_statistics.csv", stats)):
        pd.DataFrame(data).to_csv(directory / filename, index=False)
    for filename, data in (("solver_trace.json", diagnostics), ("oracles.json", oracle_rows), ("risk.json", risk)):
        write_json(directory / filename, data)
    return rows, pairs


def run_experiment(spec: Experiment, directory, *, resume=False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    cells = spec.cells()
    physical = tuple(dict.fromkeys(oracle_scenario(s) for s, _, _ in cells))
    calls = spec.blocks * (2 * spec.weeks * len(cells) + len(physical))
    if calls > spec.max_calls:
        raise ValueError(f"planned {calls} solver calls exceed the frozen ceiling of {spec.max_calls}")
    def checkpoint_name(key):
        index, scenario, horizon, method, policy = key
        return f"{index:04d}_{scenario}_{horizon}_{method}_{policy}.json"

    keys = [(index, scenario, horizon, method, policy)
            for index in range(spec.blocks) for scenario, horizon, method in cells for policy in "ABC"]
    keys += [(index, scenario, 0, "truth", "D") for index in range(spec.blocks) for scenario in physical]
    expected = {checkpoint_name(key): key for key in keys}
    if len(expected) != len(keys):
        raise ValueError("duplicate experimental cell identity")
    source = source_revision()
    protocol = {
        "schema_version": SCHEMA_VERSION, "config": asdict(spec), "cells": cells,
        "expected_checkpoints": list(expected), "planned_solver_calls": calls, "source": source,
        "streams": {"split_namespaces": SPLITS, "network": 0, "warmup": 1, "demand": 2, "events": 3},
        "hypotheses": "exploratory" if spec.profile != "full" or spec.blocks < 64 else "protocol_scale",
        "runtime": {"python": platform.python_version(), "platform": platform.platform(),
                    "numpy": np.__version__, "scipy": scipy.__version__, "highs": backend_version()},
        "source_digest": source_digest(),
    }
    signature = digest(json_bytes(protocol))
    manifest_file = directory / "manifest.json"
    if manifest_file.exists():
        if not resume:
            raise ValueError("existing experiment requires --resume")
        manifest = read_json(manifest_file)
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("unsupported manifest schema; use the original version or a new run directory")
        if (manifest.get("signature") != signature
                or digest(json_bytes({key: manifest.get(key) for key in protocol})) != signature):
            raise ValueError("resume requires the same source revision, platform and frozen manifest configuration")
        if (type(manifest.get("reserved_solver_calls")) is not int
                or not 0 <= manifest["reserved_solver_calls"] <= spec.max_calls
                or type(manifest.get("elapsed_seconds")) not in (int, float)
                or not 0 <= manifest["elapsed_seconds"] < float("inf")
                or manifest.get("status") not in ("running", "complete", "budget_exhausted")):
            raise ValueError("invalid experiment reservation or status")
    else:
        if any(directory.iterdir()):
            raise ValueError("new experiment output must be empty")
        manifest = protocol | {"signature": signature, "reserved_solver_calls": 0,
                               "elapsed_seconds": 0., "status": "running", "peak_process_rss_bytes": None}
        write_json(manifest_file, manifest)
    checkpoints = directory / "checkpoints"
    checkpoints.mkdir(exist_ok=True)
    existing = {path.name for path in checkpoints.glob("*.json")}
    if existing.difference(expected):
        raise ValueError("unexpected checkpoint file outside the experiment manifest")
    if manifest["status"] == "complete" and set(expected) != existing:
        raise ValueError("completed experiment is missing expected checkpoints")
    def reservation(policy):
        return spec.weeks if policy in ("B", "C") else int(policy == "D")

    completed_reservations = sum(reservation(expected[filename][-1]) for filename in existing)
    if completed_reservations > manifest["reserved_solver_calls"]:
        raise ValueError("checkpoint calls exceed the experiment's reservations")
    operational, oracles, episodes = {}, {}, {}
    inputs, completed = {}, set()
    initial_elapsed, started = manifest["elapsed_seconds"], perf_counter()

    def elapsed():
        return initial_elapsed + perf_counter() - started

    def checkpoint(index, scenario, horizon, method, policy, episode, settings, calculate):
        path = checkpoints / checkpoint_name((index, scenario, horizon, method, policy))
        if (index, scenario) not in inputs:
            inputs[index, scenario] = input_digest(episode)
        config = SolverConfig(settings.time_limit, settings.mip_gap) if policy in ("B", "C", "D") else None
        identity = {
            "schema_version": SCHEMA_VERSION, "experiment_signature": signature, "source_revision": source,
            "input_digest": inputs[index, scenario], "episode_length": spec.weeks,
            "cell": {"realization": index, "scenario": scenario, "horizon": horizon, "method": method, "policy": policy},
            "planning_horizon": spec.weeks if policy == "D" else horizon,
            "forecast_configuration": None if policy == "D" else
            {"method": method, "lookback": settings.lookback, "bias": BIASES.get(scenario, 1.),
             "season_length": settings.season_length, "alpha": settings.alpha},
            "protection_configuration": None if policy == "D" else
            {"buffer_quantile": settings.buffer_quantile, "protection_quantile": settings.protection_quantile,
             "protection_weight": settings.protection_weight, "planning_penalty_factor": settings.planning_penalty_factor},
            "solver_configuration": asdict(config) if config is not None else None,
        }
        if path.exists():
            result = read_result(path, identity, episode)
        else:
            reserved = reservation(policy)
            if elapsed() >= spec.wall_seconds or manifest["reserved_solver_calls"] + reserved > spec.max_calls:
                raise BudgetExhausted("frozen time or solve-call budget exhausted before the next episode")
            manifest["reserved_solver_calls"] += reserved
            write_json(manifest_file, manifest | {"elapsed_seconds": elapsed()})
            result = calculate()
            write_result(path, identity, result)
        completed.add(path.name)
        return result

    status, reason = "complete", None
    try:
        for index in range(spec.blocks):
            for scenario, horizon, method in cells:
                if (index, scenario) not in episodes:
                    episodes[index, scenario] = generate(spec.split, index, scenario, seed=spec.seed, weeks=spec.weeks)
                episode = episodes[index, scenario]
                settings = replace(spec.settings, horizon=horizon, method=method)
                key = index, scenario, horizon, method
                operational[key] = {}
                for name in ("A", "B", "C"):
                    operational[key][name] = checkpoint(
                        *key, name, episode, settings,
                        lambda: run_episode(episode, name, settings, bias=BIASES.get(scenario, 1.)),
                    )
            for scenario in physical:
                episode = episodes.get((index, scenario))
                if episode is None:
                    episode = generate(spec.split, index, scenario, seed=spec.seed, weeks=spec.weeks)
                references = [policies[p] for (i, name, _, _), policies in operational.items()
                              if i == index and oracle_scenario(name) == scenario for p in ("A", "B", "C")]
                settings = replace(spec.settings, time_limit=spec.oracle_time_limit)
                oracles[index, scenario] = checkpoint(
                    index, scenario, 0, "truth", "D", episode, settings,
                    lambda: run_oracle(episode, settings, witnesses=references),
                )
            print(f"{spec.split} block {index + 1}/{spec.blocks} checkpointed", flush=True)
    except BudgetExhausted as exc:
        status, reason = "budget_exhausted", str(exc)
    missing = sorted(set(expected) - completed)
    if status == "complete" and (missing or {path.name for path in checkpoints.glob("*.json")} != set(expected)):
        raise ValueError("experiment cannot complete without exactly the manifest's verified checkpoints")
    rows, pairs = _reports(directory, operational, oracles, episodes)
    all_results = [result for policies in operational.values() for result in policies.values()] + list(oracles.values())
    unique = [episode_metrics(result) for result in all_results]
    peak = max(peak_rss_bytes() or 0, manifest.get("peak_process_rss_bytes") or 0)
    manifest.update(status=status, stop_reason=reason, elapsed_seconds=elapsed(), peak_process_rss_bytes=peak or None,
                    checked_episodes=len(rows), paired_rows=len(pairs), completed_checkpoints=len(all_results),
                    missing_checkpoints=missing,
                    solver_calls=sum(row["solver_calls"] for row in unique), timeouts=sum(row["timeouts"] for row in unique),
                    fallbacks=sum(row["fallback_count"] for row in unique),
                    available_numeric_duals=sum(row["available_numeric_duals"] for row in unique),
                    total_build_seconds=sum(row["build_seconds"] for row in unique),
                    total_solver_seconds=sum(row["solver_seconds"] for row in unique))
    write_json(manifest_file, manifest)
    return manifest
