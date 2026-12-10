"""Run the deterministic perfect-information benchmark and export its evidence."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .artifacts import POLICIES, run_manifest, write_json, write_schedule
from .data import make_case, scenario
from .model import metrics, solve
from .numerics import InvalidInput, ModelConstructionError, SolverExecutionError, UnsupportedNumericalScale
from .solver import NoFeasiblePlan, SolverConfig, failed_diagnostics, objective_difference


SCENARIOS = ("normal", "demand_surge", "plant_outage", "freight_shock")
KPI_COLUMNS = (
    "total_cost", "operating_cost", "production_cost", "freight_cost", "holding_cost",
    "activation_cost", "lost_sales_penalty", "service_rate", "lost_units", "demand_units",
    "shipped_units", "mean_inventory", "capacity_utilization",
)
CAPACITY_COLUMNS = ("scenario", "plan", "plant", "week", "used_hours", "available_hours")


def comparison(name, summaries, outcomes):
    fixed, flexible = (summaries[policy] for policy in POLICIES)
    fixed_outcome, flexible_outcome = (outcomes[policy] for policy in POLICIES)
    lower, upper = objective_difference(fixed_outcome, flexible_outcome)
    row = {"scenario": name, "optimal_objective_difference_lower": lower,
           "optimal_objective_difference_upper": upper,
           "lower_unavailable_reason": unavailable_endpoint(lower, "fixed", fixed_outcome,
                                                           "flexible", flexible_outcome),
           "upper_unavailable_reason": unavailable_endpoint(upper, "flexible", flexible_outcome,
                                                           "fixed", fixed_outcome)}
    fields = {
        "operating_cost": "modeled_operating_cost_reduction",
        "lost_sales_penalty": "modeled_penalty_reduction",
        "total_cost": "total_objective_reduction",
    }
    both_feasible = fixed["total_cost"] is not None and flexible["total_cost"] is not None
    for field, key in fields.items():
        row[key] = fixed[field] - flexible[field] if both_feasible else None
    row["service_level_improvement_pp"] = (
        100 * (flexible["service_rate"] - fixed["service_rate"]) if both_feasible else None
    )
    return row


def unavailable_endpoint(value, dual_policy, dual_source, primal_policy, primal_source):
    if value is not None:
        return None
    reasons = []
    if dual_source.dual_bound is None:
        reasons.append(f"{dual_policy} dual: {dual_source.dual_unavailable_reason}")
    if primal_source.primal_objective is None:
        reasons.append(f"{primal_policy} primal: {primal_source.primal_unavailable_reason}")
    return " | ".join(reasons) or "comparison inputs contain contradictory bounds"


def write_report(path, summary, comparisons):
    costs = ["total_cost", "operating_cost", "lost_sales_penalty"]
    per_plan = summary[["scenario", "plan", *costs, "service_rate", "mip_gap", "solver_status"]].copy()
    per_plan["plan"] = per_plan["plan"].map({"incumbent": "Fixed sourcing", "optimized": "Flexible sourcing"})
    per_plan["service_rate"] *= 100
    per_plan["mip_gap"] *= 100
    per_plan.columns = ["Scenario", "Policy", "Total objective (BRL)", "Operating cost (BRL)",
                        "Lost-sales penalty (BRL)", "Unit fill (%)", "MIP gap (%)", "Solver status"]
    differences = comparisons[[
        "scenario", "modeled_operating_cost_reduction", "modeled_penalty_reduction",
        "service_level_improvement_pp", "total_objective_reduction",
        "optimal_objective_difference_lower", "optimal_objective_difference_upper",
    ]].copy()
    differences.columns = [
        "Scenario", "Operating cost reduction (BRL)", "Penalty reduction (BRL)",
        "Service improvement (pp)", "Total objective reduction (BRL)",
        "Optimal difference lower (BRL)", "Optimal difference upper (BRL)",
    ]
    style = ("body{font:16px system-ui;max-width:1200px;margin:48px auto;padding:0 24px;color:#132c37;background:#f6f8fa}"
             "table{width:100%;border-collapse:collapse;background:white;font-size:14px}"
             "th,td{padding:12px;text-align:left;border-bottom:1px solid #e2e7ea}"
             "th{background:#163946;color:white}.scroll{overflow:auto}")
    def number_format(value):
        return f"{value:,.2f}"
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Sourcing benchmark</title><style>{style}</style>"
        "<h1>Supply Chain Planning Review</h1>"
        "<p>Deterministic perfect-information benchmark comparing fixed and flexible sourcing policies.</p>"
        "<p>All results use synthetic data. Operating costs and lost-sales penalties are modeled amounts. "
        "Both policies know the full demand and disruption path before planning.</p>"
        '<h2>Plan outcomes</h2><div class="scroll">'
        + per_plan.to_html(index=False, border=0, float_format=number_format, na_rep="Unavailable")
        + '</div><h2>Fixed versus flexible sourcing</h2><div class="scroll">'
        + differences.to_html(index=False, border=0, float_format=number_format, na_rep="Unavailable")
        + "</div><p>Positive reductions favor flexible sourcing. Difference bounds use the available "
        "primal objectives and dual bounds for the two minimization problems.</p></html>",
        encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--time-limit", type=float, default=15)
    parser.add_argument("--mip-gap", type=float, default=.005)
    parser.add_argument("--output", type=Path, help="New or empty directory (default: timestamped runs/ directory)")
    parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="normal")
    args = parser.parse_args()
    try:
        config = SolverConfig(args.time_limit, args.mip_gap)
        base = make_case(args.seed)
    except ValueError as exc:
        parser.error(str(exc))
    output = args.output
    if output is None:
        output = Path("runs") / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        parser.error(f"output must be a new or empty directory: {output}")
    output.mkdir(parents=True, exist_ok=True)

    scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
    manifest = run_manifest(args.seed, base.shape, scenarios, config, complete=False)
    write_json(output / "manifest.json", manifest)
    rows, details, differences = [], [], []
    complete = True
    for name in scenarios:
        case = scenario(base, name)
        directory = output / name
        directory.mkdir()
        write_json(directory / "case.json", case.to_dict())
        scenario_rows, outcomes = {}, {}
        for label, restricted in POLICIES.items():
            export = directory / label
            export.mkdir()
            row = dict.fromkeys(KPI_COLUMNS)
            rejected_candidate = None
            try:
                plan = solve(case, incumbent_only=restricted, time_limit=config.time_limit,
                             mip_gap=config.mip_rel_gap)
            except NoFeasiblePlan as exc:
                outcome = exc.diagnostics
                rejected_candidate = exc.detail or None
                complete = False
                print(name, label, outcome.status, outcome.termination_reason, flush=True)
            except (InvalidInput, UnsupportedNumericalScale, ModelConstructionError, SolverExecutionError) as exc:
                outcome = failed_diagnostics(config, exc.status, str(exc))
                complete = False
                print(name, label, outcome.status, outcome.solver_message, flush=True)
            else:
                outcome = plan.diagnostics
                row.update(metrics(case, plan))
                write_schedule(export, case, plan)
                p_count, _, _, t_count = case.shape
                used_hours = (plan.shipments * case.hours[:, None, :, None]).sum(axis=(1, 2))
                for p in range(p_count):
                    for t in range(t_count):
                        details.append(dict(scenario=name, plan=label, plant=p+1, week=t+1,
                                            used_hours=used_hours[p, t], available_hours=case.capacity[p, t]))
                print(name, label, outcome.status, f"cost={row['total_cost']:,.0f}",
                      f"service={row['service_rate']:.2%}", flush=True)
            diagnostics = asdict(outcome)
            write_json(export / "solver.json", {**diagnostics, "rejected_candidate": rejected_candidate})
            row.update({
                "solver_status": outcome.status, "mip_gap": outcome.relative_gap,
                "raw_solver_status": outcome.raw_status, "termination_reason": outcome.termination_reason,
                "primal_objective": outcome.primal_objective, "dual_bound": outcome.dual_bound,
                "absolute_gap": outcome.absolute_gap, "relative_gap": outcome.relative_gap,
                "execution_seconds": outcome.execution_seconds, "node_count": outcome.node_count,
                "solver_version": outcome.solver_version,
                "native_solver_status": outcome.native_status, "reported_primal_objective": outcome.reported_primal_objective,
                "reported_dual_bound": outcome.reported_dual_bound, "dual_unavailable_reason": outcome.dual_unavailable_reason,
                "primal_unavailable_reason": outcome.primal_unavailable_reason,
                "max_solver_sanitization": outcome.max_solver_sanitization,
                "max_witness_adjustment": outcome.max_witness_adjustment,
            })
            rows.append({"scenario": name, "plan": label, **row})
            scenario_rows[label] = row
            outcomes[label] = outcome
        differences.append(comparison(name, scenario_rows, outcomes))
    summary = pd.DataFrame(rows)
    comparisons = pd.DataFrame(differences)
    summary.to_csv(output / "summary.csv", index=False)
    comparisons.to_csv(output / "comparisons.csv", index=False)
    pd.DataFrame(details, columns=CAPACITY_COLUMNS).to_csv(output / "capacity.csv", index=False)
    write_report(output / "report.html", summary, comparisons)
    write_json(output / "manifest.json", {**manifest, "complete": True, "all_plans_feasible": complete})
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
