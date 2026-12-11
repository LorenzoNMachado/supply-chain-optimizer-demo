
"""Bounded exact-event optimization for the industrial G1-7 research case."""

import argparse
from collections import Counter
from dataclasses import asdict
from fractions import Fraction as Q
from functools import lru_cache
from itertools import permutations, product
import hashlib
import json
from math import ceil
from pathlib import Path
from random import Random
from time import perf_counter

from beverage_check import read_case
from construct_g17 import BOOK, resource_schedule
from fresh_acquire import sha256, write_json
from timed_witness import StageEvent, verify_timed

STUDY = Path(__file__).resolve().parent.parent
LOCK = json.loads((STUDY / "013-b/search-lock.json").read_bytes())


def event_from_row(row):
    return StageEvent(**(row | {k: Q(row[k]) for k in ("start", "end", "volume")}))


def load_baseline(case, path):
    payload = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(payload).hexdigest() != LOCK["baseline_witness_sha256_lf"]:
        raise ValueError("Heuristic witness identity differs from the search lock")
    saved = json.loads(payload)
    if saved["case"] != LOCK["case"] or saved["source_workbook_sha256"] != LOCK["workbook_sha256"]:
        raise ValueError("Heuristic case identity differs from the search lock")
    events = [event_from_row(row) for row in saved["events"]]
    opening = {(r["stage"], r["line"], r["week"]): (r["product"], r["last_clean"]) for r in saved["opening"]}
    if len(opening) != len(saved["opening"]):
        raise ValueError("Duplicate openings in comparator")
    report = verify_timed(events, case, opening)
    if report != saved["verification"] or report["state"] != "valid_in_declared_scope":
        raise ValueError("Frozen comparator failed exact independent verification")
    indicators = summarize(case, events, report)
    if (indicators["objective"], indicators["due_liters"], indicators["lots"], len(events),
            indicators["paired_changeovers"], indicators["cleanings"]) != ("78", "2700948", 250, 594, 16, 62):
        raise ValueError("Frozen comparator totals disagree")
    return events, opening, report


def lot_data(case, week):
    result = []
    for p, (ratio, lower, upper, *_) in enumerate(case["properties"]):
        volume = Q(ratio) * Q(case["quantities"][p][week - 1])
        n = ceil(volume / Q(upper))
        size = volume / n if n else Q(0)
        if n and size < lower:
            raise ValueError("Frozen equal-sized-lot family cannot fulfill due demand")
        result.append((n, size))
    return tuple(result)


