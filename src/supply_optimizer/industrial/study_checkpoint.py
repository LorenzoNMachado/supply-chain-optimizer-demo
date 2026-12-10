"""Bind industrial cell evidence and replay its executable action ledger."""

from dataclasses import asdict, replace
from io import BytesIO
from math import fsum, isclose
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile

import numpy as np

from ..prospective.checkpoint import (
    digest, input_digest, json_bytes, read_json, verify_oracle, verify_trace, write_json,
)
from ..prospective.environment import generate
from ..prospective.evaluation import clairvoyance_interval
from ..prospective.forecasting import issue
from ..prospective.information import decision_view
from ..prospective.policies import heuristic_action
from ..prospective.protection import safety_target
from ..prospective.reports import episode_metrics, segment_metrics
from ..prospective.settlement import settle
from ..prospective.simulation import EpisodeResult
from ..prospective.state import Action
from ..prospective.validation import certify_ledger, executable_action
from ..solver import SolverConfig, termination
from .study_design import CELLS, SCHEMA, checksum, integer, number, object_fields


def variant_settings(variant, settings):
    return settings if variant.endswith("1") else replace(settings, protection_quantile=None)


def realized_rows(episode, results, *, include_segments=False):
    rows, segment_rows = [], []
    for variant, result in results.items():
        targets = [item.safety_stock for item in result.forecasts if item.safety_stock is not None]
        row = {"variant": variant} | episode_metrics(result)
        if targets:
            target = np.stack(targets)
            closing = np.stack([item.closing.stock for item in result.outcomes])
            row["target_units"] = float(target.sum())
            row["target_met_units"] = float(np.minimum(target, closing).sum())
        if variant == "D":
            row |= result.oracle or {}
        if variant == "C1" and "D" in results:
            exact = certify_ledger(episode, result.outcomes, fixed=False)
            row |= clairvoyance_interval(exact, results["D"].oracle)
        rows.append(row)
        if include_segments:
            segment_rows.extend({"variant": variant} | member for member in segment_metrics(episode.network, result))
    return rows, segment_rows


def episodes_for(protocol, index):
    return {scenario: generate(protocol["split"], index, scenario, seed=protocol["seed"], weeks=protocol["weeks"])
            for scenario in protocol["scenarios"]}


def cell_identity(protocol, signature, index, scenario, variant, digest_input, settings):
    settings = variant_settings(variant, settings)
    oracle = variant == "D"
    solver = None if variant[0] == "A" else asdict(SolverConfig(
        protocol["oracle_time_limit"] if oracle else settings.time_limit, settings.mip_gap))
    return {
        "schema_version": SCHEMA, "experiment_signature": signature, "source_revision": protocol["source"],
        "input_digest": digest_input, "realization_index": index, "scenario": scenario, "variant": variant,
        "cell": {"policy": variant[0], "routes": "fixed" if variant[0] in "AB" else "flexible"},
        "episode_length": protocol["weeks"], "planning_horizon": protocol["weeks"] if oracle else settings.horizon,
        "forecast_configuration": None if oracle else {
            "method": settings.method, "lookback": settings.lookback, "season_length": settings.season_length,
            "alpha": settings.alpha, "bias": 1.,
        },
        "protection_configuration": None if oracle else {
            "buffer_quantile": settings.buffer_quantile, "protection_quantile": settings.protection_quantile,
            "protection_weight": settings.protection_weight, "planning_penalty_factor": settings.planning_penalty_factor,
        },
        "solver_configuration": solver,
        "solver_runtime": None if solver is None else {
            "scipy": protocol["runtime"]["scipy"], "highs": protocol["runtime"]["highs"],
        },
    }


def forecast_hash(forecasts):
    # Origin, cutoff, method, targets, values and safety stock are part of every record.
    return digest(json_bytes([asdict(item) for item in forecasts]))


def action_hash(shipments, activations):
    # Canonical little-endian values make equivalent reference-platform arrays hash identically.
    volume = np.ascontiguousarray(shipments, dtype="<f8")
    setup = np.ascontiguousarray(activations, dtype=np.bool_)
    return digest(json_bytes([volume.shape, setup.shape]) + volume.tobytes() + setup.tobytes())


def _arrays(prefix, result, plans):
    if not result.outcomes:
        return None
    shipments = np.stack([row.action.shipments for row in result.outcomes]).astype("<f8")
    activations = np.stack([row.action.activate for row in result.outcomes])
    plans[f"{prefix}_shipment"] = shipments
    plans[f"{prefix}_activation"] = activations
    return action_hash(shipments, activations)


