"""Construct a feasible upper-bound witness in exact arithmetic."""

from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from .numerics import outward
from .validation import FEASIBILITY_ATOL, FEASIBILITY_RTOL, Schedule


@dataclass(frozen=True)
class PrimalWitness:
    schedule: Schedule
    upper_bound: float
    max_adjustment: float


def exact_array(values):
    return np.fromiter((Fraction(float(value)) for value in values.flat), dtype=object).reshape(values.shape)


def certify_primal(case, candidate):
    """Repair feasibility residuals by reducing dispatch and settling material balances.

    Inputs must already pass the independent verifier. A repair may only move continuous
    quantities within their feasibility budget. Activation decisions are immutable.
    """
    plants, warehouses, products, weeks = case.shape
    shipped = exact_array(candidate.shipments)
    closing = np.empty(case.demand.shape, dtype=object)
    lost = np.empty(case.demand.shape, dtype=object)
    stock = exact_array(case.initial_stock)
    demand = exact_array(case.demand)
    hours = exact_array(case.hours)
    capacity = exact_array(case.capacity)
    storage = exact_array(case.storage)
    raw_lost = exact_array(candidate.lost)
    zero = Fraction()

    for t in range(weeks):
        for p in range(plants):
            flows = shipped[p, :, :, t]
            used = sum((flows * hours[p]).flat)
            if used > capacity[p, t]:
                flows *= capacity[p, t] / used

        for w in range(warehouses):
            receipts = shipped[:, w, :, t]
            available = stock[w] + receipts.sum(axis=0)
            served = np.minimum(available, np.maximum(zero, demand[w, :, t] - raw_lost[w, :, t]))
            ending = available - served
            overage = sum(ending) - storage[w]
            if overage > 0:
                for k in range(products):
                    extra_service = min(overage, ending[k], demand[w, k, t] - served[k])
                    served[k] += extra_service
                    ending[k] -= extra_service
                    overage -= extra_service
                    if overage == 0:
                        break
            if overage > 0:
                for p, k in np.ndindex(receipts.shape):
                    reduction = min(overage, ending[k], receipts[p, k])
                    receipts[p, k] -= reduction
                    ending[k] -= reduction
                    overage -= reduction
                    if overage == 0:
                        break
            if overage > 0:
                raise ValueError("opening stock cannot be settled within storage without disposal")
            closing[w, :, t] = ending
            lost[w, :, t] = demand[w, :, t] - served
        stock = closing[:, :, t]

    schedule = Schedule(shipped.astype(float), closing.astype(float), lost.astype(float), candidate.active)
    changes = []
    for previous, repaired in ((candidate.shipments, schedule.shipments),
                               (candidate.inventory, schedule.inventory), (candidate.lost, schedule.lost)):
        change = np.abs(previous - repaired)
        if np.any(change > FEASIBILITY_ATOL + FEASIBILITY_RTOL * previous):
            raise ValueError("constructing an exact feasible witness exceeds the repair tolerance")
        changes.append(float(change.max()))

    production = sum((shipped.sum(axis=(1, 3)) * exact_array(case.production_cost)).flat)
    freight = sum((shipped.sum(axis=(2, 3)) * exact_array(case.freight)).flat)
    holding = sum(closing.sum(axis=(0, 2)) * exact_array(case.holding))
    penalty = sum(lost.sum(axis=(0, 2)) * exact_array(case.penalty))
    activation = sum((exact_array(candidate.active) * exact_array(case.activation)).flat)
    objective = production + freight + holding + penalty + activation
    return PrimalWitness(schedule, outward(objective, upper=True), max(changes))
