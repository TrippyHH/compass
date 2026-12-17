"""Search admission uses the model step and branch, independent of physical I/O."""

import asyncio
import json
from contextlib import contextmanager
from dataclasses import replace
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.context_runtime.source_access import read_private
from compass_agent.execution_context import current_execution, execution_scope
from compass_agent.memory.client import MemoryServiceError
from compass_agent.memory.search_rounds import claim_search, search_digest
from compass_agent.models.errors import ModelError
from compass_agent.runtime.private_state import PrivateState
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.contracts import ToolBatchPolicy
from cryptography.fernet import Fernet

from .test_memory_tools import client, tools
from .test_tool_dispatcher import call, context, dispatcher


class Store:
    """In-memory message table with the real Run-bound private envelope."""

    def __init__(self):
        self.messages = {}
        self.mutex = Lock()
        self.private = PrivateState(Fernet.generate_key().decode())
        self.epoch = uuid4()

    @contextmanager
    def transaction(self):
        with self.mutex:
            yield self

    def lock(self, tx, run_id):
        assert tx is self and self.mutex.locked()
        return None, SimpleNamespace(id=run_id)

    def require_epoch(self, _run, epoch):
        if self.epoch != epoch:
            raise ModelError("execution_fenced", 409)

    def get(self, _model, identifier):
        return self.messages.get(identifier)

    def scalar(self, _query):
        return len(self.messages)

    def add(self, message):
        self.messages[message.id] = message


@pytest.fixture
async def run(monkeypatch):
    store = Store()
    ctx = context("memory_search")
    receipts = {}
    calls = []

    async def record(_kind, key, _inputs, invoke, _type, **_options):
        if key not in receipts:
            with execution_scope(key, absolute=True):
                receipts[key] = await invoke()
        return receipts[key]

    journal = SimpleNamespace(
        store=store,
        epoch=store.epoch,
        run_id=ctx.run_id,
        context_binding={"memoryReadPolicy": 1},
        call=record,
    )

    async def search(_client, *, query, **_options):
        calls.append(query)
        await asyncio.sleep(0.01)
        if query == "offline":
            raise MemoryServiceError()
        return {"items": [], "degraded_reason": ""}, 0, 0, 0

    monkeypatch.setattr("compass_agent.memory.client.timed_hybrid_search", search)
    registry = dispatcher(*tools(client(lambda _: pytest.fail("unexpected HTTP"))))

    async def batch(step, *queries):
        return await dispatch_batch(registry, queries, step, ToolBatchPolicy(mode="parallel"))

    token = current_execution.set(journal)
    try:
        yield journal, ctx, batch, calls
    finally:
        current_execution.reset(token)


def query(text, **kwargs):
    return call("memory_search", args=json.dumps({"query": text, **kwargs}))


@pytest.mark.anyio
async def test_parallel_duplicate_never_cancels_the_original_and_replay_is_free(run):
    journal, step, batch, calls = run
    types = ["entity_alias", "business_exception"]
    queries = (
        query(" private   name ", memory_types=types),
        query("private name", memory_types=[*reversed(types), types[0]], limit=5),
        query("period"),
    )
    results = await batch(step, *queries)
    assert sum(r.status == "ok" for r in results) == 2
    (duplicate,) = [r for r in results if r.reason_code == "duplicate_search"]
    assert duplicate.payload["nextAction"] and "private" not in str(duplicate.payload)
    assert len(calls) == 2 and "period" in calls
    assert results == await batch(step, *queries)
    assert len(calls) == 2

    second = replace(step, step_id=uuid4())
    assert (await batch(second, query("period")))[0].reason_code == "duplicate_search"
    assert (await batch(second, query("period", as_of="2024-01-01")))[0].status == "ok"
    third = replace(step, step_id=uuid4())
    (result,) = await batch(third, query("another"))
    assert result.reason_code == "search_rounds_exhausted" and result.payload["nextAction"]
    assert len(calls) == 3
    state = read_private(journal.store, journal.store, step.run_id, "memory/read-rounds/v1/root")
    assert isinstance(state, dict)
    assert set(state) == {str(step.step_id), str(second.step_id)}
    assert "private" not in str(state) and "period" not in str(state)
    with execution_scope("child"):
        assert (await batch(third, query("period")))[0].status == "ok"


@pytest.mark.anyio
async def test_invalid_arguments_are_free_but_sent_requests_count_even_on_failure(run):
    _, step, batch, calls = run
    for invalid in (query("x", limit=20), query("x", as_of="invalid"), query("  ")):
        (result,) = await batch(replace(step, step_id=uuid4()), invalid)
        assert result.status == "rejected"
    assert not calls
    assert (await batch(step, query("offline")))[0].reason_code == "memory_unavailable"
    assert (await batch(replace(step, step_id=uuid4()), query("new")))[0].status == "ok"
    (rejected,) = await batch(replace(step, step_id=uuid4()), query("third"))
    assert rejected.reason_code == "search_rounds_exhausted"
    assert calls == ["offline", "new"]


@pytest.mark.anyio
async def test_unfinished_claim_survives_worker_change_and_honors_fencing(run):
    journal, step, _, _ = run
    wrapped = replace(step, call_id="restored", search_dispatch=journal.call)
    path = f"root/search:{step.step_id}:restored"
    await claim_search(journal, path, wrapped, {"query": "name"})
    journal.store.epoch = uuid4()
    with pytest.raises(ModelError) as stale:
        await claim_search(journal, path, wrapped, {"query": "name"})
    assert stale.value.code == "execution_fenced"
    resumed = SimpleNamespace(**(vars(journal) | {"epoch": journal.store.epoch}))
    await claim_search(resumed, path, wrapped, {"query": "name"})
    with pytest.raises(ModelError) as drift:
        await claim_search(resumed, path, wrapped, {"query": "changed"})
    assert drift.value.code == "execution_replay_mismatch"
    state = read_private(journal.store, journal.store, step.run_id, "memory/read-rounds/v1/root")
    assert state == {str(step.step_id): {"restored": search_digest({"query": "name"})}}
    assert search_digest({"query": "name"}) != search_digest({"query": "name", "limit": 4})


@pytest.mark.anyio
async def test_unpinned_old_run_keeps_original_repeated_reads(run):
    journal, step, batch, calls = run
    journal.context_binding = {"memoryVersion": 2}
    for _ in range(3):
        assert (await batch(replace(step, step_id=uuid4()), query("old")))[0].status == "ok"
    assert calls == ["old"] * 3 and not journal.store.messages
