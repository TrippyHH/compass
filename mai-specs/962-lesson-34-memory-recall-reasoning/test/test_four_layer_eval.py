"""Audit the four-layer lesson report without network, model, or database access."""

import json
import unittest
from copy import deepcopy

from four_layer_eval import ROOT, evaluate, passed, ranking_metrics, trigger_metrics


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.bank = json.loads((ROOT / "retail-gold-v3.json").read_text())
        self.report = json.loads((ROOT / "retail-four-layer.json").read_text())
        self.runs = self.report["runs"]
        self.experiments = self.report["probes"]

    def compute(self):
        return evaluate(self.bank, self.runs, self.experiments)

    def test_full_recalculation(self):
        self.assertEqual(self.report["version"], self.bank["version"])
        self.assertEqual(self.compute(), self.report["summary"])
        self.assertEqual(len(self.runs), 56)
        self.assertEqual(sum(map(len, self.experiments.values())), 72)
        self.assertEqual(len(self.bank["cases"]), 12)

    def test_partial_recall_and_fixed_denominator(self):
        r = ranking_metrics({"required": ["a", "b"], "ranked": ["x", "a"]}, 5)
        self.assertEqual(
            (r["all"], r["recall"], r["precision"], r["reciprocal_rank"]), (0, 0.5, 0.2, 0.5)
        )
        self.assertAlmostEqual(r["ndcg"], 0.3868528, places=6)
        self.assertEqual(ranking_metrics({"required": ["a"], "ranked": []}, 1)["ndcg"], 0)
        with self.assertRaises(ValueError):
            ranking_metrics({"required": ["a"], "ranked": ["a", "a"]}, 3)

    def test_count_trigger_once_and_exclude_optional(self):
        cases = {
            k: {"trigger": t}
            for k, t in zip("abcde", [True, True, False, False, None], strict=True)
        }
        calls = [{"tool": "memory_search"}] * 2
        runs = {
            "C" + k: {
                "recall": calls if k in "ace" else [{"tool": "memory_get"}],
                "memory_tools": ["memory_search"],
            }
            for k in cases
        }
        score = trigger_metrics({"cases": cases}, runs)
        self.assertEqual([score[k] for k in ("tp", "tn", "fp", "fn")], [1, 1, 1, 1])
        self.assertEqual(score["f1"], 0.5)

    def test_ledger_and_delivery_are_independent_of_content_score(self):
        r = {"answer": "ok", "status": "completed", "ledger_reads": 0, "review": {"correct": True}}
        self.assertFalse(passed({"ledger": True}, r))
        self.assertTrue(passed({"ledger": False}, r))
        self.assertFalse(passed({"ledger": False}, dict(r, answer=" ")))
        self.assertFalse(passed({"ledger": True}, dict(r, status="failed", ledger_reads=1)))

    def test_reject_trial_contamination_and_incomplete_costs(self):
        for k, change in [
            ("AQ01", {"preload": ["format"]}),
            ("AQ01", {"model": "unexpected"}),
            ("AQ02", {"session": self.runs["AQ01"]["session"]}),
            ("BQ01", {"memory_tools": ["memory_search"]}),
            ("BQ04", {"preload": ["format"]}),
            ("CQ06", {"metered": 0}),
            ("DQ05", {"preload": ["area"]}),
        ]:
            with self.subTest(key=k, fields=list(change)):
                original = self.runs[k]
                self.runs[k] = original | change
                with self.assertRaises(ValueError):
                    self.compute()
                self.runs[k] = original
        self.runs.pop("DV01")
        with self.assertRaises(ValueError):
            self.compute()

    def test_reject_hidden_records_and_repeated_probes(self):
        src = self.experiments["10"]
        for invalid in ("remote", "prev", "noise001"):
            self.experiments["10"] = deepcopy(src)
            self.experiments["10"][0]["ranked"] = [invalid]
            with self.assertRaises(ValueError):
                self.compute()
        self.experiments["10"][0] = src[2]
        with self.assertRaises(ValueError):
            self.compute()

    def test_controls_excluded_from_paired_main_trials(self):
        score = self.compute()
        self.assertEqual(score["controls"]["n"], 8)
        for key, groups in score["comparisons"].items():
            result = sum(groups.values(), [])
            self.assertCountEqual(result, self.bank["cases"].keys())
            delta = score["groups"][key[0]]["success"] - score["groups"][key[-1]]["success"]
            self.assertEqual(delta, len(groups["gains"]) - len(groups["losses"]))
