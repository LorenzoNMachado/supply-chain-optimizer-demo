"""Paired development experiments for route and standby capacity economics."""

from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from json import loads
from math import fsum, isclose
from pathlib import Path
from time import perf_counter, time

import numpy as np
import pandas as pd
from scipy.stats import t

from ..artifacts import source_revision
from ..prospective.checkpoint import digest, input_digest, json_bytes, read_json, write_json
from ..prospective.environment import Event, generate
from ..prospective.information import operating_calendar
from ..prospective.policies import Settings, optimize
from ..prospective.reports import episode_metrics, segment_metrics
from ..prospective.simulation import run_episode
from ..prospective.validation import certify_ledger
from .sources import file_hash
from .sensitivity_integrity import (
    POLICIES, bounded, equal, number, route_sets, validate_episode, validate_segments,
)
from .study import _locked, _runtime, _write_csv
from .study_design import evidence_source


INDICES = tuple(range(300, 308))
WEEKS = 24
OUTAGE_START, OUTAGE_PLANT, RESERVE_PLANT = 8, 0, 1
SINGLE = ((1, 0),)
COVERAGE = (*SINGLE, (2, 3))
VALUATIONS = (0., .25, .5, 1., 2.)
QUALIFICATION_SWEEP = (0., 10_000., 25_000., 50_000., 100_000., 250_000., 500_000.)
SETTINGS = Settings(horizon=1, protection_quantile=.90)
SCHEMA = 2


@dataclass(frozen=True)
class Case:
    name: str
    loss: float
    duration: int
    routes: str
    callable_only: bool = False
    premium: float = 0.
    reserve_fraction: float = 0.
    reserve_price: float = 0.
    qualification: float = 0.
    penalty: float = 1.
    stock: float | None = .90


CASES = (
    Case("normal_single", 0., 2, "single"),
    Case("normal_full", 0., 2, "full"),
    Case("half_outage_single", .5, 2, "single"),
    Case("full_outage_single", 1., 2, "single"),
    Case("long_full", 1., 4, "full"),
    Case("long_ablation", 1., 4, "ablate"),
    Case("long_callable", 1., 4, "coverage", callable_only=True),
    Case("long_reserve", 1., 4, "coverage", callable_only=True, reserve_fraction=.25, reserve_price=2.),
    Case("long_premium", 1., 4, "full", premium=35.),
    Case("long_low_penalty", 1., 4, "full", penalty=.5),
    Case("long_no_stock", 1., 4, "full", stock=None),
    Case("long_high_stock", 1., 4, "full", stock=.98),
)


def alternatives(network, scope):
    fixed = network.routing(True)
    if scope in {"full", "ablate"}:
        enabled = (network.lanes & ~fixed).copy()
        if scope == "ablate":
            enabled[SINGLE[0]] = False
    else:
        enabled = np.zeros_like(fixed)
        for lane in SINGLE if scope == "single" else COVERAGE:
            enabled[lane] = True
    return enabled & network.lanes & ~fixed


def configure(base, case, *, flexible):
    enabled = alternatives(base.network, case.routes) if flexible else np.zeros_like(base.network.lanes)
    fixed = base.network.routing(True)
    network = replace(base.network, lanes=fixed | enabled,
                      freight=base.network.freight + enabled * case.premium if flexible else base.network.freight)
    events = tuple(Event("capacity", week, week, week + 1, OUTAGE_PLANT, 1 - case.loss)
                   for week in range(OUTAGE_START, OUTAGE_START + case.duration) if case.loss)
    reserve_hours = float(base.network.capacity[RESERVE_PLANT] * case.reserve_fraction) if flexible else 0.
    if reserve_hours and case.loss:
        events += tuple(Event("capacity", week, week, week + 1, RESERVE_PLANT, 1 + case.reserve_fraction)
                        for week in range(OUTAGE_START, OUTAGE_START + case.duration))
    return replace(base, network=network, truth=replace(base.truth, events=events)), enabled, reserve_hours


