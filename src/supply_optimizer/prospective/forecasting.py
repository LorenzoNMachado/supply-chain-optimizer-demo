"""Point forecasts from observations available before the decision."""

import numpy as np

from ..numerics import MIN_QUANTITY, UnsupportedNumericalScale
from .state import Forecast


METHODS = ("naive", "seasonal_naive", "moving_average", "exponential_smoothing")


def point_forecast(history, horizon, method, lookback=4, *, season_length=8, alpha=.3):
    if method not in METHODS or horizon < 1 or history.shape[-1] == 0:
        raise ValueError("forecast requires prior observations, positive horizon and known method")
    if method == "seasonal_naive":
        if season_length < 1 or history.shape[-1] < season_length:
            raise ValueError("seasonal naive requires a full preceding season")
        return history[..., -season_length + np.arange(horizon) % season_length]
    if method == "exponential_smoothing":
        if not 0 < alpha <= 1:
            raise ValueError("smoothing alpha must be in (0, 1]")
        value = history[..., 0]
        for observed in np.moveaxis(history[..., 1:], -1, 0):
            value = alpha * observed + (1 - alpha) * value
    else:
        value = history[..., -1] if method == "naive" else history[..., -lookback:].mean(axis=-1)
    return np.repeat(value[..., None], horizon, axis=-1)


def planning_resolution(forecast):
    """Suppress positive forecast residuals below the planning volume domain."""
    return np.where((forecast > 0) & (forecast < MIN_QUANTITY), 0., forecast)


def issue(view, method, *, lookback=4, bias=1., season_length=8, alpha=.3):
    if lookback not in (4, 8) or not np.isfinite(bias) or bias <= 0:
        raise ValueError("forecast lookback must be 4 or 8 and bias must be positive")
    horizon = view.capacity.shape[-1]
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        unadjusted = point_forecast(view.history, horizon, method, lookback, season_length=season_length, alpha=alpha)
        values = unadjusted * bias
    if not np.isfinite(values).all() or ((unadjusted > 0) & (values == 0)).any():
        raise UnsupportedNumericalScale("forecast adjustment overflowed or underflowed")
    return Forecast(view.week, view.week - 1, tuple(range(view.week, view.week + horizon)),
                    method, planning_resolution(values))


def forecast_errors(records, outcomes):
    """Match forecasts to realized target weeks and aggregate by lead."""
    actual = {outcome.week: outcome.demand for outcome in outcomes}
    groups = {}
    for record in records:
        for lead, target in enumerate(record.targets):
            if target not in actual:
                continue
            request = actual[target]
            error = record.values[..., lead] - request
            entry = groups.setdefault(lead + 1, np.zeros(4))
            entry += (np.abs(error).sum(), error.sum(), request.sum(), request.size)
    return {
        str(lead): {"mae": absolute / n, "wape": absolute / demand if demand else None,
                    "bias": signed / n, "relative_bias": signed / demand if demand else None,
                    "n": int(n), "realized_demand": demand}
        for lead, (absolute, signed, demand, n) in groups.items()
    }
