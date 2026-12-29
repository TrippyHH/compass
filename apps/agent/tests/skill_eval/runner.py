"""从仓库根运行 python -m apps.agent.tests.skill_eval.runner。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import LiteralString, cast

import psycopg

from .harness import load_assets, run_case
from .metrics import summarize

HERE = Path(__file__).parent
DEFAULT_DIR = HERE.parents[3] / "work" / "l29" / "eval"


def read(name):
    return json.loads((HERE / name).read_bytes())


def refresh():
    """从已导入合成样本的专用 PostgreSQL 复算。仅允许只读会话。"""
    with psycopg.connect(
        os.environ["SKILL_EVAL_RETAIL_URL"], options="-c default_transaction_read_only=on"
    ) as db:
        db.execute("SET LOCAL search_path TO retail_course")
        db.execute("SET LOCAL TIME ZONE 'Asia/Shanghai'")
        row = db.execute(
            cast(LiteralString, (HERE / "extract.sql").read_text(encoding="utf8"))
        ).fetchone()
        if not row:
            raise ValueError("无零售样本")
        return row[0]


def evaluate(folder, snapshot, **pricing):
    cases = read("dataset.json")
    assets = load_assets()
    output = {}
    for group in ("v0", "v1", "v2"):
        traces = []
        for case in cases:
            # 题号仅用于隔离写盘；策略只读取提问、可见范围以及用户是否点选技能。
            prompt = {k: case[k] for k in ("turns", "scope", "manual", "access") if k in case}
            traces.append(run_case(group, prompt, assets, snapshot, folder / group / case["id"]))
        output[group] = summarize(cases, traces, **pricing)
    return output


def check(experiments):
    baseline, full, tuned = [experiments[v]["metrics"] for v in ("v0", "v1", "v2")]
    checks = {
        "trigger": tuned["f1"] >= 0.95 and tuned["false_positive"] == 0,
        "trajectory": tuned["trajectory"] >= 0.90,
        "recall": tuned["causes"] >= 0.88,
        "rejection": tuned["rejection"] == 1,
        "artifacts": tuned["integrity"] >= 0.95,
        "cost": tuned["skill_tokens"] <= 0.60 * full["skill_tokens"],
        "duplicates": tuned["repeated"] <= 0.03,
        "improvement": all(tuned[k] > baseline[k] for k in ("trajectory", "causes", "rejection")),
    }
    # 单独检查多因与结构错觉，避免简单题掩盖高难度退化。
    cases = read("dataset.json")
    for family in ("multi_offset", "simpsons_mix"):
        indexes = [i for i, c in enumerate(cases) if c["group"] == family]
        for measure in ("recall", "compliant"):
            base = experiments["v0"]["records"]
            tuned_rows = experiments["v2"]["records"]
            checks[f"{family}_{measure}"] = sum(tuned_rows[i][measure] for i in indexes) > sum(
                base[i][measure] for i in indexes
            )
    for c, r in zip(cases, experiments["v2"]["records"], strict=True):
        if c["group"] == "single_driver":
            checks[f"early_{r['id']}"] = len(r["tools"]) <= 5
        if not c.get("branch"):
            checks[f"lookup_{r['id']}"] = not r["missed"] and r["l1"] <= 70 and not r["l2"]
    return checks


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_DIR)
    parser.add_argument(
        "--live", action="store_true", help="从专用 PostgreSQL 只读复算后核对聚合快照"
    )
    for key, default in (("input", 1.0), ("output", 3.0), ("cached", 0.1)):
        parser.add_argument(f"--{key}-usd", type=float, default=default)
    args = parser.parse_args()
    snapshot = refresh() if args.live else read("retail.json")
    if snapshot != read("retail.json"):
        raise SystemExit("零售聚合快照有差异，请先核对版本与时区。")
    pricing = {k: v for k, v in vars(args).items() if k.endswith("_usd")}
    output = evaluate(args.out, snapshot, **pricing)
    checks = check(output)
    summary = {k: v["metrics"] for k, v in output.items()}
    report = dict(
        protocol="offline-policy",
        live=args.live,
        pricing=pricing,
        dataset=digest(read("dataset.json")),
        snapshot=digest(snapshot),
        skill=digest(load_assets()[1]),
        experiments=output,
        checks=checks,
    )
    args.out.mkdir(exist_ok=True, parents=True)
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(json.dumps(dict(metrics=summary, checks=checks), indent=2))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