def _option_optimizer(case, nominal):
    def plan(view, forecast, settings, *, fixed):
        if case.callable_only and view.capacity[OUTAGE_PLANT, 0] >= nominal:
            view = replace(view, network=replace(view.network, lanes=view.network.routing(True)))
        return optimize(view, forecast, settings, fixed=fixed)
    return plan


def option_ledger(base, episode, outcomes, enabled, reserve_hours, case, *, flexible):
    """Reprice each surcharge from executed quantities and check the option release."""
    fraction = Fraction
    native_cost = certify_ledger(episode, outcomes, fixed=not flexible)
    base_freight = fraction()
    premium = fraction()
    alternate_units = fraction()
    used_reserve = 0.
    for outcome in outcomes:
        active = outcome.capacity[OUTAGE_PLANT] < base.network.capacity[OUTAGE_PLANT]
        if case.callable_only and not active and np.any(outcome.action.shipments[enabled]):
            raise ValueError("alternate lane used outside its released outage window")
        excess = max(0., outcome.hours_used[RESERVE_PLANT] - base.network.capacity[RESERVE_PLANT])
        if excess and not (active and reserve_hours and excess <= reserve_hours + 1e-10):
            raise ValueError("reserve usage outside the contracted and released capacity")
        used_reserve += excess
        for p, w, k in zip(*np.nonzero(outcome.action.shipments), strict=True):
            qty = fraction(outcome.action.shipments[p, w, k])
            original = fraction(base.network.freight[p, w])
            base_freight += qty * original
            if enabled[p, w]:
                alternate_units += qty
                # The solver's binary64 tariff is exactly the tariff used for realized accounting.
                premium += qty * (fraction(episode.network.freight[p, w]) - original)
    freight = fsum(row.costs[1] for row in outcomes)
    if not isclose(freight, float(base_freight + premium), rel_tol=1e-12, abs_tol=1e-7):
        raise ValueError("independent lane and base freight charges do not reconcile")
    qualification = case.qualification * int(enabled.sum()) if flexible else 0.
    reserve_fee = reserve_hours * len(outcomes) * case.reserve_price
    operating = fsum(row.operating for row in outcomes)
    lost = fsum(row.costs[-1] for row in outcomes)
    if not isclose(float(native_cost), operating + lost, rel_tol=1e-12, abs_tol=1e-7):
        raise ValueError("pricing options must preserve the exact trajectory reconciliation")
    return {
        "base_freight": float(base_freight), "premium_cost": float(premium),
        "qualification_cost": qualification, "reserve_cost": reserve_fee,
        "reserve_hours_per_week": reserve_hours,
        "committed_hours": reserve_hours * len(outcomes),
        "released_reserve_hours": reserve_hours * case.duration if case.loss else 0.,
        "used_reserve_hours": used_reserve, "alternate_units": float(alternate_units),
        "qualified_lanes": int(enabled.sum()), "modeled_penalty": lost * case.penalty,
        "operating_with_options": operating + reserve_fee + qualification,
        "total_with_options": operating + reserve_fee + qualification + lost * case.penalty,
    }


def _details(episode, result, enabled):
    shipments = np.stack([item.action.shipments for item in result.outcomes])
    lane = [{"axis": "lane", "id": f"{p+1}-{w+1}", "shipments": shipments[:, p, w].sum(),
             "freight_cost": sum(np.dot(item.action.shipments[p, w], np.full(episode.network.shape[2], item.freight[p, w]))
                                 for item in result.outcomes),
             "alternate": bool(enabled[p, w])} for p, w in np.ndindex(episode.network.lanes.shape)]
    weekly = []
    for row in result.outcomes:
        for plant, (used, available) in enumerate(zip(row.hours_used, row.capacity, strict=True), 1):
            weekly.append({"axis": "week_plant", "id": f"{row.week+1}-{plant}", "used_hours": used,
                           "available_hours": available,
                           "binding_share": float(available > 0 and isclose(used, available, rel_tol=1e-9))})
        for dc in range(episode.network.shape[1]):
            stock = fsum(map(float, row.closing.exact_stock[dc])) + row.served[dc].sum()
            weekly.append({"axis": "week_dc", "id": f"{row.week+1}-{dc+1}",
                           "demand_units": row.demand[dc].sum(), "lost_sales_units": row.lost[dc].sum(),
                           "closing_stock": row.closing.stock[dc].sum(), "pre_demand_stock": stock,
                           "storage_limit": episode.network.storage[dc],
                           "binding_share": float(isclose(stock, episode.network.storage[dc], rel_tol=1e-9))})
    return [*segment_metrics(episode.network, result), *lane, *weekly]


