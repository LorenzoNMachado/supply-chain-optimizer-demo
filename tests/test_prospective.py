from dataclasses import replace
from fractions import Fraction
from itertools import product
import json
from shutil import copyfile
import subprocess
import sys

import numpy as np
import pytest

from supply_optimizer.numerics import UnsupportedNumericalScale
from supply_optimizer.prospective import evaluation
from supply_optimizer.prospective.checkpoint import digest, json_bytes
from supply_optimizer.prospective.environment import Episode, Event, GroundTruth, generate, stream
from supply_optimizer.prospective.evaluation import Experiment, run_experiment
from supply_optimizer.prospective.forecasting import forecast_errors, issue
from supply_optimizer.prospective.information import decision_view
from supply_optimizer.prospective.planning import PlanningResult, solve
from supply_optimizer.prospective.policies import Settings, optimize
from supply_optimizer.prospective.reports import episode_metrics, paired_summary
from supply_optimizer.prospective.simulation import run_episode, run_oracle
from supply_optimizer.prospective.state import Action, Network, State
from supply_optimizer.prospective.settlement import settle
from supply_optimizer.prospective.validation import certify_ledger, check_action, check_ledger, executable_action
from supply_optimizer.solver import SolverConfig, failed_diagnostics


def tiny(demand=(2, 4), *, stock=0., storage=6., capacity=6., events=()):
    network = Network(np.array([[1.]]), np.array([capacity]), np.array([[2.]]), np.array([[1.]]),
                      np.array([1.]), np.array([10.]), np.array([[4.]]), np.array([storage]),
                      np.array([0]), np.ones((1, 1), bool), np.ones((1, 1), bool))
    return Episode(network, State(np.array([[stock]]), np.zeros((1, 1), bool)),
                   np.full((1, 1, 16), 3.), GroundTruth(np.array([[demand]], float), tuple(events)))


def exact_integer_oracle(demands, caps, storage, opening):
    """Enumerate the integer schedules of an integral one-SKU fixture."""
    scores = []
    for dispatch in product(*(range(cap + 1) for cap in caps)):
        stock, paid, cost = opening, False, 0
        for d, produced in zip(demands, dispatch):
            stock += produced
            if stock > storage:
                break
            served = min(stock, d)
            stock -= served
            cost += 3 * produced + stock + 10 * (d - served) + (4 if produced and not paid else 0)
            paid = paid or produced > 0
        else:
            scores.append(cost)
    return min(scores)


@pytest.mark.parametrize("events", [(), (Event("capacity", 1, 1, 2, 0, 0.),)])
def test_oracle_matches_independent_integer_enumeration_and_execution(events):
    episode = tiny(events=events)
    caps = (6, 0 if events else 6)
    exact = exact_integer_oracle((2, 4), caps, 6, 0)
    d = run_oracle(episode, Settings(horizon=2, time_limit=10., mip_gap=0.))
    assert d.oracle["incumbent_source"] == "clairvoyant_milp_incumbent"
    total = check_ledger(episode, d.outcomes, fixed=False)
    assert total == pytest.approx(exact)
    assert d.oracle["numeric_lower"] <= exact <= d.oracle["verified_incumbent_cost"] + 1e-8
    assert sum(o.costs[3] for o in d.outcomes) == 4


def test_same_physics_and_one_activation_across_reoptimization():
    episode = tiny((3, 3, 3), storage=4.)
    results = [run_episode(episode, name, Settings(horizon=1, mip_gap=0.)) for name in ("A", "B", "C")]
    for result in results:
        assert [o.costs[3] for o in result.outcomes] == [4, 0, 0]
        assert all(o.served.item() == 3 for o in result.outcomes)
        assert check_ledger(episode, result.outcomes, fixed=False) == 31
    d = run_oracle(episode, Settings(time_limit=5., mip_gap=0.), witnesses=results)
    assert d.oracle["verified_incumbent_cost"] <= 31 + 1e-8


