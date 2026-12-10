"""Shared deterministic rolling and full-information MILP."""

from dataclasses import dataclass, replace
from fractions import Fraction
from math import fsum
from time import perf_counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from ..numerics import (
    MAX_OBJECTIVE, MIN_COST, MIN_MATRIX, ModelConstructionError, SolverExecutionError, outward, within_scale,
)
from ..solver import SolverConfig, SolverDiagnostics, diagnose, failed_diagnostics, termination
from .settlement import settle
from .state import Action
from .validation import check_state, executable_action, validate_scale


@dataclass(frozen=True)
class PlanningResult:
    actions: tuple[Action, ...]
    diagnostics: SolverDiagnostics
    build_seconds: float
    validation_seconds: float


class Rows:
    def __init__(self):
        self.row, self.col, self.val = [], [], []
        self.lower, self.upper = [], []

    def add(self, indices, coeff, lo=-np.inf, hi=np.inf):
        indices = np.asarray(indices).ravel()
        self.row.extend([len(self.lower)] * indices.size)
        self.col.extend(indices.tolist())
        self.val.extend(np.broadcast_to(coeff, indices.shape).tolist())
        self.lower.append(lo)
        self.upper.append(hi)

    def compile(self, count):
        within_scale(self.val, "constraint coefficients", MIN_MATRIX)
        lower, upper = np.asarray(self.lower), np.asarray(self.upper)
        within_scale(lower[lower != -np.inf], "constraint lower bounds", 0)
        within_scale(upper[upper != np.inf], "constraint upper bounds", 0)
        if (lower > upper).any():
            raise ModelConstructionError("inverted prospective row bounds")
        try:
            return LinearConstraint(coo_matrix((self.val, (self.row, self.col)),
                                               shape=(len(lower), count)).tocsc(), lower, upper)
        except (ValueError, OverflowError) as exc:
            raise ModelConstructionError(str(exc)) from exc


def build(view, demand, fixed, *, safety_stock=None, protection_weight=.5, penalty_factor=1.):
    n = view.network
    p_count, w_count, k_count = n.shape
    t_count = view.capacity.shape[-1]
    shape = w_count, k_count, t_count
    if (demand.shape != shape or view.freight.shape != (p_count, w_count, t_count)
            or view.capacity.shape != (p_count, t_count)):
        raise ValueError("invalid planning horizon or array dimensions")
    check_state(n, view.state)
    rates, capacity, unit = validate_scale(n, view.capacity, view.freight, demand)
    planning_penalty = n.penalty * penalty_factor
    protection_cost = n.penalty * protection_weight
    within_scale(planning_penalty, "planning lost-sales penalty", MIN_COST)
    if safety_stock is not None:
        if safety_stock.shape != shape[:2] or (safety_stock < 0).any():
            raise ValueError("invalid planning safety targets")
        within_scale(safety_stock, "planning safety stock", 0)
        within_scale(protection_cost, "stock target penalty", MIN_COST)
    if penalty_factor != 1. or safety_stock is not None:
        envelope = (float(np.sum(demand)) * (planning_penalty.max() + unit.max())
                    + float(np.sum(n.storage)) * (unit.max() + t_count * n.holding.max())
                    + float(n.activation.sum()))
        if safety_stock is not None:
            envelope += float(np.sum(safety_stock * protection_cost))
        within_scale(envelope, "protected planning objective envelope", 0, MAX_OBJECTIVE)
    opening = view.state.exact_stock
    # Separate the economic coefficients' upward rounding from the solver gap.
    error = max(0., max(fsum((unit[p, w, k, t], -n.production_cost[p, k], -view.freight[p, w, t]))
                        for p, w, k, t in np.ndindex(unit.shape)))
    cost_rounding = Fraction(error) * (sum(map(Fraction, demand.flat)) + sum(map(Fraction, n.storage)))

    count = 0

    def indices(shape):
        nonlocal count
        next_count = count + int(np.prod(shape))
        result = np.arange(count, next_count).reshape(shape)
        count = next_count
        return result

    x = indices((p_count, *shape))
    stock, lost, stocked = (indices(shape) for _ in range(3))
    activate, active = (indices((p_count, k_count, t_count)) for _ in range(2))
    slack = indices(shape[:2]) if safety_stock is not None else None
    c, integrality = np.zeros(count), np.zeros(count, dtype=np.uint8)
    upper = np.full(count, np.inf)
    mask = n.routing(fixed)
    allowed = (mask[:, :, None, None] & n.eligibility[:, None, :, None] & (capacity > 0)[:, None, None, :]
               & (n.storage > 0)[None, :, None, None])
    upper[x[~allowed]] = 0
    upper[stock] = n.storage[:, None, None]
    upper[lost] = demand
    upper[stocked] = upper[activate] = upper[active] = 1
    upper[activate[~n.eligibility]] = 0
    integrality[stocked] = integrality[activate] = 1
    c[x], c[stock], c[lost], c[activate] = (
        unit, n.holding[None, :, None], planning_penalty[None, :, None], n.activation[..., None],
    )
    rows = Rows()
    if slack is not None:
        upper[slack] = safety_stock
        c[slack] = protection_cost
        for w, k in np.ndindex(safety_stock.shape):
            if safety_stock[w, k] > 0:
                rows.add([stock[w, k, 0], slack[w, k]], 1., lo=safety_stock[w, k])
    for w in range(w_count):
        for t in range(t_count):
            if t:
                rows.add(np.r_[x[:, w, :, t].ravel(), stock[w, :, t - 1]], 1., hi=n.storage[w])
            else:
                room = Fraction(n.storage[w]) - sum(opening[w])
                rows.add(x[:, w, :, t], 1., hi=outward(room, upper=True))
            for k in range(k_count):
                d = demand[w, k, t]
                coupling = [stock[w, k, t], lost[w, k, t], *x[:, w, k, t]]
                coefficients = [1., -1., *([-1.] * p_count)]
                if t:
                    coupling.append(stock[w, k, t - 1])
                    coefficients.append(-1.)
                    lo = hi = -d
                else:
                    balance = opening[w][k] - Fraction(d)
                    lo, hi = outward(balance, upper=False), outward(balance, upper=True)
                rows.add(coupling, coefficients, lo, hi)
                rows.add([stock[w, k, t], stocked[w, k, t]], [1., -n.storage[w]], hi=0.)
                rows.add([lost[w, k, t], stocked[w, k, t]], [1., d], hi=d)

    for p in range(p_count):
        reachable = sum(map(Fraction, n.storage[mask[p]]))
        for t in range(t_count):
            rows.add(x[p, :, :, t], np.tile(rates[p], w_count), hi=capacity[p, t])
            for k in range(k_count):
                if t:
                    rows.add([active[p, k, t], activate[p, k, t], active[p, k, t-1]], [1., -1., -1.], 0., 0.)
                else:
                    prior = float(view.state.active[p, k])
                    rows.add([active[p, k, t], activate[p, k, t]], [1., -1.], prior, prior)
                bound = outward(min(reachable, Fraction(capacity[p, t]) / Fraction(rates[p, k])), upper=True)
                rows.add([*x[p, :, k, t], active[p, k, t]], [*([1.] * w_count), -bound], hi=0.)
    within_scale(upper[np.isfinite(upper)], "finite decision bounds", 0)
    return c, integrality, Bounds(np.zeros(count), upper), rows.compile(count), x, activate, cost_rounding


