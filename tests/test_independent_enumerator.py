"""Tiny integral min-cost-flow oracles from the 003-A audit."""

from functools import lru_cache
from itertools import product

import numpy as np
import pytest

from supply_optimizer.data import Case
from supply_optimizer.model import solve
from supply_optimizer.validation import verify_plan


def audit_cases():
    rng = np.random.default_rng(803)
    return [
        Case(
            demand=rng.integers(0, 4, (2, 1, 2)), capacity=rng.integers(0, 4, (2, 2)),
            hours=np.ones((2, 1)), production_cost=rng.integers(1, 5, (2, 1)),
            freight=rng.integers(0, 4, (2, 2)), holding=np.array([1]), penalty=np.array([10]),
            activation=rng.integers(0, 6, (2, 1)), storage=np.array([2, 2]),
            initial_stock=rng.integers(0, 3, (2, 1)), incumbent=np.array([0, 1]),
            lanes=rng.random((2, 2)) >= .2,
        )
        for _ in range(16)
    ]


def enumerate_cost(case, fixed):
    """Enumerate integer flows and state for one SKU with unit processing hours.

    For any fixed activation set its time-expanded network is an integral min-cost flow.
    The integer optimum therefore also solves the continuous shipping formulation.
    """
    plants, warehouses, _, weeks = case.shape
    storage = tuple(map(int, case.storage))

    def dispatches(plant, week):
        cap = int(case.capacity[plant, week])
        allowed = [case.lanes[plant, w] and (not fixed or case.incumbent[w] == plant) for w in range(warehouses)]
        return (row for row in product(*(range(cap + 1) if lane else (0,) for lane in allowed))
                if sum(row) <= cap)

    @lru_cache(None)
    def future(week, stock, active):
        if week == weeks:
            return 0
        best = float("inf")
        demand = tuple(map(int, case.demand[:, 0, week]))
        for flows in product(*(dispatches(p, week) for p in range(plants))):
            available = tuple(stock[w] + sum(row[w] for row in flows) for w in range(warehouses))
            lost_ranges = [range(max(0, d - available[w]), min(d, d + storage[w] - available[w]) + 1)
                           for w, d in enumerate(demand)]
            used = frozenset(p for p, row in enumerate(flows) if any(row))
            setup = sum(int(case.activation[p, 0]) for p in used - active)
            shipping = sum(q * int(case.production_cost[p, 0] + case.freight[p, w])
                           for p, row in enumerate(flows) for w, q in enumerate(row))
            for lost in product(*lost_ranges):
                closing = tuple(available[w] - demand[w] + lost[w] for w in range(warehouses))
                cost = setup + shipping + int(case.holding[0]) * sum(closing) + int(case.penalty[0]) * sum(lost)
                best = min(best, cost + future(week + 1, closing, active | used))
        return best

    return future(0, tuple(map(int, case.initial_stock[:, 0])), frozenset())


@pytest.mark.parametrize("case", audit_cases(), ids=[f"audit-case-{i + 1:02d}" for i in range(16)])
@pytest.mark.parametrize("fixed", [True, False], ids=["fixed", "flexible"])
def test_independent_enumerator_of_audit_cases(case, fixed):
    optimum = enumerate_cost(case, fixed)
    plan = solve(case, incumbent_only=fixed, mip_gap=0)
    report = verify_plan(case, plan, incumbent_only=fixed, expected_objective=optimum)
    assert report.feasible, report.violations
    assert report.costs["total_cost"] == pytest.approx(optimum, abs=1e-8, rel=0)
    assert plan.diagnostics.dual_bound <= optimum <= plan.diagnostics.primal_objective
