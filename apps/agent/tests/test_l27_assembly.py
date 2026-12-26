"""以模型实收参数、宿主授权和前缀字节为断言，独立于评测回放桩。"""

import json
from datetime import date
from hashlib import sha256
from statistics import quantiles
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.context_runtime.answer import complete_answer, ordered_evidences
from compass_agent.prompt_assets import raw_factory_text
from compass_agent.promptops.errors import PromptError
from compass_agent.promptops.structured import validate_tool
from compass_agent.schemas import (
    CitationDetail,
    DashboardDocumentV1,
    ToolDefinition,
    ToolFunction,
    ToolSelection,
)
from compass_agent.tools.assembler import GOVERN, ToolAssembler
from compass_agent.tools.builtin.schedule_write import cron_for
from compass_agent.tools.builtin.todo_write import apply_plan
from compass_agent.tools.builtin.todo_write.plan import ExecutionPlan, TodoRejected
from compass_agent.tools.business.submit_semantic_change import Input as Submit
from compass_agent.tools.catalog import TOOLS
from compass_agent.tools.contracts import ToolRejected, json_bytes
from compass_agent.tools.feedback import feedback, for_call
from compass_agent.tools.normalize import normalize
from compass_agent.tools.registry import validate_catalog
from pydantic import ValidationError

BASE = {
    "final_answer",
    "read_tool_result",
    "search_semantics",
    "get_metric_definition",
    "resolve_semantics",
    "query_metric",
    "database_query",
    "search_documents",
    "read_document",
    "schedule_read",
    "schedule_write",
}
DEEP = {"todo_write", "sub_agent", "python_analysis"}
ALL = [spec.definition(None) for spec in TOOLS]
MAIN = [t for t in ALL if t.function.name != "report_to_parent"]


def names(result):
    return {t.function.name for t in result.definitions}


def build(scene="SC-01", pool=MAIN, **kw):
    return ToolAssembler().assemble(pool, scene=scene, **kw)


def test_schema_boundaries_and_promptops():
    def check(schema):
        assert not set(schema).intersection(
            ("$defs", "title", "anyOf", "if", "else", "not", "oneOf")
        )
        for prop in schema.get("properties", {}).values():
            assert prop["description"].strip()
            check(prop)
        if "items" in schema:
            check(schema["items"])

    assert len(TOOLS) == 20 and len(MAIN) == 19
    for spec, definition in zip(TOOLS, ALL, strict=True):
        assert spec.governance.channel in {"always_on", "scene_routed", "user_selected"}
        assert 0 < len(definition.function.description) <= 1200
        check(definition.function.parameters)
        path = f"tools/{spec.name}.json"
        doc = json.loads(raw_factory_text(path))
        validate_tool(path, doc)
        doc["function"]["parameters"]["properties"]["mechanical_key"] = {
            "type": "string",
            "description": "非法字段",
        }
        with pytest.raises(PromptError):
            validate_tool(path, doc)
    for count in range(5):
        path = "tools/final_answer.json"
        doc = json.loads(raw_factory_text(path))
        doc["examples"] = [{"description": "澄清", "arguments": {"mode": "plain"}}] * count
        if count <= 3:
            validate_tool(path, doc)
        else:
            with pytest.raises(PromptError):
                validate_tool(path, doc)
    assert len(json_bytes([v.model_dump() for v in MAIN])) <= 15000
    print("static_bytes", len(json_bytes([v.model_dump() for v in MAIN])))


