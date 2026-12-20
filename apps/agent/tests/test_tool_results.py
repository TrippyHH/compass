"""通过实际的工具调度、运行日志和私有索引验证工具原件协议。"""

import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from compass_agent.context_runtime import source_access
from compass_agent.context_runtime.profiles import POLICY_DIGEST, resolve_profile
from compass_agent.context_runtime.search_control import SearchProgress, search_messages
from compass_agent.data_connections import retail_access_refs
from compass_agent.data_connections.transport import AuthorizedDatabaseBinding
from compass_agent.database import Base
from compass_agent.execution_context import current_execution
from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits
from compass_agent.runtime.context import compass_definition
from compass_agent.runtime.entities import AgentMessage, AgentRun, AgentSession
from compass_agent.runtime.journal import ExecutionJournal
from compass_agent.runtime.service import RunService
from compass_agent.runtime.session_management import update_session
from compass_agent.runtime.store import RuntimeStore, public_run
from compass_agent.schemas import SessionMutation
from compass_agent.settings import get_settings
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.builtin import database_query, read_tool_result
from compass_agent.tools.builtin.database_query.handler import registration as database
from compass_agent.tools.catalog import registrations
from compass_agent.tools.contracts import ExecutionReceipt, ToolBatchPolicy, json_bytes
from compass_agent.tools.result_store import INLINE, PAGE, Spool
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import create_engine, event

from tests.test_agent_run import run_command
from tests.test_tool_dispatcher import call, context, dispatcher, registration

READ = "read_tool_result"
QUERY = "database_query"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'runtime.sqlite'}")

    # SQLite 只负责单线程测试中的事务与约束，生产环境的命令锁由 PostgreSQL 提供。
    @event.listens_for(engine, "connect")
    def emulate_command_lock(dbapi_connection, _):
        dbapi_connection.create_function("pg_advisory_xact_lock", 1, lambda _: None)

    Base.metadata.create_all(engine)
    settings = get_settings().model_copy(update={"compass_tool_result_dir": str(tmp_path / "lib")})
    try:
        yield RuntimeStore(engine, Fernet.generate_key().decode(), settings=settings)
    finally:
        engine.dispose()


@contextmanager
def turn(store, session_id, ordinal=1):
    """每一轮使用独立的 Run、租约和工具上下文，防止测试靠内存共享通过。"""
    ctx = context(QUERY, READ, "sample")
    tenant, workspace, owner = ctx.owner
    now, epoch = datetime.now(UTC), uuid4()
    with store.transaction() as tx:
        if ordinal == 1:
            tx.add(
                AgentSession(
                    id=session_id,
                    tenant_id=tenant,
                    workspace_id=workspace,
                    owner_user_id=owner,
                    title="原件",
                    created_at=now,
                    updated_at=now,
                )
            )
            # PostgreSQL 立即校验外键，先写入会话和父 Run，再创建消息。
            tx.flush()
        run = AgentRun(
            id=ctx.run_id,
            session_id=session_id,
            request_id=uuid4(),
            ordinal=ordinal,
            status="running",
            execution_epoch=epoch,
            config_snapshot={
                "contextRuntime": {"policyDigest": POLICY_DIGEST, "generation": 1},
                "context": ctx.trusted.model_dump(mode="json"),
                "command": run_command().model_dump(mode="json", by_alias=True),
            },
            public_view={},
            created_at=now,
        )
        tx.add(run)
        tx.flush()
        # 与实际提交共用版本化快照，审批与取消事件由真实投影器按版本顺序合入。
        run.public_view = {"schemaVersion": 1, "run": public_run(run), "objects": {}}
        for i, role in enumerate(("user", "assistant"), 1):
            tx.add(
                AgentMessage(
                    id=uuid4(),
                    run_id=ctx.run_id,
                    ordinal=i,
                    channel="conversation",
                    role=role,
                    status="completed",
                    source_refs=[],
                    public_content={"text": "查询"},
                    created_at=now,
                    updated_at=now,
                )
            )
    journal = ExecutionJournal(
        store, SimpleNamespace(require_owner=lambda: None, flush=AsyncMock()), ctx.run_id, epoch
    )
    token = current_execution.set(journal)
    try:
        yield ctx, journal
        with store.transaction() as tx:
            _, run = store.lock(tx, ctx.run_id)
            run.status, run.finished_at = "completed", datetime.now(UTC)
            run.public_view = {**run.public_view, "run": public_run(run)}
            source_access.save_private(store, tx, run, "final-answer", {"text": "已查询"}, None)
    finally:
        current_execution.reset(token)


