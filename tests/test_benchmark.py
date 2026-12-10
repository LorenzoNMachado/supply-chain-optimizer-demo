import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from supply_optimizer import cli
from supply_optimizer.artifacts import DC_AXES, POLICIES, SHIPMENT_AXES, read_tensor, verify_export
from supply_optimizer.data import make_case, scenario
from supply_optimizer.validation import OBJECTIVE_ATOL, OBJECTIVE_RTOL, Schedule, verify_plan


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "outputs"
COST_FIELDS = (
    "total_cost", "operating_cost", "production_cost", "freight_cost", "holding_cost",
    "activation_cost", "lost_sales_penalty",
)
COST_TOLERANCE = {"abs": 0.01, "rel": OBJECTIVE_RTOL}
SERVICE_TOLERANCE = {"abs": 1e-6, "rel": 0}


@pytest.fixture(scope="module")
def frozen_rows():
    with (REFERENCE / "summary.csv").open(newline="", encoding="utf-8") as stream:
        return {(row["scenario"], row["plan"]): row for row in csv.DictReader(stream)}


@pytest.mark.parametrize("name", cli.SCENARIOS)
@pytest.mark.parametrize("policy", POLICIES)
def test_independent_validation_of_frozen_plans(name, policy, frozen_rows):
    case = scenario(make_case(seed=42), name)
    p, w, k, t = case.shape
    directory = REFERENCE / name / policy
    shipments = read_tensor(directory / "shipments.csv", (p, w, k, t), SHIPMENT_AXES)
    # The legacy archive did not record y. Every fixture activation coefficient is positive,
    # so an unused activation could only increase the objective. Reprice and check that inference.
    assert (case.activation > 0).all()
    active = (shipments.sum(axis=(1, 3)) > 1e-8).astype(float)
    plan = Schedule(
        shipments,
        read_tensor(directory / "inventory.csv", (w, k, t), DC_AXES),
        read_tensor(directory / "lost_sales.csv", (w, k, t), DC_AXES),
        active,
    )
    reference = frozen_rows[name, policy]
    check = verify_plan(case, plan, incumbent_only=POLICIES[policy],
                        expected_objective=float(reference["total_cost"]))
    assert check.feasible, check.violations
    for field in COST_FIELDS:
        assert check.costs[field] == pytest.approx(float(reference[field]), abs=OBJECTIVE_ATOL, rel=OBJECTIVE_RTOL)


@pytest.fixture(scope="module")
def exported_benchmark(tmp_path_factory):
    output = tmp_path_factory.mktemp("benchmark")
    subprocess.run(
        [sys.executable, "-m", "supply_optimizer.cli", "--scenario", "all", "--seed", "42",
         "--time-limit", "20", "--output", str(output)],
        cwd=ROOT, check=True, capture_output=True, text=True, timeout=180,
    )
    return output


def test_all_cli_scenarios_reproduce_cost_and_service(exported_benchmark, frozen_rows):
    output = exported_benchmark
    with (output / "summary.csv").open(newline="", encoding="utf-8") as stream:
        rows = {(row["scenario"], row["plan"]): row for row in csv.DictReader(stream)}
    assert rows.keys() == frozen_rows.keys()
    for (name, policy), row in rows.items():
        reference = frozen_rows[name, policy]
        check = verify_export(output / name, policy)
        assert check.feasible, check.violations
        for field in ("total_cost", "operating_cost", "lost_sales_penalty"):
            assert float(row[field]) == pytest.approx(float(reference[field]), **COST_TOLERANCE)
            assert check.costs[field] == pytest.approx(float(row[field]), abs=OBJECTIVE_ATOL, rel=OBJECTIVE_RTOL)
        assert float(row["service_rate"]) == pytest.approx(float(reference["service_rate"]), **SERVICE_TOLERANCE)
        assert row["solver_status"] in {"optimal", "optimal_within_tolerance"}
        assert float(row["relative_gap"]) <= .005 + 1e-9

    comparisons = pd.read_csv(output / "comparisons.csv").set_index("scenario")
    for name, row in comparisons.iterrows():
        fixed = rows[name, "incumbent"]
        flexible = rows[name, "optimized"]
        assert row.optimal_objective_difference_lower == pytest.approx(
            float(fixed["dual_bound"]) - float(flexible["primal_objective"])
        )
        assert row.optimal_objective_difference_upper == pytest.approx(
            float(fixed["primal_objective"]) - float(flexible["dual_bound"])
        )
        assert row.optimal_objective_difference_lower <= row.total_objective_reduction + 1e-8
        assert row.total_objective_reduction <= row.optimal_objective_difference_upper + 1e-8
        assert row.total_objective_reduction == pytest.approx(
            row.modeled_operating_cost_reduction + row.modeled_penalty_reduction
        )
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["complete"] and manifest["all_plans_feasible"]
    assert manifest["seed"] == 42
    assert manifest["solver"]["config"] == {"time_limit": 20, "mip_rel_gap": .005}
    if manifest["packages"]["scipy"] == "1.18.1":
        assert manifest["solver"]["version"] == "1.12.0"


def test_audit_rejects_tampered_exported_activation(exported_benchmark, tmp_path):
    scenario_dir = tmp_path / "normal"
    shutil.copytree(exported_benchmark / "normal", scenario_dir)
    path = scenario_dir / "incumbent" / "activation.csv"
    activation = pd.read_csv(path)
    index = activation.index[activation.active == 1][0]
    activation.loc[index, "active"] = 0
    activation.to_csv(path, index=False)
    check = verify_export(scenario_dir, "incumbent")
    assert not check.feasible
    assert set(check.violations) == {"production_without_activation", "objective_mismatch"}


def test_cli_exports_timeout_without_a_schedule(tmp_path):
    output = tmp_path / "timeout"
    proc = subprocess.run(
        [sys.executable, "-m", "supply_optimizer.cli", "--scenario", "normal",
         "--time-limit", "0", "--output", str(output)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 1, proc.stderr
    for policy in POLICIES:
        plan = output / "normal" / policy
        diagnostic = json.loads((plan / "solver.json").read_text(encoding="utf-8"))
        assert diagnostic["status"] == "no_feasible_solution_found"
        assert diagnostic["termination_reason"] == "time_limit"
        assert diagnostic["primal_objective"] is None
        assert not (plan / "shipments.csv").exists()
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["complete"] and not manifest["all_plans_feasible"]


@pytest.mark.parametrize(("payload", "message"), [
    ("warehouse,units\n1,0\n1,1\n", "duplicate coordinate"),
    ("warehouse,units\n1,0\n", "missing coordinates"),
    ("warehouse,units\n1,0\n3,2\n", "nonexistent coordinate"),
    ("warehouse,units\n1,0\n2,nan\n", "finite number"),
])
def test_tensor_rejects_corrupted_identifiers_or_values(tmp_path, payload, message):
    path = tmp_path / "table.csv"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        read_tensor(path, (2,), ("warehouse",))
