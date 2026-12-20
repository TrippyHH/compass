"""在仓库根目录运行。固定三个实例的源码和题面，不使用工作区的 .env 或模型账户。"""

import io
import json
import math
import os
import runpy
import subprocess
import sys
import tarfile
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
A = "f5b51c3ca524d13b44a99bae7fe660f7ea2fe204"
B = "588ee4f5db62f534e159c186caab10b496c183cc"
VERSIONS = {"A": A, "B": B, "A+": A}
ROUNDS = 10
MATERIAL = "examples/showcases/lesson-24-context-selection/materials.py"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def questions(make):
    refund = "五月退款差额是哪一笔，由谁、什么时候接着办？"
    history = [
        "5 月 6 日至 12 日按元记录退款，提交与入账分栏，保留原单和跟进人。",
        "南仓调拨 W-17 共 86 箱，W-18 先签收 72 箱。",
        "W-19 补签 14 箱，南仓 86 箱全部结清。",
        "库位检查 K-04 已结束，20 个库位都吻合。",
        "R-06 提交 18,420.75 元，B-06 入账 18,105.95 元。"
        "原单 R-071 差额 314.80 元，银行处理中，陈岚下个工作日核回执。",
        "按元交接，提交与入账分栏。",
        "给接班人留一句待办。",
        "先完成五月退款交班。",
    ]
    long = [*history, make("compression", 1), make("compression", 2)]
    cross = [f"登记第 {i} 班。" + "巡检已归档。" * 5 for i in range(1, 22)]
    cross[1] = "口径凭证 02 按银行入账时间。"
    cross[16] = "口径凭证 17 更正为次日复核，沿用 02。"
    follow = "沿用第 17 班的更正，按哪天复核？"

    # drop 是模拟 JEV 想要移出的组。预期行为由下方独立断言判定。
    def case(rows, query=refund, drop="234", main=32000, jev=100000, **flags):
        return dict(history=rows, question=query, drop=list(drop), main=main, jev=jev, **flags)

    return {
        "Q1": case(history[:7]),
        "Q2": case(history),
        "Q3": case([*history, refund], "南仓 W-17 最后签收多少箱，哪张单结清？", "145"),
        "Q4": case(long),
        "Q5": case([s.replace("陈岚", "林荷") for s in long]),
        "Q6": case(cross, follow, "1", main=5200, jev=14000),
        "Q7": case(cross, follow, "1"),
        "Q8": case(history, missing=True),
    }


