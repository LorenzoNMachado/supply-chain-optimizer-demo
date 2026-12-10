"""Sequenced prospective execution and the separate theoretical oracle."""

from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from math import fsum
from numbers import Integral
from time import perf_counter

import numpy as np

from ..numerics import MIN_QUANTITY, outward, within_scale
from ..solver import SolverConfig, finite_float
from . import planning
from .forecasting import issue
from .information import decision_view, operating_calendar
from .policies import heuristic_action, optimize
from .protection import safety_target
from .settlement import settle
from .state import DecisionView, Forecast, Outcome
from .validation import certify_ledger, check_action, check_state, executable_action, validate_scale


@dataclass(frozen=True)
class EpisodeResult:
    policy: str
    outcomes: tuple[Outcome, ...]
    forecasts: tuple[Forecast, ...]
    trace: tuple[dict, ...]
    oracle: dict | None = None


def _validate_episode(episode):
    if episode.truth.demand.ndim != 3 or episode.warmup.ndim != 3:
        raise ValueError("invalid episode or warm-up dimensions")
    weeks = episode.truth.demand.shape[-1]
    _, warehouses, products = episode.network.shape
    if (weeks < 1 or episode.truth.demand.shape != (warehouses, products, weeks)
            or episode.warmup.shape[:2] != (warehouses, products) or not episode.warmup.shape[-1]):
        raise ValueError("invalid episode or warm-up dimensions")
    for observed in (episode.truth.demand, episode.warmup):
        if not np.isfinite(observed).all() or (observed < 0).any():
            raise ValueError("invalid request quantities")
    for event in episode.truth.events:
        coordinates = (event.announced, event.start, event.end, event.plant)
        multiplier = finite_float(event.multiplier)
        if (event.kind not in {"capacity", "freight"}
                or not all(isinstance(value, Integral) and not isinstance(value, bool) for value in coordinates)
                or not 0 <= event.announced <= event.start < event.end <= weeks
                or not 0 <= event.plant < episode.network.shape[0] or multiplier is None or multiplier < 0):
            raise ValueError("invalid event timing, scope or magnitude")
    check_state(episode.network, episode.initial)
    within_scale(episode.warmup, "historical quantities", MIN_QUANTITY)
    within_scale(episode.network.capacity, "nominal capacity", 1e-150, 1e150)
    within_scale(episode.network.freight, "nominal freight", 1e-6)
    capacity, freight = operating_calendar(episode.network, episode.truth.events, 0, weeks,
                                           announced_through=weeks - 1)
    validate_scale(episode.network, capacity, freight, episode.truth.demand)
    return weeks, capacity, freight


def run_episode(episode, policy, settings, *, bias=1., optimizer=optimize):
    """Freeze a checked action before the simulator reads this week's demand."""
    if policy not in ("A", "B", "C"):
        raise ValueError("operational policy must be A, B or C")
    weeks, _, _ = _validate_episode(episode)
    outcomes, forecasts, trace = [], [], []
    prior_next = None
    state, history = episode.initial, episode.warmup
    for week in range(weeks):
        total_start = perf_counter()
        horizon = min(settings.horizon, weeks - week)
        view = decision_view(episode, state, history, week, horizon)
        start = perf_counter()
        forecast = issue(view, settings.method, lookback=settings.lookback, bias=bias,
                         season_length=settings.season_length, alpha=settings.alpha)
        validate_scale(view.network, view.capacity, view.freight, forecast.values)
        if settings.protection_quantile is not None:
            forecast = replace(forecast, safety_stock=safety_target(
                view.history, view.remaining, settings, bias=bias, observed=episode.observations_before(week)))
        forecast_time = perf_counter() - start
        planned, fallback, revision = None, None, None
        fixed = policy != "C"
        if policy == "A":
            action = heuristic_action(view, forecast, settings)
        else:
            planned = optimizer(view, forecast, settings, fixed=fixed)
            if planned.actions:
                action = planned.actions[0]
                try:
                    check_action(view.network, state, view.capacity[:, 0], action, fixed=fixed)
                except ValueError as exc:
                    fallback = f"invalid_first_action: {exc}"
            else:
                fallback = planned.diagnostics.primal_unavailable_reason or planned.diagnostics.termination_reason
            if fallback is not None:
                action = heuristic_action(view, forecast, settings)
            if planned.actions and fallback is None and prior_next is not None:
                revision = float(np.abs(prior_next - action.shipments).sum())
            prior_next = planned.actions[1].shipments if fallback is None and len(planned.actions) > 1 else None
        verify_start = perf_counter()
        action, adjustment = executable_action(view.network, state, view.capacity[:, 0],
                                                action.shipments, action.activate, fixed=fixed)
        verify_time = perf_counter() - verify_start

        # Ground truth is accessed by the simulation after the immutable action is accepted.
        settlement_start = perf_counter()
        demand = episode.truth.demand[..., week]
        outcome = settle(view, action, demand, fallback)
        settlement_time = perf_counter() - settlement_start
        state = outcome.closing
        history = np.concatenate((history, demand[..., None]), axis=-1)
        outcomes.append(outcome)
        forecasts.append(forecast)
        trace.append({
            "week": week, "forecast_seconds": forecast_time, "total_seconds": perf_counter() - total_start,
            "action_check_seconds": verify_time, "settlement_seconds": settlement_time,
            "action_adjustment": adjustment, "rolling_revision_units": revision,
            "fallback_reason": fallback, "build_seconds": planned.build_seconds if planned else 0.,
            "validation_seconds": planned.validation_seconds if planned else 0.,
            "solver": asdict(planned.diagnostics) if planned else None,
        })
    certify_ledger(episode, outcomes, fixed=policy != "C")
    return EpisodeResult(policy, tuple(outcomes), tuple(forecasts), tuple(trace))


