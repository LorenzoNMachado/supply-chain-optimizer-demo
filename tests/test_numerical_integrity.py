from dataclasses import replace
from fractions import Fraction

import numpy as np
import pytest
from scipy.optimize import OptimizeResult

from supply_optimizer import model
from supply_optimizer.artifacts import read_tensor
from supply_optimizer.data import Case, make_case
from supply_optimizer.model import metrics, solve
from supply_optimizer.numerics import InvalidInput, ModelConstructionError, SolverExecutionError, UnsupportedNumericalScale
from supply_optimizer.solver import NoFeasiblePlan, objective_difference
from supply_optimizer.validation import Schedule, verify_plan


def scarce_two_sku(hour_unit):
    return Case(
        demand=np.ones((1, 2, 1)), capacity=np.array([[hour_unit]]),
        hours=np.full((1, 2), hour_unit), production_cost=np.zeros((1, 2)),
        freight=np.zeros((1, 1)), holding=np.zeros(2), penalty=np.full(2, 10.0),
        activation=np.zeros((1, 2)), storage=np.array([3.0]),
        initial_stock=np.zeros((1, 2)), incumbent=np.array([0]),
    )


@pytest.mark.parametrize("hour_unit", [1e-120, 1e-10, 1e-4, 1., 3600., 1e120])
def test_aud_003_01_machine_hour_units_are_invariant(hour_unit):
    case = scarce_two_sku(hour_unit)
    plan = solve(case, mip_gap=0)
    assert plan.shipments.sum() == pytest.approx(1.)
    assert plan.lost.sum() == pytest.approx(1.)
    assert plan.objective == 10
    assert plan.diagnostics.dual_bound <= 10 <= plan.diagnostics.primal_objective
    assert metrics(case, plan)["capacity_utilization"] == pytest.approx(1.)
    assert verify_plan(case, plan).feasible

    impossible = Schedule(np.ones((1, 1, 2, 1)), np.zeros((1, 2, 1)),
                          np.zeros((1, 2, 1)), np.ones((1, 2)))
    assert "production_capacity" in verify_plan(case, impossible).violations


@pytest.mark.parametrize("scale", [0.01, 10., 100.])
def test_solving_equivalent_unit_sizes(small_case, scale):
    changed = replace(
        small_case, demand=small_case.demand * scale, storage=small_case.storage * scale,
        initial_stock=small_case.initial_stock * scale, hours=small_case.hours / scale,
        production_cost=small_case.production_cost / scale, freight=small_case.freight / scale,
        holding=small_case.holding / scale, penalty=small_case.penalty / scale,
    )
    plan = solve(changed, mip_gap=0)
    assert plan.objective == pytest.approx(26)
    np.testing.assert_allclose(plan.shipments / scale, [[[[6., 0.]]]], atol=1e-9)
    assert verify_plan(changed, plan).feasible


def backend_result(**changes):
    payload = dict(status=0, message="Optimal", x=np.array([6., 0., 4., 0., 0., 0., 1.]),
                   fun=26., mip_dual_bound=26., mip_gap=0., mip_node_count=1)
    return OptimizeResult(**(payload | changes))


@pytest.mark.parametrize(("info", "reason"), [
    ({"fun": 25.999995}, "inconsistent with the reconstructed cost"),
    ({"fun": np.inf}, "missing, nonfinite"),
    ({"fun": np.nan}, "missing, nonfinite"),
    ({"fun": None}, "missing, nonfinite"),
    ({"mip_dual_bound": 26.001}, "exceeds a primal objective"),
    ({"mip_dual_bound": np.inf}, "missing, nonfinite"),
    ({"mip_dual_bound": None}, "missing, nonfinite"),
])
def test_aud_003_02_invalid_certificates_do_not_hide_verified_candidates(monkeypatch, small_case, info, reason):
    exact = solve(small_case, mip_gap=0).diagnostics
    monkeypatch.setattr(model, "milp", lambda *args, **kwargs: backend_result(**info))
    diagnostics = solve(small_case, mip_gap=0).diagnostics
    assert diagnostics.status == "feasible_not_proven"
    assert diagnostics.primal_objective == 26
    assert diagnostics.dual_bound is None
    assert reason in diagnostics.dual_unavailable_reason
    assert diagnostics.relative_gap is None
    lower, upper = objective_difference(diagnostics, exact)
    assert lower is None and upper >= 0


