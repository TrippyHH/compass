"""无状态 Streamable HTTP。短期令牌封装服务端已验证的作用域，调用时仍复权。"""

import base64
import hashlib
import hmac
import json
from uuid import UUID

from cryptography.fernet import Fernet
from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from compass_agent.context_ops.queries import flow, query
from compass_agent.context_ops.snapshots import audit, cases
from compass_agent.models.errors import ModelError
from compass_agent.schemas import ContextFilters, TrustedContext
from compass_agent.settings import get_settings

TOOLS = {
    "contextops_list_runs": "查询当前工作区的运行轨迹",
    "contextops_get_run_flow": "查看指定运行的脱敏步骤",
    "contextops_get_stats": "汇总上下文指标和失败热点",
    "contextops_list_badcases": "列出当前工作区的脱敏样本",
}


def scoped_cipher():
    key = get_settings().compass_agent_service_token
    if not key:
        raise ModelError("unavailable", 503)
    return Fernet(
        base64.urlsafe_b64encode(hmac.digest(key.encode(), b"contextops-read-v1", hashlib.sha256))
    )


def issue(ctx):
    return {
        "token": scoped_cipher().encrypt(ctx.model_dump_json().encode()).decode(),
        "expires_in": 3600,
    }


def authenticate(token):
    try:
        return TrustedContext.model_validate_json(scoped_cipher().decrypt(token.encode(), ttl=3600))
    except Exception:
        raise ModelError("unauthenticated", 401) from None


def dispatch(store, ctx, rpc):
    name = rpc.params.get("name")
    if rpc.method == "initialize":
        return {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "compass-contextops", "version": "1.0"},
        }
    if rpc.method == "notifications/initialized":
        return {}
    if rpc.method == "tools/list":
        return {
            "tools": [
                {
                    "name": key,
                    "description": desc,
                    "inputSchema": {
                        "type": "object",
                        "properties": {"run_id": {"type": "string", "format": "uuid"}},
                        "required": ["run_id"],
                        "additionalProperties": False,
                    }
                    if key == "contextops_get_run_flow"
                    else ContextFilters.model_json_schema(),
                }
                for key, desc in TOOLS.items()
            ]
        }
    if rpc.method != "tools/call" or not isinstance(name, str) or name not in TOOLS:
        raise LookupError
    args = rpc.params.get("arguments", {})
    with Session(store.engine) as tx:
        if name == "contextops_get_run_flow":
            if not isinstance(args, dict) or set(args) != {"run_id"}:
                raise ValueError
            data = flow(tx, ctx, ContextFilters(), UUID(str(args["run_id"])))
        else:
            q = ContextFilters.model_validate(args)
            if name == "contextops_list_badcases":
                data = cases(tx, ctx, q)
                # MCP 不需要备注和自由输入标题，避免把样本变为外部指令。
                data = {
                    "badcases": [v.model_dump(exclude={"note", "title"}) for v in data["badcases"]]
                }
            else:
                data = query(tx, ctx, q, "runs" if name == "contextops_list_runs" else "overview")
    result = jsonable_encoder(data)
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "structuredContent": result,
        "isError": False,
    }


def respond(store, ctx, rpc):
    name = rpc.params.get("name")
    target = name if isinstance(name, str) and name in TOOLS else None
    allowed = False
    try:
        result = dispatch(store, ctx, rpc)
        allowed = True
        return dict(id=rpc.id, result=result)
    except LookupError:
        return dict(id=rpc.id, error={"code": -32601, "message": "不支持该只读操作"})
    except (TypeError, ValueError):
        return dict(id=rpc.id, error={"code": -32602, "message": "参数无效"})
    finally:
        audit(store, ctx, "mcp_queried", target, allowed)
