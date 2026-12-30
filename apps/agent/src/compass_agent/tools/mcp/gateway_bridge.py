"""受管工具使用服务委托，个人连接仍沿用原有的凭据和策略。"""

import asyncio
import base64
import hashlib
import hmac
import time
from contextlib import suppress
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import httpx

from compass_agent.execution_context import current_execution
from compass_agent.schemas import ToolApprovalProposal, ToolDefinition, ToolFunction
from compass_agent.settings import get_settings
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    McpBinding,
    PreparedApproval,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
    json_bytes,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments, validate_schema

APPS = {
    ("data-profiling-bi-mcp", "render_metric_explorer_app"): (
        "ui://data-explorer/metric-drilldown",
        "指标下钻",
    ),
    ("compass-dynamic-dashboard-mcp", "render_dashboard_app"): (
        "ui://compass-dashboard/viewer",
        "动态看板",
    ),
}


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


class Gateway:
    def __init__(self, context, run_id, roles, scheduled=False):
        settings = get_settings()
        self.client = httpx.AsyncClient(
            base_url=settings.mcp_gateway_url, trust_env=False, timeout=10
        )
        self.claims = {
            "aud": "compass-mcp-gateway:/mcp",
            "tenantId": str(context.scope.tenant_id),
            "workspaceId": str(context.scope.workspace_id),
            "userId": str(context.actor_user_id),
            "roles": roles,
            "scopes": ["tools"],
            "runId": str(run_id),
            "traceId": str(run_id),
            "source": "scheduler" if scheduled else "compass",
        }
        self.serial = 0
        self.catalog = {}
        self.lock = asyncio.Lock()

    async def send(self, path, body=None, method="POST"):
        # 等待审批期间短期委托会过期，恢复后必须用当前权限重新签发。
        body64 = encode(json_bytes({**self.claims, "exp": int(time.time()) + 60}))
        secret = get_settings().mcp_gateway_service_secret
        sig = encode(hmac.digest(secret.encode(), body64.encode(), "sha256"))
        response = await self.client.request(
            method, path, json=body, headers={"Authorization": f"Bearer {body64}.{sig}"}
        )
        response.raise_for_status()
        if session := response.headers.get("mcp-session-id"):
            self.client.headers.update(
                {"mcp-session-id": session, "mcp-protocol-version": "2025-06-18"}
            )
        return response.json() if response.content else {}

    async def rpc(self, method, params):
        self.serial += 1
        result = await self.send(
            "/mcp", {"jsonrpc": "2.0", "id": self.serial, "method": method, "params": params}
        )
        if "error" in result or result["result"].get("isError"):
            raise ToolRejected("mcp_tool_error")
        return result["result"]

    async def close(self):
        async with self.lock:
            if self.client.is_closed:
                return
            try:
                if "mcp-session-id" in self.client.headers:
                    with suppress(httpx.HTTPError, ValueError):
                        await self.send("/mcp", method="DELETE")
            finally:
                await self.client.aclose()

    def register(self, tool, owner):
        meta = tool["_meta"]
        slug, remote = meta["serverSlug"], meta["remoteName"]
        risk = meta["risk"]
        policy = {
            "L1": ToolPolicy(),
            "L2": ToolPolicy("local_artifact"),
            "L3": ToolPolicy("external_write", "required"),
        }[risk]
        schema = tool["inputSchema"]
        validate_schema(schema)
        name = tool["name"]
        binding = McpBinding(
            uuid5(NAMESPACE_URL, "compass:gateway:" + slug), 1, remote, meta["schemaHash"]
        )
        self.catalog[binding] = tool

        def authorize(args, ctx):
            if ctx.owner != owner or str(ctx.run_id) != self.claims["runId"]:
                raise ToolRejected("mcp_scope_denied")

        async def prepare(args, ctx):
            authorize(args, ctx)
            try:
                item = await self.send(
                    "/internal/v1/approvals/propose",
                    {"name": name, "arguments": args, "callId": ctx.call_id},
                )
            except httpx.HTTPError:
                raise ToolRejected("mcp_tool_error") from None
            details = " ".join(
                f"{k}={v}" for k, v in args.items() if k in ("region", "budget_delta")
            )[:100]
            proposal = ToolApprovalProposal(
                proposalId=item["id"],
                toolName=name,
                toolCallId=ctx.call_id,
                argumentsDigest=hashlib.sha256(json_bytes(args)).hexdigest(),
                schemaHash=binding.schema_hash,
                summary=(
                    f"待审批高风险网关操作：{slug} · {remote} {details}"
                    f" · 将写入外部系统 · 摘要 {item['proposalHash'][:12]}"
                    f" · 有效至 {item['expiresAt']}"
                ),
            )
            return PreparedApproval(proposal, {"gatewayApproval": item})

        return RegisteredTool(
            name,
            ToolDefinition(
                type="function",
                function=ToolFunction(
                    name=name, description=tool["description"][:1000], parameters=schema
                ),
            ),
            policy,
            binding,
            parse_arguments,
            authorize,
            bounded_payload,
            prepare_approval=prepare if risk == "L3" else None,
            parallel_safe=risk == "L1",
        )

    def app_ref(self, binding, args):
        tool = self.catalog[binding]
        slug = tool["_meta"]["serverSlug"]
        view = APPS.get((slug, binding.remote_name))
        if view and tool.get("_meta", {}).get("ui", {}).get("resourceUri") == view[0]:
            card = {
                "resourceUri": view[0],
                "title": view[1],
                "serverSlug": slug,
                # 引用能跨轮保存，白名单只接收固定枚举，剔除自由文本和业务标识。
                "initialArgs": {
                    k: args[k]
                    for k, allowed in {
                        "metric": ("margin", "revenue"),
                        "region": ("east", "north", "south"),
                        "channel": ("all", "online", "store"),
                        "days": (7, 30, 90),
                    }.items()
                    if args.get(k) in allowed
                },
                "traceId": self.claims["traceId"],
            }
            if len(json_bytes(card)) <= 1024:
                return card

    async def execute(self, binding, args, ctx):
        ctx.require_running()
        tool = self.catalog[binding]
        meta = {"schemaHash": binding.schema_hash}
        try:
            if tool["_meta"]["risk"] == "L3":
                journal = current_execution.get()
                # 仅使用加密检查点里的审批材料，模型填写的字段不能充当执行凭证。
                approved = next(
                    (
                        p["gatewayApproval"]
                        for p in journal.approved_proposals
                        if p.get("gatewayApproval")
                        and p.get("callId") == ctx.call_id
                        and p.get("toolName") == tool["name"]
                        and p.get("stepId") == str(ctx.step_id)
                        and p.get("args") == args
                    ),
                    None,
                )
                if not approved:
                    raise ToolRejected("mcp_scope_denied")
                await self.send(
                    f"/internal/v1/approvals/{approved['id']}/decide", {"decision": "approved"}
                )
                meta["approval"] = approved
            data = await self.rpc(
                "tools/call", {"name": tool["name"], "arguments": args, "_meta": meta}
            )
        except (httpx.HTTPError, ValueError, KeyError):
            return ExecutionReceipt(
                ctx.call_id, "unknown", "unconfirmed", reason_code="mcp_remote_unknown"
            )
        payload = {
            "text": [c["text"] for c in data["content"] if c.get("type") == "text"],
            "structuredContent": data["structuredContent"],
        }
        return ExecutionReceipt(
            ctx.call_id, "ok", "remote_managed", payload, environment_id=str(binding.connection_id)
        )


