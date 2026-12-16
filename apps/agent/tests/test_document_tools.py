"""The actual Chat catalog and dispatcher, with only Web transport and disk journal substituted."""

import asyncio
import json
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import httpx
import pytest
from compass_agent.context_runtime.source_access import SourceAccessChecker
from compass_agent.documents.client import DocumentClient
from compass_agent.models.errors import ModelError
from compass_agent.runtime.context import compass_definition
from compass_agent.runtime.journal import RecoveryStop
from compass_agent.runtime.service import RunService
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.catalog import registrations
from compass_agent.tools.contracts import ToolBatchPolicy

from .test_tool_dispatcher import call, context, dispatcher

NAMES = ("search_documents", "read_document")
TEXT = "按发票日期确认费用。"
DIGEST = "a" * 64
META = {"knownAt": "2025-10-09T01:00:00Z", "collectionDigest": DIGEST}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Owner:
    def __init__(self, ctx):
        self.ctx = ctx
        self.ops = []
        self.allowed = True
        self.state = "ok"
        self.text = TEXT
        self.client = DocumentClient(
            SimpleNamespace(
                compass_web_authz_url="https://web.invalid/api/internal/analysis/authorize",
                compass_agent_service_token="unit",
            ),
            transport=httpx.MockTransport(self.respond),
        )

    async def respond(self, request):
        assert request.headers["authorization"] == "Bearer unit"
        assert request.url.host == "web.invalid"
        body = json.loads(request.content)
        assert body["actor_user_id"] == str(self.ctx.trusted.actor_user_id)
        assert body["tenant_id"] == str(self.ctx.owner[0])
        assert body["workspace_id"] == str(self.ctx.owner[1])
        assert body["run_id"] == str(self.ctx.run_id)
        op = request.url.path.rsplit("/", 1)[1]
        self.ops.append(op)
        if self.state == "offline":
            return httpx.Response(503, text="private upstream data")
        if self.state == "forbidden":
            return httpx.Response(403)
        if op == "pin":
            await asyncio.sleep(0.01)
            if self.state == "no_library":
                return httpx.Response(
                    200, json={"status": "empty", "reason": self.state, "collectionDigest": None}
                )
            return httpx.Response(200, json={**META, "status": "ok"})
        if op == "verify":
            assert body["args"]["refs"] == ["b" * 64]
            return httpx.Response(200, json={"allowed": self.allowed, "accessDigest": "d" * 64})
        section = {
            "docId": "A-1",
            "version": "1",
            "kind": "knowledge",
            "title": "出差制度",
            "issuer": "财务",
            "publishedAt": "2025-09-10T02:00:00Z",
            "effectiveFrom": "2025-10-01",
            "sectionId": "sec1",
            "heading": "报销",
            "sectionHash": sha256(TEXT.encode()).hexdigest(),
            "sourceRef": "b" * 64,
        }
        data: dict[str, Any] = {**META, "status": "ok", "sections": [section]}
        if op == "search":
            section["summary"] = "按发票日期"
            data["retrievalMode"] = "lexical"
        else:
            assert op == "read" and body["args"] == {"sourceRef": "b" * 64, "offset": 0}
            section["text"] = self.text
        return httpx.Response(200, json=data)


class Journal:
    schedule_tools = False

    def __init__(self, ctx, owner):
        self.run_id = ctx.run_id
        self.store = SimpleNamespace(document_client=owner.client)
        self.context_runtime = {"generation": 1}
        self.accepted_source_refs = []
        self.accepted_fact_refs = set()
        self.saved = {}

    async def local_read(self, key, inputs, operation):
        if key not in self.saved:
            self.saved[key] = (inputs, await operation())
        assert inputs == self.saved[key][0]
        return self.saved[key][1]


async def catalog(ctx, journal, snapshot=None):
    service = RunService(cast(Any, None), cast(Any, None), definition=compass_definition())
    config, declarations, _ = await service.tool_catalog(ctx.trusted, journal, (), None, snapshot)
    entries = registrations(config, lambda _: None)
    assert [e.definition for e in entries] == declarations
    return dispatcher(*entries)


async def invoke(d, ctx, *calls):
    return await dispatch_batch(d, calls, ctx, ToolBatchPolicy(mode="parallel"))


