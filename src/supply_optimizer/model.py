from dataclasses import dataclass
from time import perf_counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from .data import Case
from .numerics import (
    MIN_MATRIX, ModelConstructionError, SolverExecutionError, activation_limits, balance_bounds,
    canonical_case, capacity_rows, model_costs, within_scale,
)
from .primal import certify_primal
from .solver import NoFeasiblePlan, SolverConfig, SolverDiagnostics, diagnose, termination
from .validation import Schedule, sanitize_solver_schedule, verify_plan


@dataclass
class Plan(Schedule):
    status: str
    gap: float
    objective: float
    diagnostics: SolverDiagnostics | None = None


def solve(case: Case, *, incumbent_only=False, time_limit=20, mip_gap=.005):
    """Optimize same-week production and shipments under known demand."""
    case = canonical_case(case)
    config = SolverConfig(time_limit, mip_gap)
    rates, machine_capacity = capacity_rows(case)
    shipment_costs, cost_rounding = model_costs(case)
    big_m = activation_limits(case, rates, machine_capacity)
    plants, warehouses, products, weeks = case.shape
    dc_count = warehouses * products * weeks
    flow_count = plants * dc_count
    variable_count = flow_count + 2 * dc_count + plants * products
    shipments = np.arange(flow_count).reshape(case.shape)
    inventory = np.arange(flow_count, flow_count + dc_count).reshape(case.demand.shape)
    lost_sales = inventory + dc_count
    activation = np.arange(flow_count + 2 * dc_count, variable_count).reshape(plants, products)

    costs = np.zeros(variable_count)
    upper_bounds = np.full(variable_count, np.inf)
    integrality = np.zeros(variable_count)
    costs[shipments] = shipment_costs[:, :, :, None]
    costs[inventory] = case.holding[None, :, None]
    costs[lost_sales] = case.penalty[None, :, None]
    costs[activation] = case.activation
    upper_bounds[activation] = 1
    integrality[activation] = 1
    upper_bounds[lost_sales] = case.demand
    upper_bounds[shipments[~case.allowed_lanes(incumbent_only)]] = 0
    if case.plant_sku_available is not None:
        upper_bounds[activation[~case.plant_sku_available]] = 0

    rows, columns, values, lower, upper = [], [], [], [], []

    def add(indices, coefficients, minimum=-np.inf, maximum=np.inf):
        indices = np.asarray(indices).ravel()
        rows.extend([len(lower)] * len(indices))
        columns.extend(indices.tolist())
        values.extend(np.broadcast_to(coefficients, indices.shape).tolist())
        lower.append(minimum)
        upper.append(maximum)

    for w in range(warehouses):
        for k in range(products):
            for t in range(weeks):
                indices = [*shipments[:, w, k, t], lost_sales[w, k, t], inventory[w, k, t]]
                coefficients = [*[1] * plants, 1, -1]
                if t:
                    indices.append(inventory[w, k, t-1])
                    coefficients.append(1)
                    minimum = maximum = case.demand[w, k, t]
                else:
                    minimum, maximum = balance_bounds(case.demand[w, k, t], case.initial_stock[w, k])
                add(indices, coefficients, minimum, maximum)

    for p in range(plants):
        for t in range(weeks):
            add(shipments[p, :, :, t], np.tile(rates[p], warehouses), maximum=machine_capacity[p, t])
        for k in range(products):
            for t in range(weeks):
                add([*shipments[p, :, k, t], activation[p, k]], [*[1] * warehouses, -big_m[p, k, t]], maximum=0)
    for w in range(warehouses):
        for t in range(weeks):
            add(inventory[w, :, t], 1, maximum=case.storage[w])

    within_scale(values, "constraint matrix coefficients", MIN_MATRIX)
    within_scale(costs, "objective coefficients", 0)
    within_scale(upper_bounds[upper_bounds != np.inf], "variable bounds", 0)
    lower, upper = np.asarray(lower), np.asarray(upper)
    within_scale(lower[lower != -np.inf], "constraint lower bounds", 0)
    within_scale(upper[upper != np.inf], "constraint upper bounds", 0)
    if (lower > upper).any() or (upper_bounds < 0).any():
        raise ModelConstructionError("inverted model bounds")
    try:
        matrix = coo_matrix((values, (rows, columns)), shape=(len(lower), variable_count)).tocsc()
        bounds = Bounds(np.zeros(variable_count), upper_bounds)
        constraints = LinearConstraint(matrix, lower, upper)
    except (TypeError, ValueError, RuntimeError, OverflowError) as exc:
        raise ModelConstructionError(f"could not construct the HiGHS model: {exc}") from exc
    started = perf_counter()
    try:
        result = milp(costs, integrality=integrality, bounds=bounds, constraints=constraints, options=vars(config))
    except (TypeError, ValueError, RuntimeError, OverflowError) as exc:
        raise SolverExecutionError(f"HiGHS invocation failed: {exc}") from exc
    elapsed = perf_counter() - started

    def outcome(primal=None, **kwargs):
        return diagnose(result, config, elapsed, primal, variable_count=variable_count,
                        cost_rounding=cost_rounding, **kwargs)

    vector = getattr(result, "x", None)
    reason, _ = termination(result)
    if vector is None or reason in {"infeasibility_proven", "unbounded", "model_construction_error"}:
        raise NoFeasiblePlan(outcome())
    if np.shape(vector) != (variable_count,):
        detail = "invalid decision vector shape"
        raise NoFeasiblePlan(outcome(rejection=detail), detail)
    vector = np.asarray(vector)
    candidate = Schedule(vector[shipments], vector[inventory], vector[lost_sales], vector[activation])
    try:
        candidate, noise = sanitize_solver_schedule(case, candidate, incumbent_only=incumbent_only)
        validation = verify_plan(case, candidate, incumbent_only=incumbent_only)
        if not validation.feasible:
            raise ValueError(", ".join(validation.violations))
        witness = certify_primal(case, candidate)
        exported = verify_plan(case, witness.schedule, incumbent_only=incumbent_only,
                               expected_objective=witness.upper_bound)
        if not exported.feasible:
            raise ValueError("rounded feasible witness: " + ", ".join(exported.violations))
    except ValueError as exc:
        raise NoFeasiblePlan(outcome(rejection=str(exc)), str(exc)) from exc
    diagnostics = outcome(witness.upper_bound, checked_objective=validation.costs["total_cost"],
                          sanitization=noise, witness_adjustment=witness.max_adjustment)
    gap = diagnostics.relative_gap if diagnostics.relative_gap is not None else np.nan
    candidate = witness.schedule
    return Plan(candidate.shipments, candidate.inventory, candidate.lost, candidate.active,
                diagnostics.status, gap, witness.upper_bound, diagnostics)


def metrics(case, plan):
    shipments = plan.shipments
    production = float((shipments * case.production_cost[:, None, :, None]).sum())
    freight = float((shipments * case.freight[:, :, None, None]).sum())
    holding = float((plan.inventory * case.holding[None, :, None]).sum())
    activation = float((plan.active * case.activation).sum())
    lost_cost = float((plan.lost * case.penalty[None, :, None]).sum())
    operating = production + freight + holding + activation
    demand = float(case.demand.sum(dtype=float))
    lost = float(plan.lost.sum())
    hours = float((shipments * case.hours[:, None, :, None]).sum())
    capacity = float(case.capacity.sum(dtype=float))
    return {
        "total_cost": operating + lost_cost, "operating_cost": operating,
        "production_cost": production, "freight_cost": freight, "holding_cost": holding,
        "activation_cost": activation, "lost_sales_penalty": lost_cost,
        "service_rate": 1 - lost / demand if demand else 1.0, "lost_units": lost, "demand_units": demand,
        "shipped_units": float(shipments.sum()), "mean_inventory": float(plan.inventory.sum(axis=(0, 1)).mean()),
        "capacity_utilization": hours / capacity if capacity else 0.0,
        "solver_status": plan.status, "mip_gap": plan.gap,
    }
