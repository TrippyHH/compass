"""Run with python -B -m unittest discover -s <this directory> -p test_statistics960.py."""

import itertools
import math
import unittest
from pathlib import Path
from runpy import run_path

# This standalone report lives outside the Python packages and pytest's import path.
module = run_path(str(Path(__file__).with_name("statistics960.py")))
ARMS = module["ARMS"]
bootstrap_ci = module["bootstrap_ci"]
mcnemar = module["mcnemar"]
summarize = module["summarize"]


def row(**changes):
    return {
        "ok": False,
        "answerOk": False,
        "status": "completed",
        "reason": None,
        "execution_s": 5,
        "elapsed_s": 6,
        "sent": 2,
        "metered": 2,
        "micro_usd": 100_000,
        "work": True,
        "available": False,
        "recall": [],
        "preload": [],
        "ledger_reads": 0,
        **changes,
    }


def search(*items, trace=None):
    return {"tool": "memory_search", "items": list(items), "trace": trace}


def dataset():
    cases = {
        "Q01": {"trigger": True, "ledger": True, "group": "版本", "oracle": ["a", "b", "old"]},
        "H01": {"trigger": True, "ledger": False, "group": "核查", "oracle": []},
        "H02": {"trigger": False, "ledger": False, "group": "核查", "oracle": ["other"]},
        "Q02": {"trigger": None, "ledger": False, "group": "事实", "oracle": []},
    }
    controls = {"V01": dict(cases["Q01"], parent="Q01")}
    rows = {arm + k: row() for arm in ARMS for k in cases}
    rows["ODV01"] = row()
    rows["NDV01"] = row(ok=True, answerOk=True)
    return {"cases": cases, "controls": controls, "rows": rows, "seeds": {"b": {"replaces": "old"}}}


