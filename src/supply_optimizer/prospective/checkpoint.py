
"""Versioned, cell-bound checkpoints with independent semantic replay checks."""

from dataclasses import asdict, fields
from hashlib import sha256
import json
from math import fsum, isfinite
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from ..numerics import outward
from ..solver import SolverDiagnostics
from .forecasting import planning_resolution, point_forecast
from .policies import Settings
from .protection import safety_target
from .simulation import EpisodeResult
from .state import Action, Forecast, Outcome, State
from .validation import certify_ledger


SCHEMA_VERSION = 2
ORACLE_INFORMATION = "perfect_information_theoretical_reference"


def json_bytes(value):
    def convert(item):
        if isinstance(item, np.ndarray):
            return item.tolist()
        if isinstance(item, np.generic):
            return item.item()
        raise TypeError(f"unsupported export type {type(item)}")

    return (json.dumps(value, default=convert, sort_keys=True, allow_nan=False, indent=2) + "\n").encode("utf-8")


def digest(data):
    return sha256(data).hexdigest()


def read_json(path):
    def unique(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("duplicate JSON key")
        return values

    def reject_constant(value):
        raise ValueError(f"nonfinite JSON constant: {value}")

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique, parse_constant=reject_constant)


def write_json(path, value):
    data = json_bytes(value)
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
        except OSError:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def source_digest():
    package = Path(__file__).resolve().parent
    files = (*sorted(package.glob("*.py")), package.parent / "numerics.py", package.parent / "solver.py")
    return digest(b"\0".join(path.read_bytes() for path in files))


def input_digest(episode):
    # Cover exact opening values as well as the public projection when chaining episodes.
    data = asdict(episode)
    if episode.warmup_observed is None:
        data.pop("warmup_observed")
    data["initial"]["_stock_exact"] = [[(qty.numerator, qty.denominator) for qty in row]
                                        for row in episode.initial.exact_stock]
    return digest(json_bytes(data))


def _array(value, shape, *, boolean=False):
    # Use object dtype so JSON true cannot silently become the number 1.
    array = np.asarray(value, dtype=object)
    if array.shape != shape:
        raise ValueError("incorrect checkpoint array dimensions")
    if boolean:
        if any(type(item) is not bool for item in array.flat):
            raise ValueError("checkpoint array must contain JSON booleans")
        return array.astype(bool)
    if any(not _number(item) for item in array.flat):
        raise ValueError("checkpoint array must contain finite nonnegative JSON numbers")
    if any(type(item) is int and item > 2**53 for item in array.flat):
        raise ValueError("checkpoint integer is outside the exact binary64 range")
    return array.astype(float)


def _number(value, *, signed=False):
    return type(value) in (int, float) and isfinite(value) and (signed or value >= 0)


def _optional_text(value):
    return value is None or isinstance(value, str) and bool(value)


def _key_set(row, expected):
    if not isinstance(row, dict) or row.keys() != expected:
        raise ValueError("unexpected checkpoint fields")


def _outcome(row, week, shape):
    _key_set(row, {field.name for field in fields(Outcome)})
    p, w, k = shape
    if type(row["week"]) is not int or row["week"] != week or not _optional_text(row["fallback"]):
        raise ValueError("unexpected outcome week or fallback")
    costs = row["costs"]
    if len(costs) != 5 or not all(_number(value) for value in costs):
        raise ValueError("invalid checkpoint cost components")
    _key_set(row["action"], {"shipments", "activate"})
    _key_set(row["closing"], {"stock", "active"})
    action = Action(_array(row["action"]["shipments"], (p, w, k)),
                    _array(row["action"]["activate"], (p, k), boolean=True))
    closing = State(_array(row["closing"]["stock"], (w, k)),
                    _array(row["closing"]["active"], (p, k), boolean=True))
    return Outcome(week, action, _array(row["demand"], (w, k)), _array(row["hours_used"], (p,)),
                   _array(row["capacity"], (p,)), _array(row["freight"], (p, w)),
                   _array(row["served"], (w, k)), _array(row["lost"], (w, k)), closing,
                   tuple(costs), row["fallback"])