def _rows(episodes, results, index):
    rows, segments = [], []
    for scenario, episode in episodes.items():
        metrics, breakdown = realized_rows(episode, results[scenario], include_segments=True)
        rows.extend(dict(index=index, scenario=scenario, **row) for row in metrics)
        segments.extend(dict(index=index, scenario=scenario, **row) for row in breakdown)
    return rows, segments


def paths(directory, index):
    return directory / f"block-{index}.json", directory / f"plans-{index}.npz"


def publish_block(directory, protocol, signature, index, episodes, results, settings, seconds):
    record_path, plan_path = paths(directory, index)
    cells, plans = [], {}
    inputs = {scenario: input_digest(episode) for scenario, episode in episodes.items()}
    for scenario, variant in CELLS:
        result = results[scenario][variant]
        cells.append({
            "identity": cell_identity(protocol, signature, index, scenario, variant, inputs[scenario], settings),
            "actions_sha256": _arrays(f"{scenario}_{variant}", result, plans),
            "forecasts_sha256": forecast_hash(result.forecasts), "trace": result.trace, "oracle": result.oracle,
        })
    rows, segments = _rows(episodes, results, index)
    with NamedTemporaryFile(dir=directory, suffix=".npz", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        np.savez_compressed(temporary, **plans)
        raw = temporary.read_bytes()
        block = {
            "index": index, "cells": cells, "rows": rows, "segments": segments, "seconds": seconds,
            "solver_calls": sum(row["solver_calls"] for row in rows), "plans_sha256": digest(raw),
        }
        record = {"schema_version": SCHEMA, "signature": signature, "block": block,
                  "checksum": digest(json_bytes(block))}
        validated = _verify(record, raw, protocol, signature, index, episodes, settings)
        temporary.replace(plan_path)
        write_json(record_path, record)
    finally:
        temporary.unlink(missing_ok=True)
    return validated


def _match_action(first, second):
    return (np.array_equal(first.shipments, second.shipments)
            and np.array_equal(first.activate, second.activate))


def _read_actions(plans, prefix, expected_hash, weeks, shape):
    p, w, k = shape
    shipment = plans[f"{prefix}_shipment"]
    activation = plans[f"{prefix}_activation"]
    if (shipment.dtype != np.dtype("<f8") or shipment.shape != (weeks, p, w, k)
            or activation.dtype != np.dtype(bool) or activation.shape != (weeks, p, k)):
        raise ValueError("unexpected checkpoint action shape or dtype")
    if action_hash(shipment, activation) != expected_hash:
        raise ValueError("checkpoint action digest does not match its cell")
    return tuple(Action(x, a) for x, a in zip(shipment, activation, strict=True))


def _check_solver(trace, runtime):
    for item in trace:
        solver = item["solver"]
        if solver is None:
            continue
        if (solver["scipy_version"] != runtime["scipy"] or solver["solver_version"] != runtime["highs"]
                or solver["node_count"] is not None and solver["node_count"] < 0):
            raise ValueError("checkpoint solver backend or node count does not match its valid run evidence")
        primal, dual = solver["primal_objective"], solver["dual_bound"]
        status, reason = solver["status"], solver["termination_reason"]
        raw = solver["raw_status"]
        if raw is None:
            if solver["native_status"] is not None or reason != status or primal is not None or dual is not None:
                raise ValueError("checkpoint solver failure has inconsistent native evidence")
        else:
            classified, native = termination(SimpleNamespace(status=raw, message=solver["solver_message"]))
            if (native != solver["native_status"] or classified != reason
                    and (raw not in (2, 3) or reason != "solver_status_conflict")):
                raise ValueError("checkpoint solver reason conflicts with its native message")
        primal_status = status in {"optimal", "optimal_within_tolerance", "feasible_not_proven"}
        failure_status = {"infeasibility_proven": "infeasible", "unbounded": "unbounded",
                          "model_construction_error": "model_construction_error"}.get(reason, "no_feasible_solution_found")
        if primal_status != (primal is not None) or primal is None and status not in (failure_status, reason):
            raise ValueError("checkpoint solver status does not match its primal evidence")
        expected_gap = ((primal - dual) / primal if primal else 0.) if primal is not None and dual is not None else None
        native = solver["reported_dual_bound"]
        limit_reasons = {"optimality_criterion_met", "time_limit", "iteration_limit", "node_limit", "limit_reached"}
        if (solver["relative_gap"] != expected_gap or dual is not None and
                (reason not in limit_reasons or native is None or dual > max(0., native)
                 or primal is not None and dual > primal)):
            raise ValueError("inconsistent checkpoint solver gap or bound")
        for endpoint, field in ((primal, "primal_unavailable_reason"), (dual, "dual_unavailable_reason")):
            if (endpoint is None) != bool(solver[field]):
                raise ValueError("checkpoint solver endpoint and reason do not agree")
        fallback = item["fallback_reason"]
        if fallback is not None and (not isinstance(fallback, str) or not fallback
                or (not fallback.startswith("invalid_first_action: ")
                    and fallback not in (solver["primal_unavailable_reason"], reason))):
            raise ValueError("checkpoint fallback disagrees with its solver trace")


def _replay(episode, variant, settings, actions, cell):
    trace, evidence = cell["trace"], cell["oracle"]
    oracle = variant == "D"
    weeks = cell["identity"]["episode_length"]
    if not isinstance(trace, (list, tuple)) or len(trace) != (1 if oracle else weeks):
        raise ValueError("incorrect checkpoint trace length")
    if not oracle and not actions:
        raise ValueError("operational checkpoint requires frozen actions")
    # Parse trace before using it to price the replayed planning and fallback actions.
    for entry in trace:
        if not isinstance(entry, dict) or "fallback_reason" not in entry or "solver" not in entry:
            raise ValueError("checkpoint trace is incomplete")
    history, state = episode.warmup, episode.initial
    outcomes, forecasts = [], []
    for week, action in enumerate(actions):
        horizon = 1 if oracle else min(settings.horizon, weeks - week)
        view = decision_view(episode, state, history, week, horizon)
        fallback = None
        if not oracle:
            forecast = issue(view, settings.method, lookback=settings.lookback,
                             season_length=settings.season_length, alpha=settings.alpha)
            if settings.protection_quantile is not None:
                forecast = replace(forecast, safety_stock=safety_target(
                    view.history, view.remaining, settings, observed=episode.observations_before(week)))
            forecasts.append(forecast)
            fallback = trace[week]["fallback_reason"]
            if variant[0] == "A" or fallback is not None:
                proposed = heuristic_action(view, forecast, settings)
                expected, _ = executable_action(view.network, state, view.capacity[:, 0],
                                                proposed.shipments, proposed.activate, fixed=variant[0] in "AB")
                if not _match_action(action, expected):
                    raise ValueError("checkpoint heuristic or fallback action differs from released inputs")
            elif horizon == 1:
                projected = settle(view, action, forecast.values[..., 0])
                total = projected.total + (settings.planning_penalty_factor - 1) * projected.costs[-1]
                if forecast.safety_stock is not None:
                    shortage = np.maximum(0., forecast.safety_stock - projected.closing.stock)
                    total += float(np.sum(shortage * view.network.penalty * settings.protection_weight))
                primal = trace[week]["solver"]["primal_objective"]
                if not number(primal) or not isclose(primal, total, abs_tol=1e-7, rel_tol=1e-12):
                    raise ValueError("checkpoint one-period primal does not match the forecast ledger")
        actual = episode.truth.demand[..., week]
        outcome = settle(view, action, actual, fallback)
        state = outcome.closing
        history = np.concatenate((history, actual[..., None]), axis=-1)
        outcomes.append(outcome)
    if forecast_hash(forecasts) != cell["forecasts_sha256"]:
        raise ValueError("checkpoint forecast origins, targets, values or protection do not match released inputs")
    score = certify_ledger(episode, outcomes, fixed=variant[0] in "AB") if outcomes else None
    verify_trace(trace, outcomes, cell["identity"])
    _check_solver(trace, cell["identity"]["solver_runtime"])
    if oracle:
        verify_oracle(evidence, score, outcomes, trace[0]["solver"])
    elif evidence is not None:
        raise ValueError("operational checkpoint contains oracle evidence")
    return EpisodeResult(variant[0], tuple(outcomes), tuple(forecasts), tuple(trace), evidence), score


def _check_witness(result, actions_hash, score, operational):
    source = result.oracle["incumbent_source"]
    lower = result.oracle["numeric_lower"]
    if lower is not None and lower > min(value for _, _, value in operational):
        raise ValueError("oracle numerical lower bound contradicts a verified operational witness")
    if source == "clairvoyant_milp_incumbent":
        primal = result.trace[0]["solver"]["primal_objective"]
        if primal is None or not isclose(primal, fsum(item.total for item in result.outcomes),
                                         abs_tol=1e-7, rel_tol=1e-12):
            raise ValueError("oracle primal does not match its verified executable incumbent")
    elif source is not None and not any(
        source == f"verified_{variant[0]}_witness_for_D" and actions_hash == candidate and score == value
        for variant, candidate, value in operational
    ):
        raise ValueError("oracle witness does not match the cited operational actions")


def _verify(record, raw, protocol, signature, index, episodes, settings):
    if (not object_fields(record, "schema_version", "signature", "block", "checksum")
            or not integer(record["schema_version"], SCHEMA, SCHEMA)):
        raise ValueError("unsupported industrial checkpoint schema; archived studies require their original source SHA")
    block = record["block"]
    if (record["signature"] != signature or record["checksum"] != digest(json_bytes(block))
            or not object_fields(block, "index", "cells", "rows", "segments", "seconds", "solver_calls", "plans_sha256")
            or not integer(block["index"]) or block["index"] != index or not number(block["seconds"])
            or not integer(block["solver_calls"]) or digest(raw) != block["plans_sha256"]):
        raise ValueError("saved block identity or checksum mismatch")
    if not isinstance(block["cells"], list) or len(block["cells"]) != len(CELLS):
        raise ValueError("saved block requires exactly 14 scenario–variant cells")

    expected_keys = set()
    results = {scenario: {} for scenario in episodes}
    inputs = {scenario: input_digest(episode) for scenario, episode in episodes.items()}
    witnesses = {scenario: [] for scenario in episodes}
    for (scenario, variant), cell in zip(CELLS, block["cells"], strict=True):
        identity = cell_identity(protocol, signature, index, scenario, variant, inputs[scenario], settings)
        if (not object_fields(cell, "identity", "actions_sha256", "forecasts_sha256", "trace", "oracle")
                or json_bytes(cell["identity"]) != json_bytes(identity)
                or not checksum(cell["forecasts_sha256"])):
            raise ValueError("saved checkpoint cell identity or forecast digest mismatch")
        if checksum(cell["actions_sha256"]):
            expected_keys.update((f"{scenario}_{variant}_shipment", f"{scenario}_{variant}_activation"))
        elif variant != "D" or cell["actions_sha256"] is not None:
            raise ValueError("missing or invalid checkpoint action digest")

    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        if (len(members) != len(expected_keys) or {member.filename for member in members} !=
                {f"{key}.npy" for key in expected_keys} or any(member.file_size > 1_000_000 for member in members)):
            raise ValueError("unexpected checkpoint NPZ members")
    with np.load(BytesIO(raw), allow_pickle=False) as plans:
        for (scenario, variant), cell in zip(CELLS, block["cells"], strict=True):
            episode = episodes[scenario]
            actions = () if cell["actions_sha256"] is None else _read_actions(
                plans, f"{scenario}_{variant}", cell["actions_sha256"], protocol["weeks"], episode.network.shape)
            result, score = _replay(episode, variant, variant_settings(variant, settings), actions, cell)
            results[scenario][variant] = result
            if variant == "D":
                _check_witness(result, cell["actions_sha256"], score, witnesses[scenario])
            else:
                witnesses[scenario].append((variant, cell["actions_sha256"], score))
    rows, segments = _rows(episodes, results, index)
    if (json_bytes(block["rows"]) != json_bytes(rows) or json_bytes(block["segments"]) != json_bytes(segments)
            or block["solver_calls"] != sum(row["solver_calls"] for row in rows)):
        raise ValueError("saved episode or segment KPIs do not reconcile with the frozen action ledger")
    return block | {"rows": rows, "segments": segments, "checksum": record["checksum"]}


def read_block(directory, protocol, signature, index, settings):
    record_path, plan_path = paths(Path(directory), index)
    try:
        return _verify(read_json(record_path), plan_path.read_bytes(), protocol, signature, index,
                       episodes_for(protocol, index), settings)
    except (AttributeError, BadZipFile, EOFError, IndexError, KeyError, OSError, OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid industrial checkpoint at block {index}: {exc}") from exc