def cost_pair(fixed, flexible, case, index):
    fixed_op = fixed["realized_operating_cost"]
    gross = (fixed_op - flexible["realized_operating_cost"] + flexible["premium_cost"]
             + fixed["modeled_penalty"] - flexible["modeled_penalty"])
    units = flexible["alternate_units"]
    lanes = flexible["qualified_lanes"]
    return {
        "case": case.name, "index": index, "gross_option_value": gross,
        "net_option_value": fixed["total_with_options"] - flexible["total_with_options"],
        "operating_gain": fixed["operating_with_options"] - flexible["operating_with_options"],
        "penalty_gain": fixed["modeled_penalty"] - flexible["modeled_penalty"],
        "production_gain": fixed["production_cost"] - flexible["production_cost"],
        "base_freight_gain": fixed["base_freight"] - flexible["base_freight"],
        "activation_gain": fixed["activation_cost"] - flexible["activation_cost"],
        "holding_gain": fixed["inventory_holding_cost"] - flexible["inventory_holding_cost"],
        "fill_gain": flexible["fill_rate"] - fixed["fill_rate"],
        "shortage_units_avoided": fixed["lost_sales_units"] - flexible["lost_sales_units"],
        "qualification_ceiling": gross if lanes else None,
        "qualification_per_lane_ceiling": gross / lanes if lanes else None,
        "premium_per_unit_ceiling": gross / units if units > 0 else None,
        "premium_per_unit_after_fixed_fees": (gross - flexible["reserve_cost"] - flexible["qualification_cost"]) / units
        if units > 0 else None,
        "standby_hours_ceiling": (gross - flexible["premium_cost"] - flexible["qualification_cost"])
        / flexible["committed_hours"] if flexible["committed_hours"] > 0 else None,
        "alternate_units": units, "premium_cost": flexible["premium_cost"],
        "qualification_cost": flexible["qualification_cost"], "reserve_cost": flexible["reserve_cost"],
        "committed_hours": flexible["committed_hours"], "released_reserve_hours": flexible["released_reserve_hours"],
        "used_reserve_hours": flexible["used_reserve_hours"],
    }


def _block(index, cases, base):
    episodes, pairs, detail = [], [], []
    windows = []
    fixed_runs = {}
    used_calls = 0
    for case in cases:
        settings = replace(SETTINGS, protection_quantile=case.stock, planning_penalty_factor=case.penalty)
        by_policy = {}
        for label, flexible in (("fixed", False), ("flexible", True)):
            episode, routes, reserve = configure(base, case, flexible=flexible)
            key = (case.loss, case.duration if case.loss else 0, case.stock, case.penalty)
            if flexible or key not in fixed_runs:
                result = run_episode(episode, "C" if flexible else "B", settings,
                                     optimizer=_option_optimizer(case, base.network.capacity[OUTAGE_PLANT])
                                     if flexible else optimize)
                used_calls += sum(item["solver"] is not None for item in result.trace)
                if not flexible:
                    fixed_runs[key] = result
            else:
                result = fixed_runs[key]
            row = {"case": case.name, "index": index, "policy": label}
            by_policy[label] = episode_metrics(result) | row | option_ledger(
                base, episode, result.outcomes, routes, reserve, case, flexible=flexible)
            episodes.append(by_policy[label])
            detail.extend(row | line for line in _details(episode, result, routes))
            for outcome in result.outcomes:
                for plant, dc in zip(*np.nonzero(routes), strict=True):
                    windows.append(row | {"week": outcome.week + 1, "lane": f"{plant+1}-{dc+1}",
                                          "shipments": outcome.action.shipments[plant, dc].sum()})
        pairs.append(cost_pair(by_policy["fixed"], by_policy["flexible"], case, index))
    return {"index": index, "calls": used_calls, "episodes": episodes, "pairs": pairs,
            "segments": detail, "route_windows": windows}


