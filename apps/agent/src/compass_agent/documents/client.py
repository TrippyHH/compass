"""Private Web document contract. Only trusted Run state supplies an identity."""

from __future__ import annotations

from typing import Annotated, Literal, TypeVar
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from compass_agent.models.errors import ModelError
from compass_agent.schemas import TrustedContext

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=160)]


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Pin(Wire):
    status: Literal["ok", "empty"]
    reason: Literal["no_library", "no_indexed_documents"] | None = None
    collectionDigest: Digest | None
    knownAt: str | None = None


class Section(Wire):
    sourceRef: Digest
    docId: Label
    version: Label
    sectionId: Label
    sectionHash: Digest
    heading: Label
    title: Label
    issuer: Label
    entities: list[Label] = Field(default_factory=list, max_length=64)
    kind: Literal["history", "knowledge", "external"]
    publishedAt: str
    effectiveFrom: str
    effectiveTo: str | None = None
    summary: str | None = Field(default=None, min_length=1, max_length=180)
    text: str | None = Field(default=None, min_length=1, max_length=4000)


class Result(Wire):
    status: Literal["ok", "empty"]
    reason: Literal["no_library", "no_indexed_documents", "no_match"] | None = None
    collectionDigest: Digest
    knownAt: str
    retrievalMode: Literal["lexical", "hybrid"] | None = None
    sections: list[Section] = Field(max_length=3)


class Verdict(Wire):
    allowed: bool
    accessDigest: Digest


T = TypeVar("T", bound=Wire)


class DocumentClient:
    def __init__(self, settings, *, transport: httpx.AsyncBaseTransport | None = None):
        origin = urlsplit(settings.compass_web_authz_url)
        self.url = f"{origin.scheme}://{origin.netloc}/api/internal/documents"
        self.token = settings.compass_agent_service_token
        self.transport = transport

    async def request(
        self,
        op: Literal["pin", "search", "read", "verify"],
        principal: TrustedContext,
        run_id: UUID,
        args: dict,
        schema: type[T],
    ) -> T:
        scope = principal.scope
        if scope.kind != "tenant":
            raise ModelError("source_access_denied", 403)
        if not self.token:
            raise ModelError("authorization_unavailable", 503)
        try:
            async with httpx.AsyncClient(
                trust_env=False, timeout=5, transport=self.transport
            ) as client:
                response = await client.post(
                    f"{self.url}/{op}",
                    headers={"Authorization": "Bearer " + self.token},
                    json={
                        "actor_user_id": str(principal.actor_user_id),
                        "tenant_id": str(scope.tenant_id),
                        "workspace_id": str(scope.workspace_id),
                        "run_id": str(run_id),
                        "args": args,
                    },
                )
            if response.status_code in {401, 403}:
                raise ModelError("source_access_denied", 403)
            if response.status_code != 200:
                raise ModelError("authorization_unavailable", 503)
            return schema.model_validate_json(response.content)
        except (httpx.HTTPError, OSError, ValidationError):
            raise ModelError("authorization_unavailable", 503) from None

    async def verify(self, principal: TrustedContext, run_id: UUID, refs: list[str]) -> None:
        for start in range(0, len(refs), 64):
            result = await self.request(
                "verify", principal, run_id, {"refs": refs[start : start + 64]}, Verdict
            )
            if not result.allowed:
                raise ModelError("source_access_denied", 403)
