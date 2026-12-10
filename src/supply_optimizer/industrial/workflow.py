
"""Chronological historical replay and development-only operational controls."""

from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from ..prospective.checkpoint import write_json
from ..prospective.environment import generate
from ..prospective.policies import Settings
from ..prospective.reports import episode_metrics
from .backtest import QUANTILES, candidate_id, candidates, forecast_summary, rolling_backtest
from .retail import historical_episode, load_panel
from .study import SCENARIOS, realized_rows, run_variants


def historical(panel_directory, output, *, horizon=1):
    panel = load_panel(panel_directory)
    design = panel.design
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if (output / "historical-selection.json").exists():
        raise ValueError("historical evaluation requires a fresh output directory")
    train, validation_end = design.train, design.train + design.validation
    options = candidates(train)
    val = pd.concat([rolling_backtest(panel, option, train, validation_end) for option in options], ignore_index=True)
    val_metrics = forecast_summary(val)
    first_lead = val_metrics[val_metrics.lead == 1].set_index("method")
    ranked = sorted(options, key=lambda option: (first_lead.loc[candidate_id(option), "wape"], candidate_id(option)))
    unique = {option.method: option for option in reversed(ranked)}
    primary = ranked[0]
    best = first_lead.loc[candidate_id(primary)]
    available = [tau for tau in QUANTILES if best[f"quantile_{int(tau*100)}_n"] > 0]
    quantile = min(available, key=lambda tau: (abs(best[f"coverage_{int(tau*100)}"]-.90), -tau)) if available else .90
    selection = {
        "panel_sha256": panel.manifest["panel_sha256"], "candidate_selection": "lowest validation WAPE, lead 1",
        "protection_selection": "validation quantile coverage nearest .90, ties choose higher",
        "partitions": {"fit": [0, train], "validation": [train, validation_end], "test": [validation_end, design.weeks]},
        "annual_seasonal_eligible": train >= 104, "primary": candidate_id(primary),
        "selected_models": {candidate_id(option): asdict(option) for option in unique.values()},
        "protection_quantile": quantile, "planning_horizon": horizon,
    }
    write_json(output / "historical-selection.json", selection)
    val_metrics.to_csv(output / "forecast-validation.csv", index=False)
    val.to_csv(output / "forecast-ledger-validation.csv.gz", index=False)
    test = pd.concat([rolling_backtest(panel, option, validation_end, design.weeks)
                      for option in unique.values()], ignore_index=True)
    test_summary = forecast_summary(test)
    test.to_csv(output / "forecast-ledger-test.csv.gz", index=False)
    test_summary.to_csv(output / "forecast-test.csv", index=False)

    economic, segments = [], []
    for split in ("validation", "test"):
        for scenario in SCENARIOS:
            episode = historical_episode(panel, split, outage=scenario == "outage")
            for option in unique.values():
                chosen = option == primary
                settings = replace(option, protection_quantile=quantile, horizon=horizon)
                results = run_variants(episode, settings, names=("A0", "A1", "B0", "B1", "C0", "C1") if chosen else ("C1",),
                                       oracle=chosen)
                reports, detail = realized_rows(episode, results, include_segments=chosen)
                key = dict(partition=split, scenario=scenario, method=candidate_id(option), primary=chosen)
                economic.extend(key | row for row in reports)
                segments.extend(key | row for row in detail)
    pd.DataFrame(economic).to_csv(output / "historical-economics.csv", index=False)
    pd.DataFrame(segments).to_csv(output / "historical-segments.csv", index=False)
    return selection


def develop(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    start = perf_counter()
    data = []
    for index in range(100, 104):
        for scenario in SCENARIOS:
            episode = generate("development", index, scenario)
            for horizon in (1, 4):
                settings = Settings(horizon=horizon, protection_quantile=.90)
                results = run_variants(episode, settings, names=("B1", "C1"), oracle=False)
                for name, result in results.items():
                    row = dict(index=index, scenario=scenario, horizon=horizon, variant=name)
                    data.append(row | episode_metrics(result))
        print(f"development block {index} completed", flush=True)
    table = pd.DataFrame(data)
    table.to_csv(output / "development-horizons.csv", index=False)
    cost = table.pivot(index=["index", "scenario", "variant"], columns="horizon", values="total_realized_modeled_cost")
    fill = table.pivot(index=["index", "scenario", "variant"], columns="horizon", values="fill_rate")
    pair_relative_gain = float(((cost[1] - cost[4]) / cost[1]).mean())
    fill_gain = float((fill[4] - fill[1]).mean())
    time_ratio = float(table.loc[table.horizon == 4, "computational_seconds"].sum()
                       / table.loc[table.horizon == 1, "computational_seconds"].sum())
    # Prefer the faster immediate decision benchmark unless H4 improves planning
    # by a decision-relevant margin across the development policies/scenarios.
    horizon = 4 if pair_relative_gain >= .02 or fill_gain >= .005 else 1
    decision = {
        "criteria": "select H4 when mean within-policy cost gain is at least 2% or fill gain at least 0.5 pp",
        "development_indices": list(range(100, 104)), "h4_relative_cost_gain": pair_relative_gain,
        "h4_fill_gain": fill_gain, "h4_h1_runtime_ratio": time_ratio, "elapsed_seconds": perf_counter() - start,
        "settings": asdict(Settings(horizon=horizon, protection_quantile=.90)),
    }
    write_json(output / "development-selection.json", decision)
    return decision


def penalty_sensitivity(output, settings):
    rows = []
    for index in (104, 105):
        for scenario in SCENARIOS:
            episode = generate("development", index, scenario)
            for factor in (.5, 1., 2.):
                config = replace(settings, planning_penalty_factor=factor)
                results = run_variants(episode, config, names=("A1", "B1", "C1"), oracle=False)
                for name, result in results.items():
                    metrics = episode_metrics(result)
                    rows.append(dict(index=index, scenario=scenario, variant=name, planning_penalty_factor=factor,
                                     economy_at_common_penalty=metrics["total_realized_modeled_cost"],
                                     economy_at_sweep_penalty=metrics["realized_operating_cost"]
                                     + factor * metrics["lost_sales_penalty"], **metrics))
    pd.DataFrame(rows).to_csv(Path(output) / "penalty-sensitivity.csv", index=False)
