from dataclasses import replace

import numpy as np
import pytest

from supply_optimizer.data import Case, make_case
from supply_optimizer.model import metrics, solve
from supply_optimizer.solver import NoFeasiblePlan
from supply_optimizer.validation import verify_plan


@pytest.mark.parametrize(("capacity", "expected", "lost", "inventory"), [
    (6, 26, 0, 4),  # 6 * (2 + 1) + 4 * 1 + 4
    (2, 50, 4, 0),  # 2 * (2 + 1) + 4 + 4 * 10
])
def test_analytical_optima(small_case, capacity, expected, lost, inventory):
    case = replace(small_case, capacity=np.array([[capacity, 0.]]))
    plan = solve(case, mip_gap=0)
    check = verify_plan(case, plan, expected_objective=expected)
    assert check.feasible, check.violations
    assert check.costs["total_cost"] == pytest.approx(expected)
    assert plan.objective == pytest.approx(expected)
    assert plan.status == "optimal"
    assert plan.lost.sum() == pytest.approx(lost)
    assert plan.inventory[0, 0, 0] == pytest.approx(inventory)


@pytest.mark.parametrize(("field", "position", "value", "rule"), [
    ("shipments", (0, 0, 0, 0), 5., "material_balance"),
    ("shipments", (0, 0, 0, 0), 7., "production_capacity"),
    ("shipments", (0, 0, 0, 1), -1., "negative_shipments"),
    ("inventory", (0, 0, 0), 11., "storage_capacity"),
    ("inventory", (0, 0, 1), -1., "negative_inventory"),
    ("lost", (0, 0, 1), 5., "lost_sales_exceed_demand"),
    ("lost", (0, 0, 1), -1., "negative_lost_sales"),
    ("active", (0, 0), 0., "production_without_activation"),
    ("active", (0, 0), 0.5, "nonbinary_activation"),
    ("active", (0, 0), 2., "nonbinary_activation"),
])
def test_deliberately_altered_schedules(small_case, field, position, value, rule):
    plan = solve(small_case, mip_gap=0)
    corrupted = getattr(plan, field).copy()
    corrupted[position] = value
    check = verify_plan(small_case, replace(plan, **{field: corrupted}), expected_objective=plan.objective)
    assert not check.feasible
    assert rule in check.violations


def test_independent_objective_rejects_changed_reported_cost(small_case):
    plan = solve(small_case)
    check = verify_plan(small_case, plan, expected_objective=plan.objective + 1)
    assert set(check.violations) == {"objective_mismatch"}
    assert check.costs["total_cost"] == pytest.approx(26)


def test_routes_with_explicit_unavailability_and_policy_restriction(small_case):
    case = replace(
        small_case,
        capacity=np.array([[6., 0.], [6., 0.]]),
        hours=np.ones((2, 1)),
        production_cost=np.array([[2.], [2.]]),
        freight=np.ones((2, 1)),
        activation=np.full((2, 1), 4.),
        lanes=np.array([[False], [True]]),
    )
    flexible = solve(case, mip_gap=0)
    fixed = solve(case, incumbent_only=True, mip_gap=0)
    assert flexible.objective == pytest.approx(26)
    assert fixed.objective == pytest.approx(60)
    assert fixed.lost.sum() == pytest.approx(6)
    assert "forbidden_lane" in verify_plan(case, flexible, incumbent_only=True).violations
    corrupted = replace(flexible, shipments=flexible.shipments[::-1], active=flexible.active[::-1])
    assert set(verify_plan(case, corrupted, expected_objective=26).violations) == {"forbidden_lane"}


