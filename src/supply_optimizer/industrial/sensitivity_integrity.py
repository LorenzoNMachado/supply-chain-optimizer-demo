"""Semantic checks shared by sensitivity checkpoints and solver-free exports."""

from collections import defaultdict
from itertools import product
from math import fsum, isclose, isfinite


POLICIES = ("fixed", "flexible")
DIMENSIONS = (3, 5, 20)
WEEKS = 24
OUTAGE_WEEK = 9  # One-based published coordinates.
RESERVE_PLANT = 2
COMPONENTS = ("production_cost", "freight_cost", "inventory_holding_cost", "activation_cost")
SUMMARY_AXES = ("plant", "dc", "sku", "lane", "week_plant", "week_dc")
SEGMENT_FIELDS = {
    "plant": ("production_cost", "freight_cost", "activation_cost", "used_hours", "available_hours",
              "capacity_utilization", "decision_stability"),
    "dc": ("freight_cost", "holding_cost", "penalty", "lost_sales_units", "demand_units", "fill_rate",
           "average_inventory", "terminal_inventory", "decision_stability"),
    "sku": ("production_cost", "freight_cost", "activation_cost", "holding_cost", "penalty", "lost_sales_units",
            "demand_units", "fill_rate", "average_inventory", "terminal_inventory", "decision_stability"),
    "lane": ("shipments", "freight_cost"),
    "week_plant": ("used_hours", "available_hours", "binding_share"),
    "week_dc": ("demand_units", "lost_sales_units", "closing_stock", "pre_demand_stock", "storage_limit", "binding_share"),
}
EPISODE_FIELDS = frozenset((
    *COMPONENTS, "realized_operating_cost", "total_realized_modeled_cost", "lost_sales_penalty", "lost_sales_units",
    "demand_units", "fill_rate", "used_hours", "available_hours", "capacity_utilization", "average_inventory",
    "terminal_inventory", "decision_stability", "weeks_with_outcomes", "solver_calls", "fallback_count",
    "fallback_frequency", "timeouts", "available_numeric_duals", "median_reported_gap", "build_seconds", "solver_seconds",
    "median_solver_seconds", "p95_solver_seconds", "forecast_seconds", "action_check_seconds", "validation_seconds",
    "settlement_seconds", "computational_seconds", "p95_decision_seconds", "rolling_revision_units",
    "rolling_revision_count", "forecast_mae", "forecast_wape", "forecast_bias", "base_freight", "premium_cost",
    "qualification_cost", "reserve_cost", "reserve_hours_per_week", "committed_hours", "released_reserve_hours",
    "used_reserve_hours", "alternate_units", "qualified_lanes", "modeled_penalty", "operating_with_options",
    "total_with_options",
))
OPTIONAL = frozenset(("fallback_frequency", "median_reported_gap", "median_solver_seconds", "p95_solver_seconds",
                      "p95_decision_seconds", "rolling_revision_units", "forecast_mae", "forecast_wape", "forecast_bias"))
COUNTS = frozenset(("weeks_with_outcomes", "solver_calls", "fallback_count", "timeouts", "available_numeric_duals",
                    "rolling_revision_count", "qualified_lanes"))


def number(value, field, *, signed=False):
    if type(value) is int and abs(value) > 2**53:
        raise ValueError(f"numeric value outside the exact integer range for {field}")
    if type(value) not in (int, float) or not isfinite(value) or (not signed and value < 0):
        raise ValueError(f"invalid numeric value for {field}")
    return value


def equal(actual, expected, field):
    if expected is None:
        if actual is not None:
            raise ValueError(f"unreconciled {field}: expected an unavailable value")
    elif not isclose(number(actual, field, signed=True), expected, abs_tol=1e-7, rel_tol=4e-12):
        raise ValueError(f"unreconciled {field}: {actual} versus {expected}")


def bounded(value, limit, field):
    if value > limit and not isclose(value, limit, abs_tol=1e-9, rel_tol=4e-12):
        raise ValueError(f"{field} exceeds its physical limit")


