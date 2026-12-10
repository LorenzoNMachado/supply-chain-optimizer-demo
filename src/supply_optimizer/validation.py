"""Validate schedules from business constraints, without using MILP rows or KPIs."""

from dataclasses import dataclass

import numpy as np

from .data import Case
from .numerics import ZERO_NOISE, UnsupportedNumericalScale, binary64, canonical_case


FEASIBILITY_ATOL = 1e-5
FEASIBILITY_RTOL = 1e-9
INTEGRALITY_ATOL = 1e-6
OBJECTIVE_ATOL = 1e-5
OBJECTIVE_RTOL = 1e-9


@dataclass
class Schedule:
    shipments: np.ndarray
    inventory: np.ndarray
    lost: np.ndarray
    active: np.ndarray


@dataclass(frozen=True)
class ValidationReport:
    violations: dict[str, float]
    costs: dict[str, float]

    @property
    def feasible(self):
        return not self.violations


def sanitize_solver_schedule(case, plan, *, incumbent_only):
    """Canonicalize only a solver candidate's documented roundoff before full validation."""
    if any(value.dtype.kind not in "iuf" or not np.isfinite(value).all()
           for value in (plan.shipments, plan.inventory, plan.lost, plan.active)):
        raise ValueError("solver decision vector must contain finite real numbers")
    active = np.where(np.abs(plan.active - np.rint(plan.active)) <= INTEGRALITY_ATOL,
                      np.rint(plan.active), plan.active)
    allowed = case.allowed_lanes(incumbent_only)[:, :, None, None] & (active[:, None, :, None] == 1)
    allowed = allowed & (case.capacity[:, None, None, :] > 0)
    if case.plant_sku_available is not None:
        allowed &= case.plant_sku_available[:, None, :, None]
    shipments = np.where(((plan.shipments < 0) | ~allowed) & (np.abs(plan.shipments) <= ZERO_NOISE),
                         0.0, plan.shipments)
    inventory, lost = (np.where((value < 0) & (value >= -ZERO_NOISE), 0.0, value)
                       for value in (plan.inventory, plan.lost))
    change = max(float(np.max(np.abs(after - before))) for after, before in
                 zip((shipments, inventory, lost, active), (plan.shipments, plan.inventory, plan.lost, plan.active)))
    return Schedule(shipments, inventory, lost, active), change


def verify_plan(case: Case, plan: Schedule, *, incumbent_only=False, expected_objective=None):
    """Return violated rules and independently priced components for a candidate plan."""
    case = canonical_case(case)
    p, w, k, t = case.shape
    shapes = {"shipments": (p, w, k, t), "inventory": (w, k, t), "lost": (w, k, t), "active": (p, k)}
    data = {}
    for name, shape in shapes.items():
        value = getattr(plan, name, None)
        if (not isinstance(value, np.ndarray) or value.shape != shape or value.dtype.kind not in "iuf"
                or not np.isfinite(value).all()):
            raise ValueError(f"{name} must be a finite numeric array with shape {shape}")
        data[name] = binary64(value, name)

    shipped, stock, lost, active = (data[name] for name in shapes)
    violations = {}

    def check(name, excess, reference=0, *, atol=FEASIBILITY_ATOL, rtol=FEASIBILITY_RTOL):
        tolerance = atol + rtol * np.abs(reference)
        if np.any(~np.isfinite(excess)):
            violations[name] = float("inf")
        elif np.any(excess > tolerance):
            violations[name] = float(np.max(excess))

    # Check domains and structural zeros before using any aggregated quantities.
    check("negative_shipments", -shipped, atol=0)
    check("negative_inventory", -stock, atol=0)
    check("negative_lost_sales", -lost, atol=0)
    allowed = np.ones((p, w), dtype=bool) if case.lanes is None else case.lanes.copy()
    if incumbent_only:
        allowed &= np.arange(p)[:, None] == case.incumbent
    check("forbidden_lane", np.abs(shipped[~allowed]), atol=0)
    check("nonbinary_activation", np.minimum(np.abs(active), np.abs(active - 1)), atol=0, rtol=0)
    positive_flow = np.maximum(shipped, 0)
    check("production_without_activation", positive_flow.transpose(0, 2, 1, 3)[active != 1], atol=0)
    if case.plant_sku_available is not None:
        check("ineligible_plant_sku_activation", np.abs(active[~case.plant_sku_available]), atol=0)
        check("ineligible_plant_sku_flow",
              positive_flow.transpose(0, 2, 1, 3)[~case.plant_sku_available], atol=0)

    check("lost_sales_exceed_demand", lost - case.demand, case.demand)
    previous = np.concatenate((case.initial_stock[:, :, None], stock[:, :, :-1]), axis=2)
    served = case.demand - lost
    check("material_balance", np.abs(previous + shipped.sum(axis=0) - stock - served), case.demand)
    # Independently use each plant's maximum rate as the reference unit. A relative
    # residual keeps the admissible fraction of capacity invariant in hours or seconds.
    unit = case.hours.max(axis=1)[:, None]
    with np.errstate(over="ignore", under="ignore"):
        scaled_capacity = case.capacity / unit
        rates = case.hours / unit
    if not np.isfinite(scaled_capacity).all() or np.any(rates == 0):
        raise UnsupportedNumericalScale("cannot verify physical capacity at this machine-hour scale")
    used = np.einsum("pwkt,pk->pt", positive_flow, rates)
    check("production_capacity", used - scaled_capacity, scaled_capacity, atol=0)
    check("production_capacity_zero", positive_flow.transpose(0, 3, 1, 2)[case.capacity == 0], atol=0)
    check("storage_capacity", stock.sum(axis=1) - case.storage[:, None], case.storage[:, None])

    production, freight, holding, fixed, penalty = map(float, (
        np.einsum("pk,pk->", shipped.sum(axis=(1, 3)), case.production_cost),
        np.einsum("pw,pw->", shipped.sum(axis=(2, 3)), case.freight),
        np.einsum("k,k->", stock.sum(axis=(0, 2)), case.holding),
        np.einsum("pk,pk->", active, case.activation),
        np.einsum("k,k->", lost.sum(axis=(0, 2)), case.penalty),
    ))
    operating = production + freight + holding + fixed
    total = operating + penalty
    costs = {
        "production_cost": production, "freight_cost": freight, "holding_cost": holding,
        "activation_cost": fixed, "lost_sales_penalty": penalty, "operating_cost": operating,
        "total_cost": total,
    }
    check("nonfinite_objective", 0 if np.isfinite(total) else float("inf"))
    if expected_objective is not None:
        check("objective_mismatch", abs(total - expected_objective), expected_objective,
              atol=OBJECTIVE_ATOL, rtol=OBJECTIVE_RTOL)
    return ValidationReport(violations, costs)