@pytest.mark.parametrize("policy", ("A", "B", "C"))
def test_counterfactuals_hide_future_requests_and_events(policy):
    episode = tiny((3, 0, 3, 3), storage=6.)
    twin = replace(episode, truth=GroundTruth(np.array([[[3., 4., 0., 3.]]]),
                                             (Event("capacity", 2, 2, 3, 0, 0.),)))
    settings = Settings(horizon=4, time_limit=5., mip_gap=0.)
    for actual, other in zip(run_episode(episode, policy, settings).outcomes[:2],
                             run_episode(twin, policy, settings).outcomes[:2]):
        np.testing.assert_array_equal(actual.action.shipments, other.action.shipments)
        np.testing.assert_array_equal(actual.action.activate, other.action.activate)


def test_view_is_immutable_and_late_event_only_changes_released_calendar():
    base = tiny((3, 3, 3))
    twin = replace(base, truth=GroundTruth(base.truth.demand, (Event("freight", 1, 1, 3, 0, 1.4),)))
    for e in (base, twin):
        view = decision_view(e, e.initial, e.warmup, 0, 3)
        assert view.history.shape[-1] == 16
        assert np.all(view.freight == 1)
        assert not hasattr(view, "truth")
        for value in (view.history, view.network.capacity, view.freight, view.state.stock):
            with pytest.raises(ValueError):
                value.setflags(write=True)
    assert decision_view(twin, twin.initial, twin.warmup, 1, 2).freight[0, 0, 0] == 1.4


def test_warmup_and_seeds_are_ex_ante_and_paired():
    dev = generate("development", 0, "normal")
    surge = generate("development", 0, "demand_shock")
    bias = generate("development", 0, "underforecast")
    pilot = generate("pilot", 0, "normal")
    for field in ("capacity", "storage"):
        np.testing.assert_array_equal(getattr(dev.network, field), getattr(surge.network, field))
    np.testing.assert_array_equal(dev.warmup, surge.warmup)
    np.testing.assert_array_equal(dev.initial.stock, surge.initial.stock)
    np.testing.assert_array_equal(dev.truth.demand, bias.truth.demand)
    assert not np.array_equal(dev.truth.demand, surge.truth.demand)
    assert not np.array_equal(dev.warmup, pilot.warmup)
    assert len({int(stream(split, 0, 0).integers(2**50)) for split in ("development", "pilot", "heldout")}) == 3


def test_zero_demand_saturation_and_zero_capacity_settlement():
    episode = tiny((0, 6), storage=2., events=(Event("capacity", 1, 1, 2, 0, 0.),))
    a = run_episode(episode, "A", Settings(horizon=1))
    assert a.outcomes[0].closing.stock.item() == 2
    assert a.outcomes[0].lost.item() == 0
    assert a.outcomes[1].action.shipments.item() == 0
    assert a.outcomes[1].lost.item() == 4
    assert a.outcomes[1].closing.stock.item() == 0
    assert episode_metrics(a)["fill_rate"] == pytest.approx(1 / 3)
    over = Action(np.array([[[2.1]]]), np.ones((1, 1), bool))
    with pytest.raises(ValueError, match="storage before demand"):
        check_action(episode.network, episode.initial, episode.network.capacity, over, fixed=True)
    with pytest.raises(ValueError, match="does not reconcile"):
        check_ledger(episode, (replace(a.outcomes[0], costs=(0.,) * 5), a.outcomes[1]), fixed=True)


@pytest.mark.parametrize("policy", ("B", "C"))
def test_invalid_candidate_falls_back_to_common_heuristic(policy):
    episode = tiny()
    settings = Settings(time_limit=0.)
    diagnostics = failed_diagnostics(SolverConfig(0., 0.), "time_limit", "no valid action")
    bad = Action(np.array([[[7.]]]), np.ones((1, 1), bool))

    def optimizer(view, forecast, settings, *, fixed):
        return PlanningResult((bad,), diagnostics, 0., 0.)

    result = run_episode(episode, policy, settings, optimizer=optimizer)
    heuristic = run_episode(episode, "A", settings)
    for a, b in zip(result.outcomes, heuristic.outcomes):
        assert a.fallback.startswith("invalid_first_action")
        np.testing.assert_array_equal(a.action.shipments, b.action.shipments)
        np.testing.assert_array_equal(a.action.activate, b.action.activate)


