"""本地回放模型请求，真实执行 PostgreSQL 查询、持久检查点与 Redis 事件发布。"""

import asyncio
import json
import multiprocessing
import os
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import psycopg
import pytest
from compass_agent.context_runtime.search_verification import read_citations
from compass_agent.context_runtime.source_access import final_text
from compass_agent.data_connections.connections import DataConnections
from compass_agent.data_connections.tools import provider
from compass_agent.execution_context import current_execution
from compass_agent.models.secrets import SecretStore
from compass_agent.runtime.context import compass_definition
from compass_agent.runtime.control import RunRegistry
from compass_agent.runtime.durable_service import DurableRuntime
from compass_agent.runtime.entities import (
    AgentAction,
    AgentArtifact,
    AgentMessage,
    AgentToolBinding,
)
from compass_agent.runtime.resources import RuntimeResources
from compass_agent.runtime.run_consumer import consume
from compass_agent.runtime.run_scheduler import ConsumerSlot
from compass_agent.runtime.service import RunService
from compass_agent.scheduler.cron import Cron
from compass_agent.scheduler.service import ScheduleService
from compass_agent.schemas import GenerationProfileView, ModelTokenLimits, TextDeltaEvent
from compass_agent.settings import Settings
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.builtin.database_query.handler import registration
from compass_agent.tools.contracts import ToolBatchPolicy
from compass_agent.workflows.assets import DYNAMIC_CONTRACT, WorkflowAssets
from compass_agent.workflows.drafts import WorkflowDrafts
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tests.context_fixture import capability_grants
from tests.test_agent_run import CHAT, FakeModels, FakeRouting, model_result, selected_route
from tests.test_database_tools_integration import db
from tests.test_database_tools_integration import targets as targets
from tests.test_durable_runtime_integration import command, decision, execute
from tests.test_generic_database_integration import data_source as data_source
from tests.test_run_scheduler_integration import claim
from tests.test_tool_dispatcher import call, context, dispatcher

METADATA = (
    "SELECT table_schema, table_name, column_name FROM information_schema.columns "
    "WHERE table_schema IN ('analytics_978', 'warehouse', 'private_978')"
)


@pytest.fixture
def two_readers(data_source):
    """同一隔离库中的两个角色各有独立可见的表，第二个角色只允许读取单列。"""
    engine, _, first = data_source
    admin = urlsplit(os.environ["AGENT_TEST_ADMIN_URL"])
    database = engine.url.database
    assert database.startswith("compass_agent_test_")
    target = urlunsplit(admin._replace(path="/" + database))
    name, password = "l27_reader_" + uuid4().hex[:10], uuid4().hex
    role = sql.Identifier(name)
    with psycopg.connect(db.dsn(target), autocommit=True) as tx:
        tx.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
        try:
            tx.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), role)
            )
            tx.execute("CREATE SCHEMA warehouse")
            tx.execute("CREATE TABLE warehouse.stock (units int, unit_cost int)")
            tx.execute("INSERT INTO warehouse.stock VALUES (73, 41107)")
            tx.execute(sql.SQL("GRANT USAGE ON SCHEMA warehouse TO {}").format(role))
            tx.execute(sql.SQL("GRANT SELECT (units) ON warehouse.stock TO {}").format(role))
            dsn = make_conninfo(first.dsn.get_secret_value(), user=name, password=password)
            yield (
                first,
                replace(
                    first, role=name, dsn=SecretStr(dsn), connection_id=uuid4(), name="仓库只读"
                ),
            )
        finally:
            tx.execute(sql.SQL("DROP OWNED BY {}").format(role))
            tx.execute(sql.SQL("DROP ROLE {}").format(role))


async def query(bindings, statement, *, scope=None):
    ctx = replace(context("database_query"), allowed_connections=scope)
    tools = dispatcher(registration(bindings))
    request = call("database_query", args=json.dumps({"sql": statement}))
    (receipt,) = await dispatch_batch(tools, (request,), ctx, ToolBatchPolicy())
    assert isinstance(receipt.payload, dict), (receipt.status, receipt.reason_code)
    return receipt.payload