def _expected_calls(cases):
    unique_fixed = {(c.loss, c.duration if c.loss else 0, c.stock, c.penalty) for c in cases}
    return WEEKS * (len(cases) + len(unique_fixed))


def _spread(values):
    values = np.asarray(values, dtype=float)
    q = float(values.mean())
    spread = float(values.std(ddof=1)) if len(values) > 1 else None
    # Descriptive paired marginal interval over development realizations.
    width = float(t.ppf(.975, len(values)-1) * spread / len(values)**.5) if spread is not None else None
    return {"n": len(values), "mean": q, "sd": spread, "lower": q - width if width is not None else None,
            "upper": q + width if width is not None else None, "minimum": float(values.min()),
            "maximum": float(values.max()), "positive": int((values > 0).sum())}


def _summaries(pairs, episodes, details):
    summary = []
    for key, group in pairs.groupby("case", sort=False):
        for metric in ("gross_option_value", "net_option_value", "operating_gain", "penalty_gain",
                       "fill_gain", "shortage_units_avoided", "premium_per_unit_ceiling",
                       "standby_hours_ceiling"):
            sample = group[metric].dropna()
            if len(sample):
                summary.append({"case": key, "metric": metric, **_spread(sample)})
    joined = episodes.set_index(["case", "index", "policy"])
    sensitivity = []
    for case, index in episodes.groupby(["case", "index"]).groups:
        fixed = joined.loc[case, index, "fixed"]
        flex = joined.loc[case, index, "flexible"]
        for factor in VALUATIONS:
            for fee in QUALIFICATION_SWEEP:
                value = (fixed.operating_with_options - flex.operating_with_options
                         + factor * (fixed.lost_sales_penalty - flex.lost_sales_penalty) - fee * flex.qualified_lanes)
                sensitivity.append({"case": case, "index": index, "valuation_multiplier": factor,
                                    "additional_fee_per_lane": fee, "net_value": value})
    sensitivity = pd.DataFrame(sensitivity).groupby(
        ["case", "valuation_multiplier", "additional_fee_per_lane"])["net_value"].agg(
        n="count", mean="mean", minimum="min", maximum="max").reset_index()
    frontier_names = ["long_no_stock", "long_full", "long_high_stock"]
    frontier = episodes[episodes.case.isin(frontier_names)].groupby(
        ["case", "policy"])[["operating_with_options", "fill_rate", "average_inventory", "lost_sales_units",
                             "modeled_penalty", "reserve_cost", "qualification_cost", "premium_cost"]].mean().reset_index()
    frontier["n"] = episodes.groupby(["case", "policy"]).size().reindex(
        pd.MultiIndex.from_frame(frontier[["case", "policy"]])).to_numpy()
    frontier["nondominated"] = [
        not ((frontier.operating_with_options <= x.operating_with_options)
             & (frontier.fill_rate >= x.fill_rate)
             & ((frontier.operating_with_options < x.operating_with_options)
                | (frontier.fill_rate > x.fill_rate))).any() for x in frontier.itertuples()
    ]
    group = details.groupby(["case", "policy", "axis", "id"])
    granularity = group.mean(numeric_only=True).drop(columns="index")
    granularity["n"] = group.size()
    return pd.DataFrame(summary), sensitivity, frontier, granularity.reset_index()