def test_forecast_methods_issue_and_error_denominators():
    episode = tiny((0., 0.))
    history = np.arange(16., dtype=float)[None, None, :]
    view = decision_view(episode, episode.initial, history, 0, 2)
    for method, expected in [("naive", [15, 15]), ("seasonal_naive", [8, 9]), ("moving_average", [13.5, 13.5])]:
        issued = issue(view, method)
        assert (issued.origin, issued.training_cutoff, issued.targets, issued.horizon) == (0, -1, (0, 1), 2)
        np.testing.assert_array_equal(issued.values.ravel(), expected)
        result = run_episode(episode, "A", Settings())
        errors = forecast_errors((issued,), result.outcomes)
        assert errors["1"]["mae"] == expected[0]
        assert errors["1"]["bias"] == expected[0]
        assert errors["1"]["wape"] is None


def test_flexible_lanes_reroute_during_an_outage():
    episode = tiny((3.,))
    n = episode.network
    expanded = replace(n, hours=np.ones((2, 1)), capacity=np.array([6., 6.]),
                       production_cost=np.array([[2.], [3.]]), freight=np.ones((2, 1)), activation=np.full((2, 1), 4.),
                       lanes=np.ones((2, 1), bool), eligibility=np.ones((2, 1), bool))
    changed = replace(episode, network=expanded, initial=State(np.zeros((1, 1)), np.zeros((2, 1), bool)),
                      truth=GroundTruth(episode.truth.demand, (Event("capacity", 0, 0, 1, 0, 0.),)))
    b = run_episode(changed, "B", Settings(horizon=1))
    c = run_episode(changed, "C", Settings(horizon=1))
    assert b.outcomes[0].lost.item() == 3
    assert c.outcomes[0].action.shipments[1].sum() == 3
    assert c.outcomes[0].lost.item() == 0


@pytest.mark.parametrize("hour_unit", [1e-10, 1., 3600.])
def test_shared_scaling_prevents_double_capacity(hour_unit):
    episode = tiny((1.,), capacity=hour_unit)
    n = replace(episode.network, hours=np.full((1, 2), hour_unit), production_cost=np.zeros((1, 2)),
                penalty=np.full(2, 10.), holding=np.zeros(2), activation=np.zeros((1, 2)),
                eligibility=np.ones((1, 2), bool))
    episode = Episode(n, State(np.zeros((1, 2)), np.zeros((1, 2), bool)), np.ones((1, 2, 16)),
                      GroundTruth(np.ones((1, 2, 1)), ()))
    result = run_oracle(episode, Settings(time_limit=5., mip_gap=0.))
    assert result.outcomes[0].action.shipments.sum() == pytest.approx(1)
    assert result.oracle["verified_incumbent_cost"] == pytest.approx(11)


def test_checkpoints_resume_without_new_solves_and_detect_tampering(tmp_path, monkeypatch):
    spec = Experiment("episode", "development", Settings(horizon=1), 1, 30., 3, weeks=1)
    started = run_experiment(spec, tmp_path)
    assert started["reserved_solver_calls"] == started["solver_calls"] == 3
    assert started["checked_episodes"] == 4 and started["paired_rows"] == 3

    def unexpected(*args, **kwargs):
        pytest.fail("checkpointed episode should not run again")

    monkeypatch.setattr(evaluation, "run_episode", unexpected)
    monkeypatch.setattr(evaluation, "run_oracle", unexpected)
    resumed = run_experiment(spec, tmp_path, resume=True)
    assert resumed["reserved_solver_calls"] == 3
    path = next((tmp_path / "checkpoints").glob("*_A.json"))
    payload = json.loads(path.read_text())
    payload["payload"]["outcomes"][0]["costs"][0] = -1
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="digest mismatch"):
        run_experiment(spec, tmp_path, resume=True)


