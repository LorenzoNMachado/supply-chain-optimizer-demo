"""Records passed across the prospective information boundary."""

from dataclasses import dataclass, field, fields
from fractions import Fraction
from math import fsum

import numpy as np

from ..numerics import binary64, outward


def immutable(value):
    array = np.ascontiguousarray(value)
    return np.frombuffer(array.tobytes(), array.dtype).reshape(array.shape)


def numeric_array(value, name):
    array = np.asarray(value)
    if array.dtype.kind not in "iuf":
        raise ValueError(f"{name} must contain real numbers")
    return binary64(array, name)


class ArrayRecord:
    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if isinstance(value, np.ndarray):
                object.__setattr__(self, field.name, immutable(value))


@dataclass(frozen=True)
class Network(ArrayRecord):
    hours: np.ndarray
    capacity: np.ndarray
    production_cost: np.ndarray
    freight: np.ndarray
    holding: np.ndarray
    penalty: np.ndarray
    activation: np.ndarray
    storage: np.ndarray
    incumbent: np.ndarray
    lanes: np.ndarray
    eligibility: np.ndarray

    def __post_init__(self):
        p, w, k = self.shape
        if min(p, w, k) < 1:
            raise ValueError("network axes must be nonempty")
        for name, shape in (("hours", (p, k)), ("capacity", (p,)), ("production_cost", (p, k)),
                            ("freight", (p, w)), ("holding", (k,)), ("penalty", (k,)),
                            ("activation", (p, k)), ("storage", (w,))):
            value = np.asarray(getattr(self, name))
            if value.shape != shape or value.dtype.kind not in "iuf":
                raise ValueError(f"invalid {name} dimensions or type")
            value = binary64(value, name)
            if not np.isfinite(value).all() or (value < 0).any() or (name == "hours" and (value == 0).any()):
                raise ValueError(f"invalid {name} values")
            object.__setattr__(self, name, value)
        if (self.incumbent.shape != (w,) or self.incumbent.dtype.kind not in "iu"
                or ((self.incumbent < 0) | (self.incumbent >= p)).any()):
            raise ValueError("invalid fixed-source mapping")
        if (self.lanes.shape != (p, w) or self.eligibility.shape != (p, k)
                or self.lanes.dtype.kind != "b" or self.eligibility.dtype.kind != "b"):
            raise ValueError("invalid lane or SKU eligibility mask")
        super().__post_init__()

    @property
    def shape(self):
        return len(self.capacity), len(self.storage), len(self.penalty)

    def routing(self, fixed):
        if not fixed:
            return self.lanes
        return self.lanes & (np.arange(self.shape[0])[:, None] == self.incumbent)


@dataclass(frozen=True)
class State(ArrayRecord):
    stock: np.ndarray
    active: np.ndarray
    _stock_exact: tuple | None = field(default=None, init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "stock", numeric_array(self.stock, "stock"))
        super().__post_init__()

    @property
    def exact_stock(self):
        if self._stock_exact is not None:
            return self._stock_exact
        return tuple(tuple(map(Fraction, row)) for row in self.stock)

    @classmethod
    def from_exact(cls, stock, active):
        # The public projection is conservative. Execution carries the exact stock.
        projection = np.array([[outward(value, upper=False) for value in row] for row in stock])
        result = cls(projection, active)
        object.__setattr__(result, "_stock_exact", stock)
        return result


@dataclass(frozen=True)
class Action(ArrayRecord):
    shipments: np.ndarray
    activate: np.ndarray

    def __post_init__(self):
        object.__setattr__(self, "shipments", numeric_array(self.shipments, "shipments"))
        super().__post_init__()


@dataclass(frozen=True)
class DecisionView(ArrayRecord):
    week: int
    network: Network
    state: State
    history: np.ndarray
    capacity: np.ndarray
    freight: np.ndarray
    remaining: int = 1


@dataclass(frozen=True)
class Forecast(ArrayRecord):
    origin: int
    training_cutoff: int
    targets: tuple[int, ...]
    method: str
    values: np.ndarray
    safety_stock: np.ndarray | None = None

    @property
    def horizon(self):
        return len(self.targets)


@dataclass(frozen=True)
class Outcome(ArrayRecord):
    week: int
    action: Action
    demand: np.ndarray
    hours_used: np.ndarray
    capacity: np.ndarray
    freight: np.ndarray
    served: np.ndarray
    lost: np.ndarray
    closing: State
    costs: tuple[float, float, float, float, float]
    fallback: str | None = None

    @property
    def operating(self):
        return fsum(self.costs[:-1])

    @property
    def total(self):
        return fsum(self.costs)