def segment_keys(shape):
    p, d, k = shape
    base = {(axis, i) for axis, size in (("plant", p), ("dc", d), ("sku", k)) for i in range(1, size + 1)}
    for axis, height, width in (("lane", p, d), ("week_plant", WEEKS, p), ("week_dc", WEEKS, d)):
        base.update((axis, f"{i}-{j}") for i, j in product(range(1, height + 1), range(1, width + 1)))
    return base


def route_sets(case, policy, incumbent):
    fixed = {(plant, dc) for dc, plant in enumerate(incumbent, 1)}
    if policy == "fixed":
        return fixed, set()
    all_alternates = set(product(range(1, DIMENSIONS[0] + 1), range(1, DIMENSIONS[1] + 1))) - fixed
    single = {(2, 1)}
    alternates = {"single": single, "coverage": single | {(3, 4)}, "full": all_alternates,
                  "ablate": all_alternates - single}[case["routes"]]
    return fixed | alternates, alternates


def validate_episode(row, case, alternates):
    if row.keys() != EPISODE_FIELDS | {"case", "index", "policy"}:
        raise ValueError("unexpected sensitivity episode fields")
    for field in EPISODE_FIELDS:
        value = row[field]
        if field not in OPTIONAL or value is not None:
            number(value, field, signed=field == "forecast_bias")
        if field in COUNTS and type(value) is not int:
            raise ValueError(f"invalid integer count for {field}")
    for field in ("weeks_with_outcomes", "solver_calls"):
        equal(row[field], WEEKS, field)
    for field in ("fallback_count", "timeouts", "available_numeric_duals", "rolling_revision_count"):
        bounded(row[field], WEEKS, field)
    bounded(row["used_hours"], row["available_hours"], "used capacity")
    bounded(row["lost_sales_units"], row["demand_units"], "lost sales")
    bounded(row["used_reserve_hours"], row["released_reserve_hours"], "used reserve hours")
    bounded(row["released_reserve_hours"], row["committed_hours"], "released reserve hours")
    bounded(row["used_reserve_hours"], row["used_hours"], "reserve share of used capacity")
    if not alternates:
        equal(row["alternate_units"], 0., "alternate volume")
    reserve = row["reserve_hours_per_week"]
    if row["policy"] == "fixed" or case["reserve_fraction"] == 0:
        equal(reserve, 0., "reserve options without a contract")
    elif reserve <= 0.:
        raise ValueError("reserve contract requires positive contracted capacity")
    base_cost = fsum(row[field] for field in COMPONENTS)
    operating = base_cost + row["reserve_cost"] + row["qualification_cost"]
    loss = row["lost_sales_penalty"]
    constraint = {
        "qualified_lanes": len(alternates), "commitment": reserve * WEEKS,
        "released": reserve * case["duration"] if case["loss"] else 0.,
        "reserve_cost": row["committed_hours"] * case["reserve_price"],
        "qualification_cost": len(alternates) * case["qualification"],
        "premium_cost": row["alternate_units"] * case["premium"],
        "freight_cost": row["base_freight"] + row["premium_cost"],
        "realized_operating_cost": base_cost, "total_realized_modeled_cost": base_cost + loss,
        "operating_with_options": operating, "modeled_penalty": loss * case["penalty"],
        "total_with_options": operating + loss * case["penalty"],
        "fill_rate": 1. - row["lost_sales_units"] / row["demand_units"] if row["demand_units"] else 1.,
        "capacity_utilization": row["used_hours"] / row["available_hours"] if row["available_hours"] else 0.,
        "fallback_frequency": row["fallback_count"] / WEEKS,
    }
    for field, expected in constraint.items():
        equal(row[{"commitment": "committed_hours", "released": "released_reserve_hours"}.get(field, field)],
              expected, field)


