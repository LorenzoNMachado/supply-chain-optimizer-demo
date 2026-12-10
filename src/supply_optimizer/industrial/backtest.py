
"""Rolling-origin point and quantile forecast evidence with dated target masks."""

from dataclasses import replace

import numpy as np
import pandas as pd

from ..prospective.forecasting import point_forecast
from ..prospective.policies import Settings


QUANTILES = (.50, .75, .90, .95)


def candidates(training_weeks):
    base = Settings(season_length=52)
    rows = [replace(base, method="naive")]
    rows.extend(replace(base, method="moving_average", lookback=window) for window in (4, 8))
    rows.extend(replace(base, method="exponential_smoothing", alpha=alpha) for alpha in (.15, .30, .60))
    if training_weeks >= 2 * base.season_length:
        rows.append(base)
    return rows


def candidate_id(settings):
    if settings.method == "moving_average":
        return f"moving_average_{settings.lookback}"
    if settings.method == "exponential_smoothing":
        return f"exponential_smoothing_{settings.alpha:g}"
    return settings.method


def forward_fill(values, observed):
    history = np.zeros_like(values)
    prior = np.zeros(values.shape[:-1])
    for t in range(values.shape[-1]):
        prior = np.where(observed[..., t], values[..., t], prior)
        history[..., t] = prior
    return history


def _quantile(adjustments, tau, template):
    if not adjustments:
        return np.full_like(template, np.nan)
    errors = np.stack(adjustments, axis=-1)
    result = np.full_like(template, np.nan)
    for sku, group in enumerate(errors.transpose(1, 0, 2)):
        pooled = group[np.isfinite(group)]
        for dc, series in enumerate(group):
            sample = series[np.isfinite(series)]
            if len(sample) < 30:
                sample = pooled
            if len(sample) >= 30:
                result[dc, sku] = np.quantile(sample, tau)
    return result


def rolling_backtest(panel, settings, begin, end, *, horizon=12):
    """Score only specified targets; quantiles use past issued and observed errors."""
    y, mask = panel.values, panel.observed
    if not 1 <= begin < end <= y.shape[-1] or horizon < 1:
        raise ValueError("invalid rolling origin interval")
    history = forward_fill(y[..., :end], mask[..., :end])
    train_end = panel.design.train
    lag = settings.season_length if train_end >= 2 * settings.season_length else 1
    differences = np.abs(y[..., lag:train_end] - y[..., :train_end-lag])
    scaling_mask = mask[..., lag:train_end] & mask[..., :train_end-lag]
    scaling_count = scaling_mask.sum(axis=-1)
    scales = np.divide(np.where(scaling_mask, differences, 0.).sum(axis=-1), scaling_count,
                       out=np.full_like(y[..., 0], np.nan), where=scaling_count > 0)
    options = dict(season_length=settings.season_length, alpha=settings.alpha)
    minimum = max(8, settings.season_length if settings.method == "seasonal_naive" else 1)
    issued = {}
    errors = [[] for _ in range(horizon)]
    rows = []
    weeks = panel.manifest["week_start"]
    for origin in range(minimum, end):
        for lead_idx, samples in enumerate(errors):
            mature = origin - 1 - lead_idx
            if mature in issued:
                samples.append(np.where(mask[..., origin-1], y[..., origin-1] - issued[mature][..., lead_idx], np.nan))
        point = point_forecast(history[..., :origin], horizon, settings.method, settings.lookback, **options)
        issued[origin] = point
        if origin < begin:
            continue
        for lead_idx in range(min(horizon, end-origin)):
            target = origin + lead_idx
            quantiles = [np.maximum(0., point[..., lead_idx] + _quantile(errors[lead_idx], tau, point[..., lead_idx]))
                         for tau in QUANTILES]
            for dc, sku in np.ndindex(y.shape[:-1]):
                actual = y[dc, sku, target] if mask[dc, sku, target] else np.nan
                prediction = point[dc, sku, lead_idx]
                rows.append({
                    "origin": weeks[origin], "training_cutoff": weeks[origin-1], "target": weeks[target],
                    "lead": lead_idx+1, "method": candidate_id(settings), "lookback": settings.lookback,
                    "alpha": settings.alpha, "season_length": settings.season_length, "scale_lag": lag,
                    "market": panel.manifest["markets"][dc], "sku": panel.manifest["skus"][sku],
                    "data_digest": panel.manifest.get("panel_sha256"), "observed": bool(mask[dc, sku, target]),
                    "actual": actual, "point": prediction, "mase_scale": scales[dc, sku],
                    **{f"q{int(tau*100)}": values[dc, sku] for tau, values in zip(QUANTILES, quantiles, strict=True)},
                })
    return pd.DataFrame(rows)


def forecast_summary(ledger):
    rows = []
    for (method, lead), group in ledger.groupby(["method", "lead"], sort=True):
        observed = group.loc[group["observed"]]
        error = observed["point"] - observed["actual"]
        demand = observed["actual"].sum()
        scaled = error.abs().where(observed["mase_scale"] > 0) / observed["mase_scale"]
        mase = scaled.groupby([observed["market"], observed["sku"]]).mean()
        metrics = dict(method=method, lead=int(lead), scheduled=len(group), observed=len(observed),
                       demand=float(demand), mae=error.abs().mean(), wape=error.abs().sum()/demand if demand else None,
                       bias=error.mean(), mase=mase.mean(), mase_series=int(mase.notna().sum()),
                       mase_count=int(scaled.notna().sum()))
        for tau in QUANTILES:
            quantile = observed[f"q{int(tau*100)}"]
            residual = observed["actual"] - quantile
            valid = residual.notna()
            tag = str(int(tau*100))
            metrics[f"quantile_{tag}_n"] = int(valid.sum())
            metrics[f"pinball_{tag}"] = np.maximum(tau*residual, (tau-1)*residual).mean()
            metrics[f"coverage_{tag}"] = float((residual[valid] <= 0).mean()) if valid.any() else None
        rows.append(metrics)
    return pd.DataFrame(rows)