def best_paths(case, limits=LOCK):
    """Return an exact-event restricted incumbent, with explicit budget accounting."""
    start = perf_counter()
    deadline = start + limits["wall_seconds"]
    rng = Random(limits["seed"])
    allocation_counts, sequences = [], 0
    rates = tuple(map(Q, case["rates"]))
    if case["lines"] != 2:
        raise ValueError("This restricted optimizer compares exactly two modeled resource pairs")
    choices = {week: lot_data(case, week) for week in range(1, case["periods"] + 1)}
    opening = tuple(case["opening_products"][1, m] for m in (1, 2))
    if any(case["opening_products"][2, m] != opening[m-1] for m in (1, 2)):
        raise ValueError("Restricted grouped search requires matched paired opening setups")

    @lru_cache(maxsize=4096)
    def line_options(week, line, origin, counts):
        nonlocal sequences
        amounts = choices[week]
        batches = [(p, amounts[p][1]) for p, n in enumerate(counts) for _ in range(n)]
        horizon = case["capacities"][line - 1][week - 1]
        active = sorted({p for p, _ in batches})
        if not active:
            return [(origin, Q(0), Q(0), ())]
        results = {}
        for order in permutations(active):
            if perf_counter() >= deadline:
                raise TimeoutError()
            events, finish = resource_schedule(case, week, line, batches, [origin, origin], order)
            sequences += 1
            end = max(e.end for e in events)
            cleans = Counter(e.stage for e in events if e.kind == "clean")
            if end > horizon or any(cleans[s] - 1 > case["max_temporal_slots"][s-1][line-1][week-1] for s in (1, 2)):
                continue
            sequence = (origin, *order)
            weight = (sum(Q(case["change_weights"][a][b]) for a, b in zip(sequence, sequence[1:]))
                      + sum(cleans.values()) * Q(case["clean_weight"]))
            candidate = (weight, end, tuple(events))
            prior = results.get(finish[0])
            if prior is None or candidate[:2] < prior[:2]:
                results[finish[0]] = candidate
        return [(p, *value) for p, value in sorted(results.items())]

    # Keep the previous paired product state and its least-cost verified-search prefix.
    # Resource schedules are checked by a separate verifier only after a complete path.
    paths = {opening: (Q(0), Q(0), (), {})}
    candidate_complete = None
    status = "restricted_search_completed"
    try:
        for week, sizes in choices.items():
            totals = tuple(n for n, _ in sizes)
            volumes = tuple(v for _, v in sizes)
            universe = {tuple(round(n * rates[0] / sum(rates)) for n in totals)}
            for _ in range(limits["assignment_draws_per_week"]):
                universe.add(tuple(rng.randrange(n+1) for n in totals))
            options = []
            for counts in sorted(universe):
                rest = tuple(n - k for n, k in zip(totals, counts, strict=True))
                allocation = (counts, rest)
                processing = tuple(sum(k * v / rate for k, v in zip(side, volumes, strict=True))
                                   for side, rate in zip(allocation, rates, strict=True))
                if any(
                    any(n and (m + 1 not in case["eligible_pairs"][p]
                               or n > case["max_slots"][m][week-1]) for p, n in enumerate(side))
                    or processing[m] > case["capacities"][m][week-1]
                    or sum(side) * case["prep_minutes"] > case["capacities"][m][week-1]
                    for m, side in enumerate(allocation)
                ):
                    continue
                options.append((allocation, processing))
            allocation_counts.append({"week": week, "unique_sample": len(universe), "capacity_screened": len(options)})
            advanced = {}
            for origins, (spent, peak, previous, previous_openings) in sorted(paths.items()):
                def rank(option):
                    allocation, processing = option
                    blocks = sum(sum(n > 0 for n in row) - int(row[origins[m]] > 0)
                                 for m, row in enumerate(allocation))
                    return blocks, max(processing), allocation

                for allocation, _ in sorted(options, key=rank)[:limits["beam_per_opening_line"]]:
                    candidates = tuple(line_options(week, m+1, origins[m], side)
                                       for m, side in enumerate(allocation))
                    for one, two in product(*candidates):
                        end1, weight1, clock1, ev1 = one
                        end2, weight2, clock2, ev2 = two
                        end_state = end1, end2
                        key = spent + weight1 + weight2, max(peak, clock1, clock2)
                        old = advanced.get(end_state)
                        if old is not None and old[:2] <= key:
                            continue
                        starts = {(s, m, week): (origins[m-1], None)
                                  for m, ev in ((1, ev1), (2, ev2)) if ev for s in (1, 2)}
                        advanced[end_state] = (*key, previous + ev1 + ev2, previous_openings | starts)
                        if week == case["periods"] and (candidate_complete is None or key < candidate_complete[:2]):
                            candidate_complete = advanced[end_state]
            paths = dict(sorted(advanced.items(), key=lambda item: (item[1][:2], item[0]))[:limits["retained_paths"]])
            if not paths:
                status = "restricted_search_no_complete_path"
                break
    except TimeoutError:
        status = "restricted_search_time_limit"
    return candidate_complete, {
        "status": status, "runtime_seconds": round(perf_counter() - start, 3),
        "sequences_timed": sequences, "candidate_allocations": allocation_counts,
        "valid_global_bound": None, "global_gap": None,
        "bound_reason": "Pruned assignment, grouped order and timing restriction preclude a global certificate",
    }


def summarize(case, events, report):
    resources = []
    for name, finish in sorted(report["resource_ends_min"].items()):
        stage, line, week = map(int, name.split("/"))
        occupied = [e for e in events if (e.stage, e.line, e.week) == (stage, line, week)]
        duration = {kind: sum((e.end-e.start for e in occupied if e.kind == kind), Q(0))
                    for kind in ("run", "clean", "changeover")}
        elapsed = Q(finish)
        capacity = Q(case["capacities"][line-1][week-1])
        resources.append({
            "stage": stage, "pair": line, "week": week, "processing_min": str(duration["run"]),
            "cleaning_min": str(duration["clean"]), "setup_min": str(duration["changeover"]),
            "waiting_inside_makespan_min": str(elapsed - sum(duration.values())),
            "makespan_min": finish, "calendar_capacity_min": str(capacity),
            "productive_utilization": float(duration["run"] / capacity),
        })
    ledger = report["ledger"]
    due = sum(Q(r["demand_packs"]) * Q(case["properties"][r["product"]][0]) for r in ledger)
    weeks = []
    for week in range(1, case["periods"]+1):
        rows = [r for r in ledger if r["week"] == week]
        weeks.append({"week": week, "due_packs": str(sum(Q(r["demand_packs"]) for r in rows)),
                      "finished_liters": str(sum(Q(r["filled_liters"]) for r in rows)),
                      "ending_stock_packs": str(sum(Q(r["stock_packs"]) for r in rows)),
                      "ending_backlog_packs": str(sum(Q(r["backlog_packs"]) for r in rows))})
    result = {
        "objective": str(sum(map(Q, report["objective_weights"].values()))),
        "objective_components": report["objective_weights"], "due_liters": str(due),
        "lots": sum(e.stage == 2 and e.kind == "run" for e in events),
        "events": len(events), "paired_changeovers": sum(e.stage == 1 and e.kind == "changeover" for e in events),
        "cleanings": sum(e.kind == "clean" for e in events),
        "maximum_completion_min": float(max((Q(r["makespan_min"]) for r in resources), default=Q(0))),
        "resources": resources, "weekly": weeks,
    }
    for key in ("processing_min", "cleaning_min", "setup_min", "waiting_inside_makespan_min"):
        result[key] = str(sum(Q(r[key]) for r in resources))
    cap = sum(Q(r["calendar_capacity_min"]) for r in resources)
    result["productive_utilization_all_stage_minutes"] = float(Q(result["processing_min"]) / cap)
    return result


