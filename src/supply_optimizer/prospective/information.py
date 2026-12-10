"""Construct immutable views from the released part of the event calendar."""

import numpy as np

from ..numerics import UnsupportedNumericalScale, within_scale
from .state import DecisionView


def _multiply(values, multiplier, name, minimum, maximum):
    multiplier = float(multiplier)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        result = values * multiplier
    if multiplier > 0 and ((values > 0) & (result == 0)).any():
        raise UnsupportedNumericalScale(f"{name} event composition underflowed")
    within_scale(result, f"{name} event composition", minimum, maximum)
    return result


def operating_calendar(network, events, start, horizon, *, announced_through):
    capacity = np.repeat(network.capacity[:, None], horizon, axis=1)
    freight = np.repeat(network.freight[:, :, None], horizon, axis=2)
    for event in sorted(events, key=lambda item: item.announced):
        if event.announced > announced_through:
            continue
        first, last = max(start, event.start), min(start + horizon, event.end)
        if first < last:
            target = slice(first - start, last - start)
            if event.kind == "capacity":
                slot = capacity[event.plant, target]
                capacity[event.plant, target] = _multiply(slot, event.multiplier, "capacity", 1e-150, 1e150)
            elif event.kind == "freight":
                slot = freight[event.plant, :, target]
                freight[event.plant, :, target] = _multiply(slot, event.multiplier, "freight", 1e-6, 1e12)
            else:
                raise ValueError(f"unknown event type: {event.kind}")
    return capacity, freight


def decision_view(episode, state, history, week, horizon):
    capacity, freight = operating_calendar(episode.network, episode.truth.events, week, horizon,
                                           announced_through=week)
    return DecisionView(week, episode.network, state, history, capacity, freight,
                        episode.truth.demand.shape[-1] - week)