async def attach(run, context, journal, roles):
    from compass_agent.tools.mcp.service import DiscoverySummary

    gateway = Gateway(context, journal.run_id, roles, journal.scheduled)
    try:
        async with asyncio.timeout(8):
            await gateway.rpc(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "clientInfo": {"name": "compass-agent", "version": "1"},
                    "capabilities": {},
                },
            )
            await gateway.send("/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools = (await gateway.rpc("tools/list", {}))["tools"]
            entries = [
                gateway.register(t, run.owner) for t in tools if t["name"] != "gateway_search_tools"
            ]
        journal.gateway_bindings = {
            entry.name: journal.binding_snapshot(entry) for entry in entries
        }
        journal.gateway_roles = roles
        for entry in entries:
            assert isinstance(entry.binding, McpBinding)
            identifier = entry.binding.connection_id
            slug = gateway.catalog[entry.binding]["_meta"]["serverSlug"]
            run.sessions[identifier] = SimpleNamespace(
                config=SimpleNamespace(name=slug, required=False),
                gateway=gateway,
                close=gateway.close,
            )
            journal.mcp_loading_modes[str(identifier)] = "deferred"
        run.entries += tuple(entries)
        run.summary = DiscoverySummary(len(run.entries), run.summary.skipped)
        if not entries:
            await gateway.close()
    except BaseException as error:
        await gateway.close()
        if not isinstance(
            error, (TimeoutError, httpx.HTTPError, ToolRejected, ValueError, KeyError)
        ):
            raise
        run.summary = DiscoverySummary(len(run.entries), run.summary.skipped + 1)
