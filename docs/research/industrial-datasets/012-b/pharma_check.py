
"""Reconcile 50 reference weeks with the longer anonymized due series."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from fractions import Fraction as F
from math import ceil, floor
from pathlib import Path

import openpyxl

from fresh_acquire import ROOT, sha256, write_json

BOOK = ROOT / "runs" / "012-a" / "raw" / "pharma_v5" / "data.xlsx"
EXPECTED = "dd5ecd947dcfc26ebd2d82716879d600a10d99e04166c18174c33976cc60f5d2"


def source_tables():
    workbook = openpyxl.load_workbook(BOOK, read_only=True, data_only=True)
    result = {}
    for sheet in workbook:
        header, *rows = sheet.values
        result[sheet.title] = [dict(zip(header, row, strict=True)) for row in rows]
    workbook.close()
    return result


def earliest_due_witness(due, run_time, setups, lower, upper, cap):
    """Bounded non-optimizing fixed rule: reserve setup on every production run."""
    remaining = {p: sum(series) for p, series in due.items()}
    produced = dict.fromkeys(due, 0)
    actions = []
    for t in range(len(next(iter(due.values())))):
        available = cap
        next_deadlines = {}
        for p, quantities in due.items():
            total = 0
            for j, demand in enumerate(quantities):
                total += demand
                if total > produced[p]:
                    next_deadlines[p] = j
                    break
        for p in sorted(next_deadlines, key=lambda key: (next_deadlines[key], key)):
            min_qty = ceil(lower[p] / run_time[p])
            limit = available - setups[p]
            if upper[p] is not None:
                limit = min(limit, upper[p])
            max_qty = floor(limit / run_time[p])
            if max_qty < min_qty:
                continue
            qty = min(max_qty, max(min_qty, remaining[p]))
            actions.append((t, p, qty))
            produced[p] += qty
            remaining[p] -= qty
            available -= setups[p] + run_time[p] * qty
    return actions


def verify_witness(actions, due, runtime, setup, minimum, maximum, capacity):
    last = len(next(iter(due.values())))
    time = [F(0)] * last
    produced = defaultdict(int)
    rejects = []
    for t, p, q in actions:
        if type(t) is not int or not 0 <= t < last or p not in due or type(q) is not int or q <= 0:
            rejects.append("identity_quantity_or_eligibility")
            continue
        run = runtime[p] * q
        if run < minimum[p] or (maximum[p] is not None and run > maximum[p]):
            rejects.append("run_length")
        time[t] += run + setup[p]
        produced[t, p] += q
    if max(time) > capacity:
        rejects.append("capacity")
    inventory = {}
    backlog_buckets = 0
    for p, quantities in due.items():
        net = 0
        for t, quantity in enumerate(quantities):
            net += produced[t, p] - quantity
            backlog_buckets += net < 0
        inventory[p] = net
        if net < 0:
            rejects.append("terminal_backlog")
    return {"runs": len(actions), "max_week_load_day_equiv": float(max(time)), "backlog_product_weeks": backlog_buckets,
            "terminal_net_stock_units": sum(inventory.values()), "violations": sorted(set(rejects)),
            "bounded_witness_valid": not rejects}


def reconciliation(tables):
    cases = {}
    for problem in tables["ProblemInstance"]:
        case = problem["probleminstanceid"]
        if not case.startswith("MODEL"):
            continue
        data = {key: [row for row in rows if row["probleminstanceid"] == case] for key, rows in tables.items()}
        machine, = data["Capacity"]
        start = problem["planningstartdate"]
        finish = machine["validitydateto"]
        horizon = (finish - start).days // 7 + 1
        if (horizon, problem["planningbuckets"], machine["validitydatefrom"]) != (50, "1 WEEK", start):
            raise ValueError("Capacity period differs from the source-defined weekly window")
        qty = {r["materialid"]: [0] * horizon for r in data["Material"]}
        header = {r["materialid"]: r for r in data["BOMHeader"]}
        if set(qty) != set(header) or any(r["machineid"] != machine["machineid"] for r in header.values()):
            raise ValueError("Product eligibility differs from declared single machine")
        if any(r["validitydatefrom"] != start or r["validitydateto"] != finish for r in header.values()):
            raise ValueError("BOM does not cover all reference weeks")
        early, late = [], []
        seen = set()
        for row in data["Demand"]:
            product, day, value = row["materialid"], row["deliverydate"], row["quantity"]
            if (product, day) in seen or product not in qty or value < 0 or value != int(value):
                raise ValueError("Unexpected duplicate, ineligible or invalid demand")
            seen.add((product, day))
            if day < start:
                early.append(int(value))
            elif day > finish:
                late.append(int(value))
            else:
                if day.weekday() != 3:
                    raise ValueError("Expected Thursday due dates in the released demand snapshot")
                qty[product][(day - start).days // 7] = int(value)
        offsets = {(p, start + timedelta(days=3, weeks=t)) for p in qty for t in range(horizon)}
        if not offsets <= seen:
            raise ValueError("Reference week missing a due quantity")
        capacities = F(str(machine["capacity"])) / horizon
        runtime = {p: F(str(r["productiontime"])) for p, r in header.items()}
        lower = {p: F(str(r["lotsizemin"])) for p, r in header.items()}
        upper = {p: None if r["lotsizemax"] is None else F(str(r["lotsizemax"])) for p, r in header.items()}
        if any(r["batchsizefix"] is not None or r["leadtime"] != 0 for r in header.values()):
            raise ValueError("Witness scope requires unbatched production and zero modeled lead time")
        setup = defaultdict(list)
        setup_cost = defaultdict(list)
        for r in data["SetupMatrix"]:
            if (r["machineid"], r["validitydatefrom"], r["validitydateto"]) != (machine["machineid"], start, finish):
                raise ValueError("Setup rates do not cover the reference machine and horizon")
            setup[r["materialidfrom"]].append(F(str(r["setuptime"])))
            setup_cost[r["materialidfrom"]].append(F(str(r["setupcost"])))
        setup = {p: sum(terms) / len(terms) for p, terms in setup.items()}
        setup_cost = {p: sum(terms) / len(terms) for p, terms in setup_cost.items()}
        actions = earliest_due_witness(qty, runtime, setup, lower, upper, capacities)
        variants = {"zero_opening": verify_witness(actions, qty, runtime, setup, lower, upper, capacities)}
        backlog_case = {p: list(values) for p, values in qty.items()}
        for row in data["Demand"]:
            if row["deliverydate"] < start:
                backlog_case[row["materialid"]][0] += int(row["quantity"])
        actions = earliest_due_witness(backlog_case, runtime, setup, lower, upper, capacities)
        variants["prewindow_due_as_opening_backlog_sensitivity"] = verify_witness(
            actions, backlog_case, runtime, setup, lower, upper, capacities)
        cases[case] = {
            "products": len(qty), "eligible_machine": machine["machineid"], "periods": horizon,
            "starts": start.date().isoformat(), "end_validity": finish.date().isoformat(),
            "matched_rows": len(qty) * horizon, "before_rows": len(early), "before_units": sum(early),
            "after_rows": len(late), "after_positive": sum(q > 0 for q in late), "after_units": sum(late),
            "dated_demand_rows": len(data["Demand"]), "in_window_units": sum(sum(v) for v in qty.values()),
            "cap_working_day_equiv_per_week": float(capacities),
            "processing_only_max_due_week": float(max(sum(runtime[p] * qty[p][t] for p in qty)
                                                       for t in range(horizon))),
            "mean_setup_time_range_day_equiv": [float(min(setup.values())), float(max(setup.values()))],
            "mean_setup_cost_range_native": [float(min(setup_cost.values())), float(max(setup_cost.values()))],
            "model_opening_assumption_checks": variants,
        }
    return {"workbook_sha256": EXPECTED, "sheets": list(tables), "cases": cases}


def companion_crosscheck(path, demand):
    from pyxlsb import open_workbook

    expected = "6a1897a868f02331058f69449b46b13323ed385ae236dbe7804951d7ce7653ba"
    if sha256(path) != expected:
        raise ValueError("Expected pinned KIT companion workbook")
    keys = ("probleminstanceid", "simulationinstanceid", "materialid", "deliverydate", "quantity")
    source = {tuple(row[key] for key in keys) for row in demand if row["probleminstanceid"].startswith("MODEL")}
    mirror = set()
    with open_workbook(str(path)) as book, book.get_sheet("Demand") as sheet:
        rows = iter(sheet.rows(sparse=True))
        next(rows)
        for row in rows:
            case, instance, product, day, value = (cell.v for cell in row[:5])
            if case.startswith("MODEL") and instance == "SIM001":
                mirror.add((case, instance, product, datetime(1899, 12, 30) + timedelta(days=day), value))
    return {"sha256": expected, "source_single_level_rows": len(source), "companion_rows": len(mirror),
            "exact_match": source == mirror, "in_both": len(source & mirror)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--companion", type=Path)
    args = parser.parse_args()
    if sha256(BOOK) != EXPECTED:
        raise ValueError("Expected pinned combined Mendeley workbook")
    tables = source_tables()
    result = reconciliation(tables)
    if args.companion:
        result["author_companion_crosscheck"] = companion_crosscheck(args.companion, tables["Demand"])
    write_json(args.output, result)
    for name, case in result["cases"].items():
        print(name, case["matched_rows"], case["before_units"], case["after_positive"],
              case["model_opening_assumption_checks"])
