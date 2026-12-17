"""Exercise real embedding parsing and the bounded search race without any external service."""

import asyncio
import json
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from compass_agent.documents import embeddings
from compass_agent.memory.client import (
    MemoryServiceError,
    SearchDiagnostics,
    search_window,
    timed_hybrid_search,
)
from compass_agent.settings import Settings
from compass_agent.tools.contracts import StopRequested
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .test_memory_recall import dispatch, memory

VECTOR = [0.25] * embeddings.DIMENSIONS
QUERY: dict = dict(query="敏感关键词", memory_types=["decision_trace"], as_of=None, limit=3)


def test_search_window_reserves_a_read_and_preserves_compatible_settings(monkeypatch):
    monkeypatch.delenv("COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS", raising=False)
    assert Settings().compass_memory_embed_search_timeout_ms == 250
    for value in (1, 1500):
        assert Settings(compass_memory_embed_search_timeout_ms=value)
    for value in (0, 1501):
        with pytest.raises(ValidationError):
            Settings(compass_memory_embed_search_timeout_ms=value)
    assert search_window(10, 0.25) == (1.75, 0.25, 0.15)
    assert search_window(1.6, 1.5) == pytest.approx((1.6, 0.1, 0.0))
    assert search_window(1.5, 1.5) == (1.5, 0, 0)
    with pytest.raises(MemoryServiceError):
        search_window(0, 0.25)


