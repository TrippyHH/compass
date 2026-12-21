"""真实 PostgreSQL 和本地 OTLP。所有账户、材料、密钥均在测试内创建。"""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from compass_agent.context_ops import mcp_server, queries, snapshots
from compass_agent.context_ops.entities import DecisionSummary, SecurityEvent, Snapshot
from compass_agent.context_ops.recorder import cleanup
from compass_agent.context_runtime import source_access
from compass_agent.goal import service as goal_service
from compass_agent.models.errors import ModelError
from compass_agent.models.service import ModelService
from compass_agent.observability.context_spans import active_projection
from compass_agent.observability.observer import Observer
from compass_agent.runtime.store import RuntimeStore
from compass_agent.schemas import (
    ContextBadcaseCreate,
    ContextFilters,
    ContextFlow,
    ContextOverride,
    ContextReplay,
    ContextRpc,
    ContextRuns,
)
from compass_agent.settings import Settings
from cryptography.fernet import Fernet
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from pydantic import SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from .contextops_fixture import SENTINEL, seed, viewer
from .test_database_tools_integration import db
from .test_database_tools_integration import targets as targets
from .test_goal import bind, operation
from .test_observability import observer, spans
from .test_tool_results import turn


@pytest.mark.parametrize("mode", ["native", "sql"])
@pytest.mark.parametrize("start", ["empty", "0019"])
@pytest.mark.anyio
async def test_install_and_resume(targets, mode, start):
    url, _ = targets("ctx_migration")
    prior = None
    if start == "0019":
        db.migrate(target=start)
        # 在旧版上先落一条可解密的目标账本，不能只核对迁移后的空表。
        legacy = create_engine(url)
        sid, key = uuid4(), Fernet.generate_key().decode()
        try:
            old = RuntimeStore(legacy, key)
            old.context_enabled = False
            old.ready = True
            with turn(old, sid) as (ctx, journal):
                gid = bind(old, ctx, journal)
                operation(
                    ctx,
                    journal,
                    "first",
                    op="record",
                    items=[{"key": "check", "type": "todo", "title": "迁移前的待办"}],
                )
            expected = goal_service.view(old, sid, ctx.trusted)
            assert expected["goal"]["goalId"] == str(gid) and "迁移前的待办" in str(expected)
            assert expected["runId"] == str(ctx.run_id)
            prior = (key, sid, ctx.trusted, expected)
        finally:
            legacy.dispose()
    assert db.migrate(mode=mode, start=start) == "applied"
    assert db.migrate(mode=mode) == "already_applied"
    engine = create_engine(url)
    try:
        with engine.connect() as tx:
            if prior is not None:
                key, sid, owner, expected = prior
                upgraded = RuntimeStore(engine, key)
                upgraded.context_enabled = False
                upgraded.ready = True
                assert goal_service.view(upgraded, sid, owner) == expected
            assert tx.scalar(text("SELECT version_num FROM alembic_version")) == "0020"
            with pytest.raises(ProgrammingError):
                tx.execute(text("DELETE FROM context_security_event"))
    finally:
        engine.dispose()


@pytest.fixture
def store(targets):
    url, owner = targets("contextops")
    db.migrate()
    engine = create_engine(url)
    maintenance = create_engine(owner)
    try:
        key = Fernet.generate_key().decode()
        yield (
            RuntimeStore(engine, key, settings=Settings(compass_model_encryption_key=key)),
            maintenance,
        )
    finally:
        engine.dispose()
        maintenance.dispose()


def test_snapshot_access_replay_retention_and_mcp(store, monkeypatch):
    runtime, maintenance = store
    ctx, admin = viewer(), viewer(1)
    run, snap, _ = seed(runtime, ctx)
    seed(runtime, viewer(3), failed=True)
    assert b"13900001111" not in snap.ciphertext and SENTINEL.encode() not in snap.ciphertext
    data = snapshots.open_snapshot(runtime, ctx, snap.snapshot_ref)
    assert "13900001111" not in str(data) and SENTINEL in str(data)
    with pytest.raises(ModelError) as denied:
        snapshots.open_snapshot(runtime, viewer(3), snap.snapshot_ref)
    assert denied.value.status == 403
    with monkeypatch.context() as patch:
        patch.setattr(source_access, "allows", lambda *a, **k: False)
        with pytest.raises(ModelError) as revoked:
            snapshots.open_snapshot(runtime, admin, snap.snapshot_ref)
        assert revoked.value.status == 403
    q = ContextFilters(actor_id=viewer(3).actor_user_id)
    with Session(runtime.engine) as tx:
        assert ContextRuns.model_validate(queries.query(tx, ctx, q, "runs")).runs[0].run_id == run
        assert queries.query(tx, admin, ContextFilters(), "overview")["run_count"] == 2
        assert (
            queries.query(tx, admin, ContextFilters(scene_id="missing"), "overview")["drop_rate"]
            is None
        )
        flow = queries.flow(tx, ctx, ContextFilters(), run)
        assert len(ContextFlow.model_validate(flow).nodes) == 4 and SENTINEL not in str(flow)
    sample = snapshots.create(
        runtime,
        admin,
        ContextBadcaseCreate(
            run_id=run,
            step_id=snap.step_id,
            root_cause_category="ranking_cutoff",
            title="测试样本 13900001111",
        ),
    )
    assert "13900001111" not in sample.title
    for name in mcp_server.TOOLS:
        params = {"run_id": str(run)} if name.endswith("flow") else {}
        result = mcp_server.respond(
            runtime,
            admin,
            ContextRpc(
                jsonrpc="2.0", id=1, method="tools/call", params={"name": name, "arguments": params}
            ),
        )
        assert "result" in result and SENTINEL not in str(result)
    assert "error" in mcp_server.respond(
        runtime, admin, ContextRpc(jsonrpc="2.0", method="tools/call", params={"name": "write"})
    )
    cleanup(maintenance, datetime.now(UTC) + timedelta(days=31))
    with Session(runtime.engine) as tx:
        assert len(tx.scalars(select(Snapshot)).all()) == 1
        assert not tx.scalars(select(DecisionSummary)).all()
        assert (
            len(
                tx.scalars(
                    select(SecurityEvent).where(SecurityEvent.event_type == "mcp_queried")
                ).all()
            )
            == 5
        )
    comparison = snapshots.replay(
        runtime, admin, sample.id, ContextReplay(override=ContextOverride(max_input_tokens=5000))
    )
    assert comparison["added"] == ["1"] and comparison["tokens_delta"] > 0