async def invoke(d, ctx, name=READ, **args):
    (result,) = await dispatch_batch(
        d, (call(name, args=json.dumps(args)),), ctx, ToolBatchPolicy()
    )
    return result


class Rows:
    """只替代外部的 PostgreSQL 游标，保留数据库工具的校验、编码和权限依据。"""

    def __init__(self, rows):
        self.rows, self.queries = rows, 0

    async def execute(self, *_):
        pass

    async def fetchall(self):
        return [("retail.daily",)]

    async def stream(self, statement):
        self.queries += 1
        assert "row_to_json" in statement
        for i in range(self.rows):
            witness = [{"tenant": 1, "region": 2, "relation": "retail.daily"}] if not i else None
            yield json.dumps({"n": i + 1}), witness


def database_tools(ctx, monkeypatch, cursor):
    binding = AuthorizedDatabaseBinding(
        ctx.owner[0],
        ctx.owner[1],
        "reader",
        SecretStr("test"),
        connection_id=uuid4(),
        scope_check=AsyncMock(tenant_id=1),
    )

    async def read(_, control, callback):
        return await callback(cursor)

    monkeypatch.setattr(database_query, "read_database", read)
    monkeypatch.setattr(
        retail_access_refs,
        "retail_projection",
        AsyncMock(return_value=("SELECT 1", {"retail.daily": ["tenant_id", "region_id", "n"]})),
    )
    monkeypatch.setattr(source_access.DataConnections, "bindings_for_run", lambda *_: (binding,))
    monkeypatch.setattr(
        source_access, "_current_relations", lambda _, refs: refs[0]["keys"][0]["region"] == 2
    )
    return dispatcher(database((binding,)), read_tool_result.register(None))


@pytest.mark.anyio
async def test_ten_thousand_rows_next_turn_and_revocation(store, monkeypatch):
    session, cursor = uuid4(), Rows(10000)
    with turn(store, session) as (ctx, journal):
        tools = database_tools(ctx, monkeypatch, cursor)
        output = await invoke(tools, ctx, QUERY, op="query", sql="SELECT n FROM retail.daily")
        assert output.status == "ok", output.reason_code
        receipt = output.payload
        assert isinstance(receipt, dict)
        assert len(json_bytes(receipt)) <= 512
        assert receipt["preview"] == [[1], [2], [3], [4], [5]]
        assert receipt["returnedRows"] == 10000 and receipt["complete"]
        ref = receipt["ref"]
        path = journal.results.directory / ref.split("/")[1]
        assert len(path.read_bytes().splitlines()) == 10000
    # 重建存储对象，第二轮只依赖数据库中的加密索引、共享目录和相同密钥。
    store = RuntimeStore(store.engine, store.private.key, settings=store.source_settings)
    with turn(store, session, 2) as (ctx, journal):
        command = store.history_command(ctx.run_id, result_refs=journal.prior_results)
        assert ref in command.history[0].answer
        assert journal.prior_results == [ref]
        progress = SearchProgress({"knownAt": "2026-11-23", "timezone": "UTC", "kinds": ["detail"]})
        progress.prior_results = tuple(journal.prior_results)
        messages = search_messages(
            progress,
            SimpleNamespace(steps=[]),
            "第 8001 行",
            "query",
            AutonomyBudget((), AutonomyLimits()),
            None,
        )
        material = json.loads(messages[-1].content or "{}")
        assert material["priorToolResults"] == [ref] and not material["permittedReferences"]
        for offset in (0, 8000, 9999):
            result = await invoke(tools, ctx, ref=ref, offset=offset, limit=1)
            assert result.status == "ok", result.reason_code
            assert isinstance(result.payload, dict)
            assert result.payload["data"] == [[offset + 1]]
            assert result.payload["complete"] == (offset == 9999)
        assert cursor.queries == 1
        monkeypatch.setattr(source_access, "_current_relations", lambda *_: False)
        assert (await invoke(tools, ctx, ref=ref)).reason_code == "result_access_denied"
        assert not store.history_command(ctx.run_id).history
        monkeypatch.setattr(source_access, "_current_relations", lambda *_: True)
        path.write_bytes(b"[999]\n")
        assert (await invoke(tools, ctx, ref=ref)).reason_code == "result_unavailable"
    with turn(store, uuid4()) as (ctx, _):
        assert (await invoke(tools, ctx, ref=ref)).reason_code == "result_access_denied"
    orphan = path.parent / ".result-interrupted.tmp"
    orphan.write_bytes(b"partial")
    update_session(store, session, SessionMutation(requestId=uuid4()), ctx.trusted)
    assert not path.exists() and not orphan.exists()