def test_budget_preflight_and_small_sample_intervals(tmp_path):
    spec = Experiment("pilot", "development", Settings(), 1, 30., 242)
    assert 2 * 24 * len(spec.cells()) + 2 == 242
    refused = Experiment("episode", "development", Settings(), 1, 30., 2, weeks=1)
    with pytest.raises(ValueError, match="exceed"):
        run_experiment(refused, tmp_path)
    assert paired_summary([-3.])["ci95_low"] is None
    assert paired_summary([-3., 1.])["ci95_low"] < -1


def test_prospective_cli_produces_all_four_policies(tmp_path):
    result = subprocess.run([sys.executable, "-m", "supply_optimizer.prospective.cli", "episode",
                             "--weeks", "1", "--max-calls", "3", "--wall-seconds", "30", "--output", str(tmp_path)],
                            capture_output=True, text=True, timeout=40)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads((tmp_path / "manifest.json").read_text())["checked_episodes"] == 4


@pytest.mark.parametrize("policy", ("A", "B", "C", "D"))
@pytest.mark.parametrize("storage", (0., 1e-5, 1e8))
def test_impossible_opening_rejected_before_decision(policy, storage, monkeypatch):
    stock = storage + (5e-8 if storage == 0 else .005 * storage)
    episode = tiny((0.,), stock=stock, storage=storage)

    def unexpected(*args, **kwargs):
        pytest.fail("invalid exogenous stock must not reach a policy or fallback")

    monkeypatch.setattr("supply_optimizer.prospective.simulation.issue", unexpected)
    monkeypatch.setattr("supply_optimizer.prospective.planning.milp", unexpected)
    with pytest.raises(ValueError, match="opening stock exceeds storage"):
        run_oracle(episode, Settings()) if policy == "D" else run_episode(episode, policy, Settings())


@pytest.mark.parametrize("storage", (0., 1e-5))
def test_impossible_raw_dispatch_rejected_at_audit_scales(storage):
    episode = tiny((0.,), storage=storage)
    action = Action(np.array([[[storage + 5e-8]]]), np.ones((1, 1), bool))
    with pytest.raises(ValueError, match="structural zero|storage before demand"):
        check_action(episode.network, episode.initial, episode.network.capacity, action, fixed=False)
    with pytest.raises(ValueError, match="structural zero|repair budget"):
        executable_action(episode.network, episode.initial, episode.network.capacity,
                          action.shipments, action.activate, fixed=False)


@pytest.mark.parametrize("which", ("capacity", "storage"))
def test_repair_applies_before_freezing_and_rechecks_exact_limit(which):
    settings = {"capacity": 2., "storage": 2.}
    settings[which] = 1.
    episode = tiny((0.,), **settings)
    network, state = episode.network, episode.initial
    raw = np.array([[[np.nextafter(1., np.inf)]]])
    activate = np.ones((1, 1), bool)
    with pytest.raises(ValueError, match="exceeds"):
        check_action(network, state, network.capacity, Action(raw, activate), fixed=False)
    frozen, changed = executable_action(network, state, network.capacity, raw, activate, fixed=False)
    check_action(network, state, network.capacity, frozen, fixed=False)
    assert Fraction(frozen.shipments.item()) == 1 and changed > 0
    assert raw.item() > 1


def test_exact_stock_carries_across_release_and_rejects_a_projection_based_overage():
    episode = tiny((.1, 0.), stock=1., storage=1.)
    first = decision_view(episode, episode.initial, episode.warmup, 0, 1)
    zero = Action(np.zeros((1, 1, 1)), np.zeros((1, 1), bool))
    closed = settle(first, zero, episode.truth.demand[..., 0]).closing
    assert closed.exact_stock[0][0] == 1 - Fraction(.1)
    assert Fraction(closed.stock.item()) < closed.exact_stock[0][0]
    would_fit_projection = Action(np.array([[[1 - closed.stock.item()]]]), np.ones((1, 1), bool))
    with pytest.raises(ValueError, match="storage before demand"):
        check_action(episode.network, closed, episode.network.capacity, would_fit_projection, fixed=False)


