"""横向固定首稿对照和纵向换期盲测共用同一生产脚本入口。"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

from .metrics import applied, corrected, grade
from .samples import BLIND, FEEDBACK, FIRST, REGRESSIONS, STATIC, TEXT_DRAFTS, intent, replay

SKILL = (
    Path(__file__).parents[2] / "src/compass_agent/prompts/skills/executive_dashboard_and_report"
)
BUILD = SKILL / "scripts/build_dashboard_bundle.py"
VALIDATE = SKILL / "scripts/validate_dashboard_and_report.py"
ENTRY = """
import json, runpy, sys
params = json.load(sys.stdin.buffer)
value = runpy.run_path(sys.argv[1])["main"](params)
sys.stdout.buffer.write(json.dumps(value, allow_nan=False).encode())
"""


def invoke(script, payload):
    # 两个脚本分进程，只传序列化输入，避免共享 Python 对象或继承数据库口令。
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", ENTRY, str(script)],
        input=json.dumps(payload, allow_nan=False).encode(),
        env={k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP") if k in os.environ},
        capture_output=True,
        timeout=10,
        check=True,
    )
    return json.loads(result.stdout)


def attempt(rows, *, plan=None, rules=None, draft=None):
    start = perf_counter()
    rules = rules or {}
    if draft is None:
        payload = {
            "intent": plan or intent("channels"),
            "datasets": {"retail": rows},
            "learned": rules,
        }
        bundle = invoke(BUILD, payload)
    else:
        bundle = replay(rows, draft)
    # 纯文本组没有编译步骤，仍经过同一交付检查，首轮失败不允许重试。
    check = invoke(VALIDATE, {**bundle, "learned": rules})
    elapsed = round(1000 * (perf_counter() - start), 2)
    return bundle, {
        "ms": elapsed,
        "accepted": check["valid"] and bool(check["validation_receipt"]),
        "errors": sorted({e["code"] for e in check["errors"]}),
    }


def summary(records):
    return {
        "count": len(records),
        "first_pass": sum(r["legal"] and r["accepted"] for r in records),
        "identity": sum(r["identity"] for r in records),
        "anchors": [sum(r["anchors"][i] for r in records) for i in range(2)],
        "median_ms": round(median(r["ms"] for r in records), 2),
        "records": records,
    }


def horizontal(data):
    results = {"text": [], "scripts": []}
    for index, (sample, candidate) in enumerate(zip(STATIC, TEXT_DRAFTS, strict=True)):
        rows = data[sample.date]
        # 轮换执行顺序，尽量减小进程启动预热对中位耗时的影响。
        order = ("scripts", "text") if index % 2 else ("text", "scripts")
        for name in order:
            bundle, record = attempt(rows, draft=candidate if name == "text" else None)
            record.update(grade(rows, bundle), date=sample.date)
            results[name].append(record)
    return {name: summary(records) for name, records in results.items()}


def unrelated(state):
    outputs = []
    for category, title, metric, rows, expected, polarity in REGRESSIONS:
        card = dict(id="summary", type="kpi_card", metric=metric, title=title, dataset_id="retail")
        plan = dict(title=title, category=category, cards=[card])
        bundle, record = attempt(rows, plan=plan, rules=state["rules"])
        assert record["accepted"], (category, record)
        (actual,) = bundle["spec"]["cards"]
        assert actual["value"] == expected and actual["polarity"] == polarity
        outputs.append(bundle)
    return outputs


def sequence(data, read, revise, rollback):
    initial = read()

    def build(sample, state, *, filtered=False):
        rows = data[sample.date]
        bundle, record = attempt(rows, rules=state["rules"])
        assert record["accepted"], (sample.date, record)
        expected = rows[:2] if filtered else rows
        assert grade(expected, bundle)["legal"], sample.date
        return bundle

    first = applied(data[FIRST.date], build(FIRST, initial))
    controls = [build(sample, initial) for sample in BLIND]
    baseline = [applied(data[s.date], b) for s, b in zip(BLIND, controls, strict=True)]
    references = unrelated(initial)

    # 新会话只传生产存储读出的规则，不向看板意图复述纠正内容。
    revise()
    evolved = read()
    repeated = [applied(data[s.date], build(s, evolved, filtered=True)) for s in BLIND]
    retained = unrelated(evolved)
    rollback(initial, evolved)
    restored = read()
    rollback_bundles = [build(sample, restored) for sample in BLIND]
    return {
        "initial": first,
        "no_feedback": corrected(first, baseline),
        "after_feedback": corrected(first, repeated),
        "blind": repeated,
        "unrelated": [a == b for a, b in zip(references, retained, strict=True)],
        "rollback": [a == b for a, b in zip(controls, rollback_bundles, strict=True)],
        "versions": [
            {f["file_key"]: f["version_no"] for f in state["files"]}
            for state in (initial, evolved, restored)
        ],
    }


def fingerprint(data):
    def digest(payload):
        return hashlib.sha256(payload).hexdigest()

    inputs = [data, TEXT_DRAFTS, FEEDBACK, intent("channels"), REGRESSIONS]
    return {
        "dataset": digest(json.dumps(inputs, sort_keys=True).encode()),
        BUILD.name: digest(BUILD.read_bytes()),
        VALIDATE.name: digest(VALIDATE.read_bytes()),
    }