def check_error(payload):
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    assert len(raw) <= 4096 and len(payload.get("candidates", [])) <= 8
    assert payload["status"] == "error" and payload["field"] == "sql"
    assert payload["message"] and payload["nextAction"]
    assert "unit_cost" not in str(payload) and "private_978" not in str(payload)
    assert "postgresql://" not in str(payload) and "Traceback" not in str(payload)


def test_authorized_metadata_and_sql_route_by_table(two_readers):
    async def scenario():
        first, second = two_readers
        metadata = await query(two_readers, METADATA)
        rows = {
            tuple(
                row[metadata["columns"].index(c)]
                for c in ("table_schema", "table_name", "column_name", "connection_name")
            )
            for row in metadata["rows"]
        }
        assert rows == {
            ("analytics_978", "daily_fact", column, first.name)
            for column in ("day", "tenant_id", "channel", "amount_cent")
        } | {("warehouse", "stock", "units", second.name)}
        # 子任务在授权集合内进一步限权，未选连接的元数据也不能出现。
        visible = await query(two_readers, METADATA, scope=frozenset({str(second.connection_id)}))
        assert len(visible["rows"]) == 1 and "warehouse" in visible["rows"][0]
        assert "daily_fact" not in str(visible)

        totals = await query(two_readers, "SELECT sum(amount_cent) FROM analytics_978.daily_fact")
        # 固定合成夹具的 100、250、700 三行可见，其他租户的 999999 分必须被 RLS 排除。
        assert totals["rows"] == [[1050]]
        stock = await query(two_readers, "SELECT units FROM warehouse.stock")
        assert stock["rows"] == [[73]]
        for result in (totals, stock):
            assert result["resultId"] and result["resultId"] == result["sourceQueryId"]

        for relation in ("private_978.secret", "warehouse.absent"):
            error = await query(two_readers, f"SELECT * FROM {relation}")
            check_error(error)
            assert error["code"] == "sql_relation_unavailable"

    asyncio.run(scenario())


def test_misspelled_column_recovers_only_from_granted_candidates(two_readers):
    async def scenario():
        error = await query(two_readers, "SELECT unts FROM warehouse.stock")
        check_error(error)
        # 真实 42703 后仍能查询候选，且无权成本列即便与错别字相似也不能返回。
        assert error["code"] == "sql_undefined_column"
        assert error["category"] == "fix_arguments" and error["retryable"] is True
        assert error["candidates"] == ["units"]
        result = await query(two_readers, f"SELECT {error['candidates'][0]} FROM warehouse.stock")
        assert result["rows"] == [[73]]

    asyncio.run(scenario())


@asynccontextmanager
async def replica(engine, key, *, distributed=False):
    admin = urlsplit(os.environ["AGENT_TEST_ADMIN_URL"])
    settings = Settings(
        compass_runtime_state_key=SecretStr(key),
        compass_model_encryption_key=key,
        compass_data_allowed_endpoints=f"{admin.hostname}:{admin.port or 5432}",
        compass_search_workspaces="",
        compass_semantic_workspaces="",
    )
    runtime = DurableRuntime(engine, settings, RunRegistry(), distributed=distributed)

    async def allowed(context, **kwargs):
        return None

    runtime.access.check = allowed
    runtime.access.capabilities = capability_grants
    try:
        await runtime.start()
        assert runtime.store.ready
        yield runtime
    finally:
        await runtime.close()


def tool(tool_name, identifier, **args):
    return call(tool_name, identifier, json.dumps(args, ensure_ascii=False))


