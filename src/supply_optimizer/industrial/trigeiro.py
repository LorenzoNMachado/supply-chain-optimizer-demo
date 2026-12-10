
"""Independent single-machine CLST benchmark with no overtime or setup carryover."""

from dataclasses import dataclass
from io import StringIO
from math import inf, nextafter
from pathlib import Path
from tarfile import open as open_tar
from time import perf_counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix

from ..prospective.checkpoint import write_json
from ..solver import finite_float, termination
from .sources import TRIGEIRO_SHA, TRIGEIRO_URL, acquire


INSTANCES = tuple(f"G{i}" for i in range(51, 56))


@dataclass(frozen=True)
class ClstCase:
    demand: np.ndarray
    capacity: np.ndarray
    setup_time: np.ndarray
    setup_cost: np.ndarray
    holding: np.ndarray


def from_author_archive(path, instance):
    if instance not in INSTANCES:
        raise ValueError("the frozen archive subset is G51–G55")
    folder = f"test0{300 + int(instance[1:])}"
    with open_tar(path, "r:bz2") as archive:
        def read(name):
            with archive.extractfile(f"{folder}/{name}") as handle:
                return handle.read().decode("ascii").replace("\x1a", "").strip()

        def numbers(name):
            return np.loadtxt(StringIO(read(name)), delimiter=",", ndmin=1)

        items, periods, machines = map(int, numbers("index.prn"))
        expected = np.column_stack((np.ones(items), np.arange(1, items+1)))
        processing = numbers("prodkoef.prn")
        setup = numbers("ruestz.prn")
        if (machines != 1 or read("direkt-b.prn") or numbers("l0.prn").any() or numbers("lt.prn").any()
                or not np.array_equal(processing[:, :2], expected) or not (processing[:, 2] == 1).all()
                or not np.array_equal(setup[:, :2], expected)):
            raise ValueError("unexpected archive convention for the zero-boundary unit-rate benchmark")
        demand = numbers("p-bedarf.prn")
        if demand.shape != (items, periods):
            raise ValueError("unexpected benchmark demand dimensions")
        return ClstCase(demand, numbers("kapaz.prn"), setup[:, 2], numbers("ruestk.prn"), numbers("lagkost.prn"))


def verify(case, production, setups):
    """Reconstruct inventory independently of the solver's demand-allocation variables."""
    if production.shape != case.demand.shape or setups.shape != production.shape or setups.dtype.kind != "b":
        raise ValueError("invalid benchmark plan dimensions or setup type")
    if not np.isfinite(production).all() or (production < 0).any() or not np.array_equal(production, np.rint(production)):
        raise ValueError("verified unit-rate benchmark witness must consist of nonnegative integer units")
    products, periods = production.shape
    inventory = [0] * products
    setup_cost = holding = maximum_load = 0
    for week in range(periods):
        load = 0
        for sku in range(products):
            quantity = int(production[sku, week])
            if quantity and not setups[sku, week]:
                raise ValueError("benchmark production requires a new setup in each producing period")
            if setups[sku, week]:
                load += int(case.setup_time[sku])
                setup_cost += int(case.setup_cost[sku])
            load += quantity
            inventory[sku] += quantity - int(case.demand[sku, week])
            if inventory[sku] < 0:
                raise ValueError("benchmark plan leaves unmet demand")
            holding += inventory[sku] * int(case.holding[sku])
        if load > case.capacity[week]:
            raise ValueError("benchmark plan exceeds capacity including setup time")
        maximum_load = max(maximum_load, load)
    if any(inventory):
        raise ValueError("benchmark plan violates zero terminal inventory")
    return {"verified_cost": setup_cost + holding, "setup_cost": setup_cost, "holding_cost": holding,
            "max_machine_load": maximum_load}


def _assignment(case):
    products, periods = case.demand.shape
    for array in (case.demand, case.capacity, case.setup_time, case.setup_cost, case.holding):
        if (not np.isfinite(array).all() or (array < 0).any() or not np.array_equal(array, np.rint(array))):
            raise ValueError("the archive submodel requires finite nonnegative integral data")
    if (case.capacity.shape != (periods,) or any(array.shape != (products,) for array in
            (case.setup_time, case.setup_cost, case.holding))):
        raise ValueError("incompatible benchmark dimensions")
    cohorts = [(i, day) for i, day in np.ndindex(case.demand.shape) if case.demand[i, day]]
    arcs = [(i, day, start, cohort) for cohort, (i, day) in enumerate(cohorts)
            for start in range(day+1) if case.capacity[start] > case.setup_time[i]]
    holding = np.array([case.holding[i] * (day-start) for i, day, start, _ in arcs], dtype=float)
    rhs = np.array([case.demand[i, day] for i, day in cohorts])
    shipment = np.arange(len(arcs))
    reach = coo_matrix((np.ones(len(arcs)), ([cohort for _, _, _, cohort in arcs], shipment)),
                      shape=(len(cohorts), len(arcs))).tocsc()
    hours = coo_matrix((np.ones(len(arcs)), ([start for _, _, start, _ in arcs], shipment)),
                      shape=(periods, len(arcs))).tocsc()
    setup_idx = np.array([i*periods + start for i, _, start, _ in arcs], dtype=int)
    return arcs, holding, rhs, reach, hours, setup_idx


