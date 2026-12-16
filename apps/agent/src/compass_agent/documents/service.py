"""Issue private per-Run handles only for receipts accepted by the journal."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from uuid import uuid5

from compass_agent.context_runtime.contracts import AccessRef
from compass_agent.documents.client import DocumentClient, Pin, Result
from compass_agent.execution_context import execution_path
from compass_agent.models.errors import ModelError
from compass_agent.runtime.journal import RecoveryStop
from compass_agent.tools.contracts import ExecutionReceipt, ToolExecutionContext


class DocumentTools:
    def __init__(self, journal, client: DocumentClient):
        self.journal = journal
        self.client = client
        self.lock = asyncio.Lock()
        self.pin: Pin | None = None
        self.issued: dict[str, str] = {}

    async def _ensure_pin(self, ctx: ToolExecutionContext) -> Pin:
        async with self.lock:
            if self.pin is None:

                async def acquire():
                    accepted = (getattr(self.journal, "run_facts", None) or {}).get("acceptedAt")
                    args = {"acceptedAt": accepted} if accepted else {}
                    pin = await self.client.request("pin", ctx.trusted, ctx.run_id, args, Pin)
                    if (pin.status == "ok") != (pin.reason is None) or (
                        pin.status == "ok" and not (pin.collectionDigest and pin.knownAt)
                    ):
                        raise ModelError("authorization_unavailable", 503)
                    return pin.model_dump()

                saved = await self.journal.local_read(
                    "documents/pin", {"owner": list(map(str, ctx.owner))}, acquire
                )
                self.pin = Pin.model_validate(saved)
            return self.pin

    async def _lookup(self, op, args: dict, ctx: ToolExecutionContext, pin: Pin):
        result = await self.client.request(op, ctx.trusted, ctx.run_id, args, Result)
        if (
            pin.collectionDigest != result.collectionDigest
            or pin.knownAt != result.knownAt
            or bool(result.sections) != (result.status == "ok")
            or (result.reason is None) != (result.status == "ok")
            or (op == "read" and len(result.sections) > 1)
            or (op == "search" and result.retrievalMode is None)
        ):
            raise ModelError("authorization_unavailable", 503)
        for section in result.sections:
            if op == "read":
                if (
                    not section.text
                    or section.summary is not None
                    or sha256(section.text.encode()).hexdigest() != section.sectionHash
                    or (args["offset"] == 0 and args["sourceRef"] != section.sourceRef)
                ):
                    raise ModelError("authorization_unavailable", 503)
            elif section.text is not None or not section.summary:
                raise ModelError("authorization_unavailable", 503)
        return result.model_dump(exclude_none=True)

    async def invoke(self, op, args: dict, ctx: ToolExecutionContext) -> ExecutionReceipt:
        def receipt(status, code=None, **extra):
            payload = {"status": status, **extra}
            if code:
                payload["reason"] = code
            return ExecutionReceipt(ctx.call_id, status, "confirmed", payload, reason_code=code)

        ctx.require_running()
        if (
            ctx.caller != "model"
            or ctx.run_id != self.journal.run_id
            or ctx.trusted.scope.kind != "tenant"
        ):
            return receipt("rejected", "access_denied")
        if op == "read":
            source = self.issued.get(args["ref"])
            if not source:
                return receipt("rejected", "access_denied")
            args = {"sourceRef": source, "offset": args.get("offset", 0)}
        try:
            pin = await self._ensure_pin(ctx)
            if pin.status == "empty":
                return receipt("empty", pin.reason, sections=[])
            saved = await self.journal.local_read(
                f"{execution_path.get()}/documents/{ctx.step_id}/{ctx.call_id}",
                {"op": op, "args": args},
                lambda: self._lookup(op, args, ctx, pin),
            )
        except ModelError as error:
            if error.status not in {403, 503}:
                raise RecoveryStop(error.code) from None
            if error.status == 403:
                return receipt("rejected", "access_denied")
            return receipt("error", "document_service_unavailable")

        # Every replay reconstructs exactly the original handles, after live authorization.
        data = Result.model_validate(saved)
        try:
            await self.client.verify(ctx.trusted, ctx.run_id, [s.sourceRef for s in data.sections])
        except ModelError as error:
            raise RecoveryStop(error.code) from None
        ctx.require_running()
        public = data.model_dump(exclude={"sections", "collectionDigest"}, exclude_none=True)
        sections = []
        for section in data.sections:
            handle = str(uuid5(ctx.run_id, "documents:" + section.sourceRef))
            self.issued[handle] = section.sourceRef
            ref = AccessRef(
                tenant_id=str(ctx.trusted.scope.tenant_id),
                workspace_id=str(ctx.trusted.scope.workspace_id),
                kind="document",
                binding=section.sourceRef,
                revision=str(ctx.run_id),
            ).to_dict()
            if ref not in self.journal.accepted_source_refs:
                self.journal.accepted_source_refs.append(ref)
            self.journal.accepted_fact_refs.add(handle)
            sections.append(
                {"ref": handle, **section.model_dump(exclude={"sourceRef"}, exclude_none=True)}
            )
        return ExecutionReceipt(
            ctx.call_id, data.status, "confirmed", {**public, "sections": sections}
        )