def test_machine_hours_detect_an_overage_hidden_by_binary64_summation():
    episode = tiny((0.,), capacity=1.)
    base = episode.network
    network = replace(base, hours=np.ones((1, 2)), production_cost=np.ones((1, 2)),
                      holding=np.ones(2), penalty=np.ones(2), activation=np.ones((1, 2)),
                      eligibility=np.ones((1, 2), bool))
    state = State(np.zeros((1, 2)), np.zeros((1, 2), bool))
    shipments = np.array([[[1., 2.**-54]]])
    activate = np.ones((1, 2), bool)
    assert shipments.sum() == network.capacity.item()
    with pytest.raises(ValueError, match="machine-hour capacity"):
        check_action(network, state, network.capacity, Action(shipments, activate), fixed=False)
    frozen, _ = executable_action(network, state, network.capacity, shipments, activate, fixed=False)
    assert sum(map(Fraction, frozen.shipments.flat)) <= 1


@pytest.mark.parametrize(("units", "hours"), ((2.**-12, 2.**-100), (1., 1.), (2.**12, 2.**100)))
def test_prospective_physics_and_cost_are_invariant_to_equivalent_units(units, hours):
    episode = tiny((1., 3.), stock=1., storage=4., capacity=3.,
                   events=(Event("capacity", 1, 1, 2, 0, 0.),))
    network = episode.network
    converted = replace(episode, network=replace(
        network, hours=network.hours * hours / units, capacity=network.capacity * hours,
        storage=network.storage * units, production_cost=network.production_cost / units,
        freight=network.freight / units, penalty=network.penalty / units, holding=network.holding / units,
    ), initial=replace(episode.initial, stock=episode.initial.stock * units), warmup=episode.warmup * units,
        truth=replace(episode.truth, demand=episode.truth.demand * units))
    settings = Settings(horizon=2, time_limit=5., mip_gap=0.)
    for policy in ("A", "B", "C", "D"):
        def run(value):
            return run_oracle(value, settings) if policy == "D" else run_episode(value, policy, settings)

        original, scaled = run(episode), run(converted)
        assert certify_ledger(episode, original.outcomes, fixed=policy in ("A", "B")) == certify_ledger(
            converted, scaled.outcomes, fixed=policy in ("A", "B"))
        for left, right in zip(original.outcomes, scaled.outcomes, strict=True):
            np.testing.assert_array_equal(left.action.shipments, right.action.shipments / units)
            np.testing.assert_array_equal(left.action.activate, right.action.activate)


@pytest.mark.parametrize(("hours", "scale", "sign"),
                         tuple(product((2.**-30, 1., 2.**30), (2e-5, .25, 8.5), (-1, 1))))
def test_oracle_upper_contains_audit_boundary_optima(hours, scale, sign):
    stock = scale / 4
    demand = scale - sign * (1e-8 if scale == 2e-5 else 5e-8)
    capacity = hours * scale * .9
    episode = tiny((demand,), stock=stock, capacity=capacity, storage=scale)
    episode = replace(episode, network=replace(episode.network, hours=np.array([[hours]]), penalty=np.array([11.])))
    q, inventory, space = map(Fraction, (demand, stock, scale))
    endpoint = min(Fraction(capacity) / Fraction(hours), space - inventory, max(Fraction(), q - inventory))
    # Nonnegative production and holding imply surplus is dominated. With positive
    # dispatch the objective is affine up to this endpoint, plus the activation.
    optimum = min(3*x + max(Fraction(), inventory + x - q) + 11*max(Fraction(), q - inventory - x)
                  + (4 if x else 0) for x in (Fraction(), endpoint))
    result = run_oracle(episode, Settings(time_limit=5., mip_gap=0.))
    assert result.oracle["physical_trajectory_verified"]
    assert Fraction(result.oracle["primal_upper_bound"]) >= optimum
    lower = result.oracle["numeric_lower"]
    assert lower is None or Fraction(lower) <= optimum


def test_oracle_preserves_the_distinction_between_cost_and_outward_certificate():
    episode = tiny((3.,), storage=0., capacity=0.)
    episode = replace(episode, network=replace(episode.network, penalty=np.array([.3])))
    result = run_oracle(episode, Settings(mip_gap=0.))
    exact = 3 * Fraction(.3)
    assert Fraction(result.oracle["executed_cost"]) < exact
    assert Fraction(result.oracle["primal_upper_bound"]) >= exact
    assert certify_ledger(episode, result.outcomes, fixed=False) == exact