def run(case, comparator, limits=LOCK):
    baseline_events, baseline_open, baseline_report = comparator
    start = summarize(case, baseline_events, baseline_report)
    chosen_events, chosen_open, chosen_report = baseline_events, baseline_open, baseline_report
    proposed, diagnostics = best_paths(case, limits)
    selection = "verified_heuristic"
    diagnostics["verified_candidate_objective"] = None
    if proposed:
        objective, _, events, opening = proposed
        observed = verify_timed(events, case, opening)
        if observed["state"] != "valid_in_declared_scope" or observed["backlog_product_weeks"]:
            raise ValueError(f"Restricted candidate failed verifier: {observed['violations']}")
        actual = sum(map(Q, observed["objective_weights"].values()))
        if actual != objective:
            raise ValueError("Verifier and search disagree on objective accounting")
        diagnostics["verified_candidate_objective"] = str(actual)
        if (actual, max(map(Q, observed["resource_ends_min"].values()))) < (
                Q(start["objective"]), max(map(Q, baseline_report["resource_ends_min"].values()))):
            chosen_events, chosen_open, chosen_report, selection = events, opening, observed, "restricted_incumbent"
    result = summarize(case, chosen_events, chosen_report)
    return {
        "evidence_domain": "BR-BEVERAGE-G1-7", "case": LOCK["case"],
        "source_workbook_sha256": LOCK["workbook_sha256"], "baseline_sha256_lf": LOCK["baseline_witness_sha256_lf"],
        "baseline": start, "optimized": result, "selection": selection, "search": diagnostics,
        "relative_objective_reduction": float((Q(start["objective"]) - Q(result["objective"])) / Q(start["objective"])),
        "verification": chosen_report,
        "opening": [{"stage": s, "line": m, "week": t, "product": p, "last_clean": h}
                    for (s, m, t), (p, h) in sorted(chosen_open.items())],
        "optimized_events": [asdict(e) | {k: str(getattr(e, k)) for k in ("start", "end", "volume")}
                             for e in chosen_events],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", type=Path, help="Recheck a previously written optimized witness")
    args = parser.parse_args()
    if bool(args.output) == bool(args.verify):
        parser.error("Choose output or verify")
    if sha256(BOOK) != LOCK["workbook_sha256"]:
        raise ValueError("Pinned G1 workbook required")
    case = read_case(BOOK)
    case["opening_products"] = {(s, m): 0 for s in (1, 2) for m in (1, 2)}
    case["eligible_pairs"] = {p: [1, 2] for p in range(len(case["properties"]))}
    baseline = load_baseline(case, STUDY / "013-a/g17-witness.json")
    if args.verify:
        saved = json.loads(args.verify.read_bytes())
        opening_rows = saved["opening"]
        opening = {(r["stage"], r["line"], r["week"]): (r["product"], r["last_clean"]) for r in opening_rows}
        events = [event_from_row(r) for r in saved["optimized_events"]]
        report = verify_timed(events, case, opening)
        if (len(opening) != len(opening_rows) or report["state"] != "valid_in_declared_scope"
                or report != saved["verification"] or summarize(case, events, report) != saved["optimized"]
                or summarize(case, baseline[0], baseline[2]) != saved["baseline"]):
            raise ValueError("Independent replay of submitted evidence failed")
        print("Optimized and heuristic witnesses independently verified.")
        return
    result = run(case, baseline)
    write_json(args.output, result)
    print(result["selection"], result["baseline"]["objective"], result["optimized"]["objective"], result["search"])


if __name__ == "__main__":
    main()
