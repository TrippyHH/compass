"""Real PostgreSQL/Redis acceptance for decisions, authority and recovery boundaries."""

import asyncio
import os
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from compass_agent.api.models import ModelBoundaryMiddleware, error_response
from compass_agent.api.sessions import internal_router
from compass_agent.database import DemoSale
from compass_agent.execution_context import current_execution
from compass_agent.llm.admission import ExecutionGate
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.entities import ModelCall
from compass_agent.models.errors import ModelError
from compass_agent.models.repository import ModelRepository
from compass_agent.models.secrets import SecretStore
from compass_agent.models.service import ModelService, create_runtime
from compass_agent.runtime.commands import control
from compass_agent.runtime.entities import (
    AgentAction,
    AgentAttempt,
    AgentDemoEffect,
    AgentStep,
    AgentWait,
    AgentWorkflowDraft,
    ModelAttempt,
)
from compass_agent.runtime.journal import RecoveryStop
from compass_agent.runtime.resources import RuntimeResources
from compass_agent.runtime.store import now
from compass_agent.schemas import AnalysisFileNone, CallResponse, ControlCommand, RunCompleted
from compass_agent.tools.builtin.python_analysis import python_analysis_tool
from compass_agent.tools.registry import ToolRegistry
from compass_agent.workflows.assets import WorkflowAsset
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .provider_fixture import ProviderFixture
from .test_agent_run import CHAT
from .test_database_tools_integration import targets as targets
from .test_durable_runtime_integration import (
    DYNAMIC,
    command,
    decision,
    execute,
    executor,
    prepare,
    service,
)
from .test_models import ORIGINS, create, generate
from .test_models_integration import concurrent


def message_run(runtime, run):
    return next(
        packet.event.payload
        for packet in runtime.reader.messages(run.session_id, CHAT).packets
        if packet.event.type == "run.upsert" and packet.run_id == str(run.id)
    )


@pytest.mark.parametrize("competitor", ["cancel", "expire"])
def test_approval_competes_atomically_with_cancel_or_expiry(targets, competitor):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            worker, models = executor(runtime)
            run = await execute(runtime, command(showcase="budget_proposal"), worker)
            assert run.status == "waiting"
            model_count = len(models.child_requests) + len(models.parent_requests)
            approve = decision(runtime, run)
            assert runtime.ticker is not None
            runtime.ticker.cancel()
            await asyncio.gather(runtime.ticker, return_exceptions=True)
            if competitor == "expire":
                with Session(engine) as tx, tx.begin():
                    wait = tx.get(AgentWait, approve.wait_id)
                    assert wait is not None
                    clock = tx.scalar(select(func.clock_timestamp()))
                    assert clock is not None
                    wait.created_at = clock - timedelta(minutes=1)
                    wait.expires_at = clock - timedelta(seconds=1)
                other = runtime.hitl.expire
            else:
                cancel = ControlCommand(requestId=uuid4(), expectedVersion=run.version)

                def other():
                    return control(runtime.store, run.id, "cancel", cancel, CHAT)

            outcomes = await asyncio.to_thread(
                concurrent,
                [
                    lambda: runtime.hitl.decide(
                        run.id, approve, CHAT, may_approve=True, boot_id=runtime.boot_id
                    ),
                    other,
                ],
            )
            settled = runtime.store.read_run(run.id)
            await runtime.publisher.flush(run.id)
            with Session(engine) as tx:
                wait = tx.get(AgentWait, approve.wait_id)
                assert wait is not None
                actions = tx.scalar(select(func.count()).select_from(AgentAction))
                assert tx.scalar(select(func.count()).select_from(AgentDemoEffect)) == 0
                if competitor == "cancel":
                    assert outcomes.count("version_conflict") == 1
                    assert (settled.status, wait.status, actions) in {
                        ("running", "approved", 1),
                        ("canceled", "canceled", 0),
                    }
                else:
                    assert settled.status == "completed"
                    assert settled.reason_code == "approval_expired"
                    assert wait.status == "expired" and actions == 0
                    assert (
                        sum(
                            isinstance(item, dict)
                            and item.get("code") == "approval_expired"
                            or isinstance(item, list)
                            and run.id in item
                            for item in outcomes
                        )
                        == 1
                    )
            assert message_run(runtime, settled).status == settled.status
            assert model_count == len(models.child_requests) + len(models.parent_requests)

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


