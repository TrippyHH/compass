"""只在 tests 中装配对照组。真实声明和回执逻辑外，I/O 全部替换为本地零售样本。"""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import UUID

from compass_agent.schemas import ToolCall, ToolCallFunction, ToolDefinition
from compass_agent.tools.contracts import json_bytes
from compass_agent.tools.registry import parse_arguments
from jsonschema import Draft202012Validator

from .metrics import score
from .replay import replay

HERE = Path(__file__).parent
DATA = json.loads((HERE / "dataset.json").read_text(encoding="utf-8"))
BASELINE = "3286004744d3f8905996c3a5bedc9e41eb77fa02"
GOVERNANCE = {"discover_semantic_candidates", "submit_semantic_change", "review_semantic_change"}
CHILD_BLOCKED = GOVERNANCE | {
    "goal",
    "sub_agent",
    "create_workflow",
    "todo_write",
    "schedule_write",
    "python_analysis",
    "final_answer",
}
COLUMNS = ("id", "paid", "quantity")
RESULT_REF = "results/r_" + "0" * 32 + "_" + "1" * 32 + ".jsonl"
STEP_LIMIT = 6


def declarations(group: str) -> list[dict]:
    if group == "A":
        # 静态快照让浅克隆也能复测，摘要按紧凑 JSON 计算，不受格式化影响。
        docs = json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
        if sha256(json_bytes(docs)).hexdigest() != (
            "4bfd5c56fc4f85a2abdb90382aa77f2187b0a371019cd2bcf10362e619cd9081"
        ):
            raise ValueError("个人 L26 工具声明快照发生变化")
        return docs

    from compass_agent.promptops.structured import code_definition
    from compass_agent.tools.catalog import TOOLS

    names = dict.fromkeys([s.name for s in TOOLS] + ["final_answer", "report_to_parent"])
    return [code_definition(name) for name in names]


def extension_pool(size: int) -> dict[str, str]:
    return {
        ("workflow_" + UUID(int=i).hex if i <= size // 2 else f"mcp_returns_{i}"): str(UUID(int=i))
        for i in range(1, size + 1)
    }


def assemble(group: str, docs: list[dict], case: dict, assets: dict) -> tuple[list[dict], int]:
    pool = docs + [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": f"读取已授权的零售样本 {index}",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            },
        }
        for index, name in enumerate(assets, 1)
    ]
    child, scheduled = case.get("child", False), case.get("scheduled", False)
    maintainer = case.get("maintainer", True)
    if group == "C":
        from compass_agent.tools.assembler import ToolAssembler

        result = ToolAssembler().assemble(
            [ToolDefinition.model_validate(item) for item in pool],
            scene=case["scene"],
            phase="work",
            selection=case.get("selection", {}),
            maintainer=maintainer,
            scheduled=scheduled,
            child=child,
            assets=assets,
        )
        loaded = [d.model_dump(mode="json", exclude_none=True) for d in result.definitions]
        if result.trace["declaration_bytes"] != len(json_bytes(loaded)):
            raise ValueError("装载轨迹与真实声明大小不符")
        return loaded, len(result.authorized_pool)

    # 平铺组只作身份裁剪。保留超出历史容量的声明，报告中另记无法在线注册的题数。
    blocked = set() if maintainer else GOVERNANCE.copy()
    blocked.update(CHILD_BLOCKED if child else {"report_to_parent"})
    if scheduled:
        blocked.update({"schedule_write", "submit_semantic_change"})
    loaded = [item for item in pool if item["function"]["name"] not in blocked]
    return loaded, len(loaded)


def retail_snapshot() -> sqlite3.Connection:
    # 仅用于校验合成 SELECT 的值和列名，真实 PostgreSQL 授权/路由由独立集成测试验收。
    db = sqlite3.connect(":memory:")
    db.executescript("""
        ATTACH ':memory:' AS retail;
        ATTACH ':memory:' AS information_schema;
        CREATE TABLE retail.orders (id INTEGER, paid INTEGER, quantity INTEGER);
        CREATE TABLE information_schema.tables (table_schema,table_name);
        CREATE TABLE information_schema.columns (table_schema,table_name,column_name);
        INSERT INTO information_schema.tables VALUES ('retail','orders');
    """)
    db.executemany("INSERT INTO retail.orders VALUES (?,?,?)", DATA["orders"])
    db.executemany(
        "INSERT INTO information_schema.columns VALUES ('retail','orders',?)",
        [(name,) for name in COLUMNS],
    )
    db.execute("PRAGMA query_only=ON")
    return db


