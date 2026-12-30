"""回放模型与 Web 授权，实际执行持久 Run、PostgreSQL、Redis 和本机 MCP 网关。"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from compass_agent.api import sessions
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import AgentAction, AgentWait
from compass_agent.schemas import DecisionCommand, TenantScope, TrustedContext
from compass_agent.tools.mcp.repository import McpRepository
from cryptography.fernet import Fernet
from fastapi import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_database_tools_integration import targets as targets
from tests.test_durable_runtime_integration import command, prepare
from tests.test_l27_acceptance_integration import advance, catalog, replica, tool
from tests.test_l28_runtime_integration import FINISH, PluginReplay, native, reply, work_requests

WRITE = "adjust_campaign_budget"
WRITE_ALIAS = "mcp_omni_marketing_ops_mcp__adjust_campaign_budget"
EXPLORER = "render_metric_explorer_app"
BOARD = "render_dashboard_app"


@pytest.fixture
def gateway_case(targets):
    # 合成写操作仅面向本机验收网关。每例单独分配租户和空间，审计计数不依赖空库。
    url = os.getenv("MCP_GATEWAY_URL")
    if not url:
        pytest.skip("需要显式配置本机 MCP_GATEWAY_URL")
    assert urlsplit(url).hostname in {"127.0.0.1", "::1", "localhost"}
    assert os.getenv("MCP_GATEWAY_SERVICE_SECRET")
    actor = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )
    engine = prepare(targets)
    try:
        yield engine, Fernet.generate_key().decode(), actor
    finally:
        engine.dispose()


def encoded(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


async def inspect_gateway(actor, resource, **filters):
    # 审计查询用独立短期委托，测试同样遵守数据库归属边界。
    claims = {
        "aud": "compass-mcp-gateway:/mcp",
        "exp": int(time.time()) + 60,
        "tenantId": str(actor.scope.tenant_id),
        "workspaceId": str(actor.scope.workspace_id),
        "userId": str(actor.actor_user_id),
        "roles": ["admin"],
        "scopes": ["tools", "manage", "audit"],
        "source": "compass",
    }
    body = encoded(json.dumps(claims).encode())
    secret = os.environ["MCP_GATEWAY_SERVICE_SECRET"].encode()
    signature = encoded(hmac.digest(secret, body.encode(), hashlib.sha256))
    async with httpx.AsyncClient(base_url=os.environ["MCP_GATEWAY_URL"], trust_env=False) as client:
        response = await client.get(
            f"/internal/v1/{resource}",
            params=filters,
            headers={"Authorization": f"Bearer {body}.{signature}"},
        )
        response.raise_for_status()
        return response.json()["items"]


@asynccontextmanager
async def host(case, role):
    engine, key, actor = case
    async with replica(engine, key, distributed=True) as runtime:

        async def grants(context):
            assert context.scope == actor.scope
            return {"analysis": True, "model": True, "plugins": True, "actorRoles": [role]}

        async def visibility(context):
            return {"details": False, "revision": "l31"}

        runtime.access.capabilities = grants
        runtime.access.visibility = visibility
        yield runtime, McpRepository(engine, key)


def submit(runtime, actor, question):
    receipt = runtime.store.submit(
        command(question=question),
        actor,
        run_environment={
            "tenantName": "测试",
            "workspaceName": "华东",
            "timezone": "Asia/Shanghai",
        },
    )
    return UUID(receipt["runId"])


def discover(identifier, remote):
    return (tool("tool_search", identifier, query=f"select:{remote}"),)


async def views(runtime, actor, run, kind):
    # 从真实会话查询读取无明细权限的投影，避免用内部未脱敏节点替代对外回执。
    history = await sessions.messages(run.session_id, actor, runtime, Response(), cursor=None)
    packets = history.model_dump(mode="json", by_alias=True)["packets"]
    return [
        event["payload"]["value"]
        for packet in packets
        if (event := packet["event"])["type"] == "view.upsert" and event["payload"]["kind"] == kind
    ]


def check_cards(nodes):
    cards = [n["mcpApp"] for n in nodes if n.get("mcpApp") and n["status"] == "completed"]
    assert {(c["serverSlug"], c["resourceUri"]) for c in cards} == {
        ("data-profiling-bi-mcp", "ui://data-explorer/metric-drilldown"),
        ("compass-dynamic-dashboard-mcp", "ui://compass-dashboard/viewer"),
    }
    for card in cards:
        assert card["traceId"] and card["title"]
        assert len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode()) <= 1024
        assert set(card) <= {"traceId", "title", "resourceUri", "serverSlug", "initialArgs"}
    return {c["resourceUri"]: c for c in cards}


def test_gateway_tools_activate_then_publish_both_cards(gateway_case):
    _, _, actor = gateway_case

    async def scenario():
        async with host(gateway_case, "analyst") as (runtime, repo):
            replay = PluginReplay(
                runtime,
                repo,
                discover("denied", WRITE),
                discover("explore", EXPLORER),
                native("explore", EXPLORER, region="east"),
                discover("board", BOARD),
                native("board", BOARD),
                FINISH,
                "已打开华东指标下钻和工作区看板。",
            )
            run_id = submit(runtime, actor, "打开华东指标下钻和工作区动态看板。")
            run = await advance(runtime, run_id, replay)
            assert run.status == "completed", (run.reason_code, len(replay.requests))
            frames = work_requests(replay)
            # 同一租户里，分析师不能通过精确检索获得管理员的写工具。
            assert reply(frames[1], "denied")["status"] == "empty"
            for index, name in ((3, "explore"), (5, "board")):
                payload = reply(frames[index], "invoke_" + name)["structuredContent"]
                assert payload["tenantId"] == str(actor.scope.tenant_id)
                assert payload["workspaceId"] == str(actor.scope.workspace_id)
            # Run 提交与 outbox 投递独立，比较投影前先将最后一个批次送到 Redis。
            await runtime.publisher.flush(run_id)
            nodes = [
                event["payload"]["value"]
                for _, row in await runtime.streams.rows(run_id)
                if (event := row["packet"]["event"])["type"] == "view.upsert"
                and event["payload"]["kind"] == "execution.node"
            ]
            history = await views(runtime, actor, run, "execution.node")

            assert check_cards(nodes) == check_cards(history)
            assert all(not node.get("detail") for node in history)
            print("双 App", run_id, "Redis 与历史投影一致")

    asyncio.run(scenario())


async def gateway_state(actor, status, count):
    [proposal] = await inspect_gateway(actor, "approvals")
    assert proposal["status"] == status
    entries = await inspect_gateway(actor, "audit", name=WRITE_ALIAS)
    related = [e for e in entries if e["name"] == WRITE_ALIAS]
    assert any(e["decision"] == "hitl_pending" for e in related)
    completed = [e for e in related if e["phase"] == "completion"]
    assert len(completed) == count
    for entry in completed:
        assert entry["actor"] == str(actor.actor_user_id)
        assert entry["decision"] == "allowed" and entry["details"]["approvalId"] == proposal["id"]
    return proposal["id"]


@pytest.mark.parametrize("choice", ["reject", "approve"])
def test_gateway_wait_restart_and_decide_once(gateway_case, choice):
    engine, _, actor = gateway_case

    async def scenario():
        async with host(gateway_case, "admin") as (runtime, repo):
            replay = PluginReplay(
                runtime,
                repo,
                discover("budget", WRITE),
                native("budget", WRITE, region="east", budget_delta=20000),
            )
            run_id = submit(runtime, actor, "华东投放预算增加 20000，提交审批。")
            run = await advance(runtime, run_id, replay)
            assert run.status == "waiting", (run.status, run.reason_code, len(replay.requests))
            frozen = catalog(engine, run_id)
            proposal_id = await gateway_state(actor, "pending", 0)

        # 关闭原宿主并重建，让审批依赖数据库保存的提案、工具绑定和恢复检查点。
        async with host(gateway_case, "admin") as (resumed, repo):
            waiting = resumed.store.read_run(run_id)
            [card] = await views(resumed, actor, waiting, "approval")
            assert card["status"] == "pending" and card["expiresAt"]
            selected = DecisionCommand.model_validate(
                {
                    **{
                        key: card[key]
                        for key in ("waitId", "proposalId", "proposalRevision", "proposalDigest")
                    },
                    "requestId": str(uuid4()),
                    "decisionId": str(uuid4()),
                    "expectedVersion": waiting.version,
                    "decision": choice,
                }
            )
            replay = PluginReplay(resumed, repo, FINISH, "预算变更已执行。")
            worker = replay.worker()
            # 错误摘要必须在本地被拒，且不能提前推进网关提案或消耗正常审批机会。
            invalid = selected.model_copy(update={"proposal_digest": "0" * 64})
            with pytest.raises(ModelError) as conflict:
                await sessions.decide(run_id, invalid, actor, resumed, worker, Response())
            assert conflict.value.status == 409
            assert await gateway_state(actor, "pending", 0) == proposal_id
            receipt = await sessions.decide(run_id, selected, actor, resumed, worker, Response())
            if choice == "approve":
                done = await advance(resumed, run_id, replay)
                assert done.status == "completed", (done.status, done.reason_code)
                result = reply(replay.requests[0][1], "invoke_budget")["structuredContent"]
                assert result["operationId"] and result["budget_delta"] == 20000
                assert result["region"] == "east"
                assert catalog(engine, run_id) == frozen
            else:
                done = resumed.store.read_run(run_id)
                assert done.status == "completed" and done.reason_code == "approval_rejected"
                assert not replay.requests

            # 模拟相同浏览器请求重复投递，核对 Agent 决定、执行记录与网关回执三处。
            duplicate = await sessions.decide(run_id, selected, actor, resumed, worker, Response())
            assert duplicate == receipt
            with Session(engine) as tx:
                [wait] = tx.scalars(select(AgentWait).filter_by(run_id=run_id))
                assert wait.status == ("approved" if choice == "approve" else "rejected")
                states = list(tx.scalars(select(AgentAction.state).filter_by(run_id=run_id)))
                assert states == (["applied"] if choice == "approve" else [])
            status, count = ("consumed", 1) if choice == "approve" else ("rejected", 0)
            assert await gateway_state(actor, status, count) == proposal_id
            print("审批", run_id, status, "写入完成回执", count)

    asyncio.run(scenario())