@pytest.mark.parametrize(("demands", "capacity", "storage", "opening"), (
    ((2, 4, 1), (6, 0, 3), 6, 1), ((1, 2, 2), (2, 0, 4), 3, 2),
    ((0, 3, 3), (5, 0, 1), 5, 0), ((3, 0, 5), (2, 2, 0), 4, 0),
))
def test_multiperiod_oracle_matches_independent_enumeration(demands, capacity, storage, opening):
    events = tuple(Event("capacity", t, t, t + 1, 0, multiplier / 8) for t, multiplier in enumerate(capacity))
    episode = tiny(demands, storage=storage, stock=opening, capacity=8, events=events)
    # For fixed activation the one-SKU single-route problem is a capacitated
    # inventory flow with integer limits, so an integral optimum exists.
    exact = exact_integer_oracle(demands, capacity, storage, opening)
    d = run_oracle(episode, Settings(time_limit=5., mip_gap=0.))
    assert d.oracle["numeric_lower"] <= exact <= d.oracle["primal_upper_bound"]
    assert d.oracle["primal_upper_bound"] == pytest.approx(exact)


def test_drops_contradictory_lower_and_never_truncates_negative_upper(monkeypatch):
    from supply_optimizer.prospective import planning

    episode = tiny((2.,))
    solver = planning.solve

    def inconsistent(*args, **kwargs):
        response = solver(*args, **kwargs)
        return replace(response, diagnostics=replace(response.diagnostics, dual_bound=11., reported_dual_bound=11.))

    monkeypatch.setattr(planning, "solve", inconsistent)
    result = run_oracle(episode, Settings(mip_gap=0.))
    assert result.oracle["native_lower"] == 11.
    assert result.oracle["primal_upper_bound"] == 10.
    assert result.oracle["numeric_lower"] is None
    assert "exceeds" in result.oracle["lower_unavailable_reason"]
    interval = evaluation.clairvoyance_interval(Fraction(10), result.oracle | {"numeric_lower": 10.01})
    assert interval["clairvoyance_gap_lower"] == 0.
    assert interval["clairvoyance_gap_upper"] is None
    assert "contradicts" in interval["clairvoyance_gap_upper_reason"]


@pytest.mark.parametrize(("hours", "capacity", "multiplier"), (
    (1e150, 1e150, 1e160), (1e-150, 1e-150, 1e-180),
))
def test_heuristic_and_oracle_reject_event_overflow_and_underflow(hours, capacity, multiplier):
    episode = tiny((0.,), capacity=capacity, events=(Event("capacity", 0, 0, 1, 0, multiplier),))
    episode = replace(episode, network=replace(episode.network, hours=np.array([[hours]])))
    for run in (lambda: run_episode(episode, "A", Settings()), lambda: run_oracle(episode, Settings())):
        with pytest.raises(UnsupportedNumericalScale, match="event composition"):
            run()


def test_heuristic_checks_objective_envelope_and_event_types_before_forecasting(monkeypatch):
    episode = tiny((1e8,))
    episode = replace(episode, network=replace(episode.network, penalty=np.array([1e12])))
    monkeypatch.setattr("supply_optimizer.prospective.simulation.issue",
                        lambda *args, **kwargs: pytest.fail("numeric preflight must precede forecasting"))
    with pytest.raises(UnsupportedNumericalScale, match="objective envelope"):
        run_episode(episode, "A", Settings())
    malformed = replace(episode, truth=replace(episode.truth, events=(Event("freight", 0., 0, 1, 0, 1.),)))
    with pytest.raises(ValueError, match="event timing"):
        run_episode(malformed, "A", Settings())


class ThreeCheckpointCells(Experiment):
    def cells(self):
        return [("normal", 1, "seasonal_naive"), ("normal", 4, "seasonal_naive"), ("normal", 4, "naive")]


