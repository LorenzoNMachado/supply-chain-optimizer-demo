"""Deterministic fixed-source heuristic, also used by both rolling fallbacks."""

import numpy as np

from .forecasting import point_forecast
from .state import Action


def heuristic(view, forecast, *, quantile=0., lookback=4, season_length=8, alpha=.3,
              protection_weight=.5, penalty_factor=1.):
    network = view.network
    p, w, k = network.shape
    x = np.zeros((p, w, k))
    activate = np.zeros((p, k), bool)
    hours = view.capacity[:, 0].copy()
    room = np.maximum(0., network.storage - view.state.stock.sum(axis=1))
    lanes = network.routing(True)
    cost = network.production_cost[:, None, :] + view.freight[:, :, 0, None]
    deficit = np.maximum(0., forecast.values[..., 0] - view.state.stock)
    shortage_price = network.penalty * penalty_factor
    # Under fixed sourcing, plant resources and destination headroom never couple across plants.
    for buffer_pass, target in ((False, deficit), (True, None)):
        if buffer_pass:
            if forecast.safety_stock is not None:
                buffer = forecast.safety_stock
            elif quantile == 0:
                break
            else:
                limit = forecast.values[..., min(1, forecast.horizon - 1)]
                history = view.history
                errors = [
                    np.maximum(0., history[..., t] - point_forecast(
                        history[..., :t], 1, forecast.method, lookback, season_length=season_length, alpha=alpha,
                    )[..., 0]) for t in range(max(8, season_length if forecast.method == "seasonal_naive" else 1),
                                              history.shape[-1])
                ]
                if not errors:
                    break
                buffer = np.minimum(limit, np.quantile(errors, quantile, axis=0))
            target = np.maximum(0., buffer - np.maximum(
                0., view.state.stock + x.sum(axis=0) - forecast.values[..., 0],
            ))
        margin = shortage_price[None, None, :] - cost
        if buffer_pass:
            benefit = (network.penalty * protection_weight if forecast.safety_stock is not None else shortage_price)
            margin = benefit - cost - network.holding
        for plant in range(p):
            dcs = np.flatnonzero(lanes[plant])
            while hours[plant] > 0:
                best = None
                for sku in np.flatnonzero(network.eligibility[plant]):
                    new = not (view.state.active[plant, sku] or activate[plant, sku])
                    if buffer_pass and new and forecast.safety_stock is None:
                        continue
                    rate = network.hours[plant, sku]
                    remaining = hours[plant] / rate
                    offer = []
                    for dc in sorted(dcs, key=lambda i: (-margin[plant, i, sku], i)):
                        if margin[plant, dc, sku] > 0:
                            q = min(remaining, room[dc], target[dc, sku])
                            if q > 1e-10:
                                offer.append((dc, q))
                                remaining -= q
                    volume = sum(q for _, q in offer)
                    net = sum(q * margin[plant, dc, sku] for dc, q in offer)
                    net -= network.activation[plant, sku] if new else 0.
                    if volume and net > 0:
                        rank = (net / (volume * rate), -min(dc for dc, _ in offer), -sku)
                        if best is None or rank > best[0]:
                            best = (rank, sku, new, rate, offer)
                if best is None:
                    break
                _, sku, new, rate, offer = best
                activate[plant, sku] |= new
                for dc, q in offer:
                    x[plant, dc, sku] += q
                    target[dc, sku] -= q
                    room[dc] -= q
                    hours[plant] -= q * rate
    return Action(x, activate)
