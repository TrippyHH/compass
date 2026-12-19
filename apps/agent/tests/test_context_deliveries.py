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


def test_formal_report_retains_verified_rows_period_and_effective_scope():
    record = {
        "metric": {"asset_id": "ship", "name": "交付件数", "version": 2},
        "resultId": "receipt",
        "columns": ["group_key", "value", "status"],
        "rows": [["north|west", 42, "OK"]],
        "unit": "piece",
        "as_of": "2026-04-01T00:00:00Z",
        "time_range": [{"start": "2026-03-01", "end": "2026-03-08", "group_by": "area"}],
        "data_scope": {"tenant_id": 7, "all_regions": False, "region_ids": [3]},
    }
    step = SimpleNamespace(
        id=uuid4(),
        tool_calls=[SimpleNamespace(function=SimpleNamespace(name="query_metric"))],
        tool_results=[SimpleNamespace(status="ok", observation_json=json.dumps(record))],
    )
    draft = {
        "title": "交付",
        "scope": "地区",
        "body": "截至本期",
        "summary": "本期交付 42 件。",
        "views": [
            {
                "kind": "table",
                "title": "分区交付",
                "factRef": "receipt",
                "columns": ["group_key", "value"],
            }
        ],
    }

    def complete():
        return complete_delivery(
            "business_report",
            json.dumps(draft),
            SimpleNamespace(steps=[step]),
            step,
            SimpleNamespace(),
        )

    done = complete()
    assert "2026-03-08" in done.final_answer and "租户 7 地区 3" in done.final_answer
    assert "north\\|west | 42" in done._delivery.data.decode()
    second = {**record, "resultId": "second", "rows": [["south", 19, "OK"]]}
    step.tool_calls.append(SimpleNamespace(function=SimpleNamespace(name="query_metric")))
    step.tool_results.append(SimpleNamespace(status="ok", observation_json=json.dumps(second)))
    draft["summary"] = "图中地区为 42 件，另一个授权地区为 19 件。"
    assert "19 件" in complete().final_answer
    draft.update(views=[], summary="本期交付 41 件。")
    with pytest.raises(ValueError, match="measurement"):
        complete()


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


@pytest.mark.parametrize("task", ["business_report", "data_analysis"])
def test_report_after_failed_repair_only_lists_complete_authorized_formal_results(task):
    requested = [
        {"asset_id": "shipped", "name": "出库数"},
        {"asset_id": "signed", "name": "签收数"},
    ]
    window = [{"start": "2026-01-01", "end": "2026-02-01", "group_by": "zone"}]
    observations = [
        {
            "resultId": m["asset_id"],
            "metric": m,
            "columns": ["group_key", "value", "status"],
            "rows": [["west", str(v), "OK"]],
            "unit": "piece",
            "time_range": window,
            "as_of": "2026-03-01T00:00Z",
            "binding_hash": "b",
            "source_scope_hash": "s",
            "manifest_hash": "r",
        }
        for m, v in zip(requested, [32, 29], strict=True)
    ]
    step = SimpleNamespace(id=uuid4(), tool_calls=[], tool_results=[])
    journal = SimpleNamespace(registry_initial_context={"requested_metrics": requested})
    draft = {
        "title": "履约数",
        "scope": "授权地区",
        "summary": "发出 750 件。",
        "body": "错误推算占 26.21%。",
        "views": [],
    }

    def deliver_formal(raw, *, retry):
        step.tool_calls = [
            SimpleNamespace(function=SimpleNamespace(name="query_metric")) for _ in observations
        ]
        step.tool_results = [
            SimpleNamespace(status="ok", observation_json=json.dumps(r)) for r in observations
        ]
        return complete_delivery(
            task,
            json.dumps(raw) if raw is not None else None,
            SimpleNamespace(steps=[step]),
            step,
            journal,
            allow_verified_report=retry,
        )

    for malformed in [draft, {**draft, "summary": ""}, None]:
        with pytest.raises(ValueError):
            deliver_formal(malformed, retry=False)
        recovered = deliver_formal(malformed, retry=True)
        report = recovered._delivery.data.decode("utf-8-sig")
        sep = " | " if task == "business_report" else ","
        assert "未通过校验" in recovered.final_answer and sep.join(["west", "32", "OK"]) in report
        assert sep.join(["west", "29", "OK"]) in report
        assert "26.21%" not in report and "750" not in report
    observations.pop()
    with pytest.raises(ValueError):
        deliver_formal(draft, retry=True)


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


def test_managed_clarification_does_not_query_before_the_user_answers():
    from compass_agent.runtime.service import route_supports_tools

    route = SimpleNamespace(
        features=SimpleNamespace(response_mode="clarify"),
        deliverable="existing",
        provider=SimpleNamespace(
            capabilities=SimpleNamespace(tools=SimpleNamespace(state="supported"))
        ),
    )
    journal = SimpleNamespace(context_binding={"generation": 1})
    assert not route_supports_tools(route, journal)
    route.features.response_mode = "answer"
    assert route_supports_tools(route, journal)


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