class EventRunner:
    def __init__(self):
        self.models = SimpleNamespace()
        self.deliveries = 0

    async def run(self, command, context, control, emit):
        journal = current_execution.get()
        assert journal is not None

        async def ready():
            return {"ready": True}

        await journal.call("database", "root/readiness", {}, ready, dict)
        payload = await journal.external_event(
            "receipt",
            "receipt.confirmed",
            "synthetic-receipt-19",
            {
                "type": "object",
                "properties": {"amount": {"type": "integer", "minimum": 1}},
                "required": ["amount"],
                "additionalProperties": False,
            },
        )
        self.deliveries += 1
        return RunCompleted(
            status="completed",
            finalAnswer=f"已确认金额 {payload['amount']}。",
            file=AnalysisFileNone(status="none"),
        )


def test_trusted_event_http_requires_separate_identity_and_consumes_once(targets, monkeypatch):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            runtime.settings = runtime.settings.model_copy(
                update={"compass_runtime_event_token": SecretStr("isolated-event-identity-19")}
            )
            worker = EventRunner()
            app = FastAPI()
            app.include_router(internal_router)
            app.add_middleware(ModelBoundaryMiddleware)
            app.state.durable_runtime = runtime

            @app.exception_handler(ModelError)
            async def errors(request, error):
                return error_response(error)

            monkeypatch.setattr("compass_agent.api.models.get_model_service", lambda request: None)
            monkeypatch.setattr(
                "compass_agent.api.runs.get_agent_executor",
                lambda request, context, models: worker,
            )
            run = await execute(runtime, command(question="等待真实受信回执"), worker)
            assert run.status == "waiting"
            with Session(engine) as tx:
                wait = tx.scalars(select(AgentWait).where(AgentWait.run_id == run.id)).one()
                identifier, step_id = wait.id, wait.step_id
            body = {
                "eventId": str(uuid4()),
                "waitId": str(identifier),
                "eventType": "receipt.confirmed",
                "correlationKey": "synthetic-receipt-19",
                "payload": {"amount": 19},
            }
            path = f"/v1/internal/analysis/runs/{run.id}/events"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://isolated.test"
            ) as client:
                for headers in [
                    {},
                    {"Authorization": "Bearer " + runtime.settings.compass_agent_service_token},
                ]:
                    response = await client.post(path, json=body, headers=headers)
                    assert response.status_code == 401
                    assert "no-store" in response.headers["cache-control"]
                    assert runtime.store.read_run(run.id).status == "waiting"
                    assert worker.deliveries == 0
                headers = {"Authorization": "Bearer isolated-event-identity-19"}
                accepted = await client.post(path, json=body, headers=headers)
                assert accepted.status_code == 200, accepted.text
                await runtime.tasks[run.id]
                repeated = await client.post(path, json=body, headers=headers)
                assert repeated.status_code == 200 and repeated.json() == accepted.json()
                await runtime.tasks[run.id]
                assert worker.deliveries == 1
                final = runtime.store.read_run(run.id)
                assert final.status == "completed"
                assert any(
                    packet.event.type == "message.upsert"
                    and packet.event.payload.content.text == "已确认金额 19。"
                    for packet in runtime.reader.messages(final.session_id, CHAT).packets
                )
                with Session(engine) as tx:
                    attempts = tx.scalars(
                        select(AgentAttempt).where(AgentAttempt.step_id == step_id)
                    ).all()
                    assert len(attempts) == 1 and attempts[0].status == "completed"
                # Empty dedicated credentials disable this ingress even with a valid service token.
                runtime.settings = runtime.settings.model_copy(
                    update={"compass_runtime_event_token": SecretStr("")}
                )
                assert (await client.post(path, json=body, headers=headers)).status_code == 401

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_same_source_drafts_dedupe_across_runs_and_expired_offer_cannot_save(targets):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            drafts = []
            for _ in range(3):
                worker, _ = executor(runtime)
                run = await execute(
                    runtime, command(question=DYNAMIC, showcase="dynamic_workflow"), worker
                )
                assert run.status == "completed"
                offered = next(
                    packet.event.payload.value
                    for packet in runtime.reader.messages(run.session_id, CHAT).packets
                    if packet.event.type == "view.upsert"
                    and packet.event.payload.kind == "workflow"
                )
                drafts.append((run, UUID(offered.draft_id)))
            resources = RuntimeResources(runtime.store)
            saved = resources.confirm(CHAT, drafts[0][1], "跨运行保存名称")
            duplicate = resources.confirm(CHAT, drafts[1][1], "同源重复保存")
            assert saved is not None and duplicate is not None
            assert saved.asset_id == duplicate.asset_id
            assert duplicate.name == saved.name == "跨运行保存名称"
            for run, identifier in drafts[:2]:
                await runtime.publisher.flush(run.id)
                saved_view = next(
                    packet.event.payload.value
                    for packet in runtime.reader.messages(run.session_id, CHAT).packets
                    if packet.event.type == "view.upsert"
                    and packet.event.payload.kind == "workflow"
                )
                assert saved_view.status == "saved"
                assert saved_view.asset_id == str(saved.asset_id)
                assert saved_view.draft.name == "跨运行保存名称"
                repeated = resources.confirm(CHAT, identifier, "重复确认")
                assert repeated is not None and repeated.asset_id == saved.asset_id
            with Session(engine) as tx, tx.begin():
                expired = tx.get(AgentWorkflowDraft, drafts[2][1])
                assert expired is not None
                expired.expires_at = now() - timedelta(seconds=1)
                assert tx.scalar(select(func.count()).select_from(WorkflowAsset)) == 1
            for action in [
                lambda: resources.get(CHAT, drafts[2][1]),
                lambda: resources.confirm(CHAT, drafts[2][1], "已过期"),
            ]:
                with pytest.raises(ModelError, match="draft_expired") as denied:
                    action()
                assert denied.value.status == 410
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(WorkflowAsset)) == 1

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_catalog_change_blocks_recovery_before_any_repeated_database_call(targets):
    engine = prepare(targets)
    calls = []

    class CatalogRunner:
        def __init__(self, changed=False):
            self.models = SimpleNamespace()
            registered = python_analysis_tool()
            if changed:
                assert registered.definition is not None
                definition = registered.definition.model_copy(deep=True)
                definition.function.description += " Changed revision."
                registered = replace(registered, definition=definition)
            self.catalog = ToolRegistry([registered])

        async def run(self, command, context, control, emit):
            journal = current_execution.get()
            assert journal is not None
            await asyncio.to_thread(journal.freeze_catalog, self.catalog)

            async def count_rows():
                with engine.connect() as connection:
                    result = connection.scalar(select(func.count()).select_from(DemoSale))
                calls.append(result)
                return {"rows": result}

            await journal.call("database", "root/read", {}, count_rows, dict)
            raise RecoveryStop("injected_after_database_checkpoint")

    async def scenario():
        async with service(engine) as runtime:
            run = await execute(runtime, command(question="目录版本恢复检查"), CatalogRunner())
            assert run.status == "paused" and len(calls) == 1
            with Session(engine) as tx:
                before = tx.scalars(select(AgentAttempt).where(AgentAttempt.run_id == run.id)).all()
                identity = [(item.id, item.status, item.output_sha256) for item in before]
        async with service(engine) as restarted:
            current = restarted.store.read_run(run.id)
            control(
                restarted.store,
                run.id,
                "resume",
                ControlCommand(requestId=uuid4(), expectedVersion=current.version),
                CHAT,
            )
            restarted.schedule(run.id, CatalogRunner(changed=True), CHAT)
            await restarted.tasks[run.id]
            current = restarted.store.read_run(run.id)
            assert current.status == "paused" and current.reason_code == "tool_catalog_changed"
            assert len(calls) == 1
            with Session(engine) as tx:
                after = tx.scalars(select(AgentAttempt).where(AgentAttempt.run_id == run.id)).all()
                assert [(item.id, item.status, item.output_sha256) for item in after] == identity

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_real_model_retry_attempts_remain_linked_to_durable_run_step_and_checkpoint(targets):
    engine = prepare(targets)
    repository = ModelRepository(
        engine, SecretStore(os.environ["COMPASS_MODEL_ENCRYPTION_KEY"]), ORIGINS
    )
    upstream = ProviderFixture()
    models = ModelService(
        repository, create_runtime(repository.secrets, upstream.transport), gate=ExecutionGate()
    )
    _, provider = create(repository, alias="Durable retry " + uuid4().hex)
    call_id = uuid4()
    request = generate("E2E_RETRY_429_ONCE 实际重试关联")

    class RetryRunner:
        def __init__(self):
            self.models = models

        async def run(self, command, context, control, emit):
            journal = current_execution.get()
            assert journal is not None

            async def invoke():
                prepared = await models.prepare(call_id, provider.provider_id, request, CHAT)
                return await models.run(
                    prepared, request, logical_policy=LogicalPolicy(max_attempts=2)
                )

            result = await journal.call(
                "model",
                "root/model:1",
                {"request": request.model_dump(mode="json")},
                invoke,
                CallResponse,
            )
            assert result.status == "completed" and result.execution is not None
            assert len(result.execution.attempts) == 2
            return RunCompleted(
                status="completed", finalAnswer=result.text, file=AnalysisFileNone(status="none")
            )

    async def scenario():
        async with service(engine) as runtime:
            run = await execute(
                runtime, command(question=request.messages[0].content), RetryRunner()
            )
            assert run.status == "completed" and len(upstream.requests) == 2
            with Session(engine) as tx:
                call = tx.get(ModelCall, call_id)
                assert call is not None and call.run_id == run.id and call.agent_attempt_id
                logical = tx.get(AgentAttempt, call.agent_attempt_id)
                assert logical is not None and logical.run_id == run.id
                step = tx.get(AgentStep, logical.step_id)
                assert step is not None and step.kind == "model" and step.run_id == run.id
                attempts = tx.scalars(
                    select(ModelAttempt)
                    .where(ModelAttempt.call_id == call_id)
                    .order_by(ModelAttempt.number)
                ).all()
                assert [item.status for item in attempts] == ["failed", "completed"]
                assert all(item.sent and item.origin == "live" for item in attempts)
                assert all(item.output_content and item.output_sha256 for item in attempts)
                assert all(item.reserved_tokens > 0 for item in attempts)
                assert call.input_message_refs
                logical_identity = logical.id, logical.output_sha256
            snapshot = runtime.reader.messages(run.session_id, CHAT)
        async with service(engine) as restarted:
            after = restarted.reader.messages(run.session_id, CHAT)
            assert after == snapshot and len(upstream.requests) == 2
            with Session(engine) as tx:
                logical = tx.get(AgentAttempt, logical_identity[0])
                assert logical is not None and logical.output_sha256 == logical_identity[1]
                assert tx.scalar(select(func.count()).select_from(ModelAttempt)) == 2

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_real_classifier_fallback_preserves_each_attempt_under_original_run(targets):
    from compass_agent.runtime.service import RunService

    from .test_intent_routing import configured

    engine = prepare(targets)
    repository = ModelRepository(
        engine, SecretStore(os.environ["COMPASS_MODEL_ENCRYPTION_KEY"]), ORIGINS
    )
    upstream = ProviderFixture()
    models = ModelService(
        repository, create_runtime(repository.secrets, upstream.transport), gate=ExecutionGate()
    )
    _, _, routing, _, flash, jev = configured((repository, upstream, models))
    original = upstream.handle

    async def unavailable_jev(request):
        if request.url.path.endswith("/systemone"):
            upstream.requests.append(request)
            return httpx.Response(503, json={"error": {"message": "controlled unavailable"}})
        return await original(request)

    upstream.handle = unavailable_jev

    async def scenario():
        async with service(engine) as runtime:
            worker = RunService(models, routing, lambda _: None)
            run = await execute(
                runtime,
                command(
                    question="你好呀，讲个笑话", selection={"mode": "auto", "provider_id": None}
                ),
                worker,
            )
            assert run.status == "completed", run.reason_code
            assert len(upstream.requests) == 3
            with Session(engine) as tx:
                rows = tx.execute(
                    select(ModelAttempt, ModelCall, AgentStep)
                    .join(ModelCall, ModelAttempt.call_id == ModelCall.call_id)
                    .join(AgentAttempt, ModelCall.agent_attempt_id == AgentAttempt.id)
                    .join(AgentStep, AgentAttempt.step_id == AgentStep.id)
                    .where(ModelCall.run_id == run.id)
                ).all()
                assert len(rows) == 3
                assert {(item.provider_id, item.status) for item, _, _ in rows} == {
                    (jev, "failed"),
                    (flash, "completed"),
                }
                assert sum(step.kind == "routing" for _, _, step in rows) == 2
                assert sum(step.kind == "model" for _, _, step in rows) == 1
                assert all(
                    call.run_id == run.id and step.run_id == run.id for _, call, step in rows
                )
                assert all(item.sent and item.reserved_tokens > 0 for item, _, _ in rows)
                assert all(item.output_content and item.output_sha256 for item, _, _ in rows)
                ids = {item.id for item, _, _ in rows}
        async with service(engine) as restarted:
            assert restarted.store.read_run(run.id).status == "completed"
            assert len(upstream.requests) == 3
            with Session(engine) as tx:
                assert set(tx.scalars(select(ModelAttempt.id)).all()) == ids

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_parallel_workflow_process_exit_after_host_commit_replays_without_child_dispatch(
    targets, tmp_path
):
    import json
    import socket
    import subprocess
    import sys
    import time
    from collections import Counter
    from pathlib import Path

    from compass_agent.runtime.entities import AgentCheckpoint, AgentRun

    from .test_agent_run import auth_headers
    from .workflow_fixture import SOURCE

    engine = prepare(targets)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    audit_path = tmp_path / "workflow-calls.jsonl"
    log_path = tmp_path / "workflow-crash.log"
    env = {
        **os.environ,
        "COMPASS_AGENT_SERVICE_TOKEN": "run-service-token",
        "COMPASS_CONTROLLED_AUTONOMY_ENABLED": "true",
        "COMPASS_HYBRID_WORKFLOW_ENABLED": "true",
        "COMPASS_TEST_CRASH_BOUNDARY": "host_result_committed",
        "COMPASS_TEST_CRASH_HOST_RESULTS": "3",
        "COMPASS_TEST_CALL_AUDIT": str(audit_path),
        "COMPASS_TEST_REAL_MODEL": "",
    }
    child = None
    log = log_path.open("w")

    def start():
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "apps.agent.tests.durable_process_fixture:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--timeout-graceful-shutdown",
                "2",
            ],
            env=env,
            cwd=Path(__file__).resolve().parents[3],
            stdout=log,
            stderr=log,
        )
        for _ in range(150):
            assert process.poll() is None, log_path.read_text()
            try:
                if httpx.get(origin + "/readyz", timeout=1).status_code == 200:
                    return process
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        process.terminate()
        process.wait(timeout=8)
        pytest.fail("isolated Workflow Agent readiness timed out")

    def audit_rows():
        return [json.loads(line) for line in audit_path.read_text().splitlines()]

    def accepted_attempts(tx, identifier):
        return {
            row.id: (
                row.step_id,
                row.number,
                row.output_sha256,
                row.dispatched_at,
                row.finished_at,
                row.delivery_no,
            )
            for row in tx.scalars(
                select(AgentAttempt).where(
                    AgentAttempt.run_id == identifier, AgentAttempt.status == "completed"
                )
            )
        }

    try:
        child = start()
        with httpx.Client(base_url=origin, headers=auth_headers(CHAT), timeout=15) as client:
            submitted = client.post(
                "/v1/analysis/sessions/submit",
                json=command(question=DYNAMIC, showcase="dynamic_workflow").model_dump(
                    mode="json", by_alias=True
                ),
            )
            assert submitted.status_code == 202, submitted.text
            receipt = submitted.json()
            identifier = UUID(receipt["runId"])
            assert child.wait(timeout=45) == 86
            before_audit = audit_rows()
            assert before_audit[-1] == {
                "kind": "boundary",
                "runId": str(identifier),
                "hostResults": 3,
            }
            assert (
                sum(
                    row["kind"] == "model"
                    and row["phase"] == "child"
                    and row["state"] == "completed"
                    for row in before_audit
                )
                == 6
            )
            assert (
                sum(row["kind"] == "retail" and row["state"] == "completed" for row in before_audit)
                == 3
            )
            with Session(engine) as tx:
                run = tx.get(AgentRun, identifier)
                assert run is not None and run.status == "running"
                before = accepted_attempts(tx, identifier)
                workflow = tx.scalars(
                    select(AgentStep).where(
                        AgentStep.run_id == identifier, AgentStep.kind == "workflow"
                    )
                ).one()
                definition = workflow.definition_snapshot
                assert definition["source"] == SOURCE
                host_rows = tx.execute(
                    select(AgentStep, AgentAttempt)
                    .join(AgentAttempt, AgentStep.accepted_attempt_id == AgentAttempt.id)
                    .where(AgentStep.run_id == identifier, AgentStep.kind == "workflow_host")
                    .order_by(AgentAttempt.delivery_no)
                ).all()
                assert len(host_rows) == 3
                delivery_order = [
                    (step.node_key, attempt.id, attempt.delivery_no) for step, attempt in host_rows
                ]
                assert {int(key.rsplit(":", 1)[1]) for key, _, _ in delivery_order} == {1, 2, 3}
                checkpoint = tx.get(AgentCheckpoint, (identifier, run.checkpoint_no))
                assert checkpoint is not None
                completed_ids = {ref["attemptId"] for ref in checkpoint.completed_refs}
                assert {str(attempt.id) for _, attempt in host_rows} <= completed_ids
                workflow_id = workflow.id
            env["COMPASS_TEST_CRASH_BOUNDARY"] = ""
            child = start()
            with Session(engine) as tx:
                run = tx.get(AgentRun, identifier)
                assert run is not None and run.status == "paused"
                version = run.version
                assert accepted_attempts(tx, identifier) == before
            resumed = client.post(
                f"/v1/analysis/runs/{identifier}/resume",
                json={"requestId": str(uuid4()), "expectedVersion": version},
            )
            assert resumed.status_code == 200, resumed.text
            for _ in range(300):
                with Session(engine) as tx:
                    run = tx.get(AgentRun, identifier)
                    assert run is not None
                    if run.status in {"completed", "failed", "paused", "canceled"}:
                        # Scheduling may briefly retain paused before the task claims its epoch.
                        if run.status != "paused" or run.reason_code:
                            break
                time.sleep(0.1)
            assert run.status == "completed", (run.status, run.reason_code)
            with Session(engine) as tx:
                after = accepted_attempts(tx, identifier)
                assert {key: after[key] for key in before} == before
                workflow = tx.get(AgentStep, workflow_id)
                assert workflow is not None and workflow.definition_snapshot == definition
                host_rows = tx.execute(
                    select(AgentStep.node_key, AgentAttempt.id, AgentAttempt.delivery_no)
                    .join(AgentAttempt, AgentStep.accepted_attempt_id == AgentAttempt.id)
                    .where(AgentStep.run_id == identifier, AgentStep.kind == "workflow_host")
                    .order_by(AgentAttempt.delivery_no)
                ).all()
                assert [tuple(row) for row in host_rows] == delivery_order
            after_audit = audit_rows()
            before_children = [
                row for row in before_audit if row["kind"] == "model" and row["phase"] == "child"
            ]
            after_children = [
                row for row in after_audit if row["kind"] == "model" and row["phase"] == "child"
            ]
            assert after_children == before_children
            assert [row for row in after_audit if row["kind"] == "retail"] == [
                row for row in before_audit if row["kind"] == "retail"
            ]
            assert all(
                count == 1
                for count in Counter(
                    row["callId"]
                    for row in after_audit
                    if row["kind"] == "model" and row["state"] == "started"
                ).values()
            )
            draft = None
            snapshot = None
            for _ in range(100):
                snapshot = client.get(f"/v1/analysis/sessions/{receipt['sessionId']}/messages")
                assert snapshot.status_code == 200
                draft = next(
                    (
                        packet["event"]["payload"]["value"]
                        for packet in snapshot.json()["packets"]
                        if packet["event"]["type"] == "view.upsert"
                        and packet["event"]["payload"]["kind"] == "workflow"
                    ),
                    None,
                )
                if draft:
                    break
                time.sleep(0.1)
            assert snapshot is not None
            assert draft is not None, snapshot.text
            assert draft["draft"]["scriptSource"] == SOURCE
            saved = client.post(
                f"/v1/analysis/workflows/drafts/{draft['draftId']}/confirm",
                json={"name": "真实并行进程恢复后保存"},
            )
            assert saved.status_code == 200, saved.text
            repeated = client.post(
                f"/v1/analysis/workflows/drafts/{draft['draftId']}/confirm",
                json={"name": "重复保存"},
            )
            assert (
                repeated.status_code == 200
                and repeated.json()["assetId"] == saved.json()["assetId"]
            )
            assert audit_rows() == after_audit
    finally:
        if child and child.poll() is None:
            child.terminate()
            child.wait(timeout=10)
        log.close()
        engine.dispose()
