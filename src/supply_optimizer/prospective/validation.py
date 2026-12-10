
"""Independent physical and economic checks for prospective execution."""

from fractions import Fraction
from math import fsum
from types import SimpleNamespace

import numpy as np

from ..numerics import (
    MAX_OBJECTIVE, MIN_COST, MIN_QUANTITY, ZERO_NOISE, capacity_rows, outward, within_scale,
)
from .state import Action


REPAIR_REL = Fraction(1, 10**9)


def validate_scale(network, capacity, freight, demand):
    """Apply the same input and derived envelope to every policy and settlement."""
    for name, values, minimum in (
        ("demand", demand, MIN_QUANTITY), ("storage", network.storage, MIN_QUANTITY),
        ("production cost", network.production_cost, MIN_COST), ("freight", freight, MIN_COST),
        ("holding", network.holding, MIN_COST), ("penalty", network.penalty, MIN_COST),
        ("activation", network.activation, MIN_COST),
    ):
        if (values < 0).any():
            raise ValueError(f"negative {name}")
        within_scale(values, name, minimum)
    within_scale(network.hours, "processing hours", 1e-150, 1e150)
    within_scale(capacity, "capacity", 1e-150, 1e150)
    if (capacity < 0).any():
        raise ValueError("negative capacity")
    rates, scaled = capacity_rows(SimpleNamespace(hours=network.hours, capacity=capacity))
    volume = fsum(demand.flat) + fsum(network.storage)
    within_scale(volume, "aggregate demand and storage", 0)
    unit = network.production_cost[:, None, :, None] + freight[:, :, None, :]
    within_scale(unit, "combined dispatch cost", MIN_COST)
    envelope = (volume * unit.max() + fsum(network.storage) * demand.shape[-1] * network.holding.max()
                + fsum(network.activation.flat) + fsum(demand.flat) * network.penalty.max())
    within_scale(envelope, "objective envelope", 0, MAX_OBJECTIVE)
    return rates, scaled, unit


def structural_lanes(network, capacity, active, fixed):
    return (network.routing(fixed)[:, :, None] & network.eligibility[:, None, :]
            & (capacity > 0)[:, None, None] & (network.storage > 0)[None, :, None] & active[:, None, :])


def check_state(network, state):
    p, w, k = network.shape
    if (state.stock.shape != (w, k) or state.active.shape != (p, k)
            or state.active.dtype.kind != "b" or not np.isfinite(state.stock).all()
            or (state.stock < 0).any() or (state.active & ~network.eligibility).any()):
        raise ValueError("invalid operational state")
    for inventory, limit in zip(state.exact_stock, network.storage, strict=True):
        if any(value < 0 for value in inventory) or sum(inventory) > Fraction(limit):
            raise ValueError("opening stock exceeds storage")


def _check_coordinates(network, active, capacity, action, fixed):
    p, w, k = network.shape
    x, a = action.shipments, action.activate
    if (capacity.shape != (p,) or capacity.dtype.kind not in "iuf"
            or not np.isfinite(capacity).all() or (capacity < 0).any()):
        raise ValueError("invalid operating capacity")
    if x.shape != (p, w, k) or a.shape != (p, k) or a.dtype.kind != "b":
        raise ValueError("invalid action dimensions or activation type")
    if not np.isfinite(x).all() or (x < 0).any():
        raise ValueError("dispatch must contain finite nonnegative coordinates")
    if (a & (active | ~network.eligibility)).any():
        raise ValueError("activation must be eligible and purchased only once")
    if (x[~structural_lanes(network, capacity, active | a, fixed)] != 0).any():
        raise ValueError("dispatch violates a structural zero (route, eligibility, activation, outage or storage)")


def _loads(network, shipments):
    return tuple(sum(
        (Fraction(rate) * sum(map(Fraction, quantities))
         for rate, quantities in zip(rate_row, dispatch.T, strict=True) if quantities.any()), Fraction()
    ) for rate_row, dispatch in zip(network.hours, shipments, strict=True))


def check_action(network, state, capacity, action, *, fixed):
    check_state(network, state)
    _check_coordinates(network, state.active, capacity, action, fixed)
    if any(used > Fraction(cap) for used, cap in zip(_loads(network, action.shipments), capacity, strict=True)):
        raise ValueError("dispatch exceeds machine-hour capacity")
    for dc, inventory in enumerate(state.exact_stock):
        incoming = sum(map(Fraction, action.shipments[:, dc, :].flat))
        if sum(inventory) + incoming > Fraction(network.storage[dc]):
            raise ValueError("dispatch exceeds storage before demand")


def _reduce(dispatch, used, limit, reference, label):
    if used <= limit:
        return
    if used - limit > REPAIR_REL * reference:
        raise ValueError(f"dispatch exceeds {label} beyond the repair budget")
    factor = limit / used
    for idx in zip(*np.nonzero(dispatch), strict=True):
        dispatch[idx] = outward(Fraction(dispatch[idx]) * factor, upper=False)


