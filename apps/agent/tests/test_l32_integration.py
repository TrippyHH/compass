"""仅回放路由、模型与访问授权，持久运行、记忆服务、Redis 和数据库走实际链路。"""

import asyncio
import json
import os
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest
from compass_agent.context_runtime.memory_provider import cost, pack
from compass_agent.memory.client import MemoryClientScope, MemoryServiceClient
from compass_agent.memory.recent_prompts import cache, cache_key, recent_prompts
from compass_agent.runtime.session_management import update_session
from compass_agent.schemas import SessionMutation, TenantScope, TrustedContext
from cryptography.fernet import Fernet

from tests.test_database_tools_integration import targets as targets
from tests.test_durable_runtime_integration import command, prepare
from tests.test_l27_acceptance_integration import Replay, advance, replica, tool
from tests.test_l28_runtime_integration import FINISH, reply


@pytest.fixture
def memory_case(targets):
    url = os.getenv("MEMORY_API_URL")
    if (
        not url
        or not os.getenv("MEMORY_INTERNAL_TOKEN")
        or os.getenv("MEMORY_ACCEPTANCE") != "true"
    ):
        pytest.skip("仅在配置了本机独立 Memory 服务时执行")
    assert urlsplit(url).hostname == "127.0.0.1"
    actor = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )
    engine = prepare(targets)
    try:
        yield engine, actor
    finally:
        engine.dispose()


def submit(runtime, actor, question, session=None):
    result = runtime.store.submit(
        command(question=question, sessionId=session),
        actor,
        run_environment={
            "tenantName": "教学",
            "workspaceName": "华东",
            "timezone": "Asia/Shanghai",
        },
    )
    return UUID(result["runId"])


def submit_legacy(runtime, actor, question):
    from compass_agent.runtime.entities import AgentRun
    from sqlalchemy.orm import Session

    # 保留升级前尚未领取的 Run 形态，验证新 worker 仍按原冻结协议装配。
    identifier = submit(runtime, actor, question)
    with Session(runtime.store.engine) as tx, tx.begin():
        run = tx.get(AgentRun, identifier)
        assert run
        config = run.config_snapshot
        binding = dict(config["contextRuntime"])
        assert binding.pop("memoryVersion") == 2
        binding.pop("memoryExtension")
        run.config_snapshot = {**config, "contextRuntime": binding}
    return identifier


def first(replay):
    return replay.requests[0][1]


def memory_text(request):
    return next(
        m.content
        for m in request.messages
        if m.role == "user" and "<memory_context>" in (m.content or "")
    )


class ContextReplay(Replay):
    """用实际模型输入决定答复，固定脚本无法掩盖记忆缺失或遗忘失败。"""

    async def run(self, prepared, request, **kwargs):
        if self.results[0] == "按记忆回答":
            context = memory_text(first(self))
            text = "动作清单：" if "动作清单" in context else "本月概况："
            text += "先核对华东经营数据" if "华东区负责人" in context else "检查各区经营数据"
            if "华南仓搬迁" in context:
                text += "，排除华南仓搬迁干扰"
            self.results[0] = text + "。"
        return await super().run(prepared, request, **kwargs)


def test_cross_session_memory(memory_case):
    engine, actor = memory_case

    async def scenario():
        async with replica(engine, Fernet.generate_key().decode(), distributed=True) as runtime:
            settings = runtime.store.source_settings
            client = MemoryServiceClient(
                MemoryClientScope.from_context(actor),
                settings.memory_api_url,
                settings.memory_internal_token,
            )
            assert not (await client.preload())["user_preferences"]

            async def turn(question, *actions):
                replay = ContextReplay(runtime, *actions)
                run = await advance(runtime, submit_legacy(runtime, actor, question), replay)
                print(
                    "run", run.session_id, run.id, run.status, run.reason_code, len(replay.requests)
                )
                assert run.status == "completed"
                assert not replay.results
                return replay

            baseline = await turn("看看这个月经营情况", FINISH, "按记忆回答")
            assert baseline.live_text[-1] == "本月概况：检查各区经营数据。"
            started = monotonic()
            s1 = await turn(
                "记住我是华东区负责人，汇报先给动作清单；Q4 华南仓搬迁，有效期60天",
                (
                    tool(
                        "memory_save",
                        "preference",
                        memory_type="user_preference",
                        scope_level="user",
                        content="华东区负责人，汇报先给动作清单",
                    ),
                ),
                (
                    tool(
                        "memory_save",
                        "exception",
                        memory_type="business_exception",
                        scope_level="user",
                        content="Q4 华南仓搬迁",
                    ),
                ),
                FINISH,
                "已保存汇报偏好及阶段性业务例外。",
            )
            assert {"memory_save", "memory_forget"} <= {t.function.name for t in first(s1).tools}
            assert "memory_search" not in {t.function.name for t in first(s1).tools}
            assert reply(s1.requests[1][1], "preference")["saved"]
            assert reply(s1.requests[2][1], "exception")["valid_to"]
            initial = await client.preload()
            for item in initial["user_preferences"] + initial["active_business_context"]:
                print("保存", item["id"], item["scope_level"], item["valid_to"])
            assert len(initial["user_preferences"]) == len(initial["active_business_context"]) == 1
            s2 = await turn(
                "看看这个月经营情况",
                (tool("memory_search", "read", query="华南仓"),),
                FINISH,
                "按记忆回答",
            )
            assert "memory_search" in {t.function.name for t in first(s2).tools}
            assert "<memory_policy>" in first(s2).messages[0].content
            assert s2.live_text[-1] == "动作清单：先核对华东经营数据，排除华南仓搬迁干扰。"
            context = memory_text(first(s2))
            assert all(s in context for s in ("华东区负责人", "动作清单", "华南仓搬迁"))
            assert len(reply(s2.requests[1][1], "read")["items"]) == 1
            s3 = await turn(
                "忘掉华南仓搬迁那条",
                (tool("memory_forget", "forget", query="华南仓搬迁"),),
                FINISH,
                "已遗忘华南仓搬迁。",
            )
            assert reply(s3.requests[1][1], "forget")["deleted_count"] == 1
            assert reply(s3.requests[1][1], "forget")["deleted_ids"] == [
                initial["active_business_context"][0]["id"]
            ]
            s4 = await turn("再看看这个月经营情况", FINISH, "按记忆回答")
            assert s4.live_text[-1] == "动作清单：先核对华东经营数据。"
            after = memory_text(first(s4))
            assert "华东区负责人" in after and "华南仓" not in after
            assert after.count("<memory_context>") == 1
            assert not (await client.preload())["active_business_context"]
            assert not (await client.search("华南仓", memory_type="business_exception"))["items"]
            print("跨会话秒数", round(monotonic() - started, 2))

    asyncio.run(scenario())