def validate_segments(segments, episode, routes, alternates, *, shape=DIMENSIONS, samples=None):
    """Reconcile one trajectory's aggregated ledger, or policy means at the same grain."""
    keys = {}
    by_axis = defaultdict(list)
    identifiers = {"case", "policy", "axis", "id"} | ({"index"} if samples is None else {"n"})
    for row in segments:
        axis, ident = row["axis"], row["id"]
        if (type(axis) is not str or axis not in SEGMENT_FIELDS or type(ident) not in (str, int)
                or (axis in ("lane", "week_plant", "week_dc") and type(ident) is not str)):
            raise ValueError("invalid segment axis or identity")
        expected = identifiers | set(SEGMENT_FIELDS[axis])
        if axis == "lane" and samples is None:
            expected |= {"alternate"}
        if row.keys() != expected or (axis, ident) in keys:
            raise ValueError("unexpected or duplicate segment fields")
        for field in SEGMENT_FIELDS[axis]:
            number(row[field], f"{axis} {field}")
        if axis in ("plant", "dc", "sku") and (type(ident) is not int or ident < 1):
            raise ValueError("invalid integer segment identity")
        if samples is not None:
            equal(row["n"], samples, "segment coverage")
        if axis == "lane":
            lane = tuple(map(int, ident.split("-")))
            if samples is None and row["alternate"] is not (lane in alternates):
                raise ValueError("alternate route identity mismatch")
            if lane not in routes and (row["shipments"] != 0. or row["freight_cost"] != 0.):
                raise ValueError("flow on an unqualified lane")
        if axis in ("plant", "week_plant"):
            if row["available_hours"] == 0. and row["used_hours"] != 0.:
                raise ValueError("positive use of unavailable plant capacity")
            bounded(row["used_hours"], row["available_hours"], "segment capacity use")
        if axis == "week_dc":
            bounded(row["closing_stock"], row["pre_demand_stock"], "closing inventory")
            bounded(row["pre_demand_stock"], row["storage_limit"], "pre-demand inventory")
        if "lost_sales_units" in row:
            bounded(row["lost_sales_units"], row["demand_units"], "segment lost sales")
        for ratio in ("binding_share", "fill_rate", "capacity_utilization"):
            if ratio in row:
                bounded(row[ratio], 1., ratio)
        if samples is None and axis in ("plant", "dc", "sku"):
            if axis == "plant":
                expected_rate = row["used_hours"] / row["available_hours"] if row["available_hours"] else 0.
                equal(row["capacity_utilization"], expected_rate, "plant utilization")
            else:
                expected_rate = 1. - row["lost_sales_units"] / row["demand_units"] if row["demand_units"] else 1.
                equal(row["fill_rate"], expected_rate, "segment fill")
        keys[axis, ident] = row
        by_axis[axis].append(row)
    if set(keys) != segment_keys(shape):
        raise ValueError("incomplete segment identities")

    for episode_field, field, axes in (
        ("production_cost", "production_cost", ("plant", "sku")),
        ("freight_cost", "freight_cost", ("plant", "dc", "sku", "lane")),
        ("activation_cost", "activation_cost", ("plant", "sku")),
        ("inventory_holding_cost", "holding_cost", ("dc", "sku")),
        ("lost_sales_penalty", "penalty", ("dc", "sku")),
        ("lost_sales_units", "lost_sales_units", ("dc", "sku", "week_dc")),
        ("demand_units", "demand_units", ("dc", "sku", "week_dc")),
        ("used_hours", "used_hours", ("plant", "week_plant")),
        ("available_hours", "available_hours", ("plant", "week_plant")),
        ("average_inventory", "average_inventory", ("dc", "sku")),
        ("terminal_inventory", "terminal_inventory", ("dc", "sku")),
        ("decision_stability", "decision_stability", ("dc", "sku", "plant")),
    ):
        for axis in axes:
            equal(fsum(row[field] for row in by_axis[axis]), episode[episode_field], f"{axis} {field} rollup")
    equal(fsum(keys["lane", f"{plant}-{dc}"]["shipments"] for plant, dc in alternates),
          episode["alternate_units"], "alternate shipment rollup")
    return keys
