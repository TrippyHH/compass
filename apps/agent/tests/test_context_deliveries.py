"""Regression cases for artifact grounding and one-time source access."""

import json
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.context_runtime.delivery import accepted_views, complete_delivery
from compass_agent.context_runtime.source_access import allows
from compass_agent.schemas import TenantScope


def deliver(task, summary, *, columns=("amount",)):
    observation = {"resultId": "source", "columns": columns, "rows": [[120], [80]]}
    step = SimpleNamespace(
        id=uuid4(),
        tool_calls=[SimpleNamespace(function=SimpleNamespace(name="database_query"))],
        tool_results=[SimpleNamespace(status="ok", observation_json=json.dumps(observation))],
    )
    draft = {
        "title": "分区比较",
        "scope": "获准区域",
        "body": summary,
        "summary": summary,
        "views": [{"kind": "table", "title": "销售额", "factRef": "source", "columns": ["amount"]}],
    }
    return complete_delivery(
        task,
        json.dumps(draft),
        SimpleNamespace(steps=[step]),
        step,
        SimpleNamespace(context_date=date(2026, 11, 19)),
    )


def test_structured_claims_and_fact_references_use_accepted_observations():
    assert "200 元" in deliver("business_report", "两区共 200 元。").final_answer
    with pytest.raises(ValueError, match="measurement"):
        deliver("business_report", "两区共 300 元。")
    with pytest.raises(ValueError, match="columns"):
        deliver("dashboard", "区域对比", columns=("changed",))
    file = deliver("data_analysis", "两区共 200 元。")._delivery
    assert file.data.decode("utf-8-sig").splitlines() == ["销售额", "amount", "120", "80"]


def test_view_choices_only_reference_accepted_queries_and_unique_columns():
    state = SimpleNamespace(steps=[])
    assert accepted_views(state) == []
    for name, status, record in [
        ("database_query", "ok", {"resultId": "one", "columns": ["amount", "x", "x"]}),
        ("database_query", "ok", {"resultId": "two", "columns": ["orders", "region"]}),
        ("database_query", "ok", {"resultId": "ambiguous", "columns": ["x", "x"]}),
        ("database_query", "error", {"resultId": "rejected", "columns": ["amount"]}),
        ("database_query", "ok", {"columns": ["amount"]}),
        ("python_analysis", "ok", {"resultId": "other_tool", "columns": ["amount"]}),
    ]:
        state.steps.append(
            SimpleNamespace(
                tool_calls=[SimpleNamespace(function=SimpleNamespace(name=name))],
                tool_results=[SimpleNamespace(status=status, observation_json=json.dumps(record))],
            )
        )
    assert accepted_views(state) == [
        {"factRef": "one", "columns": ["amount"]},
        {"factRef": "two", "columns": ["orders", "region"]},
    ]


def test_transient_reads_end_with_live_connection_or_execution_ownership():
    scope = TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4())
    context = SimpleNamespace(scope=scope)
    epoch = uuid4()
    refs = [{"kind": "transient", "epoch": str(epoch), "capturedAt": "2026-11-19T01:01:00+00:00"}]
    assert allows(None, context, refs, epoch=epoch)
    assert allows(None, context, refs, live_since="2026-11-19T01:00:00+00:00")
    assert not allows(None, context, refs, epoch=uuid4())
    assert not allows(None, context, refs, live_since="2026-11-19T01:02:00+00:00")
    assert not allows(None, context, refs)


def test_watermark_star_captures_all_columns_under_the_exact_retail_policy():
    import asyncio
    from unittest.mock import AsyncMock

    from compass_agent.data_connections.legacy import LegacyScopeCheck
    from compass_agent.data_connections.retail_access_refs import retail_projection
    from psycopg import adapters

    columns = ["tenant_id", "status", "latest_event_at"]
    cursor = SimpleNamespace(
        connection=None,
        adapters=adapters,
        execute=AsyncMock(),
        fetchall=AsyncMock(return_value=[(c,) for c in columns]),
        fetchone=AsyncMock(return_value=(True,)),
    )
    binding = SimpleNamespace(scope_check=LegacyScopeCheck(101, "reader"))

    def project(statement):
        return asyncio.run(retail_projection(cursor, binding, statement))

    for select in ["*", "w.*"]:
        result = project(f"SELECT {select} FROM ops.source_watermark AS w ORDER BY 1")
        assert result and result[1] == {"ops.source_watermark": sorted(columns)}
    assert project("SELECT row_to_json(w.*) FROM ops.source_watermark w") is None
    assert project("SELECT * FROM ops.other") is None
    cursor.fetchone.return_value = (False,)
    assert project("SELECT * FROM ops.source_watermark") is None


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (["retail", "metadata"], "database_access_denied"),
        (["semantic_result"], "metric_access_denied"),
        (["document"], "document_access_denied"),
        (["transient"], "source_result_expired"),
        (["metadata", "transient"], None),
    ],
)
def test_source_denial_exposes_only_known_resource_category(kinds, expected):
    from compass_agent.context_runtime.source_access import source_denial

    error = source_denial([{"kind": kind, "name": "private_table"} for kind in kinds])
    assert (error.status, error.code, error.reason_code) == (403, "source_access_denied", expected)