@pytest.mark.anyio
async def test_small_result_and_actual_upstream_limit(store, monkeypatch):
    with turn(store, uuid4()) as (ctx, journal):
        cursor = Rows(3)
        tools = database_tools(ctx, monkeypatch, cursor)
        query = {"op": "query", "sql": "SELECT n FROM retail.daily"}
        small = (await invoke(tools, ctx, QUERY, **query)).payload
        assert isinstance(small, dict)
        assert small["rows"] == [[1], [2], [3]]
        assert small["resultId"] in ctx.sources and not journal.results.directory.exists()

        # 资源上限之外再探测到一行才算截断。已保存的最后一页和源查询完整性不同。
        monkeypatch.setattr(database_query, "MAX_STREAM_ROWS", 500)
        cursor.rows = 501
        partial = (await invoke(tools, ctx, QUERY, **query)).payload
        assert isinstance(partial, dict)
        assert partial["returnedRows"] == 500 and not partial["complete"]
        last = (await invoke(tools, ctx, ref=partial["ref"], offset=499, limit=1)).payload
        assert isinstance(last, dict)
        assert last["data"] == [[500]] and last["complete"] and not last["sourceComplete"]


def sample_tools(value):
    async def sample(_, ctx):
        return ExecutionReceipt(ctx.call_id, "ok", "confirmed", value)

    return dispatcher(registration("sample", sample), read_tool_result.register(None))


@pytest.mark.anyio
async def test_giant_field_cursor_is_bound_to_one_result(store):
    first = ['换行\n引号"🤝' * 780]
    tools = sample_tools([first, ["末行"]])
    session = uuid4()
    with turn(store, session) as (ctx, journal):
        output = (await invoke(tools, ctx, "sample")).payload
        assert isinstance(output, dict)
        assert output["excerpted"] and len(json_bytes(output)) <= 512
        ref = output["ref"]
        args = {"ref": ref, "offset": 0, "limit": 1}
        pieces = []
        for _ in range(60):
            part = (await invoke(tools, ctx, **args)).payload
            assert isinstance(part, dict)
            assert len(json_bytes(part)) <= PAGE
            if not pieces:
                cursor = part["nextCursor"]
                assert cursor
                # 即使内容完全相同，第二次调用也不能借用第一次调用的游标。
                other = (await invoke(tools, ctx, "sample")).payload
                assert isinstance(other, dict)
                assert (
                    await invoke(tools, ctx, ref=other["ref"], cursor=cursor)
                ).reason_code == "invalid_cursor"
                assert (
                    await invoke(tools, ctx, ref=ref, cursor=cursor, offset=0)
                ).reason_code == "invalid_parameters"
            if part["complete"]:
                assert part["data"] == [["末行"]]
                break
            pieces.append(part["data"])
            assert part["fragment"]["end"] > part["fragment"]["start"]
            args = {"ref": ref, "cursor": part["nextCursor"]}
        else:
            pytest.fail("游标未能前进到末行")
        assert json.loads("".join(pieces)) == first
        assert (await invoke(tools, ctx, ref=ref, offset=3)).reason_code == "invalid_parameters"
        assert (await invoke(tools, ctx, ref="../" + ref)).reason_code == "invalid_parameters"
        assert (
            await invoke(
                tools,
                replace(ctx, trusted=ctx.trusted.model_copy(update={"actor_user_id": uuid4()})),
                ref=ref,
            )
        ).reason_code == "result_access_denied"
        epoch = journal.epoch
        journal.epoch = uuid4()
        assert (await invoke(tools, ctx, ref=ref)).reason_code == "result_access_denied"
        journal.epoch = epoch
    with turn(store, session, 2) as (ctx, _):
        assert (await invoke(tools, ctx, ref=ref)).reason_code == "result_access_denied"