def empty(request):
    degraded = json.loads(request.content)["embedding"] is None
    return httpx.Response(
        200,
        json={
            "items": [],
            "match_stage": "none",
            "degraded_reason": "embedding_unavailable" if degraded else "",
        },
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "provider, outcome, stage",
    [
        (httpx.Response(401, text="secret body"), "provider_rejected", "provider"),
        (httpx.ConnectError("secret"), "transport_error", "provider"),
        (httpx.ReadTimeout("secret"), "timeout", "provider"),
        (httpx.Response(200, json=[]), "invalid_response", "validation"),
        (httpx.Response(200, json={"model": "wrong"}), "invalid_response", "validation"),
        ([0.5], "invalid_response", "validation"),
        ([0.0] * 1024, "invalid_response", "validation"),
        (VECTOR, "ok", None),
    ],
    ids=["rejected", "network", "timeout", "malformed", "model", "dimension", "zero", "valid"],
)
async def test_provider_phases_are_private_and_only_valid_vectors_are_sent(
    monkeypatch, provider, outcome, stage
):
    def connection(*_):
        return "https://example.invalid", {"Authorization": "Bearer secret"}

    monkeypatch.setattr(embeddings, "_connection", connection)
    if isinstance(provider, list):
        provider = httpx.Response(
            200,
            json={"model": embeddings.MODEL, "data": [{"index": 0, "embedding": provider}]},
        )
    post = (
        AsyncMock(side_effect=provider)
        if isinstance(provider, Exception)
        else AsyncMock(return_value=provider)
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    reader = Mock(side_effect=empty)
    client = memory(reader, embed_texts=partial(embeddings.embed, None, None))
    trace = SearchDiagnostics()
    result, *_ = await timed_hybrid_search(client, **QUERY, budget=1.5, diagnostics=trace)
    assert trace.embedding_outcome == outcome and trace.embedding_failure_stage == stage
    assert trace.embedding_config_ms is not None and trace.embedding_provider_ms is not None
    assert (trace.embedding_validation_ms is not None) == (stage != "provider")
    assert "secret" not in trace.model_dump_json() and QUERY["query"] not in trace.model_dump_json()
    assert trace.memory_read_count == 1 and not trace.fallback_started
    assert result["degraded_reason"] == ("" if outcome == "ok" else "embedding_unavailable")
    assert json.loads(reader.call_args.args[0].content)["embedding"] == (
        VECTOR if outcome == "ok" else None
    )
    assert embeddings.active_embedding_probe.get() is None


@pytest.mark.anyio
async def test_concurrent_configuration_failures_and_short_budget_stay_independent():
    async def run(embedding, remaining):
        trace = SearchDiagnostics()
        client = memory(empty, embed_texts=embedding)
        await timed_hybrid_search(client, **QUERY, budget=1, remaining=remaining, diagnostics=trace)
        assert trace.memory_read_count == 1 and not trace.fallback_started
        return trace.embedding_outcome, trace.embedding_failure_stage

    skipped = AsyncMock()
    assert await asyncio.gather(
        run(skipped, 1.5),
        run(None, 5),
        run(AsyncMock(side_effect=SQLAlchemyError("secret")), 5),
    ) == [("budget_limited", "budget"), ("unconfigured", "config"), ("config_error", "config")]
    skipped.assert_not_awaited()


@pytest.mark.anyio
async def test_late_vector_even_without_yield_uses_one_lexical_read(monkeypatch):
    loop = asyncio.get_running_loop()
    clock = loop.time
    offset = 0.0

    async def slow(_):
        nonlocal offset
        offset += 0.26
        return [VECTOR]

    trace = SearchDiagnostics()
    with monkeypatch.context() as patch:
        patch.setattr(loop, "time", lambda: clock() + offset)
        result, *_ = await timed_hybrid_search(
            memory(empty, embed_texts=slow), **QUERY, budget=0.25, diagnostics=trace
        )
    assert trace.embedding_outcome == "timeout" and trace.memory_read_count == 1
    assert result["degraded_reason"] == "embedding_unavailable"


@pytest.mark.anyio
@pytest.mark.parametrize("deny", [False, True])
async def test_overlap_discards_lexical_candidates_but_respects_a_known_denial(deny):
    started = asyncio.Event()
    finished = asyncio.Event()

    async def vector(*_):
        await started.wait()
        return VECTOR

    async def read(**args):
        assert {k: args[k] for k in QUERY} == QUERY
        if args["embedding"] is not None:
            assert finished.is_set()
            return {"items": ["hybrid"]}
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            if deny:
                raise MemoryServiceError(403) from None
            return {"items": ["lexical"]}
        finally:
            finished.set()

    client = SimpleNamespace(vector=vector, hybrid_search=AsyncMock(side_effect=read))
    trace = SearchDiagnostics()
    operation = timed_hybrid_search(client, **QUERY, budget=0.1, diagnostics=trace)
    if deny:
        with pytest.raises(MemoryServiceError) as error:
            await operation
        assert error.value.status == 403 and trace.memory_read_count == 1
    else:
        result, *_ = await operation
        assert result == {"items": ["hybrid"]} and trace.memory_read_count == 2
    assert trace.fallback_started and finished.is_set()


@pytest.mark.anyio
@pytest.mark.parametrize("status", [401, 403, 503, 200])
async def test_fallback_failure_stops_embedding_and_never_returns_empty(status):
    aborted = asyncio.Event()

    async def stalled(_):
        try:
            await asyncio.Future()
        finally:
            aborted.set()

    client = memory(
        lambda _: httpx.Response(status, text="malformed"), embed_texts=stalled, timeout_ms=100
    )
    result = await dispatch(client, "memory_search", {"query": "检查"})
    assert aborted.is_set() and result.status == "error"
    assert result.reason_code == (
        "memory_permission_denied" if status in (401, 403) else "memory_unavailable"
    )


@pytest.mark.anyio
async def test_parent_cancellation_reaps_vector_and_fallback_tasks():
    started = asyncio.Event()
    stopped = set()

    async def block(name):
        if name == "read":
            started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.add(name)

    client = memory(lambda _: block("read"), embed_texts=lambda _: block("vector"))
    operation = asyncio.create_task(timed_hybrid_search(client, **QUERY, budget=0.1))
    await asyncio.wait_for(started.wait(), timeout=1)
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation
    assert stopped == {"read", "vector"}


@pytest.mark.anyio
async def test_total_deadline_and_lease_loss_prevent_late_reads(monkeypatch):
    async def hang(**_):
        await asyncio.Future()

    client = SimpleNamespace(hybrid_search=AsyncMock(side_effect=hang))
    with pytest.raises(MemoryServiceError):
        await timed_hybrid_search(client, **QUERY, budget=1.5, remaining=0.01)
    client.hybrid_search.assert_awaited_once()
    revoked = False

    def connection(*_):
        nonlocal revoked
        revoked = True
        return "https://example.invalid", {}

    def check():
        if revoked:
            raise StopRequested()

    monkeypatch.setattr(embeddings, "_connection", connection)
    post = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    client = memory(
        lambda _: pytest.fail("read after lease loss"),
        embed_texts=partial(embeddings.embed, None, None),
    )
    with pytest.raises(StopRequested):
        await timed_hybrid_search(client, **QUERY, budget=1.5, check=check)
    post.assert_not_awaited()