def _forecasts(records, outcomes, episode, identity):
    forecasts = []
    history = episode.warmup
    config = identity["forecast_configuration"]
    forecast_options = {key: config[key] for key in ("method", "lookback", "season_length", "alpha")}
    settings = Settings(horizon=identity["planning_horizon"],
                        **(forecast_options | identity["protection_configuration"]))
    for week, (row, outcome) in enumerate(zip(records, outcomes, strict=True)):
        _key_set(row, {field.name for field in fields(Forecast)})
        horizon = min(identity["planning_horizon"], identity["episode_length"] - week)
        targets = tuple(range(week, week + horizon))
        if (type(row["origin"]) is not int or row["origin"] != week
                or type(row["training_cutoff"]) is not int or row["training_cutoff"] != week - 1
                or any(type(value) is not int for value in row["targets"]) or tuple(row["targets"]) != targets
                or row["method"] != config["method"]):
            raise ValueError("checkpoint forecast origin, cutoff, targets or method mismatch")
        values = _array(row["values"], (*episode.network.shape[1:], horizon))
        expected = planning_resolution(point_forecast(
            history, horizon, row["method"], config["lookback"],
            season_length=settings.season_length, alpha=settings.alpha,
        ) * config["bias"])
        if not np.array_equal(values, expected):
            raise ValueError("checkpoint forecast does not match its released inputs")
        expected_stock = safety_target(history, identity["episode_length"] - week, settings, bias=config["bias"],
                                       observed=episode.observations_before(week))
        stock = row["safety_stock"]
        if expected_stock is not None:
            stock = _array(stock, episode.network.shape[1:])
        if not np.array_equal(stock, expected_stock):
            raise ValueError("checkpoint safety stock does not match released inputs")
        forecasts.append(Forecast(week, week - 1, targets, row["method"], values, stock))
        history = np.concatenate((history, outcome.demand[..., None]), axis=-1)
    return tuple(forecasts)


def _solver(row, config):
    _key_set(row, {field.name for field in fields(SolverDiagnostics)})
    if json_bytes(row["config"]) != json_bytes(config):
        raise ValueError("checkpoint solver configuration mismatch")
    for field in ("status", "termination_reason", "solver_message", "scipy_version"):
        if not isinstance(row[field], str) or not row[field]:
            raise ValueError(f"invalid checkpoint solver {field}")
    for field in ("solver_version", "dual_unavailable_reason", "primal_unavailable_reason"):
        if not _optional_text(row[field]):
            raise ValueError(f"invalid checkpoint solver {field}")
    for field in ("native_status", "raw_status", "node_count"):
        if row[field] is not None and type(row[field]) is not int:
            raise ValueError(f"invalid checkpoint solver {field}")
    for field in ("primal_objective", "dual_bound", "relative_gap", "absolute_gap", "reported_relative_gap",
                  "execution_seconds", "max_solver_sanitization", "max_witness_adjustment",
                  "reported_dual_bound", "reported_primal_objective"):
        if row[field] is not None and not _number(row[field], signed=True):
            raise ValueError(f"invalid checkpoint solver {field}")
    if row["execution_seconds"] is not None and row["execution_seconds"] < 0:
        raise ValueError("negative checkpoint solver time")
    primal, dual, gap = row["primal_objective"], row["dual_bound"], row["absolute_gap"]
    certified = row["status"] in {"optimal", "optimal_within_tolerance"}
    if (certified and (primal is None or dual is None or row["termination_reason"] != "optimality_criterion_met")
            or dual is not None and not 0 <= dual
            or primal is not None and not 0 <= primal
            or (gap is not None) != (primal is not None and dual is not None)
            or gap is not None and gap != primal - dual
            or row["termination_reason"] in {"infeasibility_proven", "unbounded"} and primal is not None):
        raise ValueError("inconsistent checkpoint solver diagnosis")


def verify_trace(records, outcomes, identity):
    policy = identity["cell"]["policy"]
    fields = {"week", "build_seconds", "validation_seconds", "total_seconds", "fallback_reason", "solver"}
    elapsed = {"build_seconds", "validation_seconds", "total_seconds"}
    if policy != "D":
        fields |= {"forecast_seconds", "action_check_seconds", "settlement_seconds",
                   "action_adjustment", "rolling_revision_units"}
        elapsed |= {"forecast_seconds", "action_check_seconds", "settlement_seconds", "action_adjustment"}
    for week, row in enumerate(records):
        _key_set(row, fields)
        if any(not _number(row[field]) for field in elapsed):
            raise ValueError("invalid checkpoint trace time or adjustment")
        if policy == "D":
            if row["week"] is not None or row["fallback_reason"] is not None:
                raise ValueError("invalid oracle checkpoint trace")
        elif (type(row["week"]) is not int or row["week"] != week
              or row["fallback_reason"] != outcomes[week].fallback
              or policy == "A" and row["fallback_reason"] is not None
              or row["rolling_revision_units"] is not None and
              (policy == "A" or week == 0 or row["fallback_reason"] is not None
               or not _number(row["rolling_revision_units"]))):
            raise ValueError("invalid operational checkpoint trace")
        if policy == "A":
            if row["solver"] is not None:
                raise ValueError("heuristic checkpoint contains a solver call")
        else:
            _solver(row["solver"], identity["solver_configuration"])
            if policy in ("B", "C") and row["fallback_reason"] is None and row["solver"]["primal_objective"] is None:
                raise ValueError("accepted planning trace requires an incumbent")