def test_roundoff_is_outward_and_shortages_are_repriced(small_case):
    capacity = np.nextafter(6., -np.inf)
    case = replace(small_case, capacity=np.array([[capacity, 0.]]))
    plan = solve(case, mip_gap=0)
    optimum = Fraction(26) + 6 * (Fraction(6) - Fraction(capacity))
    assert Fraction(plan.diagnostics.dual_bound) <= optimum <= Fraction(plan.diagnostics.primal_objective)
    assert plan.shipments.sum() <= capacity
    assert plan.lost.sum() > 0
    check = verify_plan(case, plan)
    assert check.feasible
    assert check.costs["total_cost"] == pytest.approx(float(optimum))


@pytest.mark.parametrize(("changes", "field"), [
    ({"production_cost": np.array([[1e308]]), "freight": np.array([[1e308]])}, "production_cost"),
    ({"hours": np.array([[1e-308]]), "capacity": np.full((1, 2), 1e308),
      "demand": np.full((1, 1, 2), 1e308), "storage": np.array([1e308])}, "demand"),
    ({"production_cost": np.array([[7e11]]), "freight": np.array([[7e11]])}, "combined production"),
    ({"hours": np.array([[1.]]), "capacity": np.full((1, 2), 1e-50)}, "scaled machine capacity"),
    ({"hours": np.array([[np.nextafter(0., 1.)]])}, "hours"),
    ({"capacity": np.array([[1e-140, 0.]]), "hours": np.array([[1e140]])}, "scaled machine capacity"),
    ({"demand": np.array([[[2**53 + 1, 1]]], dtype=np.uint64)}, "exact binary64 range"),
    ({"demand": np.full((1, 1, 2), 6e11)}, "aggregate demand and storage"),
    ({"penalty": np.array([1e11]), "demand": np.full((1, 1, 2), 1e6)}, "objective envelope"),
])
def test_aud_003_03_numerical_domain_is_checked_before_solver(monkeypatch, small_case, changes, field):
    def unexpected_solver(*args, **kwargs):
        pytest.fail("unsupported numerical inputs reached HiGHS")

    monkeypatch.setattr(model, "milp", unexpected_solver)
    with pytest.raises(UnsupportedNumericalScale, match=field):
        solve(replace(small_case, **changes))


def test_individually_small_processing_rate_in_mixed_row_is_rejected():
    case = replace(scarce_two_sku(1.), hours=np.array([[1., 1e-10]]))
    with pytest.raises(UnsupportedNumericalScale, match="scaled processing hours"):
        solve(case)


@pytest.mark.parametrize(("raw", "message", "reason"), [
    (2, "(HiGHS Status 2: Model error)", "model_construction_error"),
    (2, "(HiGHS Status 13: Time limit reached)", "solver_status_conflict"),
    (2, "The problem is infeasible. (HiGHS Status 8: Model error)", "model_construction_error"),
    (2, "The problem is infeasible. (HiGHS Status 8: model_status is Infeasible; primal_status is Feasible)",
     "solver_status_conflict"),
    (2, "Infeasibility not established.", "solver_status_conflict"),
    (3, "(HiGHS Status 9: Unbounded or infeasible)", "unbounded_or_infeasible"),
    (1, "Time limit reached. (HiGHS Status 13: model_status is Time limit reached; primal_status is None)", "time_limit"),
    (1, "Iteration limit reached. (HiGHS Status 13: Time limit reached)", "solver_status_conflict"),
])
def test_native_model_errors_and_conflicts_are_not_infeasibility(monkeypatch, small_case, raw, message, reason):
    monkeypatch.setattr(model, "milp", lambda *args, **kwargs: backend_result(status=raw, message=message, x=None))
    with pytest.raises(NoFeasiblePlan) as exc:
        solve(small_case)
    diagnostics = exc.value.diagnostics
    assert diagnostics.status != "infeasible"
    assert diagnostics.termination_reason == reason
    assert diagnostics.raw_status == raw and diagnostics.solver_message == message


def test_proof_status_with_a_feasible_vector_is_rejected_as_a_certificate(monkeypatch, small_case):
    monkeypatch.setattr(model, "milp", lambda *args, **kwargs: backend_result(status=2, message="Infeasible"))
    plan = solve(small_case)
    assert plan.status == "feasible_not_proven"
    assert plan.diagnostics.termination_reason == "solver_status_conflict"
    assert plan.diagnostics.dual_bound is None


