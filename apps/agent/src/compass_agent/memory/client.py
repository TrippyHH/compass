"""从受信会话派生身份。模型参数不得指定租户、工作区或操作者。"""

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from time import perf_counter
from urllib.parse import urlencode
from uuid import UUID

import httpx

from compass_agent.tools.contracts import ToolRejected


@dataclass(frozen=True)
class MemoryClientScope:
    tenant: str
    workspace: str
    user: str

    @classmethod
    def from_context(cls, context):
        if context.scope.kind != "tenant" or not context.scope.workspace_id:
            raise ValueError("memory requires a workspace")
        return cls(
            str(context.scope.tenant_id),
            str(context.scope.workspace_id),
            str(context.actor_user_id),
        )


class MemoryUnavailable(Exception):
    """对调用方仅暴露状态，不转发地址、凭据或原始错误。"""


@dataclass(frozen=True)
class MemoryServiceClient:
    scope: MemoryClientScope
    url: str
    token: str = field(repr=False)
    timeout: float = 1.5
    version: int = 1
    embed: Callable[[str], Awaitable[list[float]]] | None = field(default=None, repr=False)
    query_timeout: float = 0.25
    telemetry: dict = field(default_factory=dict, compare=False, repr=False)
    history: dict = field(default_factory=dict, compare=False, repr=False)

    async def vector(self, text, timeout):
        if self.embed is None:
            return None, "embedding_unavailable"
        try:
            # 总期限涵盖凭据查询与连接建立。取消由上层处理，不能变成一次普通降级。
            async with asyncio.timeout(timeout):
                vec = await self.embed(text)
                if (
                    len(vec) == 1024
                    and all(
                        type(x) in (float, int) and math.isfinite(x) and abs(x) <= 1e15 for x in vec
                    )
                    and any(abs(x) >= 1e-18 for x in vec)
                ):
                    return vec, ""
        except TimeoutError:
            return None, "embedding_timeout"
        except Exception:
            pass
        return None, "embedding_unavailable"

    async def retrieve(self, call_id, *, memory_id=None, as_of=None, **args):
        from .templates import render

        options = {}
        if as_of:
            try:
                day = date.fromisoformat(as_of)
                if day.isoformat() != as_of or day > datetime.now(UTC).date():
                    raise ValueError
            except ValueError:
                raise ToolRejected("invalid_parameters") from None
            options["as_of"] = day.isoformat() + "T00:00:00Z"
        start = perf_counter()
        if memory_id:
            path = "recall/" + str(UUID(memory_id))
            if options:
                path += "?" + urlencode(options)
            data = await self.request("GET", path)
            trace = {
                "path": "get",
                "selected": [data["item"]["id"]],
                "as_of": options.get("as_of"),
                "neighbors": [data[k]["id"] for k in ("previous", "following") if data.get(k)],
            }
        else:
            vec, failure = await self.vector(args["query"], self.query_timeout)
            sent = perf_counter()
            data = await self.search(
                **args, **options, embedding=vec, mode="hybrid", include_trace=True
            )
            done = perf_counter()
            trace = {
                **data["trace"],
                "path": "search",
                "match_stage": data["match_stage"],
                "embedding_ms": round((sent - start) * 1000, 3),
                "http_ms": round((done - sent) * 1000, 3),
                "degraded_reason": failure or data["degraded_reason"],
            }
        xml = render(data, detail=bool(memory_id))
        self.history[str(call_id)] = {
            **trace,
            "historical": bool(as_of),
            "tool_ms": round((perf_counter() - start) * 1000, 3),
        }
        return {"xml": xml}

    async def still_visible(self, frames):
        # 重放只核验已引用的主键与一跳关系，不重新生成查询向量，也不改写已受理回执。
        required = {}
        for frame in frames:
            for section in frame["preload"].get("sections", {}).values():
                for key in section["ids"]:
                    required.setdefault((key, None), set())
        for event in self.history.values():
            at = event["as_of"] if event["historical"] else None
            for key in event["selected"]:
                required.setdefault((key, at), set()).update(event.get("neighbors", []))
        slots = asyncio.Semaphore(5)

        async def check(key, at, peers):
            path = "recall/" + str(UUID(key))
            if at:
                path += "?" + urlencode({"as_of": at})
            async with slots:
                try:
                    data = await self.request("GET", path)
                    return data["item"]["id"] == key and peers.issubset(
                        {data[k]["id"] for k in ("previous", "following") if data.get(k)}
                    )
                except (ToolRejected, MemoryUnavailable, KeyError, TypeError):
                    return False

        try:
            async with asyncio.timeout(self.timeout):
                return all(
                    await asyncio.gather(
                        *(check(key, at, peers) for (key, at), peers in required.items())
                    )
                )
        except TimeoutError:
            return False

    async def request(self, method, path, body=None) -> dict:
        if not self.url or not self.token:
            raise MemoryUnavailable
        headers = {
            "X-Compass-Internal-Token": self.token,
            "X-Compass-Tenant-Id": self.scope.tenant,
            "X-Compass-Workspace-Id": self.scope.workspace,
            "X-Compass-User-Id": self.scope.user,
        }
        if path == "ops/audit/events":
            headers["X-Compass-Memory-Role"] = "agent"
        try:
            # 外层限制整个请求，避免连通、读写等分项超时累加。
            async with asyncio.timeout(self.timeout):
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    response = await client.request(
                        method,
                        self.url.rstrip("/") + "/internal/v1/memory/" + path,
                        headers=headers,
                        json=body,
                    )
                    if method == "DELETE" and response.status_code == 404:
                        return {"deleted": False}
                    if self.version >= 2 and path.startswith(("search", "recall/")):
                        if response.status_code == 404 and path.startswith("recall/"):
                            raise ToolRejected("memory_item_unavailable")
                        if response.status_code in (401, 403):
                            raise ToolRejected("permission_denied")
                        if response.status_code == 422:
                            raise ToolRejected("invalid_parameters")
                    response.raise_for_status()
                    data = response.json()
                    if not isinstance(data, dict):
                        raise MemoryUnavailable
                    return data
        except (httpx.HTTPError, ValueError, TimeoutError) as error:
            raise MemoryUnavailable from error

    async def auto_extract_enabled(self):
        return (await self.request("GET", "settings")).get("auto_extract_enabled") is True

    async def preload(self):
        return await self.request("GET", "preload?shared=true" if self.version == 2 else "preload")

    async def search(self, query, **options):
        return await self.request("POST", "search", {"query": query, **options})

    async def save(self, run_id, **values):
        if self.version >= 2 and "embedding" not in values:
            values["embedding"], _ = await self.vector(values["content"], 2)
        return await self.request("POST", "items", {**values, "source_run_id": str(run_id)})

    async def forget(self, memory_id):
        return await self.request("DELETE", "items/" + str(UUID(str(memory_id))))
