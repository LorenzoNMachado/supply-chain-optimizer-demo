"""Policy interface for released views and common forecasts."""

from dataclasses import dataclass

from ..solver import SolverConfig
from . import planning
from .heuristic import heuristic


@dataclass(frozen=True)
class Settings:
    method: str = "seasonal_naive"
    horizon: int = 4
    lookback: int = 4
    buffer_quantile: float = 0.
    time_limit: float = .5
    mip_gap: float = .005
    season_length: int = 8
    alpha: float = .3
    protection_quantile: float | None = None
    protection_weight: float = .5
    planning_penalty_factor: float = 1.

    def __post_init__(self):
        from .forecasting import METHODS

        if self.method not in METHODS or self.lookback not in (4, 8) or not 0 <= self.buffer_quantile <= 1:
            raise ValueError("invalid forecast method, lookback or buffer quantile")
        if not isinstance(self.horizon, int) or self.horizon < 1:
            raise ValueError("horizon must be a positive integer")
        if (type(self.season_length) is not int or self.season_length < 1 or not 0 < self.alpha <= 1
                or self.protection_quantile is not None and not 0 <= self.protection_quantile <= 1
                or not 0 < self.protection_weight <= 1 or not 0 < self.planning_penalty_factor <= 2):
            raise ValueError("invalid season, smoothing or protection configuration")
        if self.protection_quantile is not None and self.buffer_quantile:
            raise ValueError("choose either the historical heuristic buffer or the shared stock target")
        SolverConfig(self.time_limit, self.mip_gap)


def heuristic_action(view, forecast, settings):
    return heuristic(view, forecast, quantile=settings.buffer_quantile if view.remaining > 1 else 0.,
                     lookback=settings.lookback, season_length=settings.season_length, alpha=settings.alpha,
                     protection_weight=settings.protection_weight, penalty_factor=settings.planning_penalty_factor)


def optimize(view, forecast, settings, *, fixed):
    return planning.solve(view, forecast.values, fixed=fixed,
                          config=SolverConfig(settings.time_limit, settings.mip_gap),
                          safety_stock=forecast.safety_stock, protection_weight=settings.protection_weight,
                          penalty_factor=settings.planning_penalty_factor)
