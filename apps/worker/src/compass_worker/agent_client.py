"""Agent Worker API 的 HTTP 客户端；Worker 不直连 Agent 数据库。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx


@dataclass(frozen=True, slots=True)
class WorkerGrant:
    job_id: UUID
    run_id: UUID
    worker_id: str
    boot_id: str
    lease_token: str
    epoch: int
    attempt_id: UUID
    attempt_no: int
    lease_expires_at: str
    request_id: UUID
    question: str
    input_payload: dict[str, Any]
    trusted_context: dict[str, Any]
    checkpoint: dict[str, Any] | None
    checkpoint_version: int


class AgentWorkerError(Exception):
    def __init__(self, status_code: int, code: str) -> None:
        self.status_code = status_code
        self.code = code
        super().__init__(f"Agent Worker API failed: {status_code} ({code})")


class AgentWorkerClient:
    """通过内部 HTTP 契约领取任务并提交带 Lease 的推进结果。"""

    def __init__(
        self,
        base_url: str,
        service_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not base_url or not service_token:
            raise ValueError("Agent URL and Worker service token are required")
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {service_token}"},
            timeout=httpx.Timeout(10.0, connect=3.0),
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def claim(self, worker_id: str, boot_id: str) -> WorkerGrant | None:
        response = await self._post(
            "/v1/internal/worker/jobs/claim",
            {"worker_id": worker_id, "boot_id": boot_id},
        )
        raw = response.get("grant")
        if raw is None:
            return None
        return WorkerGrant(
            job_id=UUID(raw["job_id"]),
            run_id=UUID(raw["run_id"]),
            worker_id=raw["worker_id"],
            boot_id=raw["boot_id"],
            lease_token=raw["lease_token"],
            epoch=int(raw["epoch"]),
            attempt_id=UUID(raw["attempt_id"]),
            attempt_no=int(raw["attempt_no"]),
            lease_expires_at=raw["lease_expires_at"],
            request_id=UUID(raw["request_id"]),
            question=raw["question"],
            input_payload=raw["input_payload"],
            trusted_context=raw["trusted_context"],
            checkpoint=raw["checkpoint"],
            checkpoint_version=int(raw["checkpoint_version"]),
        )

    async def heartbeat(self, grant: WorkerGrant) -> str:
        response = await self._post(
            f"/v1/internal/worker/jobs/{grant.job_id}/heartbeat", self._identity(grant)
        )
        return str(response["lease_expires_at"])

    async def advance(
        self,
        grant: WorkerGrant,
        *,
        event: dict[str, Any],
        checkpoint: dict[str, Any],
        expected_checkpoint_version: int,
    ) -> tuple[int, int]:
        response = await self._post(
            f"/v1/internal/worker/jobs/{grant.job_id}/advance",
            {
                **self._identity(grant),
                "expected_checkpoint_version": expected_checkpoint_version,
                "event": event,
                "checkpoint": checkpoint,
            },
        )
        return int(response["seq"]), int(response["checkpoint_version"])

    async def finish(self, grant: WorkerGrant, result: dict[str, Any]) -> None:
        await self._post(
            f"/v1/internal/worker/jobs/{grant.job_id}/finish",
            {**self._identity(grant), "result": result},
        )

    async def execute(self, grant: WorkerGrant) -> None:
        """Agent 提交终态后才确认，执行期间通过独立请求续租。"""
        response = await self._post(
            f"/v1/internal/worker/jobs/{grant.job_id}/execute",
            self._identity(grant),
            timeout=httpx.Timeout(10.0, connect=3.0, read=None),
        )
        if response.get("accepted") is not True:
            raise AgentWorkerError(200, "invalid_response")

    @staticmethod
    def _identity(grant: WorkerGrant) -> dict[str, Any]:
        return {
            "worker_id": grant.worker_id,
            "boot_id": grant.boot_id,
            "lease_token": grant.lease_token,
            "epoch": grant.epoch,
        }

    async def _post(
        self, path: str, payload: dict[str, Any], *, timeout: httpx.Timeout | None = None
    ) -> dict[str, Any]:
        response = await self._client.post(
            path, json=payload, timeout=timeout or self._client.timeout
        )
        if response.is_error:
            try:
                body = response.json()
                code = str(body.get("error", {}).get("code", "unknown"))
            except (ValueError, AttributeError):
                code = "unknown"
            raise AgentWorkerError(response.status_code, code)
        body = response.json()
        if not isinstance(body, dict):
            raise AgentWorkerError(response.status_code, "invalid_response")
        return body
