
"""Adversarial tests on actual preparation, prediction, and timestamped witnesses."""

from dataclasses import replace
from datetime import timedelta
from fractions import Fraction as Q
from pathlib import Path
import tempfile
from time import perf_counter
import unittest

import numpy as np
import polars as pl

from final_calibration import apply_shifts, calibrate
from fresh_experiment import prepare, tree_fit
from fresh_features import ATTR, AWARE, DAY, FIRST, SALE, STOCK, TRAIN_LAST, VALID_FIRST
from independent_development import score_independent
from locked_scoring import load_locked_offsets, primary_decision, roster_digest, score_envelopes, MODELS
from test_research import tiny_beverage
from timed_witness import StageEvent, verify_timed


def e(stage, kind, a, b, product=None, lot=None, volume=0, week=1):
    return StageEvent(stage, 1, week, kind, Q(a), Q(b), product, lot, Q(volume))


class TimedAudit(unittest.TestCase):
    def setUp(self):
        self.case = tiny_beverage()
        self.init = {(s, 1, 1): (0, Q(0)) for s in (1, 2)}
        self.prep = e(1, "run", 0, 2, 0, "a", 10)
        self.fill = e(2, "run", 2, 7, 0, "a", 10)

    def test_non_rational_nan_negative_and_zero_length_timestamps_rejected(self):
        for change in ({"start": float("nan")}, {"end": float("inf")}, {"start": Q(-1)}, {"end": Q(2)}):
            report = verify_timed([self.prep, replace(self.fill, **change)], self.case, self.init)
            self.assertIn("invalid_timestamp_or_volume_type", report["violations"])

    def test_missing_duplicated_and_overlapping_events(self):
        self.assertIn("missing_stage", verify_timed([self.prep], self.case, self.init)["violations"])
        bad = replace(self.fill, start=Q(3), end=Q(8))
        result = verify_timed([self.prep, self.fill, bad], self.case, self.init)
        self.assertTrue({"duplicate_or_missing_lot", "overlap_or_capacity"} <= set(result["violations"]))

    def test_wait_with_liquid_blocks_tank_until_transfer(self):
        events = [self.prep, replace(self.fill, start=Q(4), end=Q(9)),
                  e(1, "run", 2, 4, 0, "b", 10), e(2, "run", 9, 14, 0, "b", 10)]
        self.case["cleaning_limits_minutes"] = [30, 30]
        self.assertIn("tank_reused_before_transfer", verify_timed(events, self.case, self.init)["violations"])

    def test_hygiene_clock_counts_liquid_wait_after_prep(self):
        events = [self.prep, replace(self.fill, start=Q(9), end=Q(14))]
        self.case["cleaning_limits_minutes"] = [8, 30]
        self.assertIn("tank_hygiene_during_hold", verify_timed(events, self.case, self.init)["violations"])

    def test_changeover_does_not_reset_clock(self):
        events = [e(1, "changeover", 4, 7, 1), e(2, "changeover", 4, 7, 1),
                  e(1, "run", 7, 9, 1, "b", 10), e(2, "run", 9, 14, 1, "b", 10)]
        self.assertIn("temporal_cleaning_elapsed", verify_timed(events, self.case, self.init)["violations"])

    def test_opening_state_must_carry_and_have_documented_cleaning(self):
        self.case |= {"periods": 2, "opening_products": {(1, 1): 0, (2, 1): 0},
                      "capacities": [[60, 60]], "max_slots": [[9, 9]],
                      "max_temporal_slots": [[[9, 9]], [[9, 9]]],
                      "change_weights": self.case["setups"][0], "clean_weight": 1,
                      "cleaning_limits_minutes": [30, 30],
                      "quantities": [[0, 0], [5, 5], [0, 0], [0, 0], [0, 0]]}
        opening = {(s, 1, w): (0 if w == 1 else 1, None) for s in (1, 2) for w in (1, 2)}
        events = [e(s, "clean", 0, 2, week=w) for s in (1, 2) for w in (1, 2)]
        events += [e(s, "changeover", 2, 5, 1) for s in (1, 2)]
        events += [e(1, "run", 5, 7, 1, "a", 10), e(2, "run", 7, 12, 1, "a", 10),
                   e(1, "run", 2, 4, 1, "b", 10, 2), e(2, "run", 4, 9, 1, "b", 10, 2)]
        self.assertEqual(verify_timed(events, self.case, opening)["state"], "valid_in_declared_scope")
        broke = opening | {(2, 1, 2): (0, Q(0))}
        self.assertIn("opening_state_does_not_follow_prior_week",
                      verify_timed(events, self.case, broke)["violations"])
        self.assertIn("missing_weekly_opening_clean", verify_timed(events[1:], self.case, opening)["violations"])