def solve(case, time_limit=60.):
    from scipy.sparse import hstack, identity, vstack

    start = perf_counter()
    products, periods = case.demand.shape
    arcs, holding, rhs, reach, hours, setup_idx = _assignment(case)
    if not rhs.size:
        return {"termination": "zero demand", "native_lower": 0., **verify(
            case, np.zeros(case.demand.shape), np.zeros(case.demand.shape, bool))}
    count, binaries = len(arcs), products*periods
    setup_hours = coo_matrix((np.repeat(case.setup_time, periods),
                              (np.tile(np.arange(periods), products), np.arange(binaries))),
                             shape=(periods, binaries)).tocsc()
    arc_bound = np.array([min(case.demand[i, day], case.capacity[t]-case.setup_time[i]) for i, day, t, _ in arcs])
    link = coo_matrix((-arc_bound, (np.arange(count), setup_idx)), shape=(count, binaries)).tocsc()
    rows = vstack([hstack([reach, coo_matrix((rhs.size, binaries))]), hstack([hours, setup_hours]),
                   hstack([identity(count, format="csc"), link])], format="csc")
    result = milp(np.r_[holding, np.repeat(case.setup_cost, periods)],
                  integrality=np.r_[np.zeros(count), np.ones(binaries)],
                  bounds=Bounds(0., np.r_[arc_bound, np.ones(binaries)]),
                  constraints=LinearConstraint(rows, np.r_[rhs, np.full(periods+count, -np.inf)],
                                               np.r_[rhs, case.capacity, np.zeros(count)]),
                  options={"time_limit": time_limit, "mip_rel_gap": 0.})
    termination_reason, _ = termination(result)
    output = {"termination": termination_reason, "native_message": str(result.message),
              "solver_objective": finite_float(getattr(result, "fun", None)),
              "native_lower": finite_float(getattr(result, "mip_dual_bound", None)),
              "relative_gap": finite_float(getattr(result, "mip_gap", None)),
              "seconds": perf_counter() - start, "verified_cost": None,
              "numeric_lower": None, "lower_unavailable_reason": "no verified benchmark incumbent"}
    if result.x is None:
        return output
    raw_y = result.x[count:]
    binary = np.rint(raw_y)
    if not np.isfinite(raw_y).all() or (np.abs(binary-raw_y) > 1e-6).any() or ((binary < 0) | (binary > 1)).any():
        raise ValueError("unverifiable benchmark setup vector")
    # Fix the discrete pattern and recover an integral transportation basic solution.
    residual = case.capacity - setup_hours @ binary
    polished = linprog(holding, A_ub=hours, b_ub=residual, A_eq=reach, b_eq=rhs,
                       bounds=list(zip(np.zeros(count), arc_bound * binary[setup_idx], strict=True)), method="highs-ds")
    if not polished.success or (np.abs(polished.x-np.rint(polished.x)) > 1e-6).any():
        raise ValueError("no independently checkable integer transport for the candidate setups")
    production = np.zeros(case.demand.shape, dtype=np.int64)
    for (sku, _, week, _), quantity in zip(arcs, np.rint(polished.x).astype(int), strict=True):
        production[sku, week] += quantity
    setups = binary.reshape(case.demand.shape).astype(bool)
    checked = verify(case, production, setups)
    lower = output["native_lower"]
    tolerance = max(1e-7, 1e-12 * checked["verified_cost"])
    if lower is None or termination_reason not in {"time_limit", "optimality_criterion_met", "iteration_limit"}:
        output["lower_unavailable_reason"] = "missing native lower bound or unsupported termination"
    elif lower - checked["verified_cost"] > tolerance:
        output["lower_unavailable_reason"] = "native lower contradicts checked benchmark incumbent"
    else:
        output["numeric_lower"] = max(0., nextafter(lower-tolerance, -inf))
        output["lower_unavailable_reason"] = None
    return output | checked | {"production": production, "setups": setups}


def benchmark(path, output, *, time_limit=60.):
    archive = acquire(path, TRIGEIRO_URL, TRIGEIRO_SHA)
    results = {}
    for instance in INSTANCES:
        print(instance, flush=True)
        results[instance] = solve(from_author_archive(archive, instance), time_limit)
    record = {"source": TRIGEIRO_URL, "archive_sha256": TRIGEIRO_SHA, "time_limit": time_limit,
              "formulation": "single machine; full demand; per-period setup; zero boundary; no overtime",
              "instances": results}
    write_json(Path(output), record)
    return record