def verify_oracle(row, score, outcomes, solver):
    _key_set(row, {"information", "native_lower", "numeric_lower", "executed_cost", "physical_trajectory_verified",
                   "primal_upper_bound", "verified_incumbent_cost", "incumbent_source",
                   "upper_unavailable_reason", "lower_unavailable_reason"})
    upper = outward(score, upper=True) if score is not None else None
    executed = fsum(item.total for item in outcomes) if outcomes else None
    supports = {"clairvoyant_milp_incumbent", *(f"verified_{policy}_witness_for_D" for policy in "ABC")}
    if (row["information"] != ORACLE_INFORMATION or row["physical_trajectory_verified"] is not bool(outcomes)
            or row["primal_upper_bound"] != upper or row["verified_incumbent_cost"] != upper
            or row["executed_cost"] != executed
            or upper is not None and row["incumbent_source"] not in supports
            or upper is None and row["incumbent_source"] is not None):
        raise ValueError("oracle checkpoint does not match its verified witness")
    for endpoint, reason in (("primal_upper_bound", "upper_unavailable_reason"),
                             ("numeric_lower", "lower_unavailable_reason")):
        if (row[endpoint] is None and (not isinstance(row[reason], str) or not row[reason])
                or row[endpoint] is not None and (not _number(row[endpoint]) or row[reason] is not None)):
            raise ValueError("oracle checkpoint endpoint or missing reason is invalid")
    lower = row["numeric_lower"]
    native = row["native_lower"]
    expected_lower = solver["dual_bound"]
    expected_reason = solver["dual_unavailable_reason"]
    if expected_lower is not None and score is not None and expected_lower > score:
        expected_lower = None
        expected_reason = "qualified numerical lower bound exceeds the exact cost of a verified trajectory"
    if (native != solver["reported_dual_bound"] or native is not None and not _number(native, signed=True)
            or executed is not None and not _number(row["executed_cost"])
            or upper is not None and not _number(row["verified_incumbent_cost"])
            or lower != expected_lower or row["lower_unavailable_reason"] != expected_reason):
        raise ValueError("oracle checkpoint lower bound contradicts its trace or witness")


def read_result(path, identity, episode):
    try:
        record = read_json(path)
        if record.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("unsupported checkpoint schema; use the original version or a new run directory")
        material = {"identity": record["identity"], "payload": record["payload"]}
        if record["sha256"] != digest(json_bytes(material)):
            raise ValueError("checkpoint digest mismatch")
        if json_bytes(record["identity"]) != json_bytes(identity):
            raise ValueError("checkpoint cell identity mismatch")
        payload = material["payload"]
        _key_set(payload, {field.name for field in fields(EpisodeResult)})
        policy = identity["cell"]["policy"]
        weeks = identity["episode_length"]
        n = len(payload["outcomes"])
        if (payload["policy"] != policy or len(payload["forecasts"]) != (0 if policy == "D" else weeks)
                or len(payload["trace"]) != (1 if policy == "D" else weeks)
                or n not in ((0, weeks) if policy == "D" else (weeks,))):
            raise ValueError("checkpoint policy or episode length mismatch")

        outcomes = tuple(_outcome(row, week, episode.network.shape) for week, row in enumerate(payload["outcomes"]))
        score = certify_ledger(episode, outcomes, fixed=policy in ("A", "B")) if outcomes else None
        forecasts = () if policy == "D" else _forecasts(payload["forecasts"], outcomes, episode, identity)
        verify_trace(payload["trace"], outcomes, identity)
        if policy == "D":
            verify_oracle(payload["oracle"], score, outcomes, payload["trace"][0]["solver"])
        elif payload["oracle"] is not None:
            raise ValueError("operational checkpoint contains oracle evidence")
        return EpisodeResult(policy, outcomes, forecasts, tuple(payload["trace"]), payload["oracle"])
    except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid checkpoint {path.name}: {exc}") from exc


def write_result(path, identity, result):
    payload = asdict(result)
    for row in payload["outcomes"]:
        # Exact stock is derived from frozen actions, independently replayed at read time.
        row["closing"].pop("_stock_exact")
    material = {"identity": identity, "payload": payload}
    write_json(path, {"schema_version": SCHEMA_VERSION, **material, "sha256": digest(json_bytes(material))})


def peak_rss_bytes():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("peak_working", "working", "peak_paged", "paged",
                                                   "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
            ]

        process = ctypes.WinDLL("kernel32").GetCurrentProcess
        process.restype = wintypes.HANDLE
        memory = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        memory.restype = wintypes.BOOL
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        return counters.peak_working if memory(process(), ctypes.byref(counters), counters.cb) else None
    import resource
    import sys

    maximum = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(maximum if sys.platform == "darwin" else maximum * 1024)