def test_unavailable_memory_does_not_break_run(memory_case, monkeypatch):
    engine, actor = memory_case

    async def scenario():
        # 在启动服务前指定一个关闭的本地端口，检验完整 Run 中的工具失败反馈。
        server = await asyncio.start_server(lambda *_: None, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        server.close()
        await server.wait_closed()
        monkeypatch.setenv("MEMORY_API_URL", f"http://127.0.0.1:{port}")
        async with replica(engine, Fernet.generate_key().decode(), distributed=True) as runtime:
            for question, action in [
                (
                    "记住我关注扣除退款后的净毛利口径",
                    tool(
                        "memory_save",
                        "offline",
                        scope_level="user",
                        memory_type="user_preference",
                        content="扣除退款后的净毛利",
                    ),
                ),
                ("忘掉华南仓搬迁那条", tool("memory_forget", "offline", query="华南仓搬迁")),
            ]:
                replay = Replay(runtime, (action,), FINISH, "记忆服务不可用，未确认操作成功。")
                run = await advance(runtime, submit_legacy(runtime, actor, question), replay)
                assert run.status == "completed"
                feedback = reply(replay.requests[1][1], "offline")
                print("不可用回执", feedback)
                assert feedback["code"] == "memory_unavailable" and feedback["retryable"] is False
                assert replay.live_text[-1] == "记忆服务不可用，未确认操作成功。"
            analysis = ContextReplay(runtime, FINISH, "按记忆回答")
            run = await advance(runtime, submit_legacy(runtime, actor, "分析经营情况"), analysis)
            assert (
                run.status == "completed"
                and analysis.live_text[-1] == "本月概况：检查各区经营数据。"
            )

    asyncio.run(scenario())


def test_recent_messages_real_redis(memory_case):
    engine, actor = memory_case

    async def scenario():
        async with replica(engine, Fernet.generate_key().decode(), distributed=False) as runtime:
            scope = MemoryClientScope.from_context(actor)
            url = runtime.store.source_settings.compass_redis_url
            password = runtime.store.source_settings.compass_redis_password.get_secret_value()
            key = cache_key(scope)
            current = uuid4()

            def read(endpoint=url):
                return recent_prompts(engine, scope, endpoint, current, password)

            other = actor.model_copy(update={"actor_user_id": uuid4()})
            submit(runtime, other, "其他人专用标记")
            # 在同一主体下构造历史。提交使用真实消息表，最新一轮再用执行器完成并删会话。
            prompts = [f"问题{i:02d}华东分渠道对比" for i in range(16)]
            prompts += [
                "好的",
                "谢谢",
                "月报背景" + "甲" * 3000 + "查库存",
                "渠道背景\n" + "INFO 2026 明细\n" * 220 + "查退款",
            ]
            with cache(url, password) as redis:
                for value in prompts:
                    submit(runtime, actor, value)
                before = read()
                assert len(before) == 12 and before == read("redis://127.0.0.1:1")
                assert "含代码/数据片段" in before[0] and before[1].endswith("查库存")
                assert before[2].startswith("问题15") and max(map(len, before)) <= 240
                assert not any(x in str(before) for x in ["其他人专用标记", "谢谢", "好的"])
                raw = redis.get(key)
                assert isinstance(raw, (bytes, str))
                assert len(json.loads(raw)["items"]) == 15
                ttl = redis.ttl(key)
                assert isinstance(ttl, int) and 0 < ttl <= 600
                block = pack({"recent_user_focus": before})
                print("近期窗口", len(before), max(map(len, before)), ttl, cost(block))
                run_id = submit(runtime, actor, "删除会话专用样本")
                assert redis.get(key) is None
                assert "删除会话专用样本" not in recent_prompts(
                    engine, scope, url, run_id, password
                )
                assert read()[0] == "删除会话专用样本"
                # 此例只验持久消息与失效，结束样本会话再走正式删除路径。
                from compass_agent.runtime.entities import AgentRun
                from compass_agent.runtime.store import now

                with runtime.store.transaction() as tx:
                    run = tx.get(AgentRun, run_id)
                    assert run
                    session = run.session_id
                    run.status = "completed"
                    run.finished_at = now()
                    run.public_view = {
                        **run.public_view,
                        "run": {**run.public_view["run"], "status": "completed"},
                    }
                update_session(runtime.store, session, SessionMutation(requestId=uuid4()), actor)
                assert redis.get(key) is None
                assert read() == before
                redis.delete(key)

    asyncio.run(scenario())