def test_channels_and_scope():
    assert names(build()) == BASE
    assert names(build("SC-03")) == BASE | DEEP
    assert build().trace["declaration_bytes"] <= 7938
    assert build("SC-03").trace["declaration_bytes"] <= 10125
    assert "python_analysis" in names(build("SC-34"))
    assert "goal" in names(build("SC-40"))
    assert "goal" in names(build(flags={"has_active_goal": True}))
    assert "todo_write" in names(build(flags={"has_active_plan": True}))
    for scene in ["SC-29", "SC-30"]:
        assert "create_workflow" in names(build(scene))
    for scene in ["SC-36", "SC-38"]:
        assert set(GOVERN) <= names(build(scene, maintainer=True))
    assert set(GOVERN) <= names(build(maintainer=True, flags={"has_semantic_draft": True}))
    forged = {
        "packs": ["semantic_govern", "workflow_pack", "long_task", "python_sandbox"],
        "mcpServerIds": [str(uuid4())],
    }
    low = build("SC-36", selection=forged)
    assert not set(GOVERN).intersection(low.authorized_pool)
    assert low.trace["permission_filtered_count"] == 3
    assert all(n not in str(low.trace) for n in GOVERN)
    child = build("SC-03", ALL, child=True, selection=forged)
    assert {"report_to_parent", "read_tool_result"} <= names(child)
    assert not names(child).intersection(
        {"final_answer", "schedule_write", "goal", "create_workflow", *DEEP, *GOVERN}
    )
    scheduled = build(scheduled=True, maintainer=True, selection=forged)
    assert not names(scheduled).intersection({"schedule_write", "goal", "create_workflow", *GOVERN})
    assert names(build(phase="delivery_only")) == {"final_answer"}
    for phase in ("identify", "verify", "answer_stream"):
        assert not build(phase=phase).definitions


def extensions(count, description="查表"):
    return [
        ToolDefinition(function=ToolFunction(name=f"mcp_{i:03}", description=description))
        for i in range(count)
    ]


def test_capacity_permissions_and_stable_prefix():
    pool = [*MAIN, *extensions(31)]
    asset = str(uuid4())
    assets = {t.function.name: asset for t in pool[19:]}
    selection = dict(
        mcpServerIds=[asset],
        packs=["workflow_pack", "long_task", "semantic_govern", "python_sandbox"],
    )

    def assemble(items):
        return build("SC-03", items, maintainer=True, selection=selection, assets=assets)

    hashes = []
    for items in (pool, list(reversed(pool)), pool[15:] + pool[:15]):
        result = assemble(items)
        assert len(result.authorized_pool) == 50 and len(result.definitions) == 31
        assert len(result.deferred_pool) == 19
        raw = json_bytes([v.model_dump() for v in result.definitions])
        assert len(raw) == result.trace["declaration_bytes"] <= 65536
        assert len({v.function.name for v in result.definitions}) == 31
        hashes.append(sha256(raw).hexdigest())
    assert len(set(hashes)) == 1
    assert (
        not names(build(pool=pool, assets=assets, selection={"mcpServerIds": [str(uuid4())]}))
        - BASE
    )
    wide = assemble(MAIN + extensions(31, "大" * 1950))
    assert wide.trace["declaration_bytes"] <= 65536 and len(wide.definitions) < 31
    validate_catalog(MAIN + extensions(109))
    with pytest.raises(ToolRejected):
        validate_catalog(MAIN + extensions(110))
    with pytest.raises(ValidationError):
        ToolSelection(workflowIds=[uuid4() for _ in range(12)], mcpServerIds=[uuid4()])
    with pytest.raises(ValidationError):
        ToolSelection(packs=["long_task", "long_task"])
    samples = []
    for _ in range(500):
        start = perf_counter_ns()
        assemble(pool)
        samples.append((perf_counter_ns() - start) / 1e6)
    print(
        "pool=50 n=500 p95_ms",
        quantiles(samples, n=100)[94],
        "digest",
        hashes[0],
        "core",
        build().trace["declaration_bytes"],
        "deep",
        build("SC-03").trace["declaration_bytes"],
    )


def test_input_and_approval_adapters():
    ctx = SimpleNamespace(run_id=uuid4(), step_id=uuid4(), call_id="apply")
    payload = {"version_id": str(uuid4()), "expected_digest": "a" * 64, "note": "提交复核"}
    saved = Submit.model_validate(normalize("submit_semantic_change", payload, ctx))
    assert (
        saved.request_key
        == Submit.model_validate(normalize("submit_semantic_change", payload, ctx)).request_key
    )
    ctx.call_id = "other"
    assert (
        saved.request_key
        != Submit.model_validate(normalize("submit_semantic_change", payload, ctx)).request_key
    )
    assert cron_for("daily 08:01") == "1 8 * * *"
    assert cron_for("weekly MON 09:00") == "0 9 * * MON"
    assert cron_for("10 8 * * *") == "10 8 * * *"
    assert normalize("search_documents", {"businessDate": "2026-01-01"}, ctx)["historical"]
    period = normalize(
        "resolve_semantics", dict(mention="金额", start="2024-02-01", end="2024-02-29"), ctx
    )
    assert period["parameters"]["end"] == "2024-03-01"
    assert normalize("query_metric", {"compare_to": "previous"}, ctx)["operation"] == "compare"
    with pytest.raises(ValueError):
        normalize("query_metric", {"compare_to": "previous", "drilldown_from": {}}, ctx)
    assert normalize("database_query", {"sql": "SELECT 1"}, ctx) == {
        "sql": "SELECT 1",
        "op": "query",
    }


