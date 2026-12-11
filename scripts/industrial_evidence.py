"""Read-only G1–7 audit, reconstructing indicators and preparing a public projection."""

from collections import Counter, defaultdict
from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path
import sys

STUDY = Path(__file__).resolve().parents[1] / "docs/research/industrial-datasets"
SOURCE_SHA = "8f06954c2c88850041888cc0eb97ee25b8116661a0b7f3fe78c68c37d6fdb009"
BASELINE_SHA = "55c44bfce7a6d3fe3a2748be6d785c8c85ec3640af918e0e5c0d81b1d41420fe"
RESULT_SHA = "764cd9eb7805df3a02052cedfd89cf0dc737cedbc825e9920a636448d5d83dfe"
LOCK_SHA = "83c5b6ce611520685494fdf543c876992b033cc3399ddca2567c8819a9082159"
REVISION = "9142e5374e335e1b5d2de7f61e7b0d17657138e8"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned(path, digest, *, text=True):
    payload = path.read_bytes()
    if text:
        payload = payload.replace(b"\r\n", b"\n")
    require(sha256(payload).hexdigest() == digest, f"Frozen digest mismatch: {path.name}")
    return payload


def summarize(case, events, opening):
    """Aggregate exact intervals and completed lots over the full stage calendar."""
    tracks, completed = defaultdict(list), defaultdict(Q)
    for e in events:
        tracks[e.stage, e.line, e.week].append(e)
        if e.kind == "run" and e.stage == 2:
            completed[e.product, e.week] += e.volume
    resources, weekly, ledger = [], [], []
    weights = dict(holding=Q(0), backlog=Q(0), changeovers=Q(0), full_cleanings_including_opening=Q(0))
    for stage in (1, 2):
        for pair, calendar in enumerate(case["capacities"], 1):
            for week, capacity in enumerate(calendar, 1):
                track = sorted(tracks[stage, pair, week], key=lambda e: e.start)
                product = opening[stage, pair, week][0] if track else None
                minutes = dict(run=Q(0), clean=Q(0), changeover=Q(0))
                for e in track:
                    minutes[e.kind] += e.end - e.start
                    if e.kind == "clean":
                        weights["full_cleanings_including_opening"] += Q(case["clean_weight"])
                    if e.kind == "changeover":
                        if stage == 1:
                            weights["changeovers"] += Q(case["change_weights"][product][e.product])
                        product = e.product
                elapsed = max((e.end for e in track), default=Q(0))
                available = Q(capacity)
                resources.append(dict(stage=stage, pair=pair, week=week, processing_min=str(minutes["run"]),
                    cleaning_min=str(minutes["clean"]), setup_min=str(minutes["changeover"]),
                    waiting_inside_makespan_min=str(elapsed - sum(minutes.values())), makespan_min=str(elapsed),
                    calendar_capacity_min=str(available),
                    productive_utilization=float(minutes["run"] / available) if available else None))
    due, net = Q(0), defaultdict(Q)
    for week in range(1, case["periods"] + 1):
        row = dict(due_packs=Q(0), due_liters=Q(0), finished_liters=Q(0),
                   ending_stock_packs=Q(0), ending_backlog_packs=Q(0))
        for p, demands in enumerate(case["quantities"]):
            ratio, _, _, holding, backlog = case["properties"][p]
            packs = Q(demands[week - 1])
            produced = completed[p, week]
            need = packs * Q(ratio)
            net[p] += produced / Q(ratio) - packs
            stock, shortage = max(Q(0), net[p]), max(Q(0), -net[p])
            weights["holding"] += stock * Q(holding)
            weights["backlog"] += shortage * Q(backlog)
            due += need
            for name, value in zip(row, (packs, need, produced, stock, shortage), strict=True):
                row[name] += value
            ledger.append(dict(week=week, product=p, due_liters=str(need), finished_liters=str(produced),
                               ending_stock_packs=str(stock), ending_backlog_packs=str(shortage)))
        weekly.append({"week": week, **{k: str(v) for k, v in row.items()}})

    counts = Counter((e.kind, e.stage) for e in events)
    summary = dict(objective=str(sum(weights.values())), objective_components={k: str(v) for k, v in weights.items()},
                   due_liters=str(due), lots=counts["run", 2], events=len(events),
                   paired_changeovers=counts["changeover", 1], cleanings=counts["clean", 1] + counts["clean", 2],
                   maximum_completion_min=float(max(Q(r["makespan_min"]) for r in resources)),
                   resources=resources, weekly=weekly)
    for field in ("processing_min", "setup_min", "cleaning_min", "waiting_inside_makespan_min"):
        summary[field] = str(sum(Q(r[field]) for r in resources))
    capacity = sum(Q(r["calendar_capacity_min"]) for r in resources)
    summary["productive_utilization_all_stage_minutes"] = float(Q(summary["processing_min"]) / capacity)
    return summary, ledger, str(capacity)