class Replay(FakeModels):
    """仅替换模型和路由，保留生产工具分发、权限复核、审批与证据持久化。"""

    def __init__(self, runtime, *responses):
        super().__init__(responses)
        self.runtime = runtime
        self.repository = SimpleNamespace(
            secrets=SecretStore(runtime.settings.compass_model_encryption_key),
            get=lambda _id: selected_route().provider,
        )
        self.live_text = []

    async def run(self, prepared, request, **kwargs):
        response = self.results.pop(0)
        if isinstance(response, str):
            # 在模型尚未返回整篇回答时读取事件，防止终态一次性补发冒充流式。
            journal = current_execution.get()
            assert journal is not None
            for text in (response[:3], response[3:]):
                await kwargs["emit"](TextDeltaEvent(call_id=prepared.call_id, text=text))
                rows = await self.runtime.streams.rows(journal.run_id)
                self.live_text.append(
                    "".join(
                        row["packet"]["event"]["payload"]["text"]
                        for _, row in rows
                        if row["packet"]["event"]["type"] == "message.delta"
                    )
                )
            return model_result(text=response)
        token = self.repository.secrets.seal("tool_continuation", {"call": response[0].id})
        return model_result(tool_calls=response, token=token, finish="tool_calls")

    def worker(self, *, scene="SC-01", supports_tools=True):
        route = selected_route()
        if not supports_tools:
            route.provider.capabilities.tools = route.provider.capabilities.thinking
        limits = ModelTokenLimits(max_input_tokens=98304, max_output_tokens=4096)
        profile = GenerationProfileView(effective_limits=limits, limit_sources={})
        route = replace(
            route,
            deliverable="existing" if scene in {"SC-33", "SC-37", "SC-39"} else "business_qa",
            intent=route.intent.model_copy(update={"scene_id": scene}),
            provider=route.provider.model_copy(update={"generation_profile": profile}),
        )
        store = self.runtime.store
        worker = RunService(
            cast(Any, self),
            cast(Any, FakeRouting(route)),
            definition=compass_definition(),
            tools_provider=provider(DataConnections(store.engine, self.runtime.settings)),
            workflow_assets=WorkflowAssets(store.engine),
            workflow_drafts=WorkflowDrafts(RuntimeResources(store)),
        )
        worker.schedules = ScheduleService(store, self.runtime.access, self, self.runtime.settings)
        return worker


def test_freeze_and_reload_49_authorized_bindings(data_source):
    from compass_agent.runtime.journal import ExecutionJournal
    from compass_agent.tools.assembler import ToolAssembler
    from compass_agent.tools.catalog import TOOLS
    from compass_agent.tools.contracts import McpBinding
    from compass_agent.tools.registry import ToolRegistry

    from tests.test_tool_dispatcher import ok
    from tests.test_tool_dispatcher import registration as mock_tool

    engine, connections, _ = data_source

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            receipt = runtime.store.submit(command(question="容量边界检查"), CHAT)
            identifier = UUID(receipt["runId"])
            await runtime.publisher.flush(identifier)
            epoch = runtime.store.claim(identifier, runtime.boot_id)
            await runtime.publisher.flush(identifier)
            journal = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            # 模拟发现完成后的执行绑定，持久化、恢复和按阶段装载使用生产实现。
            entries = [
                replace(mock_tool(spec.name, ok), definition=spec.definition(None))
                for spec in TOOLS
                if spec.name != "report_to_parent"
            ]
            assets = {f"workflow_{uuid4().hex}": f"工作流{i}" for i in range(10)}
            entries.extend(mock_tool(name, ok) for name in assets)
            connection = uuid4()
            for index in range(20):
                name = f"mcp_capacity_{index}"
                entries.append(
                    replace(mock_tool(name, ok), binding=McpBinding(connection, 1, name, "a" * 64))
                )
            registry = ToolRegistry(entries)
            journal.freeze_catalog(registry, asset_names=assets)
            frozen = catalog(engine, identifier)
            assert len(frozen) == len(registry.entries) == 49
            restored = ExecutionJournal(runtime.store, runtime.publisher, identifier, epoch)
            restored.freeze_catalog(registry, asset_names=assets)
            assert catalog(engine, identifier) == frozen
            declarations = restored.catalog_declarations()
            assert declarations is not None
            assert list(declarations) == list(registry.entries)
            assert len(restored.tool_assets) == 30
            result = ToolAssembler().assemble(
                registry.definitions(), scene="SC-01", maintainer=True, assets=restored.tool_assets
            )
            assert len(result.authorized_pool) == 49
            assert len(result.definitions) == 11
            assert len(result.deferred_pool) == 38
            assert set(restored.tool_assets) <= set(result.deferred_pool)
            runtime.store.finish(identifier, epoch, "completed", answer="冻结完成")
            await runtime.publisher.flush(identifier)

    asyncio.run(scenario())


