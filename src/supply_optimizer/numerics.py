"""Binary64 input and HiGHS model limits for the deterministic optimizer."""

from dataclasses import replace
from fractions import Fraction
from math import frexp, inf, isfinite, nextafter

import numpy as np

from .data import Case


MIN_QUANTITY = 1e-5
MIN_COST = 1e-6
MIN_MATRIX = 1e-8
MAX_MODEL_VALUE = 1e12
MAX_OBJECTIVE = 1e16
ZERO_NOISE = 1e-9


class InvalidInput(ValueError):
    status = "invalid_input"


class UnsupportedNumericalScale(ValueError):
    status = "unsupported_numerical_scale"


class ModelConstructionError(RuntimeError):
    status = "model_construction_error"


class SolverExecutionError(RuntimeError):
    status = "solver_error"


def binary64(values, name):
    """Reject narrowing that would erase a positive value or an integer digit."""
    if values.dtype.kind in "iu" and np.any(np.abs(values.astype(object)) > 2**53):
        raise UnsupportedNumericalScale(f"{name} contains an integer outside the exact binary64 range")
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        converted = values.astype(np.float64, copy=False)
    if not np.isfinite(converted).all() or np.any((values != 0) & (converted == 0)):
        raise UnsupportedNumericalScale(f"{name} cannot be represented in binary64 without overflow or underflow")
    return converted


def within_scale(values, name, minimum, maximum=MAX_MODEL_VALUE):
    values = np.asarray(values)
    magnitude = np.abs(values)
    if (not np.isfinite(values).all() or np.any(magnitude > maximum)
            or np.any((magnitude != 0) & (magnitude < minimum))):
        raise UnsupportedNumericalScale(f"{name} must be zero or have magnitude in [{minimum:g}, {maximum:g}]")


def canonical_case(case: Case):
    try:
        case.validate()
    except (AttributeError, ValueError) as exc:
        raise InvalidInput(str(exc)) from exc
    quantities = ("demand", "storage", "initial_stock")
    costs = ("production_cost", "freight", "holding", "penalty", "activation")
    arrays = {name: binary64(getattr(case, name), name)
              for name in (*quantities, *costs, "hours", "capacity")}
    for name in quantities:
        within_scale(arrays[name], name, MIN_QUANTITY)
    for name in costs:
        within_scale(arrays[name], name, MIN_COST)
    for name in ("hours", "capacity"):
        within_scale(arrays[name], name, 1e-150, 1e150)
    return replace(case, **arrays)


def capacity_rows(case):
    """Rescale each plant's machine hours by an exact power of two when needed."""
    shifts = []
    for maximum in case.hours.max(axis=1):
        # Keep the benchmark representation and other ordinary inputs in their units.
        shifts.append(0 if 2**-8 <= maximum <= 2**8 else 1 - frexp(float(maximum))[1])
    shifts = np.asarray(shifts)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        rates = np.ldexp(case.hours, shifts[:, None])
        bounds = np.ldexp(case.capacity, shifts[:, None])
    within_scale(rates, "scaled processing hours", MIN_MATRIX)
    within_scale(bounds, "scaled machine capacity", MIN_QUANTITY)
    if np.any(rates == 0) or np.any((case.capacity > 0) & (bounds == 0)):
        raise UnsupportedNumericalScale("machine-hour scaling underflowed")
    return rates, bounds


def outward(value: Fraction, *, upper):
    """Convert an exact value to a finite bound in the indicated direction."""
    result = float(value)
    if not isfinite(result):
        raise UnsupportedNumericalScale("objective certificate is outside the binary64 range")
    if (upper and result < value) or (not upper and result > value):
        return nextafter(result, inf if upper else -inf)
    return result


def balance_bounds(demand, initial):
    """Outward-round an opening-week balance when subtraction is inexact."""
    exact = Fraction(float(demand)) - Fraction(float(initial))
    return outward(exact, upper=False), outward(exact, upper=True)


def activation_limits(case, rates, capacity):
    storage = sum(map(Fraction, case.storage))
    weekly = [[sum(map(Fraction, case.demand[:, k, t])) for t in range(case.shape[3])]
              for k in range(case.shape[2])]
    remaining = [[storage + sum(demand[t:]) for t in range(len(demand))] for demand in weekly]
    limits = np.empty((case.shape[0], case.shape[2], case.shape[3]))
    for p, k, t in np.ndindex(limits.shape):
        # Outward rounding keeps the original physical feasible set inside the model.
        exact = min(Fraction(capacity[p, t]) / Fraction(rates[p, k]), remaining[k][t])
        limits[p, k, t] = outward(exact, upper=True)
    within_scale(limits, "activation Big-M", MIN_MATRIX)
    return limits


def model_costs(case):
    """Return shipment coefficients and a bound on upward objective rounding."""
    rates = case.production_cost[:, None, :] + case.freight[:, :, None]
    within_scale(rates, "combined production and freight cost", MIN_COST)
    demand = sum(map(Fraction, case.demand.flat))
    storage = sum(map(Fraction, case.storage.flat))
    # Total shipment volume cannot exceed total demand plus terminal storage.
    flow_limit = demand + storage
    within_scale(float(flow_limit), "aggregate demand and storage", 0)
    objective_limit = (
        (Fraction(float(case.production_cost.max())) + Fraction(float(case.freight.max()))) * flow_limit
        + Fraction(float(case.holding.max())) * storage * case.shape[3]
        + sum(map(Fraction, case.activation.flat))
        + Fraction(float(case.penalty.max())) * demand
    )
    within_scale(float(objective_limit), "objective envelope", 0, MAX_OBJECTIVE)
    rounding = max(
        (Fraction(float(combined)) - Fraction(float(production)) - Fraction(float(freight))
         for combined, production, freight in zip(
             rates.flat,
             np.broadcast_to(case.production_cost[:, None, :], rates.shape).flat,
             np.broadcast_to(case.freight[:, :, None], rates.shape).flat,
         )), default=Fraction(),
    )
    return rates, max(Fraction(), rounding) * flow_limit