def run_oracle(episode, settings, *, witnesses=()):
    """Solve D once with the entire path and verify the same execution contract."""
    weeks, capacity, freight = _validate_episode(episode)
    view = DecisionView(0, episode.network, episode.initial, episode.warmup, capacity, freight, weeks)
    start = perf_counter()
    planned = planning.solve(view, episode.truth.demand, fixed=False,
                             config=SolverConfig(settings.time_limit, settings.mip_gap))
    outcomes = []
    state = episode.initial
    if planned.actions:
        for week, action in enumerate(planned.actions):
            week_view = replace(view, week=week, state=state, capacity=capacity[:, week:week+1],
                                freight=freight[:, :, week:week+1])
            outcome = settle(week_view, action, episode.truth.demand[..., week])
            outcomes.append(outcome)
            state = outcome.closing
    score, source = None, None
    upper_issue = "no executable clairvoyant incumbent or witness"
    if outcomes:
        try:
            score = certify_ledger(episode, outcomes, fixed=False)
            source = "clairvoyant_milp_incumbent"
        except ValueError as exc:
            upper_issue = f"clairvoyant trajectory could not be independently verified: {exc}"
            outcomes.clear()
    for witness in witnesses:
        if witness.policy not in ("A", "B", "C"):
            continue
        try:
            value = certify_ledger(episode, witness.outcomes, fixed=False)
        except ValueError as exc:
            if score is None:
                upper_issue = f"supplied trajectory could not be independently verified: {exc}"
            continue
        if score is None or value < score:
            score, outcomes = value, witness.outcomes
            source = f"verified_{witness.policy}_witness_for_D"
    diagnostics = asdict(planned.diagnostics)
    lower = finite_float(diagnostics["dual_bound"])
    lower_issue = diagnostics["dual_unavailable_reason"]
    if diagnostics["dual_bound"] is not None and (lower is None or lower < 0):
        lower = None
        lower_issue = "invalid qualified numerical lower bound"
    elif lower is not None and score is not None and Fraction(lower) > score:
        lower = None
        lower_issue = "qualified numerical lower bound exceeds the exact cost of a verified trajectory"
    upper = outward(score, upper=True) if score is not None else None
    return EpisodeResult("D", tuple(outcomes), (), ({
        "week": None, "build_seconds": planned.build_seconds, "validation_seconds": planned.validation_seconds,
        "total_seconds": perf_counter() - start, "fallback_reason": None, "solver": diagnostics,
    },), {
        "native_lower": diagnostics["reported_dual_bound"], "numeric_lower": lower,
        "executed_cost": fsum(outcome.total for outcome in outcomes) if upper is not None else None,
        "physical_trajectory_verified": upper is not None,
        "primal_upper_bound": upper, "verified_incumbent_cost": upper, "incumbent_source": source,
        "lower_unavailable_reason": lower_issue,
        "upper_unavailable_reason": None if upper is not None else upper_issue,
        "information": "perfect_information_theoretical_reference",
    })