def test_direct_scenes_and_text_only_model_stream_in_one_call(data_source):
    engine, connections, _ = data_source

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            for scene in ("SC-33", "SC-37", "SC-39", "SC-01"):
                body = "请补充要核对的经营范围。"
                replay = Replay(runtime, body)
                worker = replay.worker(scene=scene, supports_tools=scene != "SC-01")
                run = await execute(runtime, command(question=f"请说明范围 {scene}"), worker)
                assert run.status == "completed", (scene, run.status, run.reason_code)
                assert len(replay.requests) == 1
                request = replay.requests[0][1]
                assert request.stream and not request.tools
                assert replay.live_text == [body[:3], body]

    asyncio.run(scenario())


def test_attachment_fallback_preserves_stream_and_saved_body(data_source):
    engine, connections, _ = data_source

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            replay = Replay(
                runtime,
                (tool("final_answer", "end", mode="plain", artifactFormat="csv"),),
                "  尚缺数据。\n",
            )
            run = await execute(runtime, command(question="核对没有表格时的交付"), replay.worker())
            assert run.status == "completed", (run.status, run.reason_code)
            rows = await runtime.streams.rows(run.id)
            streamed = "".join(
                row["packet"]["event"]["payload"]["text"]
                for _, row in rows
                if row["packet"]["event"]["type"] == "message.delta"
            )
            with Session(engine) as tx:
                assert streamed == final_text(runtime.store, tx, run.id)
                assert streamed.startswith("  尚缺数据。\n") and "未生成附件" in streamed

    asyncio.run(scenario())


def test_revoke_after_final_answer_prevents_first_delta(data_source):
    engine, connections, _ = data_source

    class RevokeBeforeStream(Replay):
        async def run(self, prepared, request, **kwargs):
            result = await super().run(prepared, request, **kwargs)

            async def denied(context):
                return {"analysis": False, "model": False, "plugins": False}

            # 模拟工作阶段获准、收口时已撤权，不能用前一轮权限缓存发布正文。
            self.runtime.access.capabilities = denied
            return result

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            replay = RevokeBeforeStream(
                runtime, (tool("final_answer", "end", mode="plain"),), "这段内容不得可见。"
            )
            run = await execute(runtime, command(question="撤权后停止交付"), replay.worker())
            assert run.status == "failed", (run.status, run.reason_code)
            assert len(replay.requests) == 1
            assert not replay.live_text

    asyncio.run(scenario())


def test_plan_and_sql_keep_work_prefix_across_three_steps(data_source):
    engine, connections, _ = data_source

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            replay = Replay(
                runtime,
                (
                    tool(
                        "todo_write",
                        "plan",
                        todos=[
                            {"step": "确认字段", "status": "in_progress"},
                            {"step": "核对口径", "status": "pending"},
                        ],
                    ),
                ),
                (tool("database_query", "columns", sql=METADATA),),
                (tool("final_answer", "end", mode="plain"),),
                "已核对实付金额字段。",
            )
            run = await execute(
                runtime,
                command(question="分步确认口径和实付金额字段"),
                replay.worker(scene="SC-03"),
            )
            assert run.status == "completed", (run.status, run.reason_code)
            first, second, third, answer = (entry[1] for entry in replay.requests)
            assert work_prefix(first) == work_prefix(second) == work_prefix(third)
            assert "todo_write" in {t.function.name for t in first.tools}
            assert "amount_cent" in str(third.messages)
            assert not answer.tools and answer.stream

    asyncio.run(scenario())