def _incremental(episodes):
    options = episodes[episodes.policy == "flexible"].set_index(["index", "case"])
    comparisons = (
        ("reserve", "long_callable", "long_reserve"),
        ("one_lane_ablation", "long_ablation", "long_full"),
        ("reoptimized_premium", "long_full", "long_premium"),
        ("reoptimized_penalty_common_valuation", "long_full", "long_low_penalty"),
    )
    rows = []
    for name, base, treatment in comparisons:
        for index in sorted(episodes["index"].unique()):
            a, b = options.loc[index, base], options.loc[index, treatment]
            gain = a.operating_with_options - b.operating_with_options + a.lost_sales_penalty - b.lost_sales_penalty
            rows.append(dict(comparison=name, index=index, base=base, treatment=treatment, net_value=gain,
                             operating_gain=a.operating_with_options - b.operating_with_options,
                             penalty_gain=a.lost_sales_penalty - b.lost_sales_penalty, fill_gain=b.fill_rate - a.fill_rate,
                             volume_change=b.alternate_units - a.alternate_units,
                             incremental_commitment_ceiling=(gain + b.reserve_cost - a.reserve_cost) / b.committed_hours
                             if name == "reserve" and b.committed_hours > 0 else None))
    return pd.DataFrame(rows)


def _check_operational_totals(base, case, row, segments, alternates, windows):
    episode, _, reserve = configure(base, case, flexible=row["policy"] == "flexible")
    network = episode.network
    periods = tuple(range(1, WEEKS + 1))
    expected = {(week, f"{p}-{d}") for week in periods for p, d in alternates}
    actual = {}
    for item in windows:
        if (set(item) != {"case", "index", "policy", "week", "lane", "shipments"}
                or type(item["week"]) is not int or type(item["lane"]) is not str
                or (item["week"], item["lane"]) in actual):
            raise ValueError("invalid or duplicate weekly route identity")
        actual[item["week"], item["lane"]] = number(item["shipments"], "weekly alternate flow")
    if set(actual) != expected:
        raise ValueError("missing or unexpected weekly route cells")
    for p, d in alternates:
        lane = f"{p}-{d}"
        equal(fsum(actual[week, lane] for week in periods), segments["lane", lane]["shipments"],
              "weekly alternate route rollup")
    if case.callable_only:
        active = range(OUTAGE_START + 1, OUTAGE_START + 1 + case.duration) if case.loss else ()
        if any(qty != 0. and week not in active for (week, _), qty in actual.items()):
            raise ValueError("alternate flow outside its availability window")

    capacity, _ = operating_calendar(network, episode.truth.events, 0, WEEKS, announced_through=WEEKS - 1)
    used_reserve = 0.
    for week in periods:
        for plant in range(network.shape[0]):
            activity = segments["week_plant", f"{week}-{plant+1}"]
            equal(activity["available_hours"], capacity[plant, week-1], "released weekly plant capacity")
            if plant == RESERVE_PLANT:
                used_reserve += max(0., activity["used_hours"] - base.network.capacity[plant])
    equal(row["reserve_hours_per_week"], reserve, "contracted reserve hours")
    equal(row["used_reserve_hours"], used_reserve, "used reserve hours reconstructed from weekly loads")
    for dc in range(network.shape[1]):
        opening = float(episode.initial.stock[dc].sum())
        inbound = []
        for week in periods:
            activity = segments["week_dc", f"{week}-{dc+1}"]
            equal(activity["demand_units"], episode.truth.demand[dc, :, week-1].sum(), "released DC demand")
            equal(activity["storage_limit"], network.storage[dc], "DC storage limit")
            received = activity["pre_demand_stock"] - opening
            bounded(opening, activity["pre_demand_stock"], "opening inventory")
            inbound.append(received)
            opening = activity["closing_stock"]
            served = activity["demand_units"] - activity["lost_sales_units"]
            equal(activity["pre_demand_stock"], opening + served, "weekly DC material balance")
        equal(fsum(inbound), fsum(segments["lane", f"{plant}-{dc+1}"]["shipments"]
                                  for plant in range(1, network.shape[0] + 1)), "DC inbound route totals")
    for (axis, idx), item in segments.items():
        if axis == "lane":
            p, d = (int(part) - 1 for part in idx.split("-"))
            equal(item["freight_cost"], item["shipments"] * network.freight[p, d], "lane tariff")
        elif axis == "sku":
            equal(item["penalty"], item["lost_sales_units"] * network.penalty[idx-1], "SKU shortage valuation")
            equal(item["holding_cost"], item["average_inventory"] * WEEKS * network.holding[idx-1], "SKU holding cost")