def test_invalid_input_and_invocation_errors_are_distinct(monkeypatch, small_case):
    def fail(*args, **kwargs):
        raise RuntimeError("native invocation failed")

    monkeypatch.setattr(model, "milp", fail)
    with pytest.raises(InvalidInput, match="capacity"):
        solve(replace(small_case, capacity=np.array([[np.inf, 0.]])))
    with pytest.raises(SolverExecutionError, match="native invocation failed"):
        solve(small_case)

    # A construction failure should be rejected before running the backend.
    def malformed(*args, **kwargs):
        raise ValueError("invalid sparse model")

    monkeypatch.setattr(model, "coo_matrix", malformed)
    with pytest.raises(ModelConstructionError, match="invalid sparse model"):
        solve(small_case)


def test_aud_003_04_signed_flow_does_not_cancel_inactive_production():
    case = replace(make_case(plants=1, warehouses=3, products=1, weeks=1),
                   demand=np.zeros((3, 1, 1)), initial_stock=np.zeros((3, 1)))
    plan = Schedule(np.array([[[[1.8e-5]], [[-9e-6]], [[-9e-6]]]]),
                    np.array([[[1.8e-5]], [[0.]], [[0.]]]), np.zeros((3, 1, 1)), np.zeros((1, 1)))
    check = verify_plan(case, plan)
    assert "negative_shipments" in check.violations
    assert check.violations["production_without_activation"] == 1.8e-5


def test_aud_003_04_small_solver_residue_is_reported_and_rechecked(monkeypatch, small_case):
    vector = np.array([6., -5e-10, 4., -5e-10, 0., 0., 1.])
    monkeypatch.setattr(model, "milp", lambda *args, **kwargs: backend_result(x=vector))
    plan = solve(small_case)
    assert plan.shipments[0, 0, 0, 1] == 0
    assert plan.inventory[0, 0, 1] == 0
    assert plan.diagnostics.max_solver_sanitization == 5e-10
    assert verify_plan(small_case, plan, expected_objective=26).feasible

    vector[1] = -9e-6
    with pytest.raises(NoFeasiblePlan, match="negative_shipments"):
        solve(small_case)


def test_numerical_parser_rejects_underflow_and_boolean_coercion(tmp_path):
    data = make_case(plants=2, warehouses=2, products=1, weeks=1).to_dict()
    data["incumbent"] = [True, 0]
    with pytest.raises(ValueError, match="booleans"):
        Case.from_dict(data)
    path = tmp_path / "table.csv"
    path.write_text("warehouse,units\n1,1e-400\n", encoding="utf-8")
    with pytest.raises(ValueError, match="underflows binary64"):
        read_tensor(path, (1,), ("warehouse",))


def test_fractional_opening_stock_and_rounding_preserve_feasible_cost(small_case):
    # With no capacity, serving the fractional opening stock is optimal.
    case = replace(small_case, initial_stock=np.array([[0.1]]), capacity=np.zeros((1, 2)))
    plan = solve(case, mip_gap=0)
    exact = (Fraction(6) - Fraction(0.1)) * 10
    assert plan.diagnostics.dual_bound <= exact <= plan.diagnostics.primal_objective
    assert plan.inventory.sum() == 0 and plan.shipments.sum() == 0
    assert verify_plan(case, plan).feasible


def test_zero_hours_prohibit_positive_dispatch_even_at_float_noise_scale(small_case):
    case = replace(small_case, capacity=np.zeros((1, 2)))
    plan = Schedule(np.array([[[[1e-12, 0.]]]]), np.zeros((1, 1, 2)),
                    case.demand.copy(), np.ones((1, 1)))
    assert "production_capacity_zero" in verify_plan(case, plan).violations


def test_large_cost_does_not_allow_cent_scale_certificate_conflicts(monkeypatch, small_case):
    case = replace(small_case, activation=np.array([[1e8]]), penalty=np.array([1e8]))
    optimum = 1e8 + 22.
    monkeypatch.setattr(model, "milp", lambda *args, **kwargs: backend_result(
        fun=optimum - .01, mip_dual_bound=optimum,
    ))
    plan = solve(case, mip_gap=0)
    assert plan.objective == optimum
    assert plan.diagnostics.dual_bound is None
    assert plan.status == "feasible_not_proven"