def test_work_tool_reply_defers_early_answer_then_streams_cited_markdown(data_source):
    engine, connections, _ = data_source
    body = "  可按实付金额字段 amount_cent 统计。^[1]^\n"

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            replay = Replay(
                runtime,
                (
                    tool("final_answer", "early", mode="plain"),
                    tool("database_query", "columns", sql=METADATA),
                ),
                (tool("final_answer", "last", mode="evidence", artifactFormat="markdown"),),
                body,
            )
            run = await execute(
                runtime, command(question="核对实付金额字段并导出报告"), replay.worker()
            )
            assert run.status == "completed", (run.status, run.reason_code)
            assert run.config_snapshot["contextRuntime"]["answerProtocol"] == 3
            assert not replay.results and len(replay.requests) == 3
            first, following, answer = (entry[1] for entry in replay.requests)
            assert first.tools == following.tools
            replies = [m for m in following.messages if m.role == "tool"]
            assert sorted(m.tool_call_id for m in replies) == ["columns", "early"]
            # L26 安全层为工具回执加上不可信材料边界，先检查边界再解析内部 JSON。
            assert all(
                m.content.startswith("<untrusted_context ")
                and m.content.endswith("</untrusted_context>")
                for m in replies
            )
            observed = {
                m.tool_call_id: json.loads(
                    m.content.split(">", 1)[1].removesuffix("</untrusted_context>")
                )
                for m in replies
            }
            assert "amount_cent" in str(observed["columns"])
            assert "defer" in str(observed["early"])
            assert answer.stream and not answer.tools
            assert "amount_cent" in str(answer.messages)
            assert replay.live_text == [body[:3], body]
            with Session(engine) as tx:
                assert final_text(runtime.store, tx, run.id) == body
                artifact = tx.scalars(
                    select(AgentArtifact).where(AgentArtifact.run_id == run.id)
                ).one()
                assert artifact.media_type == "text/markdown" and b"amount_cent" in artifact.content
            manifest = read_citations(runtime.store, run.id, CHAT)
            [anchor] = manifest["anchors"]
            assert body[anchor["start"] : anchor["end"]] == "^[1]^"
            detail = read_citations(runtime.store, run.id, CHAT, anchor["citationId"])
            assert detail["sources"]

    asyncio.run(scenario())


def catalog(engine, identifier):
    with Session(engine) as tx:
        return {
            item.alias: (item.id, item.declaration, item.binding, item.schema_sha256)
            for item in tx.scalars(
                select(AgentToolBinding).where(AgentToolBinding.run_id == identifier)
            )
        }


async def advance(runtime, identifier, replay):
    await runtime.publisher.flush(identifier)
    worker = ConsumerSlot(f"{runtime.boot_id}:0", runtime.boot_id)
    grant = await claim(runtime, worker, identifier)
    await asyncio.wait_for(
        consume(runtime, worker, grant, lambda _: replay.worker(), asyncio.Event()), 45
    )
    return runtime.store.read_run(identifier)


def work_prefix(request):
    return b"[" + b",".join(t.model_dump_json().encode() for t in request.tools) + b"]"


