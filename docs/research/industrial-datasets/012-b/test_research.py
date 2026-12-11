
"""Isolated regression checks. No external data or held-out outcomes are opened."""

from datetime import timedelta
from decimal import Decimal
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

import numpy as np
import polars as pl

from beverage_check import PRODUCTS, reconcile
import fresh_acquire
from fresh_features import AWARE, DAY, FIRST, SALE, STOCK, TRAIN_LAST, features, metrics, select_pairs
from pharma_check import verify_witness
from timed_witness import StageEvent, verify_timed


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.rows = pl.DataFrame([
            {"store_id": i, "product_id": i % 3, "city_id": i % 2,
             "first_category_id": i % 3, DAY: FIRST + timedelta(days=t), SALE: float(t % 6 + 1),
             STOCK: t % 5}
            for i in range(4) for t in range(90)
        ])
        self.cutoff = TRAIN_LAST + timedelta(days=3)
        self.altered = self.rows.with_columns(
            pl.when(pl.col(DAY) >= self.cutoff).then(10_000.0).otherwise(pl.col(SALE)).alias(SALE),
            pl.when(pl.col(DAY) >= self.cutoff).then(16).otherwise(pl.col(STOCK)).alias(STOCK),
        )

    def test_current_and_future_sales_and_stock_do_not_enter_feature_matrix(self):
        def matrix(data):
            return features(data).filter(pl.col(DAY) <= self.cutoff).select(AWARE)
        self.assertTrue(matrix(self.rows).equals(matrix(self.altered)))
        self.assertFalse(features(self.rows).select(AWARE).equals(features(self.altered).select(AWARE)))

    def test_development_mutations_do_not_change_frozen_cohort(self):
        def cohort(data):
            return select_pairs(data).sort("store_id", "product_id")
        self.assertTrue(cohort(self.rows).equals(cohort(self.altered)))

    def test_gap_or_duplicate_cannot_create_a_fake_lag(self):
        cut = self.rows.filter(pl.col(DAY) != self.cutoff)
        with self.assertRaisesRegex(ValueError, "contiguous"):
            features(cut)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            features(pl.concat([self.rows, self.rows.head(1)]))

    def test_holdout_guard_resolves_only_pinned_train(self):
        with patch.object(fresh_acquire, "check_file") as check:
            path = fresh_acquire.training_source()
            self.assertEqual(path.name, "train.parquet")
            check.assert_called_once()
        with patch.dict(fresh_acquire.PROTOCOL, official_train_sha256=fresh_acquire.PROTOCOL["official_eval_sha256"]):
            with self.assertRaisesRegex(ValueError, "training"):
                fresh_acquire.training_source()

    def test_zero_denominator_is_unavailable_for_percent_but_keeps_errors(self):
        result = metrics(np.zeros(3), np.ones((3, 3)))
        self.assertEqual(result["mae"], 1)
        self.assertIsNone(result["wape_pct"])
        self.assertIsNone(result["bias_pct"])


def tiny_beverage():
    return {"periods": 1, "lines": 1, "rates": [2], "capacities": [[Q(60)]],
            "quantities": [[5], [0], [0], [0], [0]],
            "properties": [[Q(2), 5, 20, 0, 0] for _ in range(5)],
            "prep_minutes": 2, "setups": [[[0 if i == j else 3 for j in range(5)]
                                          for i in range(5)] for _ in range(2)],
            "cleaning_minutes": [2, 2], "cleaning_limits_minutes": [8, 8]}


class VerificationTests(unittest.TestCase):
    def test_individual_lot_input_guard(self):
        with self.assertRaisesRegex(ValueError, "Invalid"):
            reconcile(tiny_beverage(), [(PRODUCTS[0], 1, 1, 1, 1, Decimal("-10"))])

    def test_missing_timing_is_not_feasible(self):
        self.assertEqual(verify_timed([], tiny_beverage(), {})["state"], "unverified")

    def test_timed_checker_flags_clock_and_material_transfer(self):
        case = tiny_beverage()
        opening = {(1, 1, 1): (0, Q(0)), (2, 1, 1): (0, Q(0))}
        prep = StageEvent(1, 1, 1, "run", Q(0), Q(2), 0, "L1", Q(10))
        fill = StageEvent(2, 1, 1, "run", Q(2), Q(7), 0, "L1", Q(10))
        self.assertEqual(verify_timed([prep, fill], case, opening)["state"], "valid_in_declared_scope")
        corrupt = StageEvent(2, 1, 1, "run", Q(4), Q(9), 0, "L1", Q(8))
        violations = verify_timed([prep, corrupt], case, opening)["violations"]
        self.assertTrue({"temporal_cleaning_elapsed", "material_or_eligibility", "run_duration"} <= set(violations))

    def test_pharma_witness_flags_capacity_and_terminal_shortage(self):
        args = ({"p": [3]}, {"p": Q(1)}, {"p": Q(1)}, {"p": Q(1)}, {"p": None}, Q(4))
        self.assertTrue(verify_witness([(0, "p", 3)], *args)["bounded_witness_valid"])
        self.assertEqual(verify_witness([(0, "p", 4)], *args)["violations"], ["capacity"])
        self.assertEqual(verify_witness([(0, "p", 2)], *args)["violations"], ["terminal_backlog"])


if __name__ == "__main__":
    unittest.main()