def _valid_block(record, identity, cases, call_count, base):
    """Validate the saved evidence before a block is accepted or republished."""
    if not isinstance(record, dict) or set(record) != {"identity", "block", "sha256"}:
        raise ValueError("invalid sensitivity checkpoint envelope")
    block = record["block"]
    if not isinstance(block, dict) or set(block) != {"index", "calls", "episodes", "pairs", "segments", "route_windows"}:
        raise ValueError("unsupported sensitivity checkpoint schema; use the pinned executive archive for historical evidence")
    if (json_bytes(record["identity"]) != json_bytes(identity)
            or record["sha256"] != digest(json_bytes({"identity": identity, "block": block}))
            or type(block.get("index")) is not int or block["index"] != identity["index"]
            or type(block.get("calls")) is not int or block["calls"] != call_count):
        raise ValueError("sensitivity checkpoint identity or checksum mismatch")
    cells = {(case.name, policy) for case in cases for policy in POLICIES}
    groups = {}
    for name in ("episodes", "segments", "route_windows"):
        values = block[name]
        if not isinstance(values, list):
            raise ValueError("invalid sensitivity checkpoint dimensions")
        groups[name] = {key: [] for key in cells}
        for row in values:
            if not isinstance(row, dict) or type(row.get("index")) is not int or row["index"] != identity["index"]:
                raise ValueError("invalid checkpoint row identity")
            key = (row.get("case"), row.get("policy"))
            if any(type(value) is not str for value in key) or key not in cells:
                raise ValueError("unknown sensitivity checkpoint cell")
            groups[name][key].append(row)
    if any(len(items) != 1 for items in groups["episodes"].values()):
        raise ValueError("sensitivity checkpoint missing or duplicating required policy cells")
    by_key = {key: items[0] for key, items in groups["episodes"].items()}
    incumbent = tuple(int(plant) + 1 for plant in base.network.incumbent)
    for case in cases:
        for policy in POLICIES:
            key = case.name, policy
            row = by_key[key]
            routes, alternates = route_sets(asdict(case), policy, incumbent)
            validate_episode(row, asdict(case), alternates)
            segments = validate_segments(groups["segments"][key], row, routes, alternates, shape=base.network.shape)
            _check_operational_totals(base, case, row, segments, alternates, groups["route_windows"][key])
    expected = [cost_pair(by_key[case.name, "fixed"], by_key[case.name, "flexible"], case, block["index"]) for case in cases]
    if json_bytes(expected) != json_bytes(block["pairs"]):
        raise ValueError("sensitivity checkpoint pair arithmetic changed")
    return block