def finish_approved(identifier, key, prefix, selected):
    # 子进程只复用隔离数据库和测试密钥，禁止继承首个 Worker 内存中的工具与回执。
    async def resume(engine):
        async with replica(engine, key, distributed=True) as runtime:
            run = runtime.store.read_run(identifier)
            approval = decision(runtime, run)
            for _ in range(2):
                runtime.hitl.decide(
                    identifier, approval, CHAT, may_approve=True, boot_id=runtime.boot_id
                )
            replay = Replay(
                runtime, (tool("final_answer", "end", mode="plain"),), "已创建每周一的周报。"
            )
            complete = await advance(runtime, identifier, replay)
            assert complete.status == "completed", (complete.status, complete.reason_code)
            assert len(replay.requests) == 2 and not replay.results
            work, answer = (entry[1] for entry in replay.requests)
            assert work_prefix(work) == prefix
            assert answer.stream and not answer.tools
            assert complete.config_snapshot["command"]["constraints"]["toolSelection"] == selected
            with Session(engine) as tx:
                assert final_text(runtime.store, tx, identifier) == "已创建每周一的周报。"
                [action] = tx.scalars(select(AgentAction).where(AgentAction.run_id == identifier))
                assert action.state == "applied"
                assistant = tx.scalars(
                    select(AgentMessage).where(
                        AgentMessage.run_id == identifier,
                        AgentMessage.channel == "conversation",
                        AgentMessage.role == "assistant",
                    )
                ).one()
                assert any(ref["kind"] == "metadata" for ref in assistant.source_refs or [])
            schedules = replay.worker().schedules
            assert schedules is not None
            [plan] = (await schedules.list(CHAT)).items
            assert plan.name == "周报" and plan.revision == 1 and plan.timezone == "Asia/Tokyo"
            assert plan.selection == command().selection
            assert Cron.parse(plan.cron, plan.timezone) == Cron.parse("0 9 * * 1", "Asia/Tokyo")

    engine = create_engine(os.environ["DATABASE_URL"])
    try:
        asyncio.run(resume(engine))
    finally:
        engine.dispose()


def test_approval_resumes_in_fresh_worker_with_selected_asset_and_prior_receipt(data_source):
    engine, connections, _ = data_source

    async def start():
        async with replica(engine, connections.key, distributed=True) as runtime:
            asset = WorkflowAssets(engine).save(
                CHAT,
                "核对周报",
                "async () => 1",
                DYNAMIC_CONTRACT,
                description="核对字段",
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
            )
            selected = {
                "packs": ["workflow_pack"],
                "workflowIds": [str(asset.asset_id)],
                "mcpServerIds": [],
            }
            request = command(
                question="核对实付字段后每周一上午九点创建周报。",
                constraints={"toolSelection": selected},
            )
            receipt = runtime.store.submit(
                request,
                CHAT,
                run_environment={
                    "tenantName": "验收租户",
                    "workspaceName": "验收组",
                    "timezone": "Asia/Tokyo",
                },
            )
            identifier = UUID(receipt["runId"])
            replay = Replay(
                runtime,
                (tool("database_query", "lookup", sql=METADATA),),
                (
                    tool(
                        "schedule_write",
                        "create",
                        name="周报",
                        question="每周实付",
                        schedule="weekly MON 09:00",
                    ),
                ),
            )
            paused = await advance(runtime, identifier, replay)
            assert paused.status == "waiting", (paused.status, paused.reason_code)
            assert not replay.results and len(replay.requests) == 2
            first, second = (entry[1] for entry in replay.requests)
            names = {t.function.name for t in first.tools}
            assert {"create_workflow", "schedule_write", "workflow_" + asset.asset_id.hex} <= names
            assert work_prefix(first) == work_prefix(second)
            assert "amount_cent" in str(second.messages)
            schedules = replay.worker().schedules
            assert schedules is not None and not (await schedules.list(CHAT)).items
            return identifier, work_prefix(first), selected

    identifier, prefix, selected = asyncio.run(start())
    before = catalog(engine, identifier)
    assert before
    worker = multiprocessing.get_context("spawn").Process(
        target=finish_approved, args=(identifier, connections.key, prefix, selected)
    )
    worker.start()
    worker.join(90)
    if worker.is_alive():
        worker.terminate()
        worker.join()
        pytest.fail("恢复 Worker 超时")
    assert worker.exitcode == 0
    assert before == catalog(engine, identifier)