async def logical(root, projection, ctx):
    # 使用真实 ModelService 的逻辑调用边界，仅替换供应商准备过程。
    service = ModelService(None, runtime=object(), gate=cast(Any, None))
    service.root_observation = root
    service._prepare = AsyncMock(
        return_value=SimpleNamespace(
            spec=SimpleNamespace(api_model="fixture", config_version=1, binding_version=1)
        )
    )
    call = uuid4()
    token = active_projection.set(projection)
    try:
        await service.prepare(call, uuid4(), None, ctx)
        service.observations[call].end()
    finally:
        active_projection.reset(token)


def test_context_export_tree_and_private_body(store):
    runtime, _ = store
    owner, memory = observer()
    ctx = viewer()
    try:
        with owner.root(uuid4(), ctx, capture_content=False) as root:
            _, _, projection = seed(runtime, ctx, root=root)
            asyncio.run(logical(root, projection, ctx))
        exported = spans(owner, memory)
        nodes = {s.name: s for s in exported}
        parent = nodes["compass.logical"]
        assert parent.parent.span_id == nodes["compass.request"].context.span_id
        for name, kind in [
            ("retrieve", "retriever"),
            ("guardrail", "guardrail"),
            ("compile", "chain"),
        ]:
            node = nodes["compass.context." + name]
            assert node.parent.span_id == parent.context.span_id
            assert node.context.trace_id == parent.context.trace_id
            assert node.attributes["langfuse.observation.type"] == kind
        assert nodes["compass.context.guardrail"].events
        compiled = nodes["compass.context.compile"]
        assert len([event for event in compiled.events if event.name == "context.funnel"]) == 5
        counts = [
            v for k, v in compiled.attributes.items() if "trust_" in k and k.endswith("_count")
        ]
        assert len(counts) == 4 and sum(counts) == 5
        assert all(
            SENTINEL not in s.to_json() and "13900001111" not in s.to_json() for s in exported
        )
    finally:
        owner.shutdown()


def test_otlp_loopback_and_offline_run(store, monkeypatch):
    from .test_context_runtime_integration import (
        TOPICS,
        FixtureTurn,
        exercise_delivery,
        install_prompts,
    )

    runtime, _ = store
    from compass_agent.data_connections.entities import DataConnection

    from .contextops_fixture import teaching

    install_prompts(runtime.engine)
    with Session(runtime.engine) as tx, tx.begin():
        tx.add(
            DataConnection(
                id=uuid4(),
                tenant_id=teaching(10),
                workspace_id=teaching(20),
                name="ops",
                engine="postgresql",
                host="localhost",
                port=5432,
                database_name="fixture",
                role="reader",
                sslmode="disable",
                password_ciphertext="unused",
                revision=1,
            )
        )
    runtime.ready = True
    key = Fernet.generate_key().decode()
    packets = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            packets.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cfg = Settings(
        compass_observability_enabled=True,
        compass_langfuse_base_url=f"http://127.0.0.1:{server.server_port}",
        compass_langfuse_public_key="fixture",
        compass_langfuse_secret_key=SecretStr("fixture"),
    )
    owner = Observer(cfg)
    ctx = viewer()
    original = FixtureTurn._invoke_model_live
    try:
        with owner.root(uuid4(), ctx, capture_content=False) as root:

            async def invoke(self, *args, **kw):
                await logical(root, active_projection.get(), ctx)
                return await original(self, *args, **kw)

            with monkeypatch.context() as patch:
                patch.setattr(FixtureTurn, "_invoke_model_live", invoke)
                asyncio.run(
                    exercise_delivery(runtime.engine, runtime, key, ctx, "data_analysis", TOPICS[0])
                )
    finally:
        owner.shutdown()
        server.shutdown()
        server.server_close()
        thread.join()
    assert packets
    wire = [ExportTraceServiceRequest.FromString(p) for p in packets]
    assert all(word not in str(wire) for word in [SENTINEL, TOPICS[0][0], "13900001111"])
    assert all(
        "compass.context." + key in str(wire) for key in ["retrieve", "guardrail", "compile"]
    )
    asyncio.run(exercise_delivery(runtime.engine, runtime, key, ctx, "data_analysis", TOPICS[1]))
