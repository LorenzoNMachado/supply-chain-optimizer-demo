
"""Paired scheduled-event and end-to-end sealed-origin checks without external data."""

from datetime import date, timedelta
from fractions import Fraction as Q
from pathlib import Path
import tempfile
from time import perf_counter
import unittest

import numpy as np
import polars as pl

from g17_optimizer import best_paths, run, summarize
from locked_scoring import MODELS
from official_retail import DAYS, FIRST, Predictor, day_features, evaluate_window, validate_checkpoint_index
from retail_ledger import check_predictions, check_outcomes, eval_origin, observations, rebuild_calibrated, store_bundle
from timed_witness import verify_timed


def g17_shape():
    properties = [[Q("2.4"), Q(5), Q(25), Q(10), Q(100)] for _ in range(2)]
    return {"properties": properties, "lines": 2, "periods": 2,
            "quantities": [[10, 4], [4, 12]], "rates": [3, 2], "capacities": [[60, 60], [60, 60]],
            "max_slots": [[10, 10], [10, 10]], "max_temporal_slots": [[[6, 6], [6, 6]]] * 2,
            "prep_minutes": 2, "cleaning_minutes": [3, 4], "cleaning_limits_minutes": [12, 17],
            "opening_products": {(s, m): 0 for s in (1, 2) for m in (1, 2)},
            "eligible_pairs": {0: [1, 2], 1: [1, 2]}, "setups": [[[0, 2], [3, 0]]] * 2,
            "change_weights": [[0, 1], [1, 0]], "clean_weight": 1}


class IndustrialTests(unittest.TestCase):
    def test_search_witness_meets_same_constraints(self):
        case = g17_shape()
        from g17_optimizer import LOCK

        path, status = best_paths(case, LOCK | {"assignment_draws_per_week": 40, "wall_seconds": 10})
        value, _, events, initial = path
        verified = verify_timed(events, case, initial)
        self.assertEqual(verified["state"], "valid_in_declared_scope")
        self.assertFalse(verified["backlog_product_weeks"])
        self.assertEqual(Q(summarize(case, events, verified)["objective"]), value)
        self.assertIsNone(status["global_gap"])
        fallback = run(case, (events, initial, verified), LOCK | {"wall_seconds": 0})
        self.assertEqual(fallback["selection"], "verified_heuristic")
        self.assertEqual(fallback["search"]["status"], "restricted_search_time_limit")

    def test_same_case_verifier_rejects_missing_or_ineligible_event(self):
        case = g17_shape()
        _, _, events, initial = best_paths(case)[0]
        event = next(e for e in events if e.kind == "run")
        missing_fill = [e for e in events if not (e.stage == 2 and e.lot == event.lot)]
        self.assertIn("missing_stage", verify_timed(missing_fill, case, initial)["violations"])
        restricted = case | {"eligible_pairs": {0: [1, 2], 1: [1, 2]} | {event.product: [3-event.line]}}
        self.assertIn("material_or_eligibility", verify_timed(events, restricted, initial)["violations"])


class FakeTree:
    def __init__(self, idx):
        self.idx = idx

    def predict(self, matrix, **_):
        return matrix[:, 6] + self.idx * .05


