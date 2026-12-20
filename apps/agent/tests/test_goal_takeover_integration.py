"""TC-10 在子任务交付落库的两侧终止消费进程，验证另一副本接管。"""

import asyncio
import json
import multiprocessing
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.data_connections.entities import DataConnection
from compass_agent.data_connections.transport import AuthorizedDatabaseBinding
from compass_agent.goal import handoff, ledger
from compass_agent.runtime.control import RunRegistry
from compass_agent.runtime.durable_service import DurableRuntime
from compass_agent.runtime.entities import AgentAttempt, AgentGoal, AgentRunJob, AgentStep
from compass_agent.runtime.resources import RuntimeResources
from compass_agent.runtime.run_consumer import consume
from compass_agent.runtime.run_scheduler import ConsumerSlot
from compass_agent.runtime.stream_publication import publication_keys
from compass_agent.schemas import TenantScope
from compass_agent.settings import Settings
from compass_agent.tools.builtin.database_query import DatabaseResult
from compass_agent.tools.builtin.database_query.handler import registration
from compass_agent.workflows.assets import WorkflowAssets
from compass_agent.workflows.drafts import WorkflowDrafts
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from tests.context_fixture import capability_grants
from tests.test_agent_run import FakeModels, model_result
from tests.test_database_tools_integration import targets as targets
from tests.test_dynamic_workflow import response, service_for
from tests.test_goal import bind
from tests.test_run_scheduler_integration import engine as engine
from tests.test_run_scheduler_integration import owner, scheduler, submit


@asynccontextmanager
async def replica(db, namespace):
    settings = Settings().model_copy(
        update={
            "compass_runtime_lease_seconds": 6,
            "compass_context_runtime_enabled": False,
        }
    )
    runtime = DurableRuntime(db, settings, RunRegistry(), distributed=True)

    async def allowed(context, **_options):
        pass

    runtime.access.check = allowed
    runtime.access.capabilities = capability_grants
    runtime.streams.key = lambda run_id: f"{namespace}:{run_id}:events"
    try:
        await runtime.start()
        assert runtime.store.ready
        # 逐步控制回收时机，验收结束前禁止后台循环创建额外的自动轮次。
        for task in (runtime.ticker, runtime.goal_ticker):
            assert task
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        yield runtime
    finally:
        await runtime.close()


class Models(FakeModels):
    def __init__(self, primary):
        super().__init__([])
        self.primary = primary
        self.deliveries = []
        self.physical = 0

    async def run(self, prepared, request, **kwargs):
        if any(t.function.name == "report_to_parent" for t in request.tools):
            assert self.primary, "接管副本不应重新启动子任务模型"
            if len(request.messages) == 2:
                return response("report_to_parent", {"kind": "progress", "summary": "核对库存中"})
            if len(request.messages) == 4:
                return response(
                    "database_query",
                    {"op": "query", "sql": "SELECT 17 AS stock"},
                    identifier="read",
                )
            [eid] = json.loads(request.messages[-1].content)["evidenceIds"]
            return response(
                "report_to_parent",
                {
                    "kind": "final",
                    "result": {
                        "status": "completed",
                        "summary": "库存为 17",
                        "findings": [
                            {
                                "statement": "核验库存",
                                "value": 17,
                                "factKey": "stock",
                                "evidenceIds": [eid, "foreign"],
                            }
                        ],
                    },
                },
                identifier="done",
            )
        if self.primary:
            return response(
                "sub_agent", {"tasks": [{"name": "库存", "objective": "查询库存", "maxSteps": 5}]}
            )
        self.deliveries.extend(json.loads(request.messages[-1].content)["deliveries"])
        return model_result(text="库存已核对")


async def run_claim(runtime, rid, conn, models):
    db = runtime.store.engine
    scope = owner().scope
    assert isinstance(scope, TenantScope)
    executor = service_for(
        models, WorkflowAssets(db), WorkflowDrafts(RuntimeResources(runtime.store))
    )
    binding = AuthorizedDatabaseBinding(
        scope.tenant_id, scope.workspace_id, "reader", SecretStr("unused"), conn
    )

    async def query(call, _binding, _control):
        models.physical += 1
        with db.connect() as tx:
            stock = tx.scalar(text("SELECT 17 AS stock"))
        # 使用可跨轮授权的本地测试来源，保留正式工具的证据签发与子任务归属核验。
        return DatabaseResult(
            str(uuid4()),
            ("stock",),
            ((stock,),),
            False,
            source_ref={
                "kind": "metric_dictionary",
                "tenant": str(scope.tenant_id),
                "workspace": str(scope.workspace_id),
                "connection": str(conn),
                "revision": 1,
            },
        )

    async def provider(_ctx, _ctrl, emit):
        return (registration((binding,), emit=emit, query=query),)

    executor.tools_provider = provider
    worker = ConsumerSlot(f"{runtime.boot_id}:0", runtime.boot_id)
    # 崩溃可能遗留未发布的事件，调度器只会认领已清空发件箱的任务。
    async with asyncio.timeout(30):
        while True:
            await runtime.publisher.flush(rid)
            grant = await asyncio.to_thread(scheduler(runtime).claim, worker)
            if grant is not None:
                break
            await asyncio.sleep(0.25)
    assert grant.run_id == rid
    await runtime.publisher.flush(rid)
    await asyncio.wait_for(consume(runtime, worker, grant, lambda _: executor, asyncio.Event()), 45)
    return grant


