"""Lesson 19 acceptance against isolated PostgreSQL databases and real Redis Streams."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from compass_agent.models.errors import ModelError
from compass_agent.runtime.commands import context_reset, control
from compass_agent.runtime.control import RunRegistry
from compass_agent.runtime.durable_service import DurableRuntime
from compass_agent.runtime.entities import AgentCommand, AgentDemoEffect, AgentRun, AgentWait
from compass_agent.runtime.journal import RecoveryStop
from compass_agent.runtime.resources import RuntimeResources
from compass_agent.runtime.store import now
from compass_agent.schemas import ControlCommand, DecisionCommand, SessionSubmit, TenantScope
from compass_agent.settings import Settings
from compass_agent.workflows.assets import WorkflowAssets
from compass_agent.workflows.drafts import WorkflowDrafts
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import Session

from .test_agent_run import CHAT
from .test_database_tools_integration import db
from .test_database_tools_integration import targets as targets
from .workflow_fixture import make_executor

QUESTION = (
    "请按固定的预算提案流程，查询 Retail 在 2025-11-17 至 2025-11-23 和 "
    "2025-11-24 至 2025-11-30 的渠道实付，生成待人工审批的预算调整提案。"
)
DYNAMIC = (
    "对比 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30，"
    "找出实付额变化最大的渠道，再并行拆解前三项商品贡献并独立复核。"
)


def command(**fields):
    return SessionSubmit.model_validate(
        {
            "requestId": str(uuid4()),
            "question": QUESTION,
            "selection": {"mode": "fixed", "provider_id": "40000000-0000-0000-0000-000000000004"},
            **fields,
        }
    )


def prepare(targets):
    url, _ = targets("durable")
    db.migrate()
    return create_engine(url)


@asynccontextmanager
async def service(engine):
    value = DurableRuntime(engine, Settings(), RunRegistry())

    async def allowed(context, **kwargs):
        return None

    value.access.check = allowed
    await value.start()
    assert value.store.ready
    try:
        yield value
    finally:
        ids = list(value.tasks)
        await value.close()
        # Keep per-Run streams for restart scenarios; TTL owns terminal cleanup.
        assert all(task.done() for identifier, task in value.tasks.items() if identifier in ids)


def executor(service):
    assert isinstance(CHAT.scope, TenantScope)
    return make_executor(
        WorkflowAssets(service.store.engine),
        os.environ["COMPASS_WORKFLOW_E2E_RETAIL_DSN"],
        CHAT.scope,
        workflow_drafts=WorkflowDrafts(RuntimeResources(service.store)),
    )


async def execute(service, value, worker):
    receipt = await asyncio.to_thread(service.store.submit, value, CHAT)
    identifier = UUID(receipt["runId"])
    service.schedule(identifier, worker, CHAT)
    await asyncio.wait_for(service.tasks[identifier], 35)
    return service.store.read_run(identifier)


def decision(service, run, choice="approve"):
    snapshot = service.reader.messages(run.session_id, CHAT)
    wait = next(
        p.event.payload.value
        for p in snapshot.packets
        if p.event.type == "view.upsert" and p.event.payload.kind == "approval"
    )
    return DecisionCommand.model_validate(
        {
            "requestId": str(uuid4()),
            "expectedVersion": run.version,
            "waitId": wait.wait_id,
            "proposalId": wait.proposal_id,
            "proposalRevision": wait.proposal_revision,
            "proposalDigest": wait.proposal_digest,
            "decisionId": str(uuid4()),
            "decision": choice,
        }
    )


def test_atomic_first_submit_idempotency_scope_and_busy(targets):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            value = command()
            accepted = await asyncio.gather(
                *(asyncio.to_thread(runtime.store.submit, value, CHAT) for _ in range(8))
            )
            assert all(item == accepted[0] for item in accepted)
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentRun)) == 1
                assert tx.scalar(select(func.count()).select_from(AgentCommand)) == 1
            with pytest.raises(ModelError, match="request_conflict"):
                runtime.store.submit(value.model_copy(update={"question": "different"}), CHAT)
            run = runtime.store.read_run(UUID(accepted[0]["runId"]))
            assert "constraints" not in run.config_snapshot["command"]
            assert runtime.store.history_command(run.id).constraints.timeout_seconds == 180
            bounded = command(constraints={"plan": "required", "maxSteps": 2, "timeoutSeconds": 5})
            bounded_receipt = runtime.store.submit(bounded, CHAT)
            bounded_run = UUID(bounded_receipt["runId"])
            assert runtime.store.history_command(bounded_run).constraints == bounded.constraints
            assert runtime.store.submit(bounded, CHAT) == bounded_receipt
            with pytest.raises(ModelError, match="request_conflict"):
                runtime.store.submit(
                    bounded.model_copy(update={"constraints": value.constraints}), CHAT
                )
            with pytest.raises(ModelError, match="session_busy"):
                runtime.store.submit(command(sessionId=str(run.session_id)), CHAT)
            with pytest.raises(ModelError, match="not_found"):
                runtime.store.read_run(run.id, CHAT.model_copy(update={"actor_user_id": uuid4()}))

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_budget_wait_survives_restart_and_effect_commit_crash_is_at_most_once(targets):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            worker, models = executor(runtime)
            run = await execute(runtime, command(showcase="budget_proposal"), worker)
            assert run.status == "waiting"
            original_calls = len(models.child_requests)
            approval = decision(runtime, run)
            receipt = runtime.hitl.decide(
                run.id, approval, CHAT, may_approve=True, boot_id=runtime.boot_id
            )
            assert runtime.hitl.decide(run.id, approval, CHAT, may_approve=True) == receipt

            async def fault(name, identifier):
                if name == "effect_committed":
                    raise RecoveryStop("injected_process_exit")

            runtime.fault = fault
            runtime.schedule(run.id, worker, CHAT)
            await runtime.tasks[run.id]
            assert runtime.store.read_run(run.id).status == "paused"
            assert len(models.child_requests) == original_calls
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentDemoEffect)) == 1
        async with service(engine) as restarted:
            worker, models = executor(restarted)
            restarted.schedule(run.id, worker, CHAT)
            await restarted.tasks[run.id]
            result = restarted.store.read_run(run.id)
            assert result.status == "completed"
            assert not models.child_requests
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentDemoEffect)) == 1
            snapshot = restarted.reader.messages(result.session_id, CHAT)
            assert any(
                p.event.type == "message.upsert" and "已批准" in p.event.payload.content.text
                for p in snapshot.packets
            )

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


@pytest.mark.parametrize("choice", ["reject", "expire"])
def test_reject_or_expire_preserves_analysis_without_new_model_calls(targets, choice):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            worker, models = executor(runtime)
            run = await execute(runtime, command(showcase="budget_proposal"), worker)
            assert run.status == "waiting"
            calls = len(models.child_requests)
            value = decision(runtime, run, "reject" if choice == "reject" else "approve")
            if choice == "expire":
                with engine.begin() as conn:
                    conn.execute(
                        update(AgentWait)
                        .where(AgentWait.id == value.wait_id)
                        .values(
                            created_at=now() - timedelta(hours=1),
                            expires_at=now() - timedelta(seconds=1),
                        )
                    )
            receipt = runtime.hitl.decide(run.id, value, CHAT, may_approve=choice == "expire")
            assert receipt["status"] == "completed"
            await runtime.publisher.flush(run.id)
            assert runtime.store.read_run(run.id).public_view["run"]["status"] == "completed"
            assert len(models.child_requests) == calls
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentDemoEffect)) == 0

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_quickjs_host_receipt_replay_and_draft_survive_restart(targets):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            worker, models = executor(runtime)
            seen = False

            async def fault(name, identifier):
                nonlocal seen
                if name == "host_result_committed" and not seen:
                    seen = True
                    raise RecoveryStop("injected_host_delivery_exit")

            runtime.fault = fault
            run = await execute(
                runtime, command(question=DYNAMIC, showcase="dynamic_workflow"), worker
            )
            assert seen and run.status == "paused"
            before = len(models.child_requests) + len(models.parent_requests)
        async with service(engine) as restarted:
            worker, models = executor(restarted)
            run = restarted.store.read_run(run.id)
            receipt = control(
                restarted.store,
                run.id,
                "resume",
                ControlCommand(requestId=uuid4(), expectedVersion=run.version),
                CHAT,
            )
            assert receipt["status"] == "paused"
            restarted.schedule(run.id, worker, CHAT)
            await restarted.tasks[run.id]
            run = restarted.store.read_run(run.id)
            assert run.status == "completed", run.reason_code
            assert before + len(models.child_requests) + len(models.parent_requests) <= 10
            snapshot = restarted.reader.messages(run.session_id, CHAT)
            draft = next(
                p.event.payload.value
                for p in snapshot.packets
                if p.event.type == "view.upsert" and p.event.payload.kind == "workflow"
            )
            resources = RuntimeResources(restarted.store)
            saved = resources.confirm(CHAT, UUID(draft.draft_id), "恢复后的工作流")
            repeated = resources.confirm(CHAT, UUID(draft.draft_id), "重复确认")
            assert saved is not None and repeated is not None
            assert repeated.asset_id == saved.asset_id

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_control_versions_pause_resume_and_wait_cancel_preserve_terminal_state(targets):
    from compass_agent.runtime.entities import AgentStep
    from compass_agent.runtime.journal import ExecutionJournal

    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            accepted = runtime.store.submit(command(), CHAT)
            identifier = UUID(accepted["runId"])
            await runtime.publisher.flush(identifier)
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            await runtime.publisher.flush(identifier)
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            step, attempt, _ = journal.prepare("database", "query:1", {"query": "fixture"}, None)
            journal.dispatched(attempt)
            journal.accept(step, attempt, {"result": 7, "budget": {}, "continuation": None})
            run = runtime.store.read_run(identifier)
            commands = [
                ControlCommand(requestId=uuid4(), expectedVersion=run.version) for _ in range(2)
            ]
            outcomes = await asyncio.gather(
                *(
                    asyncio.to_thread(control, runtime.store, identifier, "pause", value, CHAT)
                    for value in commands
                ),
                return_exceptions=True,
            )
            assert sum(isinstance(value, dict) for value in outcomes) == 1
            assert [value.code for value in outcomes if isinstance(value, ModelError)] == [
                "version_conflict"
            ]
            with pytest.raises(RecoveryStop) as stopped:
                await journal.gate()
            assert stopped.value.reason == "user_paused"
            await runtime.pause_interrupted(identifier, epoch, stopped.value.reason)
            paused = runtime.store.read_run(identifier)
            assert paused.status == "paused" and paused.checkpoint_no == 1
            control(
                runtime.store,
                identifier,
                "resume",
                ControlCommand(requestId=uuid4(), expectedVersion=paused.version),
                CHAT,
            )
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            recovered = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            recovered.validate_checkpoint()
            assert recovered.prepare("database", "query:1", {"query": "fixture"}, None) == (
                step,
                attempt,
                {"result": 7, "budget": {}, "continuation": None},
            )
            runtime.store.finish(identifier, epoch, "completed", answer="7")
            with pytest.raises(ModelError, match="run_terminal"):
                control(
                    runtime.store,
                    identifier,
                    "resume",
                    ControlCommand(
                        requestId=uuid4(),
                        expectedVersion=runtime.store.read_run(identifier).version,
                    ),
                    CHAT,
                )
            worker, _ = executor(runtime)
            waiting = await execute(runtime, command(showcase="budget_proposal"), worker)
            cancel = ControlCommand(requestId=uuid4(), expectedVersion=waiting.version)
            result = control(runtime.store, waiting.id, "cancel", cancel, CHAT)
            assert result["status"] == "canceled"
            assert control(runtime.store, waiting.id, "cancel", cancel, CHAT) == result
            await runtime.publisher.flush(waiting.id)
            with Session(engine) as tx:
                assert (
                    tx.scalar(
                        select(func.count())
                        .select_from(AgentStep)
                        .where(AgentStep.run_id == waiting.id, AgentStep.status == "waiting")
                    )
                    == 0
                )
                assert tx.scalar(select(func.count()).select_from(AgentDemoEffect)) == 0
            assert not any(
                value["value"].get("status") in {"waiting", "running"}
                for value in runtime.store.read_run(waiting.id).public_view["objects"].values()
                if value["kind"] == "execution.node"
            )

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_approval_rejects_wrong_proposal_scope_and_revoked_approver_before_effect(targets):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            worker, _ = executor(runtime)
            run = await execute(runtime, command(showcase="budget_proposal"), worker)
            approval = decision(runtime, run)
            for update_fields in ({"proposal_revision": 2}, {"proposal_digest": "0" * 64}):
                with pytest.raises(ModelError, match="proposal_conflict"):
                    runtime.hitl.decide(
                        run.id, approval.model_copy(update=update_fields), CHAT, may_approve=True
                    )
            with pytest.raises(ModelError, match="forbidden"):
                runtime.hitl.decide(run.id, approval, CHAT, may_approve=False)
            assert isinstance(CHAT.scope, TenantScope)
            stranger = CHAT.model_copy(
                update={"scope": CHAT.scope.model_copy(update={"workspace_id": uuid4()})}
            )
            with pytest.raises(ModelError, match="not_found"):
                runtime.hitl.decide(run.id, approval, stranger, may_approve=True)
            runtime.hitl.decide(run.id, approval, CHAT, may_approve=True, boot_id=runtime.boot_id)

            async def revoked(context, *, approval=False):
                if approval:
                    raise ModelError("forbidden", 403)

            runtime.access.check = revoked
            runtime.schedule(run.id, worker, CHAT)
            await runtime.tasks[run.id]
            paused = runtime.store.read_run(run.id)
            assert paused.status == "paused" and paused.reason_code == "forbidden"
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentDemoEffect)) == 0

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


@pytest.mark.parametrize("failure", ["forbidden", "stream_unavailable"])
def test_admitted_command_failure_exposes_resumable_state_without_dispatch(targets, failure):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            accepted = runtime.store.submit(command(), CHAT)
            worker, models = executor(runtime)

            async def unavailable(*args, **kwargs):
                raise ModelError(failure, 403 if failure == "forbidden" else 503)

            original_flush = runtime.publisher.flush
            if failure == "forbidden":
                runtime.access.check = unavailable
            else:
                runtime.publisher.flush = unavailable
            identifier = UUID(accepted["runId"])
            runtime.schedule(identifier, worker, CHAT)
            await runtime.tasks[identifier]
            run = runtime.store.read_run(identifier)
            assert run.status == "paused" and run.reason_code == failure
            assert run.execution_epoch is None and run.recovery_status == "required"
            assert not models.child_requests and not models.parent_requests
            runtime.publisher.flush = original_flush
            async with asyncio.timeout(10):
                while not runtime.owner_healthy:
                    await asyncio.sleep(0.05)
            await runtime.publisher.flush(identifier)
            assert runtime.store.read_run(identifier).public_view["run"]["status"] == "paused"

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_history_and_context_reset_use_server_messages(targets):
    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            session_id = None
            for index in range(13):
                receipt = runtime.store.submit(
                    command(question=f"question {index}", sessionId=session_id), CHAT
                )
                session_id = receipt["sessionId"]
                identifier = UUID(receipt["runId"])
                await runtime.publisher.flush(identifier)
                epoch = runtime.store.claim(identifier, runtime.boot_id)
                await runtime.publisher.flush(identifier)
                runtime.store.finish(identifier, epoch, "completed", answer=f"answer {index}")
                await runtime.publisher.flush(identifier)
            page = runtime.reader.messages(UUID(session_id), CHAT)
            assert page.page is not None
            assert len(page.cursors) == 10 and page.page.next_cursor
            older = runtime.reader.messages(UUID(session_id), CHAT, cursor=page.page.next_cursor)
            assert len(older.cursors) == 3
            assert not {c.run_id for c in page.cursors} & {c.run_id for c in older.cursors}
            latest = runtime.reader.sessions(CHAT).items[0]
            context_reset(
                runtime.store,
                UUID(session_id),
                ControlCommand(requestId=uuid4(), expectedVersion=latest.version),
                CHAT,
            )
            receipt = runtime.store.submit(command(sessionId=session_id), CHAT)
            assert runtime.store.history_command(UUID(receipt["runId"])).history == []
            assert len(runtime.reader.messages(UUID(session_id), CHAT).cursors) == 10

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_outbox_lost_ack_partial_batch_projection_and_stream_loss(targets):
    from compass_agent.runtime.entities import AgentMessage
    from compass_agent.runtime.journal import ExecutionJournal
    from compass_agent.runtime.redis_stream import complete_prefix
    from redis.exceptions import ConnectionError as RedisConnectionError

    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            receipt = runtime.store.submit(command(), CHAT)
            identifier = UUID(receipt["runId"])
            run = runtime.store.read_run(identifier)
            box = runtime.store.pending(identifier)[0]
            original = runtime.streams.writer.xadd

            async def lost_ack(*args, **kwargs):
                await original(*args, **kwargs)
                raise RedisConnectionError("injected lost reply")

            runtime.streams.writer.xadd = lost_ack
            await runtime.streams.append(
                run,
                box.payload["packets"][0],
                outbox=box.id,
                index=0,
                count=len(box.payload["packets"]),
            )
            runtime.streams.writer.xadd = original
            assert complete_prefix(await runtime.streams.rows(identifier)) == []
            assert runtime.store.read_run(identifier).projected_seq == "0-0"
            await runtime.publisher.flush(identifier)
            rows = await runtime.streams.rows(identifier)
            assert len(rows) == len(box.payload["packets"])
            assert len({row[1]["packet"]["packetId"] for row in rows}) == len(rows)
            assert runtime.store.pending(identifier) == []
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            await runtime.publisher.flush(identifier)
            assert await runtime.streams.reader.ttl(runtime.streams.key(identifier)) == -1
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            await journal.text_delta("已接收的增量")
            # Observe the asynchronous publisher rather than assuming one timer tick
            # finishes all database work within 100 ms under the full acceptance load.
            async with asyncio.timeout(5):
                while True:
                    with Session(engine) as tx:
                        message = tx.scalars(
                            select(AgentMessage).where(
                                AgentMessage.run_id == identifier,
                                AgentMessage.role == "assistant",
                                AgentMessage.channel == "conversation",
                            )
                        ).one()
                        if (
                            message.public_content
                            and message.public_content["text"] == "已接收的增量"
                        ):
                            break
                    await asyncio.sleep(0.05)
            await runtime.streams.writer.delete(runtime.streams.key(identifier))
            with pytest.raises(ModelError, match="stream_data_lost"):
                await runtime.streams.validate(runtime.store.read_run(identifier))
            runtime.store.blocked(identifier, "stream_data_lost")
            snapshot = runtime.reader.messages(run.session_id, CHAT)
            state = next(p.event.payload for p in snapshot.packets if p.event.type == "run.upsert")
            assert state.recovery_status == "blocked" and state.status == "paused"
            assert not await runtime.streams.reader.exists(runtime.streams.key(identifier))
            with pytest.raises(ModelError, match="resume_blocked"):
                control(
                    runtime.store,
                    identifier,
                    "resume",
                    ControlCommand(
                        requestId=uuid4(),
                        expectedVersion=runtime.store.read_run(identifier).version,
                    ),
                    CHAT,
                )

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_terminal_ttl_and_checkpoint_unknown_or_corrupt_never_dispatch(targets):
    from compass_agent.runtime.entities import AgentCheckpoint
    from compass_agent.runtime.journal import ExecutionJournal

    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            accepted = runtime.store.submit(command(), CHAT)
            identifier = UUID(accepted["runId"])
            await runtime.publisher.flush(identifier)
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            await runtime.publisher.flush(identifier)
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            step, attempt, _ = journal.prepare("database", "read:1", {"query": "fixture"}, None)
            journal.dispatched(attempt)
            with pytest.raises(ModelError, match="execution_unknown"):
                journal.validate_checkpoint()
            journal.accept(
                step, attempt, {"result": {"value": 5}, "budget": {}, "continuation": None}
            )
            journal.validate_checkpoint()
            with Session(engine) as tx, tx.begin():
                checkpoint = tx.get(AgentCheckpoint, (identifier, 1))
                assert checkpoint is not None
                checkpoint.budget_state = {"schemaVersion": 1, "activeMs": 0, "receipts": []}
            with pytest.raises(ModelError, match="checkpoint_invalid"):
                journal.validate_checkpoint()
            runtime.store.finish(identifier, epoch, "completed", answer="committed")
            await runtime.publisher.flush(identifier)
            assert 3500 <= await runtime.streams.reader.ttl(runtime.streams.key(identifier)) <= 3600
            await runtime.streams.writer.delete(runtime.streams.key(identifier))
            with pytest.raises(ModelError, match="history_reload_required"):
                await runtime.streams.validate(runtime.store.read_run(identifier))
            snapshot = runtime.reader.messages(UUID(accepted["sessionId"]), CHAT)
            assert any(
                p.event.type == "message.upsert" and p.event.payload.content.text == "committed"
                for p in snapshot.packets
            )

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_artifact_atomic_idempotency_scope_and_corruption_blocks_recovery(targets):
    from dataclasses import replace
    from hashlib import sha256

    from compass_agent.runtime.entities import AgentArtifact, AgentOutbox
    from compass_agent.runtime.journal import ExecutionJournal
    from compass_agent.tools.contracts import ArtifactRef

    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            accepted = runtime.store.submit(command(), CHAT)
            identifier = UUID(accepted["runId"])
            await runtime.publisher.flush(identifier)
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            await runtime.publisher.flush(identifier)
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            step, attempt, _ = journal.prepare("tool", "artifact:1", {}, None)
            journal.dispatched(attempt)
            journal.last_attempt = attempt
            content = b"channel,revenue\nfixture,123\n"
            ref = ArtifactRef(
                str(uuid4()),
                "diagnosis.csv",
                "text/csv",
                identifier,
                step,
                "artifact:1",
                len(content),
                sha256(content).hexdigest(),
            )
            resources = RuntimeResources(runtime.store)
            with Session(engine) as tx:
                before = tx.scalar(select(func.count()).select_from(AgentOutbox))
                assert before is not None
            with pytest.raises(ModelError, match="artifact_invalid"):
                resources.artifact(journal, replace(ref, sha256="0" * 64), content)
            resources.artifact(journal, ref, content)
            resources.artifact(journal, ref, content)
            changed = content + b"other,10\n"
            with pytest.raises(ModelError, match="artifact_conflict"):
                resources.artifact(
                    journal,
                    replace(ref, byte_size=len(changed), sha256=sha256(changed).hexdigest()),
                    changed,
                )
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentArtifact)) == 1
                assert tx.scalar(select(func.count()).select_from(AgentOutbox)) == before + 1
            stored = runtime.store.artifact(identifier, UUID(ref.id), CHAT)
            assert stored.content == content and stored.name == ref.name
            with pytest.raises(ModelError, match="not_found"):
                runtime.store.artifact(
                    identifier, UUID(ref.id), CHAT.model_copy(update={"actor_user_id": uuid4()})
                )
            journal.accept(
                step,
                attempt,
                {"result": {"artifactId": ref.id}, "budget": {}, "continuation": None},
            )
            journal.validate_checkpoint()
            with Session(engine) as tx, tx.begin():
                tx.execute(
                    update(AgentArtifact)
                    .where(AgentArtifact.id == UUID(ref.id))
                    .values(content=b"x" * len(content))
                )
            with pytest.raises(ModelError, match="artifact_corrupt"):
                runtime.store.artifact(identifier, UUID(ref.id), CHAT)
            with pytest.raises(ModelError, match="checkpoint_invalid"):
                journal.validate_checkpoint()

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_sql_artifact_projection_failures_are_atomic_and_text_is_batched(targets):
    from contextlib import suppress
    from hashlib import sha256

    import psycopg
    from compass_agent.runtime.entities import (
        AgentArtifact,
        AgentCheckpoint,
        AgentMessage,
        AgentOutbox,
    )
    from compass_agent.runtime.journal import ExecutionJournal
    from compass_agent.tools.contracts import ArtifactRef
    from psycopg import sql
    from sqlalchemy import event
    from sqlalchemy.exc import IntegrityError, ProgrammingError

    engine = prepare(targets)

    def fault_sql(statement):
        with psycopg.connect(db.dsn(os.environ["AGENT_MIGRATION_DATABASE_URL"])) as connection:
            connection.execute("SET ROLE compass_agent_owner")
            connection.execute(statement)

    async def scenario():
        async with service(engine) as runtime:
            assert runtime.ticker is not None
            runtime.ticker.cancel()
            with suppress(asyncio.CancelledError):
                await runtime.ticker
            accepted = runtime.store.submit(command(), CHAT)
            identifier = UUID(accepted["runId"])
            await runtime.publisher.flush(identifier)
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            await runtime.publisher.flush(identifier)
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            step, attempt, _ = journal.prepare("tool", "file:1", {}, None)
            journal.dispatched(attempt)
            journal.last_attempt = attempt
            content = b"original csv bytes"
            ref = ArtifactRef(
                str(uuid4()),
                "analysis.csv",
                "text/csv",
                identifier,
                step,
                "file:1",
                len(content),
                sha256(content).hexdigest(),
            )
            with Session(engine) as tx:
                before = tx.scalar(select(func.count()).select_from(AgentOutbox))
            fault_sql(
                sql.SQL(
                    "CREATE FUNCTION reject_artifact() RETURNS trigger LANGUAGE plpgsql AS $$ "
                    "BEGIN RAISE EXCEPTION 'injected artifact storage failure'; END $$"
                )
            )
            fault_sql(
                sql.SQL(
                    "CREATE TRIGGER artifact_failure BEFORE INSERT ON agent_artifact "
                    "FOR EACH ROW EXECUTE FUNCTION reject_artifact()"
                )
            )
            with pytest.raises(ProgrammingError):
                RuntimeResources(runtime.store).artifact(journal, ref, content)
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentArtifact)) == 0
                assert tx.scalar(select(func.count()).select_from(AgentOutbox)) == before
            fault_sql(sql.SQL("DROP TRIGGER artifact_failure ON agent_artifact"))
            fault_sql(sql.SQL("DROP FUNCTION reject_artifact()"))
            RuntimeResources(runtime.store).artifact(journal, ref, content)
            journal.accept(
                step,
                attempt,
                {"result": {"artifactId": ref.id}, "budget": {}, "continuation": None},
            )
            cursor = runtime.store.read_run(identifier).projected_seq
            fault_sql(
                sql.SQL(
                    "ALTER TABLE agent_run ADD CONSTRAINT projection_failure "
                    "CHECK (projected_seq = {}) NOT VALID"
                ).format(sql.Literal(cursor))
            )
            with pytest.raises(IntegrityError):
                await runtime.publisher.flush(identifier)
            with Session(engine) as tx:
                run = tx.get(AgentRun, identifier)
                assert run is not None and run.projected_seq == cursor
                assert tx.get(AgentCheckpoint, (identifier, 1)) is not None
            before_stream = await runtime.streams.rows(identifier)
            fault_sql(sql.SQL("ALTER TABLE agent_run DROP CONSTRAINT projection_failure"))
            await runtime.publisher.flush(identifier)
            after_stream = await runtime.streams.rows(identifier)
            assert after_stream[: len(before_stream)] == before_stream
            assert len({row[1]["packet"]["packetId"] for row in after_stream}) == len(after_stream)
            assert runtime.store.pending(identifier) == []
            assert journal.prepare("tool", "file:1", {}, None)[1] == attempt
            journal.validate_checkpoint()
            writes = []

            def count_writes(connection, cursor, statement, parameters, context, executemany):
                if statement.startswith("UPDATE agent_message "):
                    writes.append(statement)

            with Session(engine) as tx:
                boxes = tx.scalar(select(func.count()).select_from(AgentOutbox))
            event.listen(engine, "before_cursor_execute", count_writes)
            try:
                for _ in range(120):
                    await journal.text_delta("增量")
                await runtime.publisher.flush(identifier)
            finally:
                event.remove(engine, "before_cursor_execute", count_writes)
            assert 0 < len(writes) < 120
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(AgentOutbox)) == boxes
                message = tx.scalars(
                    select(AgentMessage).where(
                        AgentMessage.run_id == identifier,
                        AgentMessage.role == "assistant",
                        AgentMessage.channel == "conversation",
                    )
                ).one()
                assert message.public_content is not None
                assert message.public_content["text"] == "增量" * 120

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_legacy_http_uses_durable_storage_and_cancel_after_restart(targets, monkeypatch, caplog):
    import logging

    from compass_agent.api.runs import get_agent_executor
    from compass_agent.main import app
    from compass_agent.runtime.durable_service import CurrentAccess
    from fastapi.testclient import TestClient

    from .test_agent_run import auth_headers, run_command

    engine = prepare(targets)
    monkeypatch.setattr("compass_agent.main.get_engine", lambda: engine)
    settings = Settings(compass_agent_service_token="run-service-token")
    monkeypatch.setattr("compass_agent.api.models.get_settings", lambda: settings)
    monkeypatch.setattr("compass_agent.main.get_settings", lambda: settings)

    async def allowed(self, context, **kwargs):
        return None

    monkeypatch.setattr(CurrentAccess, "check", allowed)
    caplog.set_level(logging.INFO, logger="compass_agent.api.runs")
    try:
        with TestClient(app) as client:
            runtime = app.state.durable_runtime

            async def http_executor():
                return executor(app.state.durable_runtime)[0]

            app.dependency_overrides[get_agent_executor] = http_executor

            # The production app now accepts into the M6 queue. Drive its real
            # scheduler while TestClient consumes the finite legacy response.
            async def consume_queued_run():
                from compass_agent.runtime.run_scheduler import WorkerIdentity
                from compass_agent.schemas import WorkerAdvanceCommand

                queue = runtime.store.scheduler
                assert queue is not None
                identity = WorkerIdentity("legacy-http-test", uuid4())
                async with asyncio.timeout(40):
                    while True:
                        grant = await asyncio.to_thread(queue.claim, identity)
                        if grant is not None:
                            break
                        await asyncio.sleep(0.05)
                    runner = await http_executor()
                    checkpoint = grant.checkpoint_no
                    while True:
                        grant = await asyncio.to_thread(queue.heartbeat, identity, grant)
                        request = WorkerAdvanceCommand(grant=grant, expectedCheckpoint=checkpoint)
                        _, start = await asyncio.to_thread(queue.prepare_advance, identity, request)
                        assert start
                        runtime.start_boundary(grant.run_id, runner, CHAT, grant.epoch)
                        await runtime.tasks[grant.run_id]
                        ack, start = await asyncio.to_thread(
                            queue.prepare_advance, identity, request
                        )
                        assert not start
                        if ack.status in {"parked", "done"}:
                            return
                        assert ack.status == "continue"
                        checkpoint = ack.checkpoint_no

            assert client.portal is not None
            consumer = client.portal.start_task_soon(consume_queued_run)
            response = client.post(
                "/v1/analysis/runs",
                headers=auth_headers(CHAT),
                json=run_command()
                .model_copy(update={"question": QUESTION, "showcase": "budget_proposal"})
                .model_dump(mode="json", by_alias=True),
            )
            consumer.result(timeout=45)
            assert response.status_code == 200, response.text
            import json

            packets = [
                json.loads(line[6:])
                for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            run_id = packets[0]["runId"]
            assert packets[-1]["event"]["payload"]["status"] == "waiting"
            run = runtime.store.read_run(UUID(run_id), CHAT)
            assert run.status == "waiting" and run.checkpoint_no
            assert "no-store" in response.headers["cache-control"]
            assert {"analysis.run.started", "analysis.run.finished", "analysis.run.routed"} <= {
                getattr(record, "event_name", "") for record in caplog.records
            }
        with TestClient(app) as client:
            response = client.post(
                f"/v1/analysis/runs/{run_id}/cancel", headers=auth_headers(CHAT), json={}
            )
            assert response.status_code == 202
            assert app.state.durable_runtime.store.read_run(UUID(run_id)).status == "canceled"
            hidden = client.post(
                f"/v1/analysis/runs/{run_id}/cancel",
                headers=auth_headers(CHAT.model_copy(update={"actor_user_id": uuid4()})),
                json={},
            )
            assert hidden.status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_prepared_boundary_external_event_validation_dedupe_and_replay(targets):
    from compass_agent.runtime.entities import AgentAttempt, AgentStep
    from compass_agent.runtime.journal import ExecutionJournal
    from compass_agent.schemas import ExternalRunEvent

    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            accepted = runtime.store.submit(command(), CHAT)
            identifier = UUID(accepted["runId"])
            await runtime.publisher.flush(identifier)
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)

            async def first():
                return {"readonly": 17}

            assert await journal.call("tool", "read", {}, first, dict) == {"readonly": 17}
            prepared = journal.prepare("tool", "not-sent", {"source": "frozen"}, None)
            assert (
                journal.prepare("tool", "not-sent", {"source": "frozen"}, None)[:2] == prepared[:2]
            )
            payload_schema = {
                "type": "object",
                "properties": {"confirmed": {"const": True}},
                "required": ["confirmed"],
                "additionalProperties": False,
            }
            with pytest.raises(RecoveryStop):
                await journal.external_event(
                    "payment", "payment.accepted", "order-17", payload_schema
                )
            run = runtime.store.read_run(identifier)
            assert run.status == "waiting" and run.execution_epoch is None
            with Session(engine) as tx:
                wait = tx.scalars(select(AgentWait).where(AgentWait.run_id == identifier)).one()
                step_id = wait.step_id
                wait_id = wait.id
                step = tx.get(AgentStep, step_id)
                assert step and step.status == "waiting"
            event = ExternalRunEvent.model_validate(
                {
                    "eventId": str(uuid4()),
                    "waitId": str(wait_id),
                    "eventType": "payment.accepted",
                    "correlationKey": "order-17",
                    "payload": {"confirmed": True},
                }
            )
            for changes, code in [
                ({"correlation_key": "wrong"}, "event_mismatch"),
                ({"payload": {"confirmed": False}}, "validation_failed"),
            ]:
                with pytest.raises(ModelError, match=code):
                    runtime.hitl.external_event(
                        identifier, event.model_copy(update=changes), boot_id=runtime.boot_id
                    )
            receipt = runtime.hitl.external_event(identifier, event, boot_id=runtime.boot_id)
            assert (
                runtime.hitl.external_event(identifier, event, boot_id=runtime.boot_id) == receipt
            )
            restarted = ExecutionJournal(
                runtime.store,
                runtime.publisher,
                identifier,
                runtime.store.read_run(identifier).execution_epoch,
            )
            restarted.validate_checkpoint()
            assert await restarted.external_event(
                "payment", "payment.accepted", "order-17", payload_schema
            ) == {"confirmed": True}
            assert await restarted.external_event(
                "payment", "payment.accepted", "order-17", payload_schema
            ) == {"confirmed": True}
            with Session(engine) as tx:
                attempts = tx.scalars(
                    select(AgentAttempt).where(AgentAttempt.step_id == step_id)
                ).all()
                assert len(attempts) == 1 and attempts[0].status == "completed"
            with pytest.raises(ModelError, match="request_conflict"):
                runtime.hitl.external_event(
                    identifier,
                    event.model_copy(update={"payload": {"confirmed": False}}),
                    boot_id=runtime.boot_id,
                )
            other = runtime.store.submit(command(), CHAT)
            other_id = UUID(other["runId"])
            await runtime.publisher.flush(other_id)
            other_epoch = runtime.store.claim(other_id, runtime.boot_id)
            another = ExecutionJournal(runtime.store, runtime.publisher, other_id, other_epoch)
            await another.call("tool", "read", {}, first, dict)
            with pytest.raises(RecoveryStop):
                await another.external_event(
                    "payment", "payment.accepted", "other-order", payload_schema
                )
            current = runtime.store.read_run(other_id)
            with Session(engine) as tx:
                other_wait = (
                    tx.scalars(select(AgentWait).where(AgentWait.run_id == other_id)).one().id
                )
            control(
                runtime.store,
                other_id,
                "cancel",
                ControlCommand(requestId=uuid4(), expectedVersion=current.version),
                CHAT,
            )
            with pytest.raises(ModelError, match="event_conflict"):
                runtime.hitl.external_event(
                    other_id,
                    event.model_copy(
                        update={
                            "event_id": uuid4(),
                            "wait_id": other_wait,
                            "correlation_key": "other-order",
                        }
                    ),
                    boot_id=runtime.boot_id,
                )

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()


def test_durable_observation_retains_trace_across_restart_and_terminal_replay(targets):
    from .test_observability import observer, spans

    engine = prepare(targets)
    owner, export = observer()

    async def scenario():
        async with service(engine) as runtime:
            runtime.observer = owner
            worker, _ = executor(runtime)
            value = command(showcase="budget_proposal")
            receipt = runtime.store.submit(value, CHAT)
            identifier = UUID(receipt["runId"])
            headers = runtime.begin_observation(identifier, CHAT, worker)
            assert len(headers["X-Compass-Trace-Id"]) == 32
            assert headers["X-Compass-Trace-Sampled"] == "1"
            assert runtime.begin_observation(identifier, CHAT, worker) == headers
            runtime.schedule(identifier, worker, CHAT)
            await runtime.tasks[identifier]
            run = runtime.store.read_run(identifier)
            assert run.status == "waiting"
            assert runtime.begin_observation(identifier, CHAT, worker) == headers
            assert not runtime.observations
        async with service(engine) as restarted:
            restarted.observer = owner
            worker, _ = executor(restarted)
            run = restarted.store.read_run(identifier)
            restarted.hitl.decide(
                identifier,
                decision(restarted, run),
                CHAT,
                may_approve=True,
                boot_id=restarted.boot_id,
            )
            restarted.schedule(identifier, worker, CHAT)
            await restarted.tasks[identifier]
            assert restarted.store.read_run(identifier).status == "completed"
            assert restarted.begin_observation(identifier, CHAT, worker) == headers
            assert not restarted.observations
        roots = [span for span in spans(owner, export) if span.name == "compass.request"]
        assert len(roots) == 2
        assert {f"{span.context.trace_id:032x}" for span in roots} == {
            headers["X-Compass-Trace-Id"]
        }
        assert roots[1].parent.span_id == roots[0].context.span_id

    try:
        asyncio.run(scenario())
    finally:
        owner.shutdown()
        engine.dispose()


def test_cancel_during_admission_confirms_no_physical_dispatch(targets):
    from compass_agent.runtime.entities import AgentAttempt, ModelAttempt

    engine = prepare(targets)

    async def scenario():
        async with service(engine) as runtime:
            reached = asyncio.Event()
            checks = 0

            async def access(context, **kwargs):
                nonlocal checks
                checks += 1
                if checks == 2:
                    reached.set()
                    await asyncio.Event().wait()

            runtime.access.check = access
            worker, models = executor(runtime)
            receipt = runtime.store.submit(command(), CHAT)
            identifier = UUID(receipt["runId"])
            runtime.schedule(identifier, worker, CHAT)
            await asyncio.wait_for(reached.wait(), 10)
            current = runtime.store.read_run(identifier)
            control(
                runtime.store,
                identifier,
                "cancel",
                ControlCommand(requestId=uuid4(), expectedVersion=current.version),
                CHAT,
            )
            runtime.controls[identifier].request_stop("user")
            await asyncio.wait_for(runtime.tasks[identifier], 10)
            final = runtime.store.read_run(identifier)
            assert final.status == "canceled" and final.cleanup_status == "confirmed"
            assert not models.parent_requests and not models.child_requests
            with Session(engine) as tx:
                assert tx.scalar(select(func.count()).select_from(ModelAttempt)) == 0
                attempts = tx.scalars(
                    select(AgentAttempt).where(AgentAttempt.run_id == identifier)
                ).all()
                assert attempts and all(item.status == "prepared" for item in attempts)

    try:
        asyncio.run(scenario())
    finally:
        engine.dispose()