def fake_predictor(offsets):
    predictor = Predictor.__new__(Predictor)
    predictor.roster = pl.DataFrame({"store_id": [1, 2], "product_id": [1, 1], "city_id": [0, 0],
                                    "first_category_id": [4, 4]})
    predictor.keys = predictor.roster.select("store_id", "product_id").to_numpy()
    predictor.models = {m: [FakeTree(q) for q in range(3)] for m in MODELS[3:]}
    predictor.residuals = {m: [0, .02, .04] for m in MODELS[:3]}
    predictor.offsets = offsets
    start = date(2024, 3, 28)
    predictor.history = pl.DataFrame(
        [(s, 1, start + timedelta(days=i), (i % 9 + s) / 5, i % 3)
         for i in range(90) for s in (1, 2)],
        schema=["store_id", "product_id", "dt", "sale_amount", "stock_hour6_22_cnt"], orient="row"
    ).with_columns(pl.col("stock_hour6_22_cnt").cast(pl.Int32))
    return predictor


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.offsets = {method: [-.04, .06] for method in MODELS}

    def test_interrupted_full_window_recovers_without_releasing_prior_days(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            releases = []
            def release(day):
                self.assertTrue((folder / f"{day.isoformat()}-forecast").is_dir())
                releases.append(day)
                return [(1, 1, float(day.day), 0), (2, 1, .5, 2)]
            def interrupt(marker, day):
                if day == DAYS[2]:
                    raise RuntimeError("simulated loss after seal")
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                evaluate_window(folder, fake_predictor(self.offsets), release, "train", "test",
                                self.offsets, perf_counter(), interrupt)
            self.assertEqual(releases, list(DAYS[:2]))
            result, last = evaluate_window(folder, fake_predictor(self.offsets), release, "train", "test",
                                           self.offsets, perf_counter())
            self.assertEqual(releases, list(DAYS))
            self.assertEqual(result["cohorts"]["all"]["scored"], 14)
            self.assertEqual(len(last), 64)
            for row in result["days"]:
                self.assertEqual(row["cohorts"]["all"]["scored"], 2)
                self.assertEqual(row["issued_all_methods"], 2)
            repeated, _ = evaluate_window(folder, fake_predictor(self.offsets),
                                          lambda _: self.fail("completed release must not recur"), "train",
                                          "test", self.offsets, perf_counter())
            self.assertEqual(repeated, result)

    def test_future_features_rejected_missing_history_uses_common_mask(self):
        p = fake_predictor(self.offsets)
        base = p.forecast(DAYS[0])
        p.install(DAYS[0], observations([(1, 1, 500., 0), (2, 1, None, 1)], p.keys))
        with self.assertRaisesRegex(ValueError, "previous day"):
            day_features(p.history, p.roster, DAYS[0])
        v = p.forecast(DAYS[1])
        self.assertTrue(np.isfinite(base["raw"]).all())
        self.assertTrue(np.isnan(v["raw"][:, 1]).all())
        self.assertGreater(v["raw"][3,0,1], base["raw"][3,0,1])

    def test_malformed_duplicate_and_unexpected_observations(self):
        roster = fake_predictor(self.offsets).keys
        for row in [(1, 1, None, -1), (1, 1, -1, None), (1, 1, float("nan"), None),
                    (1, 1, None, 1.5), (4, 1, 0, 0)]:
            with self.assertRaises(ValueError):
                observations([row], roster)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            observations([(1,1,None,None), (1,1,0,0)], roster)
        seen = observations([(1, 1, None, 0)], roster)
        seen["stock"][0] = 18
        with self.assertRaises(ValueError):
            check_outcomes(seen, roster)

    def test_calibration_alignment_and_rehashed_checkpoint_rejected(self):
        p = fake_predictor(self.offsets)
        a = p.forecast(FIRST)
        a["calibrated"][0, 0, 2] += .1
        with self.assertRaisesRegex(ValueError, "locked offsets"):
            check_predictions(a, p.keys, self.offsets)
        a["calibrated"] = rebuild_calibrated(a["raw"], self.offsets)
        with self.assertRaisesRegex(ValueError, "Keys"):
            check_predictions(a | {"keys": p.keys[::-1]}, p.keys, self.offsets)
        a["raw"] += 1.0
        a["calibrated"] = rebuild_calibrated(a["raw"], self.offsets)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            store_bundle(folder / f"{FIRST.isoformat()}-forecast",
                         {"run":"r", "origin":(FIRST-timedelta(days=1)).isoformat(), "target":FIRST.isoformat(),
                          "parent":"train", "methods":list(MODELS)}, a)
            with self.assertRaisesRegex(ValueError, "causal replay"):
                eval_origin(folder, FIRST, p.keys, self.offsets, "r", "train",
                            p.forecast, lambda _: self.fail("outcomes released before verification"))
            (folder / f"{DAYS[-1].isoformat()}-forecast").mkdir()
            with self.assertRaisesRegex(ValueError, "Nonconsecutive"):
                validate_checkpoint_index(folder, DAYS)


if __name__ == "__main__":
    unittest.main()