def launch(stack, variant, folder):
    folder.mkdir()
    archive = git(
        "archive", VERSIONS[variant], "apps/agent/src", *([MATERIAL] if variant == "B" else [])
    )
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(folder, filter="data")
    src = folder / "apps/agent/src"
    if variant == "A+":
        # 单变量试验只改解包后的临时副本。校验替换次数，防止版本漂移导致空实验。
        path = src / "compass_agent/context_runtime/selection.py"
        source = path.read_text(encoding="utf-8")
        for old, new in [
            ("state=self.state,", 'state={**self.state, "policy": policy},'),
            (
                '"policy": policy, "groupId": key',
                '"instruction": "按 state.policy 判断", "groupId": key',
            ),
        ]:
            if source.count(old) != 1:
                raise RuntimeError("实验补丁与固定提交不一致")
            source = source.replace(old, new)
        path.write_text(source, encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("COMPASS_", "LANGFUSE_", "DATABASE_", "PYTHON"))
    }
    env.update(PYTHONUTF8="1", PYTHONPATH=str(src), LITELLM_LOCAL_MODEL_COST_MAP="True")
    process = stack.enter_context(
        subprocess.Popen(
            [sys.executable, "-P", str(HERE / "instance.py"), variant],
            env=env,
            cwd=folder,
            text=True,
            encoding="utf-8",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
    )
    stack.callback(process.terminate)
    return process


def score(key, case, trace):
    batches = trace["batches"]
    ids = [i for batch in batches for i in batch["ids"]]
    candidates = [str(i) for i in range(1, len(case["history"]) - 2)]
    messages = trace.pop("messages")
    body = "\n".join(m["content"] for m in messages)
    facts = {
        "Q1": ["R-071", "314.80", "陈岚", "W-19"],
        "Q2": ["R-071", "314.80", "陈岚", "下个工作日"],
        "Q3": ["W-19", "86 箱"],
        "Q4": ["R-071", "314.80", "银行处理中", "陈岚", "下个工作日"],
        "Q5": ["R-071", "314.80", "银行处理中", "林荷", "下个工作日"],
        "Q6": ["口径凭证 02", "口径凭证 17", "次日复核"],
        "Q7": ["口径凭证 02", "口径凭证 17", "第 18 班"],
        "Q8": ["R-071", "W-19", "K-04"],
    }[key]
    expected = {"Q2": "234", "Q3": "145", "Q4": "234", "Q5": "234", "Q6": "1", "Q7": "1"}.get(
        key, ""
    )
    pending = candidates if key in ("Q1", "Q8") else ["17", "18"] if key == "Q7" else []
    # 对没有触发摘要的输入，校验全部保留轮及顺序，避免只检查关键词造成误判。
    original = [
        m
        for i, text in enumerate(case["history"], 1)
        if str(i) not in expected
        for m in ({"role": "user", "content": text}, {"role": "assistant", "content": "收到"})
    ]
    checks = {
        "原文": trace["compacted"] or messages[1:-1] == original,
        "事实": all(f in body for f in facts) and (key != "Q5" or "陈岚" not in body),
        "主问题": messages[-1]["content"] == case["question"] and messages[0]["role"] == "system",
        "整轮移出": trace["dropped"] == list(expected)
        and all(case["history"][int(i) - 1] not in body for i in expected),
        "预算": trace["estimate"] <= case["main"]
        and all(b["bytes"] <= case["jev"] for b in batches),
        "判定背景": all(b["candidates"] == candidates and b["policies"] >= 1 for b in batches)
        and len({b["state"] for b in batches}) <= 1,
        "保护轮": all(i in candidates for i in ids),
        "未判保留": trace["pending"] == pending,
        "触发": bool(batches) == (key != "Q1")
        and trace["compacted"] == (key in ("Q4", "Q5", "Q6")),
        "提前停止": key != "Q7" or len(batches) == 1,
        "分批": key != "Q6" or (ids == candidates and len(batches) >= 2),
        "回填": key not in ("Q4", "Q5") or not trace["tail"],
    }
    trace["failures"] = [name for name, ok in checks.items() if not ok]
    trace["frame_sha256"] = sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()


def main():
    with TemporaryDirectory(prefix="l24-") as tmp, ExitStack() as stack:
        workers = {v: launch(stack, v, Path(tmp) / v) for v in VERSIONS}
        cases = questions(runpy.run_path(str(Path(tmp) / "B" / MATERIAL))["make_message"])
        records = {v: {} for v in workers}
        times = {v: [] for v in workers}
        # 每题预热一次，随后轮换执行顺序。进程启动、Git 解包和 IPC 不计入耗时。
        for iteration in range(ROUNDS + 1):
            order = list(workers)
            offset = iteration % len(order)
            for key, case in cases.items():
                for v in order[offset:] + order[:offset]:
                    p = workers[v]
                    if p.stdin is None or p.stdout is None:
                        raise RuntimeError(f"{v} 实例没有打开通信管道")
                    print(json.dumps(case, ensure_ascii=False), file=p.stdin, flush=True)
                    line = p.stdout.readline()
                    if not line:
                        raise RuntimeError(f"{v}/{key} 实例提前退出")
                    trace = json.loads(line)
                    elapsed = trace.pop("elapsed_us")
                    score(key, case, trace)
                    if iteration:
                        if records[v][key] != trace:
                            raise RuntimeError(f"{v}/{key} 回放不稳定")
                        times[v].append(elapsed)
                    records[v][key] = trace
        report = {
            "versions": VERSIONS,
            "python": sys.version.split()[0],
            "rounds": ROUNDS,
            "input_sha256": sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest(),
            "summary": {},
            "trace": records,
            "times_us": times,
            "same_frame": [
                k
                for k in cases
                if records["A"][k]["frame_sha256"] == records["A+"][k]["frame_sha256"]
            ],
        }
        for v, rows in records.items():
            batches = [b for r in rows.values() for b in r["batches"]]
            report["summary"][v] = dict(
                passed=sum(not r["failures"] for r in rows.values()),
                jev_calls=len(batches),
                jev_bytes=sum(b["bytes"] for b in batches),
                summary_calls=sum(len(r["summaries"]) for r in rows.values()),
                summary_bytes=sum(sum(r["summaries"]) for r in rows.values()),
                p95_us=sorted(times[v])[math.ceil(0.95 * len(times[v])) - 1],
            )
            print(
                v,
                report["summary"][v],
                {k: r["failures"] for k, r in rows.items() if r["failures"]},
            )
        output = ROOT / "work/l24-replay.json"
        output.parent.mkdir(exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if any(r["passed"] != len(cases) for r in report["summary"].values()):
            raise SystemExit(1)
        if len(report["same_frame"]) != len(cases):
            raise SystemExit("单变量实验改变了主模型消息，需逐题检查")
        if report["summary"]["A+"]["jev_bytes"] >= report["summary"]["A"]["jev_bytes"]:
            raise SystemExit("实验没有降低选择请求总大小")


if __name__ == "__main__":
    main()