class PipelineAudit(unittest.TestCase):
    def test_actual_fitted_inputs_and_predictions_are_leakage_resistant(self):
        data = pl.DataFrame([
            {"store_id": s, "product_id": product, "city_id": s % 4, "first_category_id": product,
             DAY: (FIRST + timedelta(days=t)).isoformat(), SALE: float((t * 3 + s + product) % 13),
             STOCK: (t + product) % 6, "hours_sale": [0.0] * 24}
            for s in range(20) for product in range(2) for t in range(90)
        ])
        target = VALID_FIRST + timedelta(days=2)
        future = pl.col(DAY) >= pl.lit(target.isoformat())
        mutated = data.with_columns(
            pl.when(future).then(9_000.0).otherwise(pl.col(SALE)).alias(SALE),
            pl.when(future).then(16).otherwise(pl.col(STOCK)).alias(STOCK),
            *[pl.when(future).then(99).otherwise(pl.col(c)).alias(c) for c in ATTR],
        )
        with tempfile.TemporaryDirectory() as tmp:
            x, y = Path(tmp) / "clean.parquet", Path(tmp) / "mutated.parquet"
            data.write_parquet(x)
            mutated.write_parquet(y)
            cohort1, panel1 = prepare(x)
            cohort2, panel2 = prepare(y)
        self.assertTrue(cohort1.sort("store_id", "product_id").equals(cohort2.sort("store_id", "product_id")))
        original = panel1.filter(pl.col(DAY) <= TRAIN_LAST)
        changed = panel2.filter(pl.col(DAY) <= TRAIN_LAST)
        self.assertTrue(original.select(*AWARE, SALE, STOCK).equals(changed.select(*AWARE, SALE, STOCK)))
        since = pl.col(DAY).is_between(VALID_FIRST, target)
        forecast_a, forecast_b = panel1.filter(since), panel2.filter(since)
        self.assertTrue(forecast_a.select(AWARE).equals(forecast_b.select(AWARE)))
        a, _ = tree_fit(original, forecast_a, AWARE, perf_counter() + 30)
        b, _ = tree_fit(changed, forecast_b, AWARE, perf_counter() + 30)
        self.assertTrue(np.array_equal(a, b))
        self.assertTrue(np.isfinite(a).all() and (np.diff(a, axis=1) >= 0).all())
        self.assertGreater(np.ptp(a[:, 1]), 0)
        self.assertFalse(panel1.select(AWARE).equals(panel2.select(AWARE)))

    def test_actual_preparation_detects_missing_dates(self):
        data = pl.DataFrame([
            {"store_id": 0, "product_id": 0, "city_id": 0, "first_category_id": 0,
             DAY: (FIRST + timedelta(days=t)).isoformat(), SALE: 1.0, STOCK: 0, "hours_sale": [0.0] * 24}
            for t in range(90) if t != 80
        ])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.parquet"
            data.write_parquet(path)
            with self.assertRaisesRegex(ValueError, "contiguous"):
                prepare(path)

    def test_interval_shifts_keep_median_and_order_and_scoring_is_independent(self):
        self.assertEqual(set(load_locked_offsets()), set(MODELS))
        truth = np.array([1., 3., 5.])
        raw = np.array([[0., 1., 2.], [1., 2., 3.], [2., 3., 4.]])
        offsets = calibrate(truth, raw)
        adjusted = apply_shifts(raw, offsets)
        self.assertTrue(np.array_equal(raw[:, 1], adjusted[:, 1]))
        self.assertTrue((np.diff(adjusted, axis=1) >= 0).all())
        self.assertAlmostEqual(score_independent(truth, raw)["wape_pct"], 100 / 3)
        self.assertGreaterEqual(score_independent(truth, adjusted)["width"], 0)
        self.assertTrue((np.diff(apply_shifts(raw, [99, -99]), axis=1) >= 0).all())

    def test_locked_scoring_is_paired_and_missing_data_is_inconclusive(self):
        from datetime import date

        first = date(2024, 6, 26)
        roster = [(1, 2)]
        keys = [(first + timedelta(days=j), *roster[0]) for j in range(7)]
        old = np.tile([0., 1., 2.], (7, 1))
        new = np.tile([1., 2., 3.], (7, 1))
        predictions = {method: (old, old) for method in MODELS}
        predictions["lgb_sales_stock_history"] = (new, new)
        identity = roster_digest(roster)
        result = score_envelopes(roster, keys, np.full(7, 2), np.zeros(7), predictions, identity)
        self.assertEqual(result["decision"], "positive")
        y = np.full(7, 2.)
        y[-1] = np.nan
        result = score_envelopes(roster, keys, y, np.zeros(7), predictions, identity)
        self.assertEqual(result["common_n"], 6)
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(primary_decision(1., -.5, [-1.] * 7), "negative")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            score_envelopes(roster, [*keys[:-1], keys[0]], y, np.zeros(7), predictions, identity)


if __name__ == "__main__":
    unittest.main()
