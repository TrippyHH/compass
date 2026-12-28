"""本机 MCP 与可控模型，真实执行 Agent 的发现、分发、检查点和观测链路。"""

import asyncio
import json
import runpy
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import pytest
import uvicorn
from compass_agent.api import contextops, plugins
from compass_agent.execution_context import current_execution
from compass_agent.observability.context_spans import emit_context
from compass_agent.schemas import (
    ContextFilters,
    ContextFlow,
    ContextOverview,
    PluginConnectionInput,
)
from compass_agent.tools.loader import ToolLoader
from compass_agent.tools.mcp.client import EndpointPolicy
from compass_agent.tools.mcp.repository import McpRepository

from tests.test_agent_run import CHAT
from tests.test_database_tools_integration import targets as targets
from tests.test_durable_runtime_integration import command, execute
from tests.test_generic_database_integration import data_source as data_source
from tests.test_l27_acceptance_integration import (
    Replay,
    replica,
    tool,
    work_prefix,
)
from tests.test_observability import observer, spans

DEMO = Path(__file__).resolve().parents[3] / "examples/showcases/lesson-28-mcp-plugins"
PLUGINS = CHAT.model_copy(update={"purpose": "plugin_use"})
FINISH = (tool("final_answer", "end", mode="plain"),)
KEYWORD = "大促 排期"
MISS = "select:missing_c7aa"
SCHEDULE = "get_promotion_schedule"
PRICES = "get_competitor_prices"
CALENDAR = "get_calendar"