@pytest.mark.parametrize(("updates", "field"), [
    ({"demand": None}, "demand"),
    ({"demand": np.zeros((1, 0, 2))}, "demand"),
    ({"capacity": np.array([[1.]])}, "capacity"),
    ({"capacity": np.array([[1., -1.]])}, "capacity"),
    ({"capacity": np.array([[1., np.inf]])}, "capacity"),
    ({"hours": np.array([[0.]])}, "hours"),
    ({"hours": np.array([[np.nan]])}, "hours"),
    ({"initial_stock": np.array([[-1.]])}, "initial_stock"),
    ({"storage": np.array([-1.])}, "storage"),
    ({"production_cost": np.array([[-1.]])}, "production_cost"),
    ({"freight": np.array([["free"]])}, "freight"),
    ({"holding": np.array([np.nan])}, "holding"),
    ({"penalty": np.array([np.inf])}, "penalty"),
    ({"activation": None}, "activation"),
    ({"period_ids": ("week", "week")}, "duplicate"),
    ({"plant_ids": ("",)}, "plant_ids"),
    ({"lanes": np.array([[1]])}, "lanes"),
    ({"lanes": np.ones((1, 2), dtype=bool)}, "lanes"),
    ({"plant_sku_available": np.ones((1, 2), dtype=bool)}, "plant_sku_available"),
    ({"incumbent": np.array([1])}, "nonexistent plant"),
    ({"incumbent": np.array([0.5])}, "integer plant index"),
])
def test_invalid_case_errors_are_explicit(small_case, updates, field):
    with pytest.raises(ValueError, match=field):
        solve(replace(small_case, **updates))


def test_serialized_case_validates_missing_fields_and_round_trips(small_case):
    data = small_case.to_dict()
    np.testing.assert_array_equal(Case.from_dict(data).demand, small_case.demand)
    del data["freight"]
    with pytest.raises(ValueError, match="missing required case fields: freight"):
        Case.from_dict(data)


def test_generator_rejects_invalid_dimensions():
    with pytest.raises(ValueError, match="plants"):
        make_case(plants=0)


def test_zero_capacity_zero_demand_and_zero_initial_stock(small_case):
    case = replace(small_case, demand=np.zeros((1, 1, 2)), capacity=np.zeros((1, 2)))
    plan = solve(case, mip_gap=0)
    assert plan.objective == 0
    assert plan.diagnostics.relative_gap == 0
    assert metrics(case, plan)["service_rate"] == 1
    assert metrics(case, plan)["capacity_utilization"] == 0


@pytest.mark.parametrize("supply", ["zero_capacity", "unavailable"])
def test_product_without_supply_loses_all_demand(small_case, supply):
    case = (replace(small_case, capacity=np.zeros((1, 2))) if supply == "zero_capacity"
            else replace(small_case, lanes=np.zeros((1, 1), dtype=bool)))
    plan = solve(case, mip_gap=0)
    assert plan.lost.sum() == 6
    assert plan.objective == 60
    assert metrics(case, plan)["service_rate"] == 0
    assert metrics(case, plan)["capacity_utilization"] == 0


def test_ineligible_product_has_no_supply_while_another_is_served(small_case):
    case = replace(
        small_case, demand=np.repeat(small_case.demand, 2, axis=1),
        hours=np.ones((1, 2)), production_cost=np.full((1, 2), 2.),
        holding=np.ones(2), penalty=np.full(2, 10.), activation=np.full((1, 2), 4.),
        initial_stock=np.zeros((1, 2)), plant_sku_available=np.array([[True, False]]),
    )
    plan = solve(case, mip_gap=0)
    np.testing.assert_allclose(plan.lost, [[[0, 0], [2, 4]]])
    assert plan.objective == pytest.approx(86)
    altered = replace(plan, active=np.ones((1, 2)))
    assert "ineligible_plant_sku_activation" in verify_plan(case, altered).violations


def test_excess_starting_stock_can_make_instance_infeasible(small_case):
    case = replace(small_case, initial_stock=np.array([[20.]]))
    with pytest.raises(NoFeasiblePlan) as error:
        solve(case)
    assert error.value.diagnostics.status == "infeasible"
    assert error.value.diagnostics.termination_reason == "infeasibility_proven"