def run(output, *, count=8, max_calls=4608, wall_seconds=900., preflight=False):
    """Run a predeclared prefix of matched development cases under a hard solver-call ceiling."""
    if (type(count) is not int or not 1 <= count <= len(INDICES) or type(max_calls) is not int
            or not _expected_calls(CASES) <= max_calls <= 4608 or not np.isfinite(wall_seconds)
            or not 0 < wall_seconds <= 900):
        raise ValueError("invalid sensitivity budget")
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    revision = source_revision()
    budget = {"max_calls": max_calls, "wall_seconds": wall_seconds, "reservation_per_block": _expected_calls(CASES)}
    design = {"schema_version": SCHEMA, "source": revision, "source_digest": evidence_source(), "runtime": _runtime(),
              "namespace": "development", "indices": list(INDICES[:count]), "weeks": WEEKS,
              "cases": [asdict(case) for case in CASES], "initial_settings": asdict(SETTINGS), "budget": budget,
              "event_calendar": {"closure_plant": 1, "reserve_plant": 2, "start_week": OUTAGE_START + 1,
                                 "announcement": "each affected week at decision time",
                                 "scenario_weight": "none; every case is conditional"},
              "inference": "exploratory development; marginal 95% paired t intervals without multiplicity adjustment"}
    signature = digest(json_bytes(design))
    path = directory / "progress.json"
    start = perf_counter()
    blocks = []
    with _locked(directory):
        progress = read_json(path) if path.exists() else {
            "signature": signature, "reservations": [], "elapsed_seconds": 0., "pending_since": None}
        if progress["signature"] != signature:
            raise ValueError("sensitivity resume requires the original design, source and runtime")
        attempts = progress["reservations"]
        if (not isinstance(attempts, list) or any(type(item) is not int for item in attempts)
                or attempts != sorted(attempts)
                or list(dict.fromkeys(attempts)) != design["indices"][:len(set(attempts))]
                or len(attempts) * budget["reservation_per_block"] > max_calls):
            raise ValueError("invalid sensitivity reservation ledger")
        elapsed = progress["elapsed_seconds"]
        pending = progress["pending_since"]
        if (type(elapsed) not in (int, float) or not np.isfinite(elapsed) or elapsed < 0
                or pending is not None and (type(pending) not in (int, float) or not 0 < pending <= time())):
            raise ValueError("invalid sensitivity time ledger")
        if pending is not None:
            elapsed += time() - pending
        for index in design["indices"]:
            base = generate("development", index, "normal", weeks=WEEKS)
            identity = {"signature": signature, "index": index, "input_digest": input_digest(base)}
            checkpoint = directory / f"block-{index}.json"
            if checkpoint.exists():
                if index not in attempts:
                    raise ValueError("sensitivity checkpoint has no reservation")
                block = _valid_block(read_json(checkpoint), identity, CASES, budget["reservation_per_block"], base)
            else:
                if ((preflight and blocks) or (len(attempts) + 1) * budget["reservation_per_block"] > max_calls
                        or elapsed + perf_counter() - start >= wall_seconds):
                    break
                attempts.append(index)
                progress.update(elapsed_seconds=elapsed + perf_counter() - start, pending_since=time())
                write_json(path, progress)
                block = loads(json_bytes(_block(index, CASES, base)))
                material = {"identity": identity, "block": block}
                record = material | {"sha256": digest(json_bytes(material))}
                _valid_block(record, identity, CASES, budget["reservation_per_block"], base)
                write_json(checkpoint, record)
                print(f"Development block {index} verified ({block['calls']} solver calls)", flush=True)
            blocks.append(block)
        total_elapsed = elapsed + perf_counter() - start
        progress.update(elapsed_seconds=total_elapsed, pending_since=None)
        write_json(path, progress)
        manifest = design | {
            "signature": signature, "completed_indices": [block["index"] for block in blocks],
            "status": "complete" if len(blocks) == count else "partial",
            "solver_calls": sum(block["calls"] for block in blocks),
            "reserved_calls": len(attempts) * budget["reservation_per_block"],
            "seconds_this_run": perf_counter() - start, "cumulative_seconds": total_elapsed,
        }
        if blocks:
            episodes, pairs, details = [pd.DataFrame([row for block in blocks for row in block[name]])
                                        for name in ("episodes", "pairs", "segments")]
            summary, sensitivity, frontier, segments = _summaries(pairs, episodes, details)
            tables = dict(episodes=episodes, pairs=pairs, summary=summary, sensitivity=sensitivity,
                          frontier=frontier, segments=segments, incremental=_incremental(episodes))
            for name, table in tables.items():
                _write_csv(directory / f"{name}.csv", table)
            manifest["assets"] = {f"{name}.csv": file_hash(directory / f"{name}.csv") for name in tables}
            # Counts are over real dispatches elsewhere; these describe the policies scored in the pair table.
            manifest["scored_policy_fallbacks"] = int(episodes.fallback_count.sum())
            manifest["scored_policy_timeouts"] = int(episodes.timeouts.sum())
        write_json(directory / "manifest.json", manifest)
    return manifest