@asynccontextmanager
async def endpoint(*, scale=False):
    # 先保留随机端口再交给 Uvicorn。多进程验收不会误连课堂演示服务或抢占端口。
    build = runpy.run_path(str(DEMO / "mock_internal_mcp_server.py"))["build_app"]
    token = uuid4().hex
    server = uvicorn.Server(
        uvicorn.Config(build(scale_demo=scale, token=token), log_level="error", access_log=False)
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(8):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("本地 MCP 启动失败")
                    await asyncio.sleep(0.01)
            yield sock.getsockname()[1], token
        finally:
            server.should_exit = True
            await task


async def connect(repo, server, *, name="公司零售", standard=False, approval=False):
    port, token = server
    if standard:
        seed = runpy.run_path(str(DEMO / "seed_presets.py"))["seed"]
        [identifier] = seed(repo.engine, port)
        assert seed(repo.engine, port) == [identifier]
        config = {"name": "标准日历", "catalogItemId": identifier, "authType": "none"}
    else:
        config = {
            "name": name,
            "endpoint": f"http://127.0.0.1:{port}/mcp",
            "authType": "bearer",
            "token": token,
        }
    # 只有此处显式授权的合成只读工具允许免审批。恢复用例保留默认人工审批。
    if not approval:
        config["toolPolicies"] = [
            {"name": remote, "effect": "read_only", "approval": "none"}
            for remote in ([CALENDAR] if standard else [SCHEDULE, PRICES])
        ]
    saved = await plugins.create_connection(
        PLUGINS, repo, PluginConnectionInput.model_validate(config)
    )
    assert saved.enabled and saved.check_status == "passed" and saved.loading_mode == "deferred"
    assert saved.source == ("catalog" if standard else "custom")
    assert token not in saved.model_dump_json()
    return saved


def reply(request, identifier):
    message = next(m for m in request.messages if m.role == "tool" and m.tool_call_id == identifier)
    assert message.content.startswith("<untrusted_context ")
    return json.loads(message.content.split(">", 1)[1].removesuffix("</untrusted_context>"))


def native(identifier, remote, **args):
    def invoke(request):
        # 使用模型实际收到的名字发起原生 Function Calling，避免直接调用 MCP 绕过激活。
        result = reply(request, identifier)
        assert result["status"] == "activated"
        [match] = result["matches"]
        assert match["remoteName"] == remote
        name = match["toolName"]
        assert request.tools[-1].function.name == name
        return (tool(name, "invoke_" + identifier, **args),)

    return invoke


class PluginReplay(Replay):
    def __init__(self, runtime, repo, *responses):
        super().__init__(runtime, *responses)
        self.repo = repo
        self.defaults = []

    def worker(self, **options):
        worker = super().worker(**options)
        worker.tool_loader = ToolLoader(repository=self.repo, endpoints=EndpointPolicy(""))
        return worker

    async def prepare(self, call_id, provider_id, request, context, **kwargs):
        # 本地回放代替供应商请求，保留 ModelService.prepare 消费真实上下文投影的入口。
        if root := getattr(self, "root_observation", None):
            with root.child("compass.logical", stage=self.stage) as logical:
                emit_context(logical)
        return await super().prepare(call_id, provider_id, request, context, **kwargs)

    async def run(self, prepared, request, **kwargs):
        journal = current_execution.get()
        assert journal is not None
        assert not journal.tool_selection.get("mcpServerIds")
        self.defaults.append({str(i) for i in getattr(journal, "default_mcp_server_ids", ())})
        if callable(self.results[0]):
            self.results[0] = self.results[0](request)
        return await super().run(prepared, request, **kwargs)


def work_requests(replay):
    *work, answer = [entry[1] for entry in replay.requests]
    assert not replay.results and answer.stream and not answer.tools
    names = [t.function.name for t in work[0].tools]
    assert "tool_search" in names and not any(name.startswith("mcp_") for name in names)
    previous = []
    for request in work:
        assert len(request.tools) <= 32 and len(work_prefix(request)) <= 65536
        # 包括参数 Schema 在内逐字节比较，禁止重排、插队或重写已声明工具。
        declarations = [t.model_dump_json().encode() for t in request.tools]
        assert declarations[: len(previous)] == previous
        previous = declarations
    return work


async def assemblies(runtime, run, count):
    # ContextOps 使用异步写入队列，等到本次 Run 的全部工作步可见再断言。
    async with asyncio.timeout(8):
        while True:
            flow = ContextFlow.model_validate(contextops.flow(run.id, runtime, CHAT))
            work = [n.tool_assembly for n in flow.nodes if n.phase == "work" and n.tool_assembly]
            if len(work) >= count:
                assert len(work) == count
                return work, flow.model_dump_json()
            await asyncio.sleep(0.05)


async def check_observations(runtime, run, work, exported, token):
    rows, flow = await assemblies(runtime, run, len(work))
    assert all(t.tool_search_active and t.deferred_universe_count == 3 for t in rows)
    assert [t.activated_deferred_count for t in rows] == [0, 0, 1, 1, 2, 2, 2]
    assert rows[0].prefix_digest and len({t.prefix_digest for t in rows}) == 1
    labels = {t.label for t in rows[-1].exposed if t.channel == "tool_search_activated"}
    assert labels == {f"公司零售/{SCHEDULE}", f"标准日历/{CALENDAR}"}
    overview = ContextOverview.model_validate(contextops.overview(runtime, CHAT, ContextFilters()))
    assert overview.tool_search_run_count == 1 and overview.tool_search_call_count == 3
    assert overview.tool_search_hit_rate == pytest.approx(2 / 3, abs=1e-4)

    packets = [row["packet"]["event"] for _, row in await runtime.streams.rows(run.id)]
    nodes = [
        event["payload"]["value"]
        for event in packets
        if event["type"] == "view.upsert" and event["payload"]["kind"] == "execution.node"
    ]
    from compass_agent.context_runtime.source_access import read_private, view_key
    from sqlalchemy.orm import Session

    # Redis 是公开进度，授权视图以相同的 objectId 和 revision 回填加密详情。
    assert KEYWORD not in json.dumps(nodes, ensure_ascii=False)
    with Session(runtime.store.engine) as tx:
        nodes = [
            (read_private(runtime.store, tx, run.id, view_key(event["payload"])) or {})["payload"][
                "value"
            ]
            for event in packets
            if event["type"] == "view.upsert" and event["payload"]["kind"] == "execution.node"
        ]
    timeline = json.dumps(nodes, ensure_ascii=False)
    assert "检索按需工具" in timeline and KEYWORD in timeline
    assert all(label in timeline for label in labels)
    assert "bm25" in timeline.lower() and "ms" in timeline

    meta = "langfuse.observation.metadata."
    operations = {
        span.attributes.get(meta + "tool_operation")
        for span in exported
        if span.name == "compass.tool.execute"
        and span.attributes.get(meta + "tool") == "tool_search"
    }
    assert {"bm25", "exact_select"} <= operations
    assert any(span.attributes.get(meta + "deferred_count") == 3 for span in exported)
    assert any(span.attributes.get(meta + "activated_deferred_count") == 2 for span in exported)
    traces = "".join(span.to_json() for span in exported)
    assert KEYWORD not in traces and "missing_c7aa" not in traces
    for secret in [
        token,
        "127.0.0.1",
        *(t.function.name for t in work[-1].tools if t.function.name.startswith("mcp_")),
    ]:
        assert secret not in flow + timeline + traces


def test_personal_and_catalog_connections_activate_then_call_with_contextops(data_source):
    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    async def scenario():
        async with endpoint() as server, replica(engine, connections.key) as runtime:
            standard = await connect(repo, server, standard=True)
            company = await connect(repo, server)
            replay = PluginReplay(
                runtime,
                repo,
                (tool("tool_search", "miss", query=MISS),),
                (tool("tool_search", "promo", query=KEYWORD, max_results=1),),
                native("promo", SCHEDULE),
                (tool("tool_search", "calendar", query="select:get_calendar"),),
                native("calendar", CALENDAR, day="2026-11-11"),
                (
                    tool(
                        "database_query",
                        "paid",
                        sql="SELECT sum(amount_cent) FROM analytics_978.daily_fact",
                    ),
                ),
                FINISH,
                "秋季焕新从周三开始。样本累计实付 1050 分。",
            )
            owner, export = observer(compass_observability_sample_ratio=1)
            runtime.observer = owner
            try:
                run = await execute(
                    runtime,
                    command(question="查公司大促开始日是周几，并汇总样本实付。"),
                    replay.worker(),
                )
                assert run.status == "completed", (run.status, run.reason_code)
                work = work_requests(replay)
                assert replay.defaults[0] == {str(standard.id), str(company.id)}
                miss = reply(work[1], "miss")
                assert miss["status"] == "empty" and "select:" in str(miss)
                assert "公司零售" in str(miss["availableServers"]) and "标准日历" in str(
                    miss["availableServers"]
                )
                assert "2026-11-11" in str(reply(work[3], "invoke_promo"))
                assert "weekday" in str(reply(work[5], "invoke_calendar"))
                assert "1050" in str(reply(work[6], "paid"))
                await check_observations(runtime, run, work, spans(owner, export), server[1])
            finally:
                owner.shutdown()

    asyncio.run(scenario())


def test_default_plugins_do_not_force_chat_and_revoke_stops_discovery(data_source):
    from tests.context_fixture import capability_grants

    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    async def scenario():
        async with endpoint() as server, replica(engine, connections.key) as runtime:
            c = await connect(repo, server)
            replay = PluginReplay(runtime, repo, "你好，有什么可以帮你？")
            run = await execute(runtime, command(question="你好"), replay.worker(scene="SC-39"))
            assert run.status == "completed" and len(replay.requests) == 1
            request = replay.requests[0][1]
            assert request.stream and not request.tools

            async def revoked(context):
                return {**await capability_grants(context), "plugins": False}

            for reason in ["revoked", "disabled"]:
                if reason == "revoked":
                    runtime.access.capabilities = revoked
                else:
                    runtime.access.capabilities = capability_grants
                    await plugins.update_connection(
                        c.id,
                        PLUGINS,
                        repo,
                        PluginConnectionInput(revision=c.revision, enabled=False),
                    )
                replay = PluginReplay(runtime, repo, FINISH, "请补充日期。")
                run = await execute(
                    runtime, command(question="核对大促排期" + reason), replay.worker()
                )
                assert run.status == "completed" and not replay.defaults[0]
                assert all(
                    not t.function.name.startswith(("tool_search", "mcp_"))
                    for _, r, *_ in replay.requests
                    for t in r.tools
                )

    asyncio.run(scenario())


@pytest.mark.parametrize("copies", [1, 2])
def test_scale_recover_after_external_approval(data_source, copies):
    from uuid import UUID

    from tests.test_durable_runtime_integration import decision
    from tests.test_l27_acceptance_integration import advance, catalog

    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    async def scenario():
        async with endpoint(scale=True) as server:
            async with replica(engine, connections.key, distributed=True) as runtime:
                await connect(repo, server, approval=True)
                if copies == 2:
                    await connect(repo, server, name="分区零售", approval=True)
                receipt = runtime.store.submit(
                    command(question="查零售大促日期。"),
                    CHAT,
                    run_environment={
                        "tenantName": "测试",
                        "workspaceName": "验收",
                        "timezone": "Asia/Shanghai",
                    },
                )
                identifier = UUID(receipt["runId"])
                replay = PluginReplay(
                    runtime,
                    repo,
                    (tool("tool_search", "first", query="select:公司零售/" + PRICES),),
                    (tool("tool_search", "find", query="select:公司零售/" + SCHEDULE),),
                    native("find", SCHEDULE),
                )
                paused = await advance(runtime, identifier, replay)
                assert paused.status == "waiting", (paused.status, paused.reason_code)
                bindings = catalog(engine, identifier)
                assert len([n for n in bindings if n.startswith("mcp_")]) == 26 * copies
                initial = replay.requests[0][1]
                current = replay.requests[2][1]
                assert work_prefix(current).startswith(work_prefix(initial)[:-1] + b",")
                assert initial.messages[0].content == current.messages[0].content
                rows, _ = await assemblies(runtime, paused, 3)
                print(
                    "scale",
                    len(bindings),
                    rows[0].declaration_tokens,
                    rows[0].full_declaration_tokens,
                    rows[0].token_saving_ratio,
                )
                assert rows[0].token_saving_ratio >= 0.70
                assert [r.activated_deferred_count for r in rows] == [0, 1, 2]
            # 重建宿主，丢弃首次运行所有内存会话和检索索引，只允许依赖持久化回执。
            async with replica(engine, connections.key, distributed=True) as resumed:
                paused = resumed.store.read_run(identifier)
                resumed.hitl.decide(
                    identifier,
                    decision(resumed, paused),
                    CHAT,
                    may_approve=True,
                    boot_id=resumed.boot_id,
                )
                replay = PluginReplay(resumed, repo, FINISH, "排期已查到。")
                done = await advance(resumed, identifier, replay)
                assert done.status == "completed", (done.status, done.reason_code)
                restored = replay.requests[0][1]
                assert work_prefix(restored) == work_prefix(current)
                assert restored.messages[0].content == current.messages[0].content
                assert "2026-11-11" in str(reply(restored, "invoke_find"))
                assert bindings == catalog(engine, identifier)

    asyncio.run(scenario())


def test_optional_down_host_keeps_healthy_service(data_source):
    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    async def scenario():
        async with endpoint() as live, replica(engine, connections.key) as runtime:
            await connect(repo, live)
            async with endpoint() as offline:
                await connect(repo, offline, name="故障服务")
            replay = PluginReplay(
                runtime,
                repo,
                (tool("tool_search", "promo", query="select:" + SCHEDULE),),
                native("promo", SCHEDULE),
                FINISH,
                "已查到排期。",
            )
            run = await execute(runtime, command(question="查活动排期。"), replay.worker())
            assert run.status == "completed"
            work = work_requests(replay)
            assert len(replay.defaults[0]) == 2 and "故障服务" not in str(
                work[0].messages[0].content
            )
            assert "2026-11-11" in str(reply(work[2], "invoke_promo"))

    asyncio.run(scenario())
