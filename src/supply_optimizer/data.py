from dataclasses import MISSING, dataclass, fields, replace
from numbers import Integral

import numpy as np

@dataclass(frozen=True)
class Case:
    demand: np.ndarray             # warehouse, SKU, week; units
    capacity: np.ndarray           # plant, week; machine-hours
    hours: np.ndarray              # plant, SKU; hours/unit
    production_cost: np.ndarray    # plant, SKU; BRL/unit
    freight: np.ndarray             # plant, warehouse; BRL/unit
    holding: np.ndarray             # SKU; BRL/unit/week
    penalty: np.ndarray             # SKU; BRL/unit unmet
    activation: np.ndarray          # plant, SKU; BRL/horizon
    storage: np.ndarray             # warehouse; units
    initial_stock: np.ndarray       # warehouse, SKU; units
    incumbent: np.ndarray           # warehouse -> designated plant
    lanes: np.ndarray | None = None  # plant, warehouse; True means available
    plant_sku_available: np.ndarray | None = None  # plant, SKU; True means eligible
    plant_ids: tuple[str, ...] | None = None
    warehouse_ids: tuple[str, ...] | None = None
    product_ids: tuple[str, ...] | None = None
    period_ids: tuple[str, ...] | None = None

    @property
    def shape(self):
        w, k, t = self.demand.shape
        return self.capacity.shape[0], w, k, t

    def validate(self):
        """Check the input domain without ruling out mathematically infeasible cases."""
        for name, rank in (("demand", 3), ("capacity", 2)):
            value = getattr(self, name)
            if not isinstance(value, np.ndarray) or value.ndim != rank or not all(value.shape):
                raise ValueError(f"{name} is required and must be a nonempty rank-{rank} array")

        p, w, k, t = self.shape
        shapes = {
            "demand": (w, k, t), "capacity": (p, t), "hours": (p, k),
            "production_cost": (p, k), "freight": (p, w), "holding": (k,),
            "penalty": (k,), "activation": (p, k), "storage": (w,),
            "initial_stock": (w, k),
        }
        for name, shape in shapes.items():
            values = getattr(self, name)
            if not isinstance(values, np.ndarray) or values.shape != shape:
                raise ValueError(f"{name} is required and must have shape {shape}")
            if values.dtype.kind not in "iuf" or not np.isfinite(values).all():
                raise ValueError(f"{name} must contain finite real numbers")
            if np.any(values < 0):
                raise ValueError(f"{name} must be nonnegative")
        if np.any(self.hours == 0):
            raise ValueError("hours must be strictly positive")

        if (not isinstance(self.incumbent, np.ndarray) or self.incumbent.shape != (w,)
                or self.incumbent.dtype.kind not in "iu"):
            raise ValueError("incumbent must contain one integer plant index per warehouse")
        if np.any((self.incumbent < 0) | (self.incumbent >= p)):
            raise ValueError("incumbent refers to a nonexistent plant")
        for name, shape in (("lanes", (p, w)), ("plant_sku_available", (p, k))):
            mask = getattr(self, name)
            if mask is not None and (
                not isinstance(mask, np.ndarray) or mask.shape != shape or mask.dtype.kind != "b"
            ):
                raise ValueError(f"{name} must be a boolean array with shape {shape}")
        for name, size in zip(("plant_ids", "warehouse_ids", "product_ids", "period_ids"), self.shape):
            ids = getattr(self, name)
            if ids is None:
                continue
            if (not isinstance(ids, (tuple, list)) or len(ids) != size
                    or any(not isinstance(key, str) or not key.strip() or key != key.strip() for key in ids)):
                raise ValueError(f"{name} must contain {size} nonempty, trimmed string identifiers")
            if len(set(ids)) != size:
                raise ValueError(f"{name} contains duplicate identifiers")

    def allowed_lanes(self, incumbent_only=False):
        p, w, _, _ = self.shape
        available = self.lanes if self.lanes is not None else np.ones((p, w), dtype=bool)
        if incumbent_only:
            return available & (np.arange(p)[:, None] == self.incumbent[None, :])
        return available

    def to_dict(self):
        """Serialize validated coefficients and the ordered identifiers of their axes."""
        values = {field.name: getattr(self, field.name) for field in fields(self)}
        for name, count in zip(("plant_ids", "warehouse_ids", "product_ids", "period_ids"), self.shape):
            if values[name] is None:
                values[name] = tuple(str(i) for i in range(1, count + 1))
        values["lanes"] = self.allowed_lanes()
        if self.plant_sku_available is None:
            values["plant_sku_available"] = np.ones((self.shape[0], self.shape[2]), dtype=bool)
        return {name: value.tolist() if isinstance(value, np.ndarray) else value for name, value in values.items()}

    @classmethod
    def from_dict(cls, values):
        if not isinstance(values, dict):
            raise ValueError("case must be an object")
        required = {field.name for field in fields(cls) if field.default is MISSING}
        missing = required - values.keys()
        if missing:
            raise ValueError(f"missing required case fields: {', '.join(sorted(missing))}")
        known = {field.name for field in fields(cls)}
        unexpected = values.keys() - known
        if unexpected:
            raise ValueError(f"unknown case fields: {', '.join(sorted(unexpected))}")
        arrays = required | {"lanes", "plant_sku_available"}
        arguments = {}
        for key, value in values.items():
            try:
                if key in required and value is not None:
                    scalars = np.asarray(value, dtype=object)
                    if any(isinstance(item, (bool, np.bool_)) for item in scalars.flat):
                        raise ValueError(f"{key} must contain numbers rather than booleans")
                    if any(isinstance(item, Integral) and abs(int(item)) > 2**53 for item in scalars.flat):
                        raise ValueError(f"{key} contains an integer outside the exact binary64 range")
                arguments[key] = np.asarray(value) if key in arrays and value is not None else value
            except (ValueError, TypeError) as exc:
                raise ValueError(f"invalid {key}: {exc}") from exc
        case = cls(**arguments)
        case.validate()
        return case