@pytest.mark.anyio
async def test_inline_boundary_and_disk_failure_keep_original_status(store, monkeypatch):
    with turn(store, uuid4()) as (ctx, journal):
        text = "x" * (INLINE - 2)
        assert len(json_bytes(text)) == INLINE
        assert (await invoke(sample_tools(text), ctx, "sample")).payload == text
        tools = sample_tools(text + "y")
        receipt = (await invoke(tools, ctx, "sample")).payload
        assert isinstance(receipt, dict)
        page = (await invoke(tools, ctx, ref=receipt["ref"], offset=len(text), limit=1)).payload
        assert isinstance(page, dict)
        assert page["data"] == "y" and page["complete"]

        def fail(*_):
            raise OSError("disk full")

        monkeypatch.setattr(Spool, "publish", fail)
        result = await invoke(tools, ctx, "sample")
        assert result.status == "ok"
        assert isinstance(result.payload, dict)
        assert result.payload["reason"] == "result_unavailable" and "ref" not in result.payload
        assert len(list(journal.results.directory.iterdir())) == 1


@pytest.mark.anyio
async def test_catalog_and_stage_use_the_same_read_capability(store):
    with turn(store, uuid4()) as (ctx, journal):
        service = RunService(Mock(), Mock(), definition=compass_definition())
        catalog, definitions, _ = await service.tool_catalog(ctx.trusted, journal, (), None, None)
        names = tuple(d.function.name for d in definitions)
        assert READ in names
        assert READ in {t.name for t in registrations(catalog, lambda _: None)}
        for phase in ("query", "analyze", "generate"):
            profile = resolve_profile(
                "finance", "business_qa", "SC-01", phase, available=names, plugins=False
            )
            assert (READ in profile.tools) == (phase != "generate")
            assert ("shared/fragments/context-results.md" in profile.paths) == (
                READ in profile.tools
            )

        # 接管旧 Run 时必须保留旧目录，不能把新工具塞入已签收的模型请求。
        for snapshot in ({"database_query": {}}, None):
            if snapshot is None:
                journal.context_binding = {"policyDigest": "old"}
            _, frozen, _ = await service.tool_catalog(ctx.trusted, journal, (), None, snapshot)
            assert READ not in {d.function.name for d in frozen}


@pytest.mark.anyio
async def test_mcp_validates_original_schema_before_governance(store, monkeypatch):
    from compass_agent.tools.mcp.client import EndpointPolicy
    from compass_agent.tools.mcp.service import McpRun
    from mcp.types import CallToolResult, TextContent

    from tests.test_mcp_tools import Repository, configuration, fixture_server

    async with fixture_server() as (endpoint, _):
        config = configuration(endpoint)
        remote = await McpRun(
            Repository(config), EndpointPolicy("", endpoint.removesuffix("/mcp")), config.owner
        ).open()
        try:
            alias = remote.entries[0].name
            tools = dispatcher(*remote.entries, read_tool_result.register(None))
            tools.mcp = remote

            # 真实发现远端 Schema，只替换返回内容。相同的超长文本先配错误结构，再配合法结构。
            def response(value):
                return CallToolResult.model_validate(
                    {
                        "content": [TextContent(type="text", text="x" * 70000)],
                        "structuredContent": {"sum": value},
                    }
                )

            remote_call = AsyncMock(side_effect=[response("invalid"), response(5)])
            monkeypatch.setattr(remote.sessions[config.id], "call", remote_call)
            with turn(store, uuid4()) as (ctx, journal):
                ctx = replace(ctx, visible_names=frozenset({alias, READ}))
                bad = await invoke(tools, ctx, alias, left=2, right=3)
                assert bad.reason_code == "mcp_invalid_result"
                assert not journal.results.directory.exists()
                ok = await invoke(tools, ctx, alias, left=2, right=3)
                assert ok.status == "ok" and isinstance(ok.payload, dict)
                assert len(json_bytes(ok.payload)) <= 512
                page = (
                    await invoke(tools, ctx, ref=ok.payload["ref"], offset=69999, limit=100)
                ).payload
                assert isinstance(page, dict) and page["complete"]
                assert '"sum":5' in page["data"] and remote_call.await_count == 2
        finally:
            await remote.close()