@pytest.mark.parametrize("replay_same_epoch", [True, False])
def test_model_step_replay_keeps_transient_sources_scoped_to_live_epoch(
    monkeypatch, replay_same_epoch
):
    """验证 BoundaryYield 同 epoch 回放放行当前连接 transient 引用，跨 epoch 仍拒绝。"""
    import asyncio

    from compass_agent.context_runtime import model_step, source_access
    from compass_agent.models.errors import ModelError
    from compass_agent.schemas import ChatMessage, GenerateInput

    scope = TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4())
    trusted = SimpleNamespace(scope=scope, actor_user_id=uuid4())
    original_epoch = uuid4()
    active_epoch = original_epoch if replay_same_epoch else uuid4()
    transient_ref = {
        "kind": "transient",
        "epoch": str(original_epoch),
        "capturedAt": "2026-12-19T13:31:13+00:00",
    }

    async def capabilities():
        return {"analysis": True, "model": True, "plugins": True}

    def has_step(_node_key):
        return True

    async def fake_call(
        _kind,
        _key,
        _inputs,
        _invoke,
        _result_type,
        *,
        receive_frame,
        revalidate,
        **_kwargs,
    ):
        saved = {
            "input": {
                "provider": str(route.provider_id),
                "binding": route.binding_version,
                "request": draft.model_dump(mode="json", exclude={"continuation_token"}),
                "continuationDigest": None,
            },
            "continuation": None,
            "receipt": {
                "generation": 2,
                "task": "existing",
                "phase": "generate",
                "skills": [],
                "tools": [],
                "sources": {},
            },
        }
        # existed=True 模拟 BoundaryYield 后回放已接受的步骤（fresh=False）。
        receive_frame(saved, True)
        await revalidate()
        return {"ok": True}

    class DummySession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    route = SimpleNamespace(
        provider_id=uuid4(),
        binding_version=1,
        deliverable="existing",
        scene_id="general",
    )
    draft = GenerateInput(messages=[ChatMessage(role="user", content="继续分析")])
    journal = SimpleNamespace(
        run_id=uuid4(),
        epoch=active_epoch,
        store=SimpleNamespace(engine=object()),
        context_binding={"generation": 2, "scopeProfile": "platform"},
        context_phase="generate",
        context_receipts={},
        capabilities=capabilities,
        has_step=has_step,
        restore_continuation=lambda request, _cont: request,
        call=fake_call,
    )
    step = SimpleNamespace(id=uuid4(), prepared_request=None)
    executor = SimpleNamespace(models=SimpleNamespace(root_observation=None))

    def fake_require_run_sources(_store, _run_id, context, *, epoch=None):
        if not allows(None, context, [transient_ref], epoch=epoch, raise_unavailable=True):
            raise source_access.source_denial([transient_ref])

    monkeypatch.setattr(source_access, "require_run_sources", fake_require_run_sources)
    monkeypatch.setattr(model_step, "Session", DummySession)
    monkeypatch.setattr(model_step, "require_tool_bindings", lambda *_a, **_kw: None)
    monkeypatch.setattr(model_step, "sources", lambda *_a, **_kw: {})
    monkeypatch.setattr(model_step, "observe", lambda *_a, **_kw: None)

    if replay_same_epoch:
        assert asyncio.run(
            model_step.call_model(journal, executor, step, draft, route, trusted, None, None, None)
        ) == {"ok": True}
    else:
        with pytest.raises(ModelError, match="source_access_denied") as exc_info:
            asyncio.run(
                model_step.call_model(
                    journal, executor, step, draft, route, trusted, None, None, None
                )
            )
        assert exc_info.value.reason_code == "source_result_expired"


