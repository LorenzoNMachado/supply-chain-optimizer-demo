"""Metrics from the realized, independently checked ledger."""

from math import fsum

import numpy as np
from scipy.stats import t as student_t
from scipy.stats import norm

from .forecasting import forecast_errors


def ratio(numerator, denominator, empty):
    return numerator / denominator if denominator else empty


def episode_metrics(result):
    actual = result.outcomes
    calls = [row["solver"] for row in result.trace if row["solver"] is not None]
    if actual:
        metrics = dict(zip(
            ("production_cost", "freight_cost", "inventory_holding_cost", "activation_cost", "lost_sales_penalty"),
            (fsum(o.costs[i] for o in actual) for i in range(5)),
        ))
        metrics["realized_operating_cost"] = fsum(o.operating for o in actual)
        metrics["total_realized_modeled_cost"] = fsum(o.total for o in actual)
        metrics["lost_sales_units"] = fsum(o.lost.sum() for o in actual)
        metrics["demand_units"] = fsum(o.demand.sum() for o in actual)
        metrics["fill_rate"] = ratio(fsum(o.served.sum() for o in actual), metrics["demand_units"], 1.)
        metrics["used_hours"] = fsum(o.hours_used.sum() for o in actual)
        metrics["available_hours"] = fsum(o.capacity.sum() for o in actual)
        metrics["capacity_utilization"] = ratio(metrics["used_hours"], metrics["available_hours"], 0.)
        metrics["average_inventory"] = fsum(o.closing.stock.sum() for o in actual) / len(actual)
        metrics["terminal_inventory"] = float(actual[-1].closing.stock.sum())
        metrics["decision_stability"] = fsum(np.abs(b.action.shipments - a.action.shipments).sum()
                                             for a, b in zip(actual, actual[1:]))
    else:
        metrics = {}
    fallbacks = sum(row.get("fallback_reason") is not None for row in result.trace)
    gaps = [row["relative_gap"] for row in calls if row["relative_gap"] is not None]
    forecast = forecast_errors(result.forecasts, actual)
    solve_times = [row["execution_seconds"] for row in calls if row["execution_seconds"] is not None]
    total_times = [row["total_seconds"] for row in result.trace]
    revisions = [row["rolling_revision_units"] for row in result.trace
                 if row.get("rolling_revision_units") is not None]
    metrics.update(
        policy=result.policy, weeks_with_outcomes=len(actual), solver_calls=len(calls), fallback_count=fallbacks,
        fallback_frequency=ratio(fallbacks, len(actual), None) if result.policy in ("B", "C") else None,
        timeouts=sum(row["termination_reason"] == "time_limit" for row in calls),
        available_numeric_duals=sum(row["dual_bound"] is not None for row in calls),
        median_reported_gap=float(np.median(gaps)) if gaps else None,
        build_seconds=fsum(row["build_seconds"] for row in result.trace), solver_seconds=fsum(solve_times),
        median_solver_seconds=float(np.median(solve_times)) if solve_times else None,
        p95_solver_seconds=float(np.quantile(solve_times, .95)) if solve_times else None,
        forecast_seconds=fsum(row.get("forecast_seconds", 0.) for row in result.trace),
        action_check_seconds=fsum(row.get("action_check_seconds", 0.) for row in result.trace),
        validation_seconds=fsum(row.get("validation_seconds", 0.) for row in result.trace),
        settlement_seconds=fsum(row.get("settlement_seconds", 0.) for row in result.trace),
        computational_seconds=fsum(total_times),
        p95_decision_seconds=float(np.quantile(total_times, .95)) if total_times else None,
        rolling_revision_units=fsum(revisions) if revisions else None,
        rolling_revision_count=len(revisions),
        forecast_mae=forecast.get("1", {}).get("mae"), forecast_wape=forecast.get("1", {}).get("wape"),
        forecast_bias=forecast.get("1", {}).get("bias"),
    )
    return metrics


def weekly_metrics(result):
    for outcome in result.outcomes:
        yield {
            "week": outcome.week + 1, "serviced_units": float(outcome.served.sum()),
            "demand_units": float(outcome.demand.sum()), "lost_sales_units": float(outcome.lost.sum()),
            "closing_stock": float(outcome.closing.stock.sum()),
            "used_hours": float(outcome.hours_used.sum()), "available_hours": float(outcome.capacity.sum()),
            "operating_cost": outcome.operating, "penalty": outcome.costs[-1], "total": outcome.total,
        }