@pytest.mark.parametrize(("source", "target"), (
    ("0000_normal_1_seasonal_naive_B.json", "0000_normal_4_seasonal_naive_B.json"),
    ("0000_normal_4_naive_B.json", "0000_normal_4_seasonal_naive_B.json"),
))
def test_resume_rejects_moved_intact_checkpoint(tmp_path, source, target):
    spec = ThreeCheckpointCells("episode", "development", Settings(), 1, 60., 13, weeks=2)
    run_experiment(spec, tmp_path)
    directory = tmp_path / "checkpoints"
    copyfile(directory / source, directory / target)
    with pytest.raises(ValueError, match="cell identity mismatch"):
        run_experiment(spec, tmp_path, resume=True)


@pytest.fixture
def completed_experiment(tmp_path):
    spec = Experiment("episode", "development", Settings(horizon=1), 1, 60., 5, weeks=2)
    run_experiment(spec, tmp_path)
    return spec, tmp_path


@pytest.mark.parametrize(("policy", "section", "field", "bad", "reason"), (
    ("A", "forecasts", "training_cutoff", 0, "forecast origin"),
    ("A", "forecasts", "targets", [1], "forecast origin"),
    ("A", "forecasts", "method", "naive", "forecast origin"),
    ("A", "outcomes", "hours_used", [True, 1, 1], "finite nonnegative JSON numbers"),
    ("B", "trace", "week", False, "checkpoint trace"),
    ("B", "trace", "solver", {}, "unexpected checkpoint fields"),
    ("D", "trace", "week", 1, "oracle checkpoint trace"),
))
def test_resume_rejects_rehashed_semantic_errors(completed_experiment, policy, section, field, bad, reason):
    spec, path = completed_experiment
    artifact = next((path / "checkpoints").glob(f"*_{policy}.json"))
    record = json.loads(artifact.read_bytes())
    record["payload"][section][0][field] = bad
    record["sha256"] = digest(json_bytes({"identity": record["identity"], "payload": record["payload"]}))
    artifact.write_bytes(json_bytes(record))
    with pytest.raises(ValueError, match=reason):
        run_experiment(spec, path, resume=True)


def test_resume_rejects_boolean_coercion_and_an_unexpected_or_missing_checkpoint(completed_experiment):
    spec, path = completed_experiment
    directory = path / "checkpoints"
    artifact = next(directory.glob("*_A.json"))
    original = artifact.read_bytes()
    record = json.loads(original)
    record["payload"]["outcomes"][0]["action"]["activate"][0][0] = 1
    record["sha256"] = digest(json_bytes({"identity": record["identity"], "payload": record["payload"]}))
    artifact.write_bytes(json_bytes(record))
    with pytest.raises(ValueError, match="must contain JSON booleans"):
        run_experiment(spec, path, resume=True)
    artifact.unlink()
    (directory / "untracked.json").write_bytes(original)
    with pytest.raises(ValueError, match="outside the experiment manifest"):
        run_experiment(spec, path, resume=True)
    (directory / "untracked.json").unlink()
    with pytest.raises(ValueError, match="missing expected checkpoints"):
        run_experiment(spec, path, resume=True)


def test_resume_rejects_different_realized_input_digest(completed_experiment, monkeypatch):
    spec, path = completed_experiment

    def changed(*args, **kwargs):
        episode = generate(*args, **kwargs)
        return replace(episode, warmup=episode.warmup + 1.)

    monkeypatch.setattr(evaluation, "generate", changed)
    with pytest.raises(ValueError, match="cell identity mismatch"):
        run_experiment(spec, path, resume=True)


def test_rolling_revision_reports_coverage_and_distinguishes_zero():
    result = run_episode(tiny((2., 2.)), "B", Settings(horizon=1))
    assert episode_metrics(result)["rolling_revision_units"] is None
    assert episode_metrics(result)["rolling_revision_count"] == 0
    trace = (result.trace[0], result.trace[1] | {"rolling_revision_units": 0.})
    assert episode_metrics(replace(result, trace=trace))["rolling_revision_units"] == 0.
    assert episode_metrics(replace(result, trace=trace))["rolling_revision_count"] == 1