def first_process(rid, conn, namespace, when):
    # 真实进程退出，不调用 runtime.close、释放租约或帮接管方补写数据。
    async def run():
        db = create_engine(os.environ["DATABASE_URL"])
        async with replica(db, namespace) as runtime:
            merge = handoff.merge
            models = Models(True)

            def crash(journal, ctx, child, value):
                if when == "after":
                    merge(journal, ctx, child, value)
                assert models.physical == 1
                assert value["status"] == "completed" and value["rejectedEvidenceIds"] == [
                    "foreign"
                ]
                print(
                    "tc10", when, "pid", os.getpid(), "delivered", value["deliveryId"], flush=True
                )
                os._exit(73)

            handoff.merge = crash
            await run_claim(runtime, rid, conn, models)
            run = runtime.store.read_run(rid)
            raise AssertionError((run.status, run.reason_code))

    asyncio.run(run())


def snapshot(runtime, rid, gid):
    with runtime.store.transaction() as tx:
        goal = tx.get(AgentGoal, gid)
        assert goal
        entries = ledger.read(runtime.store, tx, goal)
        rows = tx.execute(
            select(AgentStep.id, AgentAttempt.id, AgentAttempt.output_sha256)
            .join(AgentAttempt, AgentAttempt.step_id == AgentStep.id)
            .where(
                AgentStep.run_id == rid,
                AgentStep.kind == "subagent",
                AgentAttempt.status == "completed",
            )
        ).all()
        assert len(rows) == 1
        return entries, goal.ledger_revision, rows[0]


@pytest.mark.parametrize("when", ["after", "before"])
def test_distributed_child_delivery_survives_parent_exit(engine, monkeypatch, when):
    monkeypatch.setenv("COMPASS_RUNTIME_STATE_KEY", Fernet.generate_key().decode())
    namespace = f"compass:test:tc10:{uuid4()}"

    async def scenario():
        async with replica(engine, namespace) as runtime:
            rid = await submit(runtime)
            conn = uuid4()
            scope = owner().scope
            assert isinstance(scope, TenantScope)
            with Session(engine) as tx, tx.begin():
                tx.add(
                    DataConnection(
                        id=conn,
                        tenant_id=scope.tenant_id,
                        workspace_id=scope.workspace_id,
                        name="tc10",
                        engine="postgresql",
                        host="localhost",
                        port=5432,
                        database_name="fixture",
                        role="reader",
                        sslmode="disable",
                        password_ciphertext="unused",
                        revision=1,
                    )
                )
            gid = bind(runtime.store, SimpleNamespace(run_id=rid), SimpleNamespace())
            proc = multiprocessing.get_context("spawn").Process(
                target=first_process, args=(rid, conn, namespace, when)
            )
            proc.start()
            try:
                async with asyncio.timeout(100):
                    while proc.is_alive():
                        await asyncio.sleep(0.2)
                assert proc.exitcode == 73
                before, rev, accepted = snapshot(runtime, rid, gid)
                key = "delivery:" + str(accepted[0])
                assert (key in before) == (when == "after")
                initial = runtime.store.read_run(rid)
                assert initial.execution_epoch and initial.owner_boot_id != runtime.boot_id
                # 等待调度器按数据库时钟判定真实租约超时，再走分布式认领。
                pending = initial
                for _ in range(50):
                    await runtime.recover_distributed()
                    await runtime.publisher.flush(rid)
                    pending = runtime.store.read_run(rid)
                    if not pending.execution_epoch:
                        break
                    await asyncio.sleep(0.25)
                assert pending.reason_code == "queued", (pending.status, pending.reason_code)
                models = Models(False)
                grant = await run_claim(runtime, rid, conn, models)
                assert grant.epoch != initial.execution_epoch
                completed = runtime.store.read_run(rid)
                assert completed.status == "completed", completed.reason_code
                entries, new_rev, again = snapshot(runtime, rid, gid)
                assert again == accepted
                assert len(entries) == 3 and new_rev == 3
                if when == "after":
                    assert rev == new_rev and before[key].body == entries[key].body
                [received] = models.deliveries
                assert received == entries[key].body["result"]
                assert len(received["evidenceIds"]) == 1
                assert received["rejectedEvidenceIds"] == ["foreign"]
                [finding] = received["result"]["findings"]
                assert finding["evidenceIds"] == received["evidenceIds"]
                assert not models.physical
                with Session(engine) as tx:
                    job = tx.get(AgentRunJob, rid)
                    assert job and job.status == "done" and job.claim_count == 2
                print(
                    "tc10",
                    when,
                    "second",
                    os.getpid(),
                    "replayed",
                    received["deliveryId"],
                    "ledger",
                    rev,
                    new_rev,
                )
            finally:
                if proc.is_alive():
                    proc.kill()
                    await asyncio.to_thread(proc.join, 5)
                await runtime.streams.writer.delete(*publication_keys(runtime.streams.key(rid)))

    asyncio.run(scenario())