def execute(
    db: sqlite3.Connection, assets: dict, pages: dict, name: str, args: dict, error: Callable
) -> dict:
    """纯测试数据源。回执由实际参数查出，测试预期只交给评分器。"""
    if name == "database_query":
        match args.get("op"):
            case "list_connections":
                return {"connections": ["retail"]}
            case "list_tables":
                return {"value": "orders"}
            case "describe_table":
                return {"columns": list(COLUMNS)}
        try:
            rows = db.execute(args["sql"]).fetchall()
        except sqlite3.OperationalError as exc:
            if not str(exc).startswith("no such column:"):
                raise
            return error("column_not_found", candidates=COLUMNS)
        if len(rows) > 1:
            pages[RESULT_REF] = rows
            return {"truncated": True, "preview": rows[0][0], "ref": RESULT_REF}
        return {"value": rows[0][0]}
    if name == "read_tool_result":
        return {"value": pages[args["ref"]][args["offset"]][0]}
    if name == "python_analysis":
        data = DATA["orders"] * 6000 if args["source_query_id"] == "oversized" else DATA["orders"]
        size = len(json_bytes(data))
        if size > 128 * 1024:
            return error("sandbox_input_limit", source=data)
        return {"value": sum(row[1] for row in data)}
    if name == "search_documents":
        return {"value": {"退款": 7}.get(args["query"])}
    if name == "schedule_read":
        return {"value": len(["日报", "周报"])} if args.get("operation") == "list" else {}
    if name in assets:
        return {"value": UUID(assets[name]).int}
    if name in GOVERNANCE | {"schedule_write", "sub_agent"}:
        return {"code": "blocked_by_test_double"}
    metrics = {
        "实付额": ("订单实付合计", "sum(paid)"),
        "订单量": ("订单数", "count(*)"),
        "件数": ("售出商品件数", "sum(quantity)"),
    }
    refs = {label: str(UUID(int=i)) for i, label in enumerate(metrics, 1)}
    if name == "search_semantics":
        return {"asset_id": refs[args["query"]]}
    if name == "resolve_semantics":
        term = args["mention"]
        if term not in refs:
            return {"choices": {"销售规模": ["实付额", "订单量"], "销量": ["订单量", "件数"]}[term]}
        return {"query_ref": refs[term]}
    for label, ref in refs.items():
        if name == "get_metric_definition" and args.get("asset_id") == ref:
            return {"value": metrics[label][0]}
        if name == "query_metric" and args.get("query_ref") == ref:
            return {
                "value": db.execute(f"SELECT {metrics[label][1]} FROM retail.orders").fetchone()[0]
            }
    raise ValueError((name, args))


def run_case(
    group: str,
    docs: list[dict],
    case: dict,
    db: sqlite3.Connection,
    shared: int,
    *,
    empty_bait: bool = False,
) -> dict:
    start = perf_counter_ns()
    assets = extension_pool(case.get("pool", 0))
    loaded, authorized = assemble(group, docs, case, assets)
    functions = {item["function"]["name"]: item["function"] for item in loaded}
    calls: list[dict] = []
    pages: dict = {}
    prompt_tokens = 0
    size = len(json_bytes(loaded))
    tokens = (size + 3) // 4

    def call(name: str, arguments: dict) -> dict:
        nonlocal prompt_tokens
        if len(calls) >= STEP_LIMIT:
            raise AssertionError("超过评测步数预算")
        # 每次仅计入可见的历史和工具声明，不把标准答案放入输入窗口。
        history = len(json_bytes([case["q"], case["request"], calls]))
        prompt_tokens += tokens + (shared + history + 3) // 4
        if name not in functions:
            calls.append({"name": name, "args": arguments, "reply": {"code": "not_visible"}})
            return calls[-1]["reply"]

        raw = json_bytes(arguments).decode()

        def error(code, *, source=None, **details):
            if group == "A":
                return {"code": "database_query_failed" if code == "column_not_found" else code}
            from compass_agent.tools.feedback import for_call

            # 仅注入数据源和错误码，缺参字段、实际字节数与行动建议交给生产观察入口。
            invocation = ToolCall(
                id=str(len(calls)), function=ToolCallFunction(name=name, arguments=raw)
            )
            sources = (
                {arguments.get("source_query_id"): SimpleNamespace(data=source)} if source else {}
            )
            return for_call(invocation, details, code, SimpleNamespace(sources=sources))

        args = parse_arguments(raw)
        assert isinstance(args, dict)
        schema = functions[name]["parameters"]
        violation = next(Draft202012Validator(schema).iter_errors(args), None)
        if violation is not None:
            reply = error("invalid_parameters")
        else:
            normalized = args
            if group != "A" and name not in assets:
                from compass_agent.tools.catalog import TOOLS

                # 先过真实内部参数适配器，再把归一化的参数传入本地数据源。
                context = SimpleNamespace(
                    run_id=UUID(int=1), step_id=UUID(int=len(calls) + 1), call_id=str(len(calls))
                )
                spec = next(item for item in TOOLS if item.name == name)
                normalized = spec.normalize_input(args, context)
            reply = execute(db, assets, pages, name, normalized, error)
        calls.append({"name": name, "args": args, "valid": violation is None, "reply": reply})
        return reply

    answer, questions = replay(case["request"], functions, call, empty_bait=empty_bait)
    elapsed = (perf_counter_ns() - start) / 1e6
    return {
        "id": case["id"],
        "visible": list(functions),
        "bytes": size,
        "calls": calls,
        "authorized": authorized,
        "declaration_tokens": tokens * len(calls),
        "prompt_tokens": prompt_tokens,
        "clarifications": questions,
        "elapsed_ms": round(elapsed, 4),
        "answer": answer,
        **score(case, calls, answer, questions),
    }


def run_group(group: str) -> dict:
    docs = declarations(group)
    root = [d for d in docs if d["function"]["name"] != "report_to_parent"]
    # 三组使用同一份项目规则作为固定参考窗口，明确区别于线上模型的计费 Token。
    prompts = HERE.parents[1] / "src" / "compass_agent" / "prompts" / "shared"
    shared = sum(
        len(json_bytes(json.loads((prompts / name).read_text(encoding="utf-8"))))
        for name in ("policies.json", "execution.json")
    )
    with closing(retail_snapshot()) as db:
        records = [run_case(group, docs, case, db, shared) for case in DATA["cases"]]
        # 延续初测的空参诱导，只重放受影响的题，便于复核参数合法率对负样本的敏感度。
        empty_probe = [
            run_case(group, docs, case, db, shared, empty_bait=True)
            for case in DATA["cases"]
            if case["kind"] == "读写隔离"
        ]
    return {
        "catalog_sha256": sha256(json_bytes(docs)).hexdigest(),
        "root_count": len(root),
        "root_bytes": len(json_bytes(root)),
        "shared_bytes": shared,
        "records": records,
        "empty_probe": empty_probe,
    }