def executable_action(network, state, capacity, shipments, activation, *, fixed):
    """Repair only bounded solver/heuristic noise and then verify the frozen action."""
    check_state(network, state)
    if not (np.isfinite(shipments).all() and np.isfinite(activation).all()):
        raise ValueError("nonfinite solver decision")
    rounded = np.rint(activation)
    if (np.abs(rounded - activation) > 1e-6).any() or ((rounded < 0) | (rounded > 1)).any():
        raise ValueError("nonbinary solver activation")
    a = rounded.astype(bool)
    allowed = structural_lanes(network, capacity, state.active | a, fixed)
    x = np.where(((shipments < 0) | ~allowed) & (np.abs(shipments) <= ZERO_NOISE), 0., shipments)
    _check_coordinates(network, state.active, capacity, Action(x, a), fixed)

    for p, used in enumerate(_loads(network, x)):
        cap = Fraction(capacity[p])
        _reduce(x[p], used, cap, cap, "machine-hour capacity")
    for w, inventory in enumerate(state.exact_stock):
        storage = Fraction(network.storage[w])
        incoming = sum(map(Fraction, x[:, w, :].flat))
        _reduce(x[:, w], incoming, storage - sum(inventory), storage, "storage before demand")
    action = Action(x, a)
    check_action(network, state, capacity, action, fixed=fixed)
    return action, max(float(np.max(np.abs(x - shipments))), float(np.max(np.abs(rounded - activation))))


def certify_ledger(episode, outcomes, *, fixed):
    """Prove feasibility and reprice the full trajectory from exogenous data and actions."""
    network = episode.network
    check_state(network, episode.initial)
    opening, active = episode.initial.exact_stock, episode.initial.active
    weeks = episode.truth.demand.shape[-1]
    if len(outcomes) != weeks:
        raise ValueError("ledger must cover the complete episode")
    events = sorted(episode.truth.events, key=lambda item: item.announced)
    total = Fraction()
    p_count, w_count, k_count = network.shape
    production_cost = tuple(tuple(map(Fraction, row)) for row in network.production_cost)
    hours = tuple(tuple(map(Fraction, row)) for row in network.hours)
    holding, penalty = map(tuple, (map(Fraction, network.holding), map(Fraction, network.penalty)))
    for week, outcome in enumerate(outcomes):
        cap, freight = network.capacity.copy(), network.freight.copy()
        for event in events:
            if event.start <= week < event.end:
                factor = Fraction(float(event.multiplier))
                if event.kind == "capacity":
                    cap[event.plant] = float(Fraction(cap[event.plant]) * factor)
                else:
                    freight[event.plant] = [float(Fraction(value) * factor) for value in freight[event.plant]]
        demand = episode.truth.demand[..., week]
        if (outcome.week != week or not np.array_equal(demand, outcome.demand)
                or not np.array_equal(cap, outcome.capacity) or not np.array_equal(freight, outcome.freight)):
            raise ValueError("ledger is inconsistent with realized conditions")

        _check_coordinates(network, active, cap, outcome.action, fixed)
        x, bought = outcome.action.shipments, outcome.action.activate
        hours_used = [Fraction() for _ in range(p_count)]
        available = list(map(list, opening))
        production = shipping = fees = Fraction()
        for p, w, k in zip(*np.nonzero(x), strict=True):
            qty = Fraction(x[p, w, k])
            available[w][k] += qty
            hours_used[p] += qty * hours[p][k]
            production += qty * production_cost[p][k]
            shipping += qty * Fraction(freight[p, w])
        for p, k in zip(*np.nonzero(bought), strict=True):
            fees += Fraction(network.activation[p, k])
        if any(used > Fraction(limit) for used, limit in zip(hours_used, cap, strict=True)):
            raise ValueError("ledger dispatch exceeds machine-hour capacity")
        if any(sum(row) > Fraction(limit) for row, limit in zip(available, network.storage, strict=True)):
            raise ValueError("ledger dispatch exceeds storage before demand")

        served = np.empty((w_count, k_count))
        lost = np.empty_like(served)
        closing = np.empty_like(served)
        holding_cost = penalty_cost = Fraction()
        for w, k in np.ndindex(demand.shape):
            request = Fraction(demand[w, k])
            served_exact = min(request, available[w][k])
            remaining = request - served_exact
            available[w][k] -= served_exact
            served[w, k], lost[w, k] = float(served_exact), float(remaining)
            closing[w, k] = outward(available[w][k], upper=False)
            holding_cost += available[w][k] * holding[k]
            penalty_cost += remaining * penalty[k]

        costs = (production, shipping, holding_cost, fees, penalty_cost)
        for reported, expected in ((outcome.served, served), (outcome.lost, lost),
                                   (outcome.closing.stock, closing), (outcome.hours_used, list(map(float, hours_used))),
                                   (outcome.costs, list(map(float, costs)))):
            if not np.array_equal(reported, expected):
                raise ValueError(f"ledger does not reconcile at week {week}")
        active = active | bought
        if not np.array_equal(outcome.closing.active, active):
            raise ValueError(f"activation state does not reconcile at week {week}")
        opening = available
        total += sum(costs)
    return total


def check_ledger(episode, outcomes, *, fixed):
    certify_ledger(episode, outcomes, fixed=fixed)
    return fsum(outcome.total for outcome in outcomes)
