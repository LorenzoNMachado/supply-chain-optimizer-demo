
"""Shared end-of-week stock targets fitted to released one-step forecast errors."""

import numpy as np

from .forecasting import planning_resolution, point_forecast


def safety_target(history, remaining, settings, *, bias=1., observed=None):
    if settings.protection_quantile is None:
        return None
    target = np.zeros(history.shape[:-1])
    if remaining == 1:
        return target
    method = settings.method
    lag = settings.season_length if method == "seasonal_naive" else 1
    start = max(lag, 8, history.shape[-1] - 52)
    options = {"season_length": settings.season_length, "alpha": settings.alpha}
    if start >= history.shape[-1]:
        return target
    actual = history[..., start:]
    if method in ("naive", "seasonal_naive"):
        predicted = history[..., start-lag:history.shape[-1]-lag]
    else:
        predicted = np.stack([
            point_forecast(history[..., :origin], 1, method, settings.lookback, **options)[..., 0]
            for origin in range(start, history.shape[-1])
        ], axis=-1)
    errors = actual - bias * predicted
    if observed is not None:
        # Imputed history can supply a lag but cannot provide a residual target.
        mask = observed[..., start:]
        adjustment = target.copy()
        for sku in range(history.shape[1]):
            pooled = errors[:, sku][mask[:, sku]]
            for dc in range(history.shape[0]):
                local = errors[dc, sku][mask[dc, sku]]
                sample = local if local.size >= 30 else pooled
                if sample.size >= 30:
                    adjustment[dc, sku] = np.quantile(sample, settings.protection_quantile)
    elif errors.shape[-1] >= 30:
        adjustment = np.quantile(errors, settings.protection_quantile, axis=-1)
    else:
        # Pool current released errors over study destinations for the same SKU.
        pooled = np.moveaxis(errors, 1, 0).reshape(history.shape[1], -1)
        if pooled.shape[-1] < 30:
            return target
        adjustment = np.quantile(pooled, settings.protection_quantile, axis=-1)
    next_week = bias * point_forecast(history, 2, method, settings.lookback, **options)[..., 1]
    return np.minimum(np.maximum(0., adjustment), planning_resolution(next_week))