def make_case(seed=42, plants=3, warehouses=5, products=20, weeks=12):
    """Reproducible synthetic network. No actual company data is used."""
    for name, size in zip(("plants", "warehouses", "products", "weeks"), (plants, warehouses, products, weeks)):
        if not isinstance(size, Integral) or isinstance(size, bool) or size < 1:
            raise ValueError(f"{name} must be a positive integer")
    if not isinstance(seed, Integral) or isinstance(seed, bool) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    rng = np.random.default_rng(seed)
    incumbent = np.arange(warehouses) % plants
    base = rng.uniform(35, 110, (warehouses, products, 1))
    seasonal = 1 + .18 * np.sin(np.arange(weeks) * 2 * np.pi / 8)
    demand = np.maximum(1, np.round(base * seasonal * rng.uniform(.85, 1.15, (warehouses, products, weeks))))
    hours = rng.uniform(.06, .14, (plants, products))
    production_cost = rng.uniform(8, 16, (1, products)) * rng.uniform(.70, 1.30, (plants, products))
    freight = rng.uniform(1.1, 3.1, (plants, warehouses))
    freight[incumbent, np.arange(warehouses)] *= .75
    # Capacity calibrated to incumbent average workload, with modest headroom.
    capacity = np.zeros((plants, weeks))
    for p in range(plants):
        load = (demand[incumbent == p] * hours[p, :, None]).sum(axis=(0, 1))
        capacity[p] = max(1, load.mean() * 1.30)
    return Case(demand, capacity, hours, production_cost, freight,
                rng.uniform(.12, .35, products), rng.uniform(45, 65, products),
                rng.uniform(100, 350, (plants, products)),
                demand.sum(axis=1).mean(axis=1) * .85,
                np.floor(demand[:, :, 0] * .10), incumbent)


def scenario(case, name):
    if name == 'normal':
        return case
    if name == 'demand_surge':
        demand = case.demand.copy()
        demand[:, :, case.shape[3]//2:] = np.round(demand[:, :, case.shape[3]//2:] * 1.25)
        return replace(case, demand=demand)
    if name == 'plant_outage':
        capacity = case.capacity.copy()
        start = case.shape[3]//3
        capacity[0, start:start+2] = 0
        return replace(case, capacity=capacity)
    if name == 'freight_shock':
        return replace(case, freight=case.freight * 1.40)
    raise ValueError(f'Unknown scenario: {name}')
