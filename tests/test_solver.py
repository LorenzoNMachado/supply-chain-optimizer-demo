from dataclasses import replace

import numpy as np
import pytest
from scipy.optimize import OptimizeResult

from supply_optimizer import model
from supply_optimizer.solver import NoFeasiblePlan, SolverConfig, objective_difference


def result(status=0, message="Optimal", **updates):
    # Shipments (6, 0), inventories (4, 0), lost (0, 0), activation 1.
    result = OptimizeResult(
        status=status, message=message, x=np.array([6., 0., 4., 0., 0., 0., 1.]),
        fun=26., mip_dual_bound=26., mip_gap=0., mip_node_count=2,
    )
    result.update(updates)
    return result


@pytest.mark.parametrize(("response", "status", "reason"), [
    (result(), "optimal", "optimality_criterion_met"),
    (result(mip_dual_bound=25.9, mip_gap=0.1/26), "optimal_within_tolerance", "optimality_criterion_met"),
    (result(1, "Time limit reached", mip_dual_bound=20., mip_gap=6/26),
     "feasible_not_proven", "time_limit"),
    (result(1, "Iteration limit reached", mip_dual_bound=None, mip_gap=None, mip_node_count=None),
     "feasible_not_proven", "iteration_limit"),
    (result(4, "Numerical issue"), "feasible_not_proven", "solver_error"),
])
def test_solve_classifies_verified_candidates(monkeypatch, small_case, response, status, reason):
    def stub(*args, **kwargs):
        assert kwargs["options"] == {"time_limit": 2, "mip_rel_gap": 0.005}
        return response

    monkeypatch.setattr(model, "milp", stub)
    plan = model.solve(small_case, time_limit=2)
    diagnostics = plan.diagnostics
    assert plan.status == status
    assert diagnostics.termination_reason == reason
    assert diagnostics.primal_objective == 26
    assert diagnostics.raw_status == response.status
    assert diagnostics.solver_message == response.message
    assert diagnostics.execution_seconds >= 0
    assert diagnostics.node_count == response.mip_node_count
    if diagnostics.dual_bound is not None:
        assert diagnostics.absolute_gap == pytest.approx(26 - diagnostics.dual_bound)
        assert diagnostics.relative_gap == pytest.approx((26 - diagnostics.dual_bound) / 26)
    else:
        assert diagnostics.absolute_gap is None
        assert diagnostics.relative_gap is None


@pytest.mark.parametrize(("response", "status", "reason"), [
    (result(1, "Time limit reached", x=None, mip_dual_bound=15.),
     "no_feasible_solution_found", "time_limit"),
    (result(2, "Infeasible", x=None), "infeasible", "infeasibility_proven"),
    (result(3, "Unbounded", x=None), "unbounded", "unbounded"),
    (result(4, "Solver failure", x=None), "no_feasible_solution_found", "solver_error"),
    (result(1, "Time limit reached", x=np.zeros(7)), "no_feasible_solution_found", "time_limit"),
    (result(1, "Time limit reached", x=np.array([np.nan] * 7)), "no_feasible_solution_found", "time_limit"),
    (result(1, "Time limit reached", x=np.zeros(4)), "no_feasible_solution_found", "time_limit"),
])
def test_solve_with_no_verified_incumbent(monkeypatch, small_case, response, status, reason):
    monkeypatch.setattr(model, "milp", lambda *args, **kwargs: response)
    with pytest.raises(NoFeasiblePlan) as error:
        model.solve(small_case)
    diagnostics = error.value.diagnostics
    assert diagnostics.status == status
    assert diagnostics.termination_reason == reason
    assert diagnostics.primal_objective is None
    assert diagnostics.dual_bound == (response.mip_dual_bound if response.status == 1 else None)


def test_objective_comparison_uses_each_available_endpoint(small_case):
    optimal = model.solve(small_case).diagnostics
    fixed = replace(optimal, primal_objective=30, dual_bound=24)
    flexible = replace(optimal, primal_objective=20, dual_bound=18)
    assert objective_difference(fixed, flexible) == (4, 12)
    assert objective_difference(fixed, replace(flexible, primal_objective=None)) == (None, 12)
    assert objective_difference(replace(fixed, primal_objective=None), flexible) == (4, None)
    assert objective_difference(replace(fixed, dual_bound=None), replace(flexible, dual_bound=None)) == (None, None)


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "20"])
def test_solver_config_rejects_invalid_time_limit(value):
    with pytest.raises(ValueError, match="time_limit"):
        SolverConfig(time_limit=value, mip_rel_gap=.005)