class TestStatistics(unittest.TestCase):
    def test_preload_and_vector_counts_are_per_task_and_per_search(self):
        data = dataset()
        event = search("a", "b", trace={"vector_used": True})
        candidate = {"channels": {"vector": 1, "lexical": 1}, "selected": True}
        event["candidates"] = [candidate, candidate]
        data["rows"]["NCQ01"] = row(preload=["a", "b"], recall=[event, search("c")])
        group = summarize(data)["groups"]["NC"]
        self.assertEqual(group["application"]["preloaded"], {"hit": 1, "n": 4, "rate": 0.25})
        self.assertEqual(group["application"]["preloadedCount"], 2)
        self.assertEqual(group["vector"]["vectorSelected"], 1)

    def test_trigger_includes_no_work_but_availability_does_not(self):
        data = dataset()
        data["rows"].update(
            NCQ01=row(available=True, recall=[search("a"), search("b")]),
            NCH01=row(work=False),
            NCH02=row(available=True, recall=[search()]),
            NCQ02=row(recall=[search()]),
        )
        rates = summarize(data)["groups"]["NC"]["trigger"]
        self.assertEqual(rates["availability"], {"hit": 2, "n": 3, "rate": 2 / 3})
        self.assertEqual(rates["conditional"]["rate"], 1)
        self.assertEqual(rates["recall"]["rate"], 0.5)
        self.assertEqual(rates["optional"]["hit"], 1)
        self.assertEqual(rates["precision"]["rate"], 0.5)
        self.assertEqual(rates["f1"], 0.5)
        self.assertEqual(rates["falseRate"]["rate"], 1)
        self.assertEqual(rates["missed"], ["H01"])
        self.assertEqual(rates["unnecessary"], ["H02"])

    def test_search_without_details_still_counts_for_conditional_recall(self):
        data = dataset()
        primary = data["rows"]["NCQ01"]
        primary.update(work=True, searchAvailable=True, available=False, recall=[search("a")])
        stats = summarize(data)["groups"]["NC"]["trigger"]
        self.assertEqual(stats["conditional"]["rate"], 1.0)
        self.assertGreater(stats["searchAvailability"]["hit"], stats["availability"]["hit"])

    def test_unknown_and_empty_denominators(self):
        data = dataset()
        for r in data["rows"].values():
            r.update(work=False)
        arm = summarize(data)["groups"]["OA"]
        for key in ["availability", "conditional", "precision"]:
            self.assertIsNone(arm["trigger"][key]["rate"])
        self.assertEqual(arm["trigger"]["recall"]["rate"], 0)
        self.assertIsNone(arm["vector"]["used"]["rate"])
        self.assertIsNone(arm["application"]["afterCoverage"]["rate"])
        self.assertIsNone(arm["bySearch"]["yes"]["cost"]["usd"])

    def test_union_detail_and_missing_traces(self):
        data = dataset()
        calls = [
            search("a", trace={"vector_used": True, "tool_ms": 120, "channel_hits": {"vector": 2}}),
            search("b", trace={"vector_used": False, "tool_ms": 200}),
            search("a"),
        ]
        data["rows"]["NCQ01"] = row(available=True, recall=calls, answerOk=True)
        arm = summarize(data)["groups"]["NC"]
        app = arm["application"]
        self.assertEqual(app["searchCovered"]["hit"], 1)
        self.assertEqual(app["covered"]["hit"], 0)
        self.assertEqual(arm["vector"]["used"], {"hit": 1, "n": 3, "rate": 1 / 3})
        self.assertEqual(arm["vector"]["missingTrace"], 1)
        self.assertEqual(arm["vector"]["fallback"], 1)
        self.assertEqual(arm["vector"]["vectorCandidates"], 2)
        self.assertEqual(arm["vector"]["toolMs"], {"n": 2, "p50": 160, "p95": 200})
        calls.append({"tool": "memory_get", "items": ["old"]})
        data["rows"]["NCH02"] = row(preload=["other"], ok=True, answerOk=True)
        app = summarize(data)["groups"]["NC"]["application"]
        self.assertEqual(app["covered"]["hit"], 2)
        self.assertEqual(app["afterCoverageAnswer"]["hit"], 2)
        self.assertEqual(app["afterCoverage"]["hit"], 1)

    def test_pairing_by_key_not_sort_order_or_difference_of_medians(self):
        data = dataset()
        data["rows"].update(
            NCQ01=row(ok=True, answerOk=True, execution_s=11, elapsed_s=13),
            OCQ01=row(execution_s=1),
            NCH01=row(execution_s=1),
            OCH01=row(ok=True, answerOk=True, execution_s=4),
            NCH02=row(ok=True, answerOk=True, execution_s=3),
            OCH02=row(ok=True, answerOk=True, execution_s=3),
            NCQ02=row(execution_s=None, elapsed_s=None, status="failed", reason="blocked"),
        )
        data["rows"] = dict(reversed(data["rows"].items()))
        res = summarize(data)
        pair = res["pairs"]["NC-OC"]
        self.assertEqual([pair[k] for k in ("wins", "losses", "both", "neither")], [1] * 4)
        self.assertEqual(pair["winIds"], ["Q01"])
        self.assertEqual(pair["lossIds"], ["H01"])
        self.assertEqual(pair["timed"], 3)
        self.assertEqual(pair["medianDelta"], 0)
        self.assertEqual([pair[k] for k in ("faster", "slower", "tied")], [1] * 3)
        self.assertEqual(pair["slices"]["H"]["delta"], -50)
        self.assertEqual(pair["slices"]["Q"]["delta"], 50)
        self.assertEqual(pair["by"]["group"]["核查"]["both"], 1)
        self.assertEqual(pair["by"]["ledger"]["yes"]["wins"], 1)
        self.assertEqual(pair["by"]["memory"]["0"]["losses"], 1)
        self.assertEqual(res["groups"]["NC"]["execution"]["n"], 3)
        self.assertEqual(res["groups"]["NC"]["reasons"], {"blocked": 1})
        self.assertEqual(res["groups"]["ND"]["score"], 0)
        self.assertEqual(res["controls"]["ND"]["score"], 100)

    def test_unknown_charges_do_not_turn_into_zero_and_failures_cost_money(self):
        data = dataset()
        data["rows"]["NCH01"] = row(ok=True, answerOk=True, micro_usd=0)
        data["rows"]["NCQ01"] = row(status="failed", micro_usd=500_000)
        res = summarize(data)
        self.assertAlmostEqual(res["groups"]["NC"]["cost"]["perPassUsd"], 0.7)
        self.assertAlmostEqual(res["pairs"]["NC-OC"]["costDeltaPct"], 75)
        data["rows"]["NCQ01"].update(metered=1)
        res = summarize(data)
        cost = res["groups"]["NC"]["cost"]
        self.assertEqual(cost["sent"], 8)
        self.assertEqual(cost["metered"], 7)
        self.assertEqual(cost["knownUsd"], 0.7)
        self.assertIsNone(cost["usd"])
        self.assertIsNone(cost["perPassUsd"])
        self.assertIsNone(res["pairs"]["NC-OC"]["costDeltaUsd"])

    def test_exact_interval_and_binomial_tail(self):
        changes = (1, 1, 0, -1)
        ordered = sorted(sum(draw) * 25 for draw in itertools.product(changes, repeat=4))
        bounds = tuple(ordered[math.ceil(len(ordered) * q) - 1] for q in (0.025, 0.975))
        self.assertEqual(bootstrap_ci(4, 2, 1), bounds)
        self.assertEqual(mcnemar(6, 0), 0.03125)
        self.assertEqual(mcnemar(0, 6), 0.03125)
        self.assertEqual(mcnemar(4, 4), 1)

    def test_reject_partial_and_mixed_batches(self):
        for mode in ("extra", "missing", "metering", "grade"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                data = dataset()
                if mode == "extra":
                    data["rows"]["OAV01"] = row()
                elif mode == "missing":
                    del data["rows"]["NDV01"]
                elif mode == "metering":
                    data["rows"]["OAQ01"]["metered"] = 3
                else:
                    data["rows"]["OAQ01"]["ok"] = "false"
                summarize(data)


if __name__ == "__main__":
    unittest.main()