def solve(view, demand, *, fixed, config: SolverConfig, safety_stock=None, protection_weight=.5, penalty_factor=1.):
    start = perf_counter()
    try:
        c, integrality, bounds, rows, x, a, cost_rounding = build(
            view, demand, fixed, safety_stock=safety_stock, protection_weight=protection_weight,
            penalty_factor=penalty_factor,
        )
    except (ValueError, ModelConstructionError) as exc:
        return PlanningResult((), failed_diagnostics(config, getattr(exc, "status", "invalid_input"), str(exc)),
                              perf_counter() - start, 0.)
    started_solver = perf_counter()
    try:
        result = milp(c, integrality=integrality, bounds=bounds, constraints=rows, options=vars(config))
    except (ValueError, RuntimeError, OverflowError) as exc:
        error = SolverExecutionError(str(exc))
        return PlanningResult((), failed_diagnostics(config, error.status, str(error)),
                              started_solver - start, 0.)
    solved = perf_counter()
    actions, costs, adjustments = [], [], []
    rejection = None
    reason, _ = termination(result)
    if result.x is not None and reason not in {"infeasibility_proven", "unbounded", "model_construction_error"}:
        state = view.state
        try:
            if np.shape(result.x) != c.shape:
                raise ValueError("invalid solver vector shape")
            for t in range(demand.shape[-1]):
                local_view = replace(view, week=view.week + t, state=state, capacity=view.capacity[:, t:t+1],
                                     freight=view.freight[:, :, t:t+1])
                action, change = executable_action(view.network, state, local_view.capacity[:, 0],
                                                   result.x[x[..., t]], result.x[a[..., t]], fixed=fixed)
                outcome = settle(local_view, action, demand[..., t])
                actions.append(action)
                adjustments.append(change)
                cost = outcome.total + (penalty_factor - 1) * outcome.costs[-1]
                if t == 0 and safety_stock is not None:
                    cost += float(np.sum(np.maximum(0., safety_stock - outcome.closing.stock)
                                         * view.network.penalty * protection_weight))
                costs.append(cost)
                state = outcome.closing
        except ValueError as exc:
            actions.clear()
            rejection = str(exc)
    checked = fsum(costs) if actions else None
    # Physical replay supplies a numerical incumbent; qualify it separately from native bounds.
    diag = diagnose(result, config, solved - started_solver, checked, checked_objective=checked,
                    variable_count=c.size, cost_rounding=cost_rounding,
                    sanitization=max(adjustments, default=None), rejection=rejection)
    return PlanningResult(tuple(actions), diag, started_solver - start, perf_counter() - solved)