def test_python_input_limits_differentiate_code_and_query_result():
    source = SimpleNamespace(data={"rows": ["a" * 131072]})
    runtime = SimpleNamespace(sources={"ref": source})
    for code, field, limit in [
        ("x" * 16385, "code", "16384"),
        ("pass", "source_query_id", "131072"),
    ]:
        args = json.dumps({"code": code, "source_query_id": "ref"})
        call = SimpleNamespace(function=SimpleNamespace(name="python_analysis", arguments=args))
        receipt = for_call(call, None, "sandbox_input_limit", runtime)
        assert receipt["field"] == field and limit in receipt["message"]
        assert len(json_bytes(receipt)) <= 4096


def test_plan_and_error_recovery():
    plan = ExecutionPlan()

    def update(status):
        apply_plan(
            plan,
            {
                "todos": [
                    {"step": "确认范围", "status": status},
                    {"step": "查数", "status": "pending"},
                ]
            },
            1,
        )

    update("in_progress")
    update("done")
    before = plan.snapshot()
    with pytest.raises(TodoRejected):
        update("pending")
    assert before == plan.snapshot()
    for code, category in [
        ("invalid_parameters", "fix_arguments"),
        ("permission_denied", "permission_denied"),
        ("connection_required", "clarify_with_user"),
        ("sandbox_input_limit", "switch_tool"),
        ("query_timeout", "retry_transient"),
    ]:
        item = feedback("python_analysis", code, actual_bytes=180000, candidates=["金额"] * 20)
        assert item["category"] == category and item["nextAction"]
        assert len(json_bytes(item)) <= 4096 and len(item.get("candidates", [])) <= 8
        if code == "sandbox_input_limit":
            assert "180000" in item["message"] and "131072" in item["message"]
        if code == "permission_denied":
            assert "candidates" not in item


def test_citations_and_attachments_are_receipt_backed():
    events = [
        (
            "database_query",
            "ok",
            dict(resultId="one", columns=["名称", "金额"], rows=[["=1+2", 23]]),
        ),
        ("database_query", "error", dict(code="invalid_parameters")),
        ("read_document", "ok", dict(title="口径", excerpt="按实付统计")),
    ]
    step = SimpleNamespace(id=uuid4(), tool_calls=[], tool_results=[])
    for i, (tool, status, payload) in enumerate([*events, events[-1]]):
        step.tool_calls.append(SimpleNamespace(id=str(i), function=SimpleNamespace(name=tool)))
        step.tool_results.append(
            SimpleNamespace(status=status, observation_json=json.dumps(payload))
        )
    state = SimpleNamespace(steps=[step])
    evidence = ordered_evidences(state)
    assert len(evidence) == 2
    journal = SimpleNamespace(run_id=uuid4(), context_date=date(2026, 12, 11))
    body = "金额23^[1]^，按实付统计[2]，无效[9]"
    for fmt in [None, "markdown", "csv", "dashboard"]:
        result = complete_answer(body, "evidence", fmt, evidence, journal, state, step)
        manifest = result._citations
        assert manifest
        assert [body[a["start"] : a["end"]] for a in manifest["anchors"]] == ["^[1]^", "[2]"]
        for detail in manifest["details"].values():
            assert CitationDetail.model_validate(detail).sources
        delivery = result._delivery
        if fmt == "csv":
            assert "'=1+2,23" in delivery.data.decode("utf-8-sig")
        if fmt == "dashboard":
            assert (
                DashboardDocumentV1.model_validate_json(delivery.data).widgets[0].rows[0][1] == 23
            )
        if fmt == "markdown":
            assert delivery.data.decode() == body
        if not fmt:
            assert not delivery