@pytest.mark.parametrize(
    ("metadata_allowed", "run_reason", "expected_reason"),
    [
        (True, "run_timeout", "run_timeout"),
        (True, "custom_sensitive_reason", "source_result_expired"),
        (False, "run_timeout", "restricted_run_result"),
    ],
)
def test_project_sources_preserves_public_failure_when_only_transient_expired(
    monkeypatch, metadata_allowed, run_reason, expected_reason
):
    """持久来源仍授权且仅 transient 过期时保留公开终态原因码，仍隐藏正文与视图。"""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from compass_agent.context_runtime import source_access
    from compass_agent.schemas import AgentResponse

    run_id = uuid4()
    session_id = uuid4()
    request_id = uuid4()
    scope = TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4())
    context = SimpleNamespace(scope=scope)
    refs = [
        {"kind": "metadata", "columns": {"retail_course.geo_area": []}},
        {
            "kind": "transient",
            "epoch": str(uuid4()),
            "capturedAt": "2026-12-19T14:12:56+00:00",
        },
    ]
    fake_run = SimpleNamespace(
        config_snapshot={"contextRuntime": {"generation": 2}},
        public_view={"run": {"status": "failed", "reasonCode": run_reason}},
    )
    fake_msg = SimpleNamespace(source_refs=refs)

    class FakeSession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def get(self, _model, _key):
            return fake_run

    def fake_allows(_store, _ctx, checked_refs, **_kw):
        if any(r.get("kind") == "transient" for r in checked_refs):
            return False
        return metadata_allowed

    monkeypatch.setattr(source_access, "Session", FakeSession)
    monkeypatch.setattr(source_access, "assistant_message", lambda _tx, _id: fake_msg)
    monkeypatch.setattr(source_access, "allows", fake_allows)

    now_iso = datetime.now(UTC).isoformat()
    response = AgentResponse.model_validate(
        {
            "protocol": "compass.run",
            "version": 2,
            "sessionId": str(session_id),
            "mode": "snapshot",
            "cursors": [{"runId": str(run_id), "seq": "1-0"}],
            "page": {"nextCursor": None},
            "packets": [
                {
                    "packetId": str(uuid4()),
                    "runId": str(run_id),
                    "seq": None,
                    "requestId": str(request_id),
                    "occurredAt": now_iso,
                    "event": {
                        "type": "message.upsert",
                        "payload": {
                            "messageId": str(uuid4()),
                            "ordinal": 1,
                            "revision": 1,
                            "role": "assistant",
                            "status": "incomplete",
                            "content": {"text": "secret", "artifactIds": []},
                        },
                    },
                },
                {
                    "packetId": str(uuid4()),
                    "runId": str(run_id),
                    "seq": None,
                    "requestId": str(request_id),
                    "occurredAt": now_iso,
                    "event": {
                        "type": "run.upsert",
                        "payload": {
                            "ordinal": 1,
                            "version": 1,
                            "status": "failed",
                            "reasonCode": run_reason,
                            "cleanupStatus": "confirmed",
                            "recoveryStatus": "ready",
                        },
                    },
                },
            ],
        }
    )
    projected = source_access.project_sources(SimpleNamespace(engine=object()), response, context)
    msg_pkt = next(p for p in projected.packets if p.event.type == "message.upsert")
    run_pkt = next(p for p in projected.packets if p.event.type == "run.upsert")
    assert msg_pkt.event.payload.content.text == ""
    assert run_pkt.event.payload.reason_code == expected_reason


def test_execution_journal_replay_checks_reuse_within_window_and_invalidate(monkeypatch):
    """验证单次 execute() 回放窗口内复用授权检查，且在失效或回调替换后立即实时复核。"""
    import asyncio
    from types import SimpleNamespace

    from compass_agent.context_runtime import source_access
    from compass_agent.runtime import journal as journal_mod

    run_id = uuid4()
    epoch = uuid4()
    scope = TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4())
    context = SimpleNamespace(scope=scope, model_dump=lambda mode="json": {"ok": True})
    fake_msg = SimpleNamespace(source_refs=[{"kind": "transient", "epoch": str(epoch)}])

    class FakeSession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    cap_calls = 0
    allow_calls = 0

    async def caps_ok():
        nonlocal cap_calls
        cap_calls += 1
        return {"analysis": True, "model": True, "plugins": True}

    async def caps_revoked():
        nonlocal cap_calls
        cap_calls += 1
        return {"analysis": False, "model": True, "plugins": True}

    def fake_allows(_store, _ctx, _refs, *, epoch=None, raise_unavailable=False):
        nonlocal allow_calls
        allow_calls += 1
        return True

    monkeypatch.setattr(journal_mod, "Session", FakeSession)
    monkeypatch.setattr(source_access, "assistant_message", lambda _tx, _id: fake_msg)
    monkeypatch.setattr(source_access, "allows", fake_allows)

    journal = object.__new__(journal_mod.ExecutionJournal)
    journal.store = SimpleNamespace(engine=object())
    journal.run_id = run_id
    journal.epoch = epoch
    journal.capabilities = caps_ok
    journal._replay_caps = None
    journal._replay_sources = None

    assert asyncio.run(journal.replay_capabilities())["analysis"] is True
    assert asyncio.run(journal.replay_capabilities())["analysis"] is True
    assert cap_calls == 1

    journal.replay_run_sources(context, epoch=epoch)
    journal.replay_run_sources(context, epoch=epoch)
    assert allow_calls == 1

    journal.invalidate_replay_checks()
    assert asyncio.run(journal.replay_capabilities())["analysis"] is True
    journal.replay_run_sources(context, epoch=epoch)
    assert cap_calls == 2 and allow_calls == 2

    journal.capabilities = caps_revoked
    assert asyncio.run(journal.replay_capabilities())["analysis"] is False
    assert cap_calls == 3
