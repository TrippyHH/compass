"""从受信会话派生身份。模型参数不得指定租户、工作区或操作者。"""

import asyncio
from dataclasses import dataclass, field
from uuid import UUID

import httpx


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

    async def request(self, method, path, body=None) -> dict:
        if not self.url or not self.token:
            raise MemoryUnavailable
        headers = {
            "X-Compass-Internal-Token": self.token,
            "X-Compass-Tenant-Id": self.scope.tenant,
            "X-Compass-Workspace-Id": self.scope.workspace,
            "X-Compass-User-Id": self.scope.user,
        }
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
        return await self.request("GET", "preload")

    async def search(self, query, **options):
        return await self.request("POST", "search", {"query": query, **options})

    async def save(self, run_id, **values):
        return await self.request("POST", "items", {**values, "source_run_id": str(run_id)})

    async def forget(self, memory_id):
        return await self.request("DELETE", "items/" + str(UUID(str(memory_id))))