def segment_metrics(network, result):
    """Retain attribution at plant, DC and SKU axes without attributing shortages to plants."""
    if not result.outcomes:
        return
    x = np.stack([o.action.shipments for o in result.outcomes])
    a = np.stack([o.action.activate for o in result.outcomes])
    stock = np.stack([o.closing.stock for o in result.outcomes])
    d = np.stack([o.demand for o in result.outcomes])
    l = np.stack([o.lost for o in result.outcomes])
    freight = np.stack([o.freight for o in result.outcomes])
    fixed_cost = a * network.activation
    production_cost = x * network.production_cost[:, None, :]
    freight_cost = x * freight[..., None]
    holding, penalty = stock * network.holding, l * network.penalty
    movement = np.abs(np.diff(x, axis=0)).sum(axis=0)
    p, w, k = network.shape
    for plant in range(p):
        used = fsum(o.hours_used[plant] for o in result.outcomes)
        cap = fsum(o.capacity[plant] for o in result.outcomes)
        yield {"axis": "plant", "id": plant + 1, "production_cost": production_cost[:, plant].sum(),
               "freight_cost": freight_cost[:, plant].sum(), "activation_cost": fixed_cost[:, plant].sum(),
               "used_hours": used, "available_hours": cap, "capacity_utilization": ratio(used, cap, 0.),
               "decision_stability": movement[plant].sum()}
    for dc in range(w):
        yield {"axis": "dc", "id": dc + 1, "freight_cost": freight_cost[:, :, dc].sum(),
               "holding_cost": holding[:, dc].sum(), "penalty": penalty[:, dc].sum(),
               "lost_sales_units": l[:, dc].sum(), "demand_units": d[:, dc].sum(),
               "fill_rate": 1 - ratio(l[:, dc].sum(), d[:, dc].sum(), 0.),
               "average_inventory": stock[:, dc].sum(axis=1).mean(), "terminal_inventory": stock[-1, dc].sum(),
               "decision_stability": movement[:, dc].sum()}
    for sku in range(k):
        yield {"axis": "sku", "id": sku + 1, "production_cost": production_cost[..., sku].sum(),
               "freight_cost": freight_cost[..., sku].sum(), "activation_cost": fixed_cost[..., sku].sum(),
               "holding_cost": holding[..., sku].sum(), "penalty": penalty[..., sku].sum(),
               "lost_sales_units": l[..., sku].sum(), "demand_units": d[..., sku].sum(),
               "fill_rate": 1 - ratio(l[..., sku].sum(), d[..., sku].sum(), 0.),
               "average_inventory": stock[..., sku].sum(axis=1).mean(), "terminal_inventory": stock[-1, :, sku].sum(),
               "decision_stability": movement[..., sku].sum()}


def paired_summary(values):
    values = np.asarray(values, dtype=float)
    n = len(values)
    if n == 0:
        return {"n": 0}
    mean = float(values.mean())
    sd = float(values.std(ddof=1)) if n > 1 else None
    width = student_t.ppf(.975, n - 1) * sd / np.sqrt(n) if n > 1 else None
    if n > 1:
        # Resample episode-level paired differences, keeping the comparison unit intact.
        rng = np.random.default_rng(4005)
        samples = rng.choice(values, size=(10000, n), replace=True).mean(axis=1)
        bootstrap = np.quantile(samples, [.025, .975]).tolist()
    else:
        bootstrap = [None, None]
    return {"n": n, "mean": mean, "sd": sd, "median": float(np.median(values)),
            "iqr": float(np.quantile(values, .75) - np.quantile(values, .25)),
            "p10": float(np.quantile(values, .1)), "p90": float(np.quantile(values, .9)),
            "improvement_fraction": float(np.mean(values > 0)),
            "ci95_low": mean - width if width is not None else None,
            "ci95_high": mean + width if width is not None else None,
            "bootstrap95_low": bootstrap[0], "bootstrap95_high": bootstrap[1]}


def tails(values):
    """Describe the empirical p90 and the mean of the largest ceil(0.10n) observations."""
    values = np.sort(values)
    n = len(values)
    count = int(np.ceil(.1 * n))
    return {"n": n, "tail_count": count, "p90": float(np.quantile(values, .9)) if n else None,
            "worst_10pct_mean": float(values[-count:].mean()) if count >= 10 else None}


def breach_interval(fills):
    n = len(fills)
    if not n:
        return {"n": 0}
    probability = np.mean(np.asarray(fills) < .95)
    z = norm.ppf(.975)
    center = (probability + z**2 / (2*n)) / (1 + z**2 / n)
    margin = z * np.sqrt(probability * (1 - probability) / n + z**2 / (4*n*n)) / (1 + z**2/n)
    return {"n": n, "threshold": .95, "probability": probability, "wilson95": [center - margin, center + margin]}
