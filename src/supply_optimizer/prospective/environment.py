"""Synthetic calibration, independent streams and realized event paths."""

from dataclasses import dataclass
from numbers import Integral

import numpy as np

from .state import ArrayRecord, Network, State, numeric_array


SPLITS = {"development": 10, "pilot": 20, "heldout": 30}
PHYSICAL_SCENARIOS = ("normal", "demand_shock", "outage", "freight_shock", "severe_capacity")
BIASES = {"underforecast": .8, "overforecast": 1.2}
SCENARIOS = (*PHYSICAL_SCENARIOS, *BIASES)
ROOT_SEED = 20261207


@dataclass(frozen=True)
class Event:
    kind: str
    announced: int
    start: int
    end: int
    plant: int
    multiplier: float


@dataclass(frozen=True)
class GroundTruth(ArrayRecord):
    demand: np.ndarray
    events: tuple[Event, ...]

    def __post_init__(self):
        object.__setattr__(self, "demand", numeric_array(self.demand, "demand"))
        object.__setattr__(self, "events", tuple(self.events))
        super().__post_init__()


@dataclass(frozen=True)
class Episode(ArrayRecord):
    network: Network
    initial: State
    warmup: np.ndarray
    truth: GroundTruth
    warmup_observed: np.ndarray | None = None

    def __post_init__(self):
        object.__setattr__(self, "warmup", numeric_array(self.warmup, "warm-up"))
        if self.warmup_observed is not None:
            mask = np.asarray(self.warmup_observed)
            if mask.shape != self.warmup.shape or mask.dtype != np.dtype(bool):
                raise ValueError("warm-up observation mask must match the historical array")
            object.__setattr__(self, "warmup_observed", mask)
        super().__post_init__()

    def observations_before(self, week):
        if self.warmup_observed is None or week == 0:
            return self.warmup_observed
        return np.concatenate((self.warmup_observed, np.ones((*self.warmup.shape[:-1], week), bool)), axis=-1)


def stream(split, index, purpose, seed=ROOT_SEED):
    if split not in SPLITS or not isinstance(index, Integral) or isinstance(index, bool) or index < 0:
        raise ValueError("a known split and nonnegative realization index are required")
    return np.random.default_rng(np.random.SeedSequence([seed, SPLITS[split], index, purpose]))


def history_values(level, start, weeks, rng):
    season = 1 + .18 * np.sin(2 * np.pi * np.arange(start, start + weeks) / 8)
    return np.round(level[:, :, None] * season * rng.uniform(.85, 1.15, (*level.shape, weeks)))


def generate(split, index, scenario, *, seed=ROOT_SEED, weeks=24, warmup_weeks=48,
             plants=3, warehouses=5, products=20):
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown prospective scenario: {scenario}")
    if min(plants, warehouses, products, weeks) < 1 or warmup_weeks < 8:
        raise ValueError("positive dimensions and at least eight warm-up weeks are required")
    parameters, warm_rng, demand_rng, event_rng = (stream(split, index, purpose, seed) for purpose in range(4))
    incumbent = np.arange(warehouses) % plants
    level = parameters.uniform(35, 110, (warehouses, products))
    history = history_values(level, 0, warmup_weeks, warm_rng)
    hours = parameters.uniform(.06, .14, (plants, products))
    production = parameters.uniform(8, 16, products) * parameters.uniform(.70, 1.30, (plants, products))
    freight = parameters.uniform(1.1, 3.1, (plants, warehouses))
    freight[incumbent, np.arange(warehouses)] *= .75
    capacity = np.array([
        max(1, 1.25 * np.einsum("wkt,k->t", history[incumbent == p], hours[p]).mean())
        for p in range(plants)
    ])
    storage = 1.25 * history.sum(axis=1).mean(axis=1)
    initial = np.floor(history[:, :, -8:].mean(axis=2) / 4)
    initial *= np.minimum(1, storage / np.maximum(1, initial.sum(axis=1)))[:, None]
    network = Network(
        hours, capacity, production, freight, parameters.uniform(.12, .35, products),
        parameters.uniform(45, 65, products), parameters.uniform(100, 350, (plants, products)),
        storage, incumbent, np.ones((plants, warehouses), bool), np.ones((plants, products), bool),
    )
    state = State(np.floor(initial), np.zeros((plants, products), bool))
    demand = history_values(level, warmup_weeks, weeks, demand_rng)
    start = min(int(event_rng.integers(6, 10)), weeks - 1)
    plant = int(event_rng.integers(plants))
    events = ()
    if scenario == "demand_shock":
        affected = event_rng.choice(warehouses, min(2, warehouses), replace=False)
        demand[affected, :, start:start + 3] *= 1.35
        demand = np.round(demand)
    elif scenario == "outage":
        # Each announcement discloses only the current week's closure.
        events = tuple(Event("capacity", t, t, t + 1, plant, 0.) for t in range(start, min(start + 2, weeks)))
    elif scenario == "freight_shock":
        events = (Event("freight", start, start, weeks, plant, 1.4),)
    elif scenario == "severe_capacity":
        events = tuple(Event("capacity", 0, 0, weeks, p, .7) for p in range(plants))
    return Episode(network, state, history, GroundTruth(demand, events))
