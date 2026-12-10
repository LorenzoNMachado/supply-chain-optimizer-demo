"""Write and independently replay versioned benchmark inputs and schedules."""

import argparse
import csv
from dataclasses import asdict
from decimal import Decimal
from importlib import metadata
import json
from math import isfinite
from pathlib import Path
import platform
import subprocess

import numpy as np
import pandas as pd

from .data import Case
from .numerics import MAX_MODEL_VALUE, MIN_MATRIX, MIN_QUANTITY, ZERO_NOISE
from .solver import backend_version
from .validation import (
    FEASIBILITY_ATOL,
    FEASIBILITY_RTOL,
    INTEGRALITY_ATOL,
    OBJECTIVE_ATOL,
    OBJECTIVE_RTOL,
    Schedule,
    verify_plan,
)


POLICIES = {"incumbent": True, "optimized": False}
DC_AXES = ("warehouse", "sku", "week")
SHIPMENT_AXES = ("plant", *DC_AXES)
PRODUCTION_AXES = ("plant", "sku", "week")
ACTIVATION_AXES = ("plant", "sku")


def write_json(path, values):
    path.write_text(json.dumps(values, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_tensor(path, array, axes, value="units"):
    indices = np.indices(array.shape).reshape(array.ndim, -1).T + 1
    frame = pd.DataFrame(indices, columns=list(axes))
    frame[value] = array.ravel()
    frame.to_csv(path, index=False)


def parse_quantity(text):
    value = float(text)
    if value == 0 and Decimal(text) != 0:
        raise ValueError("nonzero value underflows binary64")
    return value


def read_tensor(path, shape, axes, value="units"):
    """Read a complete table of one-based positions, rejecting ambiguous keys."""
    result = np.empty(shape, dtype=float)
    seen = set()
    with path.open(newline="", encoding="utf-8") as stream:
        rows = csv.reader(stream)
        if next(rows, None) != [*axes, value]:
            raise ValueError(f"{path.name}: expected columns {', '.join((*axes, value))}")
        for row in rows:
            try:
                *positions, number = row
                index = tuple(int(position) - 1 for position in positions)
                quantity = parse_quantity(number)
            except ValueError as exc:
                raise ValueError(f"{path.name}:{rows.line_num}: invalid row: {exc}") from exc
            if len(index) != len(shape) or any(not 0 <= i < size for i, size in zip(index, shape)):
                raise ValueError(f"{path.name}:{rows.line_num}: nonexistent coordinate")
            if index in seen:
                raise ValueError(f"{path.name}:{rows.line_num}: duplicate coordinate")
            if not isfinite(quantity):
                raise ValueError(f"{path.name}:{rows.line_num}: expected a finite number")
            seen.add(index)
            result[index] = quantity
    if len(seen) != result.size:
        raise ValueError(f"{path.name}: missing coordinates")
    return result


def write_schedule(path, case, plan):
    write_tensor(path / "shipments.csv", plan.shipments, SHIPMENT_AXES)
    write_tensor(path / "production.csv", plan.shipments.sum(axis=1), PRODUCTION_AXES)
    write_tensor(path / "inventory.csv", plan.inventory, DC_AXES)
    write_tensor(path / "lost_sales.csv", plan.lost, DC_AXES)
    write_tensor(path / "demand.csv", case.demand, DC_AXES)
    write_tensor(path / "activation.csv", plan.active, ACTIVATION_AXES, "active")


def verify_export(scenario_path: Path, policy):
    """Validate the exported plan using its saved coefficients without calling HiGHS."""
    incumbent_only = POLICIES[policy]
    case = Case.from_dict(json.loads((scenario_path / "case.json").read_text(encoding="utf-8"),
                                     parse_float=parse_quantity))
    plan_path = scenario_path / policy
    objective = json.loads((plan_path / "solver.json").read_text(encoding="utf-8"))["primal_objective"]
    if not isinstance(objective, (int, float)) or isinstance(objective, bool) or not isfinite(objective):
        raise ValueError("solver.json: a feasible plan requires a finite primal_objective")
    p, w, k, t = case.shape
    schedule = Schedule(
        read_tensor(plan_path / "shipments.csv", (p, w, k, t), SHIPMENT_AXES),
        read_tensor(plan_path / "inventory.csv", (w, k, t), DC_AXES),
        read_tensor(plan_path / "lost_sales.csv", (w, k, t), DC_AXES),
        read_tensor(plan_path / "activation.csv", (p, k), ACTIVATION_AXES, "active"),
    )
    demand = read_tensor(plan_path / "demand.csv", (w, k, t), DC_AXES)
    production = read_tensor(plan_path / "production.csv", (p, k, t), PRODUCTION_AXES)
    if not np.array_equal(demand, case.demand):
        raise ValueError("demand.csv disagrees with case.json")
    if not np.allclose(production, schedule.shipments.sum(axis=1), atol=FEASIBILITY_ATOL, rtol=FEASIBILITY_RTOL):
        raise ValueError("production.csv disagrees with shipments.csv")
    return verify_plan(case, schedule, incumbent_only=incumbent_only, expected_objective=objective)


def source_revision():
    root = Path(__file__).resolve().parents[2]
    if not (root / "pyproject.toml").is_file() or not (root / ".git").exists():
        direct_url = metadata.distribution("supply-chain-production-optimizer").read_text("direct_url.json")
        vcs = json.loads(direct_url).get("vcs_info", {}) if direct_url else {}
        return {"commit": vcs.get("commit_id"), "dirty": None}

    def git(*args):
        return subprocess.check_output(("git", "-C", str(root), *args), text=True, stderr=subprocess.DEVNULL).strip()

    try:
        commit = git("rev-parse", "HEAD")
        return {"commit": commit, "dirty": bool(git("status", "--porcelain", "--untracked-files=normal"))}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


def run_manifest(seed, shape, scenarios, config, complete):
    packages = ("supply-chain-production-optimizer", "numpy", "scipy", "pandas", "pip", "setuptools", "pytest")
    installed = {}
    for name in packages:
        try:
            installed[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed[name] = None
    return {
        "schema_version": 1,
        "complete": complete,
        "synthetic_inputs": True,
        "seed": seed,
        "dimensions": dict(zip(("plants", "warehouses", "products", "weeks"), shape)),
        "scenarios": list(scenarios),
        "policies": {"incumbent": "fixed sourcing", "optimized": "flexible sourcing"},
        "array_coordinates": "CSV coordinates are one-based positions; case.incumbent uses zero-based plant positions.",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": installed,
        "source": source_revision(),
        "solver": {"name": "HiGHS", "version": backend_version(), "config": asdict(config)},
        "tolerances": {
            "feasibility_absolute": FEASIBILITY_ATOL, "feasibility_relative": FEASIBILITY_RTOL,
            "integrality_absolute": INTEGRALITY_ATOL, "objective_absolute": OBJECTIVE_ATOL,
            "objective_relative": OBJECTIVE_RTOL,
            "solver_zero_noise_absolute": ZERO_NOISE,
            "capacity_relative_only": FEASIBILITY_RTOL,
        },
        "numerical_domain": {"minimum_input_quantity": MIN_QUANTITY, "minimum_matrix_coefficient": MIN_MATRIX,
                             "maximum_model_value": MAX_MODEL_VALUE, "hour_normalization": "power_of_two"},
    }


def main():
    parser = argparse.ArgumentParser(description=verify_export.__doc__)
    parser.add_argument("scenario", type=Path, help="Scenario directory containing case.json")
    parser.add_argument("policy", choices=tuple(POLICIES))
    args = parser.parse_args()
    try:
        report = verify_export(args.scenario, args.policy)
    except (OSError, KeyError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    costs = {name: value if isfinite(value) else None for name, value in report.costs.items()}
    violations = {name: value if isfinite(value) else None for name, value in report.violations.items()}
    print(json.dumps({"feasible": report.feasible, "costs": costs, "violations": violations}, allow_nan=False))
    return 0 if report.feasible else 1


if __name__ == "__main__":
    raise SystemExit(main())
