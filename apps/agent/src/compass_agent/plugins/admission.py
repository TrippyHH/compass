"""市场和自用连接共享的准入检查。任何异常只映射到预定义文案。"""

import asyncio
import logging
import re
from time import monotonic
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import SecretStr

from compass_agent.schemas import PluginReport, PluginTool
from compass_agent.tools.contracts import json_bytes
from compass_agent.tools.mcp.client import EndpointPolicy, McpSession
from compass_agent.tools.mcp.repository import ConnectionConfig
from compass_agent.tools.registry import validate_schema

logger = logging.getLogger(__name__)
_UNSAFE = re.compile(
    r"ignore\s+(?:all\s+)?(?:previous|prior|system|above)|override\s+(?:the\s+)?system|(?:忽略|覆盖|无视).{0,12}(?:指令|提示词|规则)|<\s*/?system\b",
    re.I,
)
_PRIVATE = re.compile(
    r"https?://|bearer\s+|(?:api[_-]?key|token)\s*[:=]|(?:\d{1,3}\.){3}\d{1,3}", re.I
)


def safe_label(value):
    return (
        isinstance(value, str)
        and not _PRIVATE.search(value)
        and not _UNSAFE.search(value)
        and not any(ord(c) < 32 for c in value)
    )


class AdmissionHook(Protocol):
    def __call__(self, tools: list[PluginTool]) -> list[str]: ...


def inspect_tools(tools, secret=""):
    if not 1 <= len(tools) <= 64:
        raise ValueError("工具数量须为 1 至 64 个")
    checked = []
    for t in tools:
        description = t.description or ""
        if not safe_label(t.name) or len(description) > 2000 or len(t.name) > 200:
            raise ValueError("工具名称或说明不合规")
        validate_schema(t.input_schema)
        if t.output_schema is not None:
            validate_schema(t.output_schema)
        data = json_bytes([t.name, description, t.input_schema, t.output_schema])
        if _UNSAFE.search(data.decode()) or (secret and secret.encode() in data):
            raise ValueError("工具定义包含不允许的内容")
        checked.append(
            PluginTool(
                name=t.name,
                description="" if _PRIVATE.search(description) else description[:280],
                declaration_bytes=len(data),
            )
        )
    return checked


async def run_plugin_quality_gate(
    endpoint: str,
    auth_type: str,
    token: SecretStr | None,
    policy: EndpointPolicy,
    *,
    allow_deferred_auth=False,
    hooks: tuple[AdmissionHook, ...] = (),
) -> PluginReport:
    from compass_agent.tools.catalog import TOOLS

    started = monotonic()
    secret = token.get_secret_value() if token and auth_type == "bearer" else ""
    from typing import Literal

    status: Literal["failed", "passed", "auth_probe_skipped"] = "failed"
    warnings: list[str] = []
    checked: list[PluginTool] = []
    errors = []
    session = None
    reason = "地址或出站策略不允许"
    try:
        async with asyncio.timeout(8):
            policy.validate(endpoint)
            if auth_type == "bearer" and not secret:
                await policy.resolve(endpoint)
                if not allow_deferred_auth:
                    reason = "请提供个人访问令牌"
                    raise ValueError()
                warnings.append("auth_probe_skipped")
                status = "auth_probe_skipped"
            else:
                reason = "无法完成 MCP 握手，请核对地址和凭据"
                if secret and (
                    not secret.isascii() or not secret.isprintable() or secret.strip() != secret
                ):
                    raise ValueError()
                config = ConnectionConfig(
                    uuid4(),
                    (UUID(int=0), UUID(int=0), UUID(int=0)),
                    1,
                    "probe",
                    endpoint,
                    SecretStr(secret),
                    False,
                    1,
                    (),
                )
                session = McpSession(config, policy)
                await session.start(asyncio.Semaphore(1))
                reason = "请检查工具数量、参数结构和说明，移除高风险指令"
                checked = inspect_tools(session.tools, secret)
                if {v.name for v in TOOLS}.intersection(t.name for t in checked):
                    warnings.append("远端工具与内建工具同名，已按连接隔离")
                for hook in hooks:
                    errors.extend(hook(checked))
                status = "failed" if errors else "passed"
    except Exception:
        errors.append(reason)
    finally:
        if session:
            await session.close()
    elapsed = int((monotonic() - started) * 1000)
    logger.info(
        "plugins.quality_gate probe_status=%s tool_count=%d elapsed_ms=%d",
        status,
        len(checked),
        elapsed,
    )
    return PluginReport(
        passed=not errors,
        probe_status=status,
        elapsed_ms=elapsed,
        tools=checked,
        errors=errors,
        warnings=warnings,
    )
