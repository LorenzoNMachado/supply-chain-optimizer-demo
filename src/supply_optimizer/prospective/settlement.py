
"""Apply the same weekly settlement to every frozen action."""

from fractions import Fraction

import numpy as np

from .state import Outcome, State


def settle(view, action, demand, fallback=None):
    x, a = action.shipments, action.activate
    network = view.network
    freight = view.freight[:, :, 0]
    available = [list(row) for row in view.state.exact_stock]
    hours = [Fraction() for _ in range(x.shape[0])]
    production = transport = activation = Fraction()
    for p, w, k in zip(*np.nonzero(x), strict=True):
        qty = Fraction(x[p, w, k])
        available[w][k] += qty
        production += qty * Fraction(network.production_cost[p, k])
        transport += qty * Fraction(freight[p, w])
        hours[p] += qty * Fraction(network.hours[p, k])
    for p, k in zip(*np.nonzero(a), strict=True):
        activation += Fraction(network.activation[p, k])

    served = np.empty_like(demand)
    lost = np.empty_like(demand)
    holding = penalty = Fraction()
    for w, k in np.ndindex(demand.shape):
        request = Fraction(demand[w, k])
        shipped = min(available[w][k], request)
        short = request - shipped
        available[w][k] -= shipped
        served[w, k], lost[w, k] = float(shipped), float(short)
        holding += available[w][k] * Fraction(network.holding[k])
        penalty += short * Fraction(network.penalty[k])
    closing = State.from_exact(tuple(map(tuple, available)), view.state.active | a)
    costs = tuple(map(float, (production, transport, holding, activation, penalty)))
    return Outcome(view.week, action, demand, np.array(hours, dtype=float), view.capacity[:, 0],
                   freight, served, lost, closing, costs, fallback)