@pytest.mark.anyio
async def test_chat_discovery_parallel_search_reopen_replay_and_live_revocation():
    ctx = context(*NAMES)
    owner = Owner(ctx)
    journal = Journal(ctx, owner)
    d = await catalog(ctx, journal)
    assert set(NAMES) <= set(d.registry.entries)
    legacy = await catalog(ctx, journal, {"todo_write": {}})
    assert not set(NAMES).intersection(legacy.registry.entries)
    calls = (
        call("search_documents", "one", '{"query":"费用"}'),
        call("search_documents", "two", '{"query":"报销"}'),
    )
    result, other = await invoke(d, ctx, *calls)
    assert result.status == other.status == "ok"
    assert owner.ops.count("pin") == 1 and owner.ops.count("search") == 2
    assert len(journal.accepted_source_refs) == 1
    assert "sourceRef" not in str(result.payload)
    assert "collectionDigest" not in str(result.payload)
    ref = cast(dict, result.payload)["sections"][0]["ref"]
    assert ref in journal.accepted_fact_refs
    read = call("read_document", "three", json.dumps({"ref": ref}))
    (answer,) = await invoke(d, ctx, read)
    assert cast(dict, answer.payload)["sections"][0]["text"] == TEXT
    reader = await catalog(ctx, journal)
    (unknown,) = await invoke(reader, ctx, read)
    assert unknown.status == "rejected"
    replay = await invoke(reader, ctx, *calls)
    assert replay[0].payload == result.payload
    assert (await invoke(reader, ctx, read))[0].payload == answer.payload
    assert (
        owner.ops.count("pin") == 1
        and owner.ops.count("search") == 2
        and owner.ops.count("read") == 1
    )
    checker = SourceAccessChecker(cast(Any, None), document_client=owner.client)
    refs = journal.accepted_source_refs
    assert await checker.is_authorized(ctx.trusted, refs, purpose="history")
    owner.allowed = False
    assert not await checker.is_authorized(ctx.trusted, refs, purpose="followup")
    with pytest.raises(RecoveryStop):
        await invoke(reader, ctx, read)
    owner.state = "offline"
    with pytest.raises(ModelError) as denied:
        await checker.authorize_refs(ctx.trusted, refs, purpose="sse")
    assert denied.value.status == 503


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("state", "status", "reason"),
    [
        ("no_library", "empty", "no_library"),
        ("forbidden", "rejected", "access_denied"),
        ("offline", "error", "document_service_unavailable"),
    ],
)
async def test_lookup_feedback_and_empty_snapshot(state, status, reason):
    ctx = context(*NAMES)
    owner = Owner(ctx)
    owner.state = state
    d = await catalog(ctx, Journal(ctx, owner))
    (item,) = await invoke(d, ctx, call("search_documents", args='{"query":"出差"}'))
    assert (item.status, item.cleanup) == (status, "confirmed")
    assert cast(dict, item.payload)["reason"] == reason
    if status != "empty":
        assert item.reason_code == reason
    assert "private upstream data" not in str(item.payload)
    if state == "no_library":
        owner.state = "ok"
        assert (await invoke(d, ctx, call("search_documents", args='{"query":"费用"}')))[
            0
        ].status == "empty"
    assert owner.ops == ["pin"]


@pytest.mark.anyio
async def test_invalid_inputs_forged_handles_wrong_run_and_bad_hash_are_rejected():
    ctx = context(*NAMES)
    owner = Owner(ctx)
    journal = Journal(ctx, owner)
    d = await catalog(ctx, journal)
    for args in [
        {"query": " "},
        {"query": "x", "tenant_id": str(uuid4())},
        {"query": "x", "businessDate": "2025-02-30"},
    ]:
        (item,) = await invoke(d, ctx, call("search_documents", args=json.dumps(args)))
        assert item.status == "rejected"
    for wrong in (ctx, replace(ctx, run_id=uuid4())):
        (item,) = await invoke(
            d, wrong, call("read_document", args=json.dumps({"ref": str(uuid4())}))
        )
        assert item.status == "rejected"
    assert not owner.ops
    (hit,) = await invoke(d, ctx, call("search_documents", args='{"query":"报销"}'))
    owner.text = "tampered"
    ref = cast(dict, hit.payload)["sections"][0]["ref"]
    (item,) = await invoke(d, ctx, call("read_document", args=json.dumps({"ref": ref})))
    assert item.status == "error"
    assert "tampered" not in str(item.payload)