def reconcile_saved(result, summaries, lock):
    require(result["case"] == lock["case"] == "G1-7" and result["evidence_domain"] == "BR-BEVERAGE-G1-7"
            and result["source_workbook_sha256"] == SOURCE_SHA and result["baseline_sha256_lf"] == BASELINE_SHA,
            "Industrial evidence identity does not reconcile")
    for side, (summary, ledger, _) in summaries.items():
        comparison = summary | {"weekly": [{k: v for k, v in r.items() if k != "due_liters"} for r in summary["weekly"]]}
        require(result[side] == comparison, f"Derived {side} indicators do not reconcile")
        require(all(r["ending_stock_packs"] == r["ending_backlog_packs"] == "0" for r in ledger),
                "Unexpected stock or backlog at a weekly boundary")
    baseline, improved = (summaries[side][0] for side in ("baseline", "optimized"))
    relative = (Q(baseline["objective"]) - Q(improved["objective"])) / Q(baseline["objective"])
    require(result["relative_objective_reduction"] == float(relative), "Objective improvement differs from witnesses")
    require((baseline["due_liters"], improved["due_liters"], baseline["lots"], improved["lots"]) ==
            ("2700948", "2700948", 250, 250), "Frozen workload differs")
    search = result["search"]
    rows = search["candidate_allocations"]
    require(result["selection"] == "restricted_incumbent" and search["status"] == "restricted_search_completed"
            and search["valid_global_bound"] is None and search["global_gap"] is None
            and search["verified_candidate_objective"] == improved["objective"]
            and search["bound_reason"] == "Pruned assignment, grouped order and timing restriction preclude a global certificate"
            and 0 <= search["runtime_seconds"] <= lock["wall_seconds"] and search["sequences_timed"] > 0
            and [r["week"] for r in rows] == [1, 2, 3, 4]
            and all(0 < r["capacity_screened"] <= r["unique_sample"] <= lock["assignment_draws_per_week"] + 1
                    for r in rows), "Restricted search evidence is incompatible with the lock")
    return float(relative), float(Q(baseline["paired_changeovers"] - improved["paired_changeovers"],
                                   baseline["paired_changeovers"]))


def check_restricted(case, events):
    """Verify the incumbent's observable search-family restrictions."""
    seen, bounds = defaultdict(list), defaultdict(list)
    prep = {e.lot: e for e in events if e.stage == 1 and e.kind == "run"}
    for e in sorted((e for e in events if e.stage == 2 and e.kind == "run"), key=lambda e: e.start):
        seen[e.week, e.line].append(e.product)
        bounds[e.product, e.week].append(e.volume)
        require(prep[e.lot].end == e.start, "Restricted trace does not use just-in-time preparation")
    for sequence in seen.values():
        require(sum(i == 0 or v != sequence[i-1] for i, v in enumerate(sequence)) == len(set(sequence)),
                "Restricted trace contains a split flavor block")
    from math import ceil
    for p, demand in enumerate(case["quantities"]):
        ratio, _, size, *_ = case["properties"][p]
        for week, packs in enumerate(demand, 1):
            volume = Q(ratio) * Q(packs)
            count = ceil(volume / Q(size))
            require(bounds[p, week] == ([volume / count] * count if count else []),
                    "Restricted lot counts or quantities differ")


def audit(book):
    """Replay both frozen witnesses without importing or invoking the optimizer."""
    sys.path.insert(0, str(STUDY / "012-b"))
    from beverage_check import PRODUCTS, read_case
    from timed_witness import StageEvent, verify_timed

    pinned(book, SOURCE_SHA, text=False)
    lock = json.loads(pinned(STUDY / "013-b/search-lock.json", LOCK_SHA))
    baseline = json.loads(pinned(STUDY / "013-a/g17-witness.json", BASELINE_SHA))
    result = json.loads(pinned(STUDY / "013-b/g17-optimization.json", RESULT_SHA))
    require(baseline["case"] == "G1-7" and baseline["source_workbook_sha256"] == SOURCE_SHA
            and lock["baseline_witness_sha256_lf"] == BASELINE_SHA and lock["workbook_sha256"] == SOURCE_SHA,
            "Frozen baseline identity is inconsistent")
    case = read_case(book)
    case["opening_products"] = {(s, m): 0 for s in (1, 2) for m in (1, 2)}
    case["eligible_pairs"] = {p: [1, 2] for p in range(len(PRODUCTS))}
    summaries, timelines = {}, {}
    for side, item, event_key in (("baseline", baseline, "events"), ("optimized", result, "optimized_events")):
        events = [StageEvent(**(r | {k: Q(r[k]) for k in ("start", "end", "volume")})) for r in item[event_key]]
        opening = {(r["stage"], r["line"], r["week"]): (r["product"], r["last_clean"]) for r in item["opening"]}
        physical = verify_timed(events, case, opening)
        require(len(opening) == len(item["opening"]) and physical["state"] == "valid_in_declared_scope"
                and physical == item["verification"], f"Exact physical replay failed: {side}")
        summaries[side] = summarize(case, events, opening)
        if side == "optimized":
            check_restricted(case, events)
        lots = {e.lot: i for i, e in enumerate(sorted((x for x in events if x.stage == 1 and x.kind == "run"),
                                                     key=lambda x: (x.week, x.line, x.start)), 1)}
        timelines[side] = [[e.week, e.line, e.stage, e.kind, e.product, lots.get(e.lot),
                            str(e.start), str(e.end), str(e.volume)] for e in sorted(
                                events, key=lambda x: (x.week, x.line, x.stage, x.start))]
    relative, changeovers = reconcile_saved(result, summaries, lock)
    return dict(schema=1, domain="BR-BEVERAGE-G1-7", case="G1-7", workbook_sha256=SOURCE_SHA,
                data_version="10.17632/j2x3gbskfw.1", source_revision=REVISION, products=list(PRODUCTS),
                resource_calendar_minutes=summaries["baseline"][2], objective_reduction=relative,
                changeover_reduction=changeovers, restrictions=lock["distance_from_full_model"],
                plans={s: dict(summary=v[0], ledger=v[1], events=timelines[s]) for s, v in summaries.items()})
