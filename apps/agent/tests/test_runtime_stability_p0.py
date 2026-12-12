"""Unit tests for Feature 970-runtime-stability-p0 (P0-1 & P0-2)."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from compass_agent.context_runtime import source_access
from compass_agent.models.errors import MESSAGES, ModelError
from compass_agent.runtime import commands
from compass_agent.schemas import ControlCommand, RunFailed, TenantScope
from compass_agent.semantic import results as semantic_results
from compass_agent.semantic import service as semantic_service
from compass_agent.tools.contracts import ResourceUnconfirmed


def _trusted_context():
    return SimpleNamespace(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        role="analyst",
        purpose="chat",
    )


def test_run_async_uses_selector_loop_on_windows(monkeypatch):
    seen = {}

    def fake_run(coro, **kwargs):
        seen["kwargs"] = kwargs
        coro.close()
        return True

    monkeypatch.setattr(source_access.sys, "platform", "win32")
    monkeypatch.setattr(source_access.asyncio, "run", fake_run)

    async def sample():
        return True

    assert source_access.run_async(sample()) is True
    assert seen["kwargs"].get("loop_factory") is asyncio.SelectorEventLoop


def test_verified_read_classifies_driver_and_cleanup_errors_as_503(monkeypatch):
    monkeypatch.setattr(source_access.time, "sleep", lambda _s: None)

    for exc_factory in (
        lambda: psycopg.InterfaceError("ProactorEventLoop not supported"),
        lambda: psycopg.OperationalError("connection reset"),
        lambda: ResourceUnconfirmed(),
        lambda: TimeoutError("timed out"),
    ):
        calls = 0

        def failing(factory=exc_factory):
            nonlocal calls
            calls += 1
            raise factory()

        with pytest.raises(ModelError) as exc_info:
            source_access._verified_read(failing)
        assert exc_info.value.status == 503
        assert exc_info.value.code == "source_authorization_unavailable"
        assert calls == 2


def test_verified_read_returns_false_immediately_on_permission_errors(monkeypatch):
    monkeypatch.setattr(source_access.time, "sleep", lambda _s: None)

    for exc_factory in (
        lambda: psycopg.errors.InsufficientPrivilege("denied"),
        lambda: psycopg.errors.UndefinedTable("missing"),
        lambda: psycopg.errors.UndefinedColumn("missing"),
        lambda: psycopg.errors.InvalidSchemaName("missing"),
    ):
        calls = 0

        def denied(factory=exc_factory):
            nonlocal calls
            calls += 1
            raise factory()

        assert source_access._verified_read(denied) is False
        assert calls == 1


def test_allows_deduplicates_semantic_open_refs(monkeypatch):
    calls = []

    async def fake_verify_open(_store, _ctx, ref):
        calls.append((ref["run"], ref["offer"]))
        return True

    monkeypatch.setattr(semantic_service, "verify_open", fake_verify_open)
    ref = {"kind": "semantic_open", "run": str(uuid4()), "offer": str(uuid4())}
    assert source_access.allows(None, _trusted_context(), [ref, dict(ref), dict(ref)]) is True
    assert len(calls) == 1


def test_rls_scope_covers_enforces_region_and_tenant_revocation():
    # Non-RLS tables always pass RLS scope check
    assert semantic_service._rls_scope_covers(None, {"mode": "none"}) is True
    # Unknown RLS policy always fails closed
    assert semantic_service._rls_scope_covers({"mode": "guard"}, {"mode": "unsupported"}) is False
    # Legacy offer without rls_scope fails closed on RLS-active table
    current_all = {
        "mode": "guard",
        "guardSchema": "sec",
        "tenantId": 101,
        "needsRegion": True,
        "allRegions": True,
        "regionIds": [],
    }
    assert semantic_service._rls_scope_covers(None, current_all) is False
    # Downgrade from all_regions to subset immediately denied
    recorded_all = dict(current_all)
    downgraded = {**current_all, "allRegions": False, "regionIds": [2]}
    assert semantic_service._rls_scope_covers(recorded_all, downgraded) is False
    # Revoking region 1 while keeping region 2 immediately denied
    recorded_r12 = {**current_all, "allRegions": False, "regionIds": [1, 2]}
    assert semantic_service._rls_scope_covers(recorded_r12, downgraded) is False
    # Superset or equal regions allowed
    same_or_more = {**current_all, "allRegions": False, "regionIds": [1, 2, 3]}
    assert semantic_service._rls_scope_covers(recorded_r12, same_or_more) is True
    assert semantic_service._rls_scope_covers(recorded_r12, current_all) is True
    # Tenant-only RLS (needsRegion=False) passes without region_ids
    tenant_only = {**current_all, "needsRegion": False, "allRegions": False, "regionIds": []}
    assert semantic_service._rls_scope_covers(tenant_only, tenant_only) is True
    # Policy tightened from tenant-only (needsRegion=False) to region-scoped (needsRegion=True)
    # must reject partial-region users and only allow allRegions=True
    assert semantic_service._rls_scope_covers(tenant_only, downgraded) is False
    assert semantic_service._rls_scope_covers(tenant_only, current_all) is True


def test_capture_rls_scope_propagates_503_driver_errors_and_checks_policy_flags():
    from compass_agent.tools.builtin.database_query import capture_rls_scope

    binding = SimpleNamespace(scope_check=None)

    class _OperationalErrorCursor:
        def __init__(self):
            self.step = 0

        async def execute(self, _sql, _params=None):
            self.step += 1
            if self.step == 2:
                raise psycopg.OperationalError("db connection dropped")

        async def fetchall(self):
            return [("core.orders", "core", True, ["sec.allowed(tenant_id, region_id)"], True)]

    with pytest.raises(psycopg.OperationalError):
        source_access.run_async(
            capture_rls_scope(_OperationalErrorCursor(), binding, ["core.orders"])
        )

    class _NonPermissivePolicyCursor:
        async def execute(self, _sql, _params=None):
            pass

        async def fetchall(self):
            return [("core.orders", "core", True, ["sec.allowed(tenant_id, region_id)"], False)]

    allowed, scope = source_access.run_async(
        capture_rls_scope(_NonPermissivePolicyCursor(), binding, ["core.orders"])
    )
    assert allowed == {"core.orders"}
    assert scope == {"mode": "unsupported"}


def test_verify_open_uses_zero_row_check_and_propagates_driver_errors(monkeypatch):
    ctx = _trusted_context()
    run_id = uuid4()
    session_id = uuid4()
    offer_id = uuid4()
    conn_id = uuid4()
    executed_sql: list[str] = []

    offer_row = SimpleNamespace(
        kind="open",
        run_id=run_id,
        session_id=session_id,
        owner_id=ctx.actor_user_id,
        private_payload=b"sealed",
    )
    payload = {
        "connection": str(conn_id),
        "revision": 1,
        "query": {"op": "query", "sql": "SELECT count(*) FROM retail_course.order_header"},
        "rls_scope": {"mode": "none"},
    }

    class FakeTx:
        def get(self, _cls, key):
            return offer_row if key == offer_id else None

    @contextmanager
    def fake_transaction():
        yield FakeTx()

    store = SimpleNamespace(
        engine=None,
        source_settings=None,
        read_run=lambda rid, _ctx: SimpleNamespace(id=rid, session_id=session_id),
        transaction=fake_transaction,
        private=SimpleNamespace(open=lambda _rid, _kind, _raw: payload),
    )
    binding = SimpleNamespace(
        connection_id=conn_id, workspace_id=ctx.scope.workspace_id, revision=1
    )

    monkeypatch.setattr(
        semantic_service,
        "DataConnections",
        lambda _engine, _settings: SimpleNamespace(bindings_for_run=lambda _scope: [binding]),
    )

    class FakeCursor:
        async def execute(self, query, _params=None):
            executed_sql.append(str(query))

    async def fake_read_database(_binding, _control, callback):
        return await callback(FakeCursor())

    async def fake_capture(_cursor, _binding, relations):
        return set(relations), {"mode": "none"}

    import compass_agent.data_connections.transport as transport_mod
    import compass_agent.tools.builtin.database_query as dbq_mod

    monkeypatch.setattr(transport_mod, "read_database", fake_read_database)
    monkeypatch.setattr(dbq_mod, "capture_rls_scope", fake_capture)

    ref = {"kind": "semantic_open", "run": str(run_id), "offer": str(offer_id)}
    assert source_access.run_async(semantic_service.verify_open(store, ctx, ref)) is True
    assert any("WHERE false" in sql for sql in executed_sql)

    # Driver InterfaceError must bubble out of verify_open so _verified_read converts it to 503
    async def broken_read_database(_binding, _control, _callback):
        raise psycopg.InterfaceError("ProactorEventLoop")

    monkeypatch.setattr(transport_mod, "read_database", broken_read_database)
    monkeypatch.setattr(source_access.time, "sleep", lambda _s: None)
    with pytest.raises(ModelError) as exc_info:
        source_access._verified_read(
            lambda: source_access.run_async(semantic_service.verify_open(store, ctx, ref))
        )
    assert exc_info.value.status == 503
    assert exc_info.value.code == "source_authorization_unavailable"


def test_record_sources_compacts_metadata_and_valid_transient_fallback(monkeypatch):
    epoch = uuid4()
    fake_store = SimpleNamespace(require_epoch=lambda _r, _e: None)
    fake_msg = SimpleNamespace(source_refs=[])
    fake_run = SimpleNamespace(id=uuid4(), config_snapshot={"contextRuntime": True})
    monkeypatch.setattr(source_access, "assistant_message", lambda _tx, _rid: fake_msg)

    # 80 metadata refs on the same connection should compact to 1 ref (not trigger fallback)
    meta_refs = [
        {
            "kind": "metadata",
            "tenant": "t1",
            "workspace": "w1",
            "connection": "c1",
            "revision": 1,
            "role": "ro",
            "columns": {f"retail_course.t{i}": ["id"]},
        }
        for i in range(80)
    ]
    source_access.record_sources_locked(fake_store, None, fake_run, meta_refs, epoch)
    assert len(fake_msg.source_refs) == 1
    assert fake_msg.source_refs[0]["kind"] == "metadata"
    assert len(fake_msg.source_refs[0]["columns"]) == 80

    # >64 unmergeable refs should fall back to valid transient with epoch + capturedAt
    fake_msg.source_refs = []
    docs = [{"kind": "document", "document_id": f"doc-{i}"} for i in range(70)]
    source_access.record_sources_locked(fake_store, None, fake_run, docs, epoch)
    assert len(fake_msg.source_refs) == 1
    saved = fake_msg.source_refs[0]
    assert saved["kind"] == "transient"
    assert saved["epoch"] == str(epoch)
    assert saved.get("capturedAt")
    assert source_access.allows(None, _trusted_context(), fake_msg.source_refs, epoch=epoch) is True

    # Retail compaction deduplicates keys and splits cleanly at MAX_KEYS=64 without dropping keys
    fake_msg.source_refs = []
    retail_refs = [
        {
            "kind": "retail",
            "tenant": "t1",
            "workspace": "w1",
            "connection": "c1",
            "revision": 1,
            "role": "ro",
            "columns": {"core.orders": ["tenant_id", "region_id"]},
            "keys": [{"relation": "core.orders", "tenant": 101, "region": i}],
        }
        for i in range(70)
    ]
    source_access.record_sources_locked(fake_store, None, fake_run, retail_refs, epoch)
    assert len(fake_msg.source_refs) == 2
    assert sum(len(r["keys"]) for r in fake_msg.source_refs) == 70


def test_run_failed_private_failure_reason_and_error_messages():
    rf = RunFailed(status="failed", errorCode="internal_error")
    rf._failure_reason = "database_access_denied"
    assert rf._failure_reason == "database_access_denied"
    dumped = rf.model_dump(by_alias=True)
    assert dumped == {"status": "failed", "errorCode": "internal_error"}
    for key in (
        "source_access_denied",
        "source_authorization_unavailable",
        "state_conflict",
        "run_terminal",
    ):
        assert key in MESSAGES and MESSAGES[key]


def test_visible_propagates_503_while_list_results_isolates_503(monkeypatch):
    ctx = _trusted_context()
    row = SimpleNamespace(
        offer_id=uuid4(),
        run_id=uuid4(),
        owner_id=ctx.actor_user_id,
        status="active",
        private_payload=b"sealed",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )

    def raise_503(*_args, **_kwargs):
        raise ModelError("source_authorization_unavailable", 503)

    monkeypatch.setattr(semantic_results, "allows", raise_503)
    # visible() propagates 503 so decide_result() never misclassifies 503 as 403
    with pytest.raises(ModelError) as exc_info:
        semantic_results.visible(None, ctx, row, {"refs": [{"kind": "semantic_open"}]})
    assert exc_info.value.status == 503

    # list_results() isolates per-item 503 and returns remaining items cleanly
    class _FakeTx:
        def scalars(self, _q):
            return SimpleNamespace(all=lambda: [row])

    @contextmanager
    def _fake_tx():
        yield _FakeTx()

    fake_store = SimpleNamespace(
        read_run=lambda _rid, _ctx: SimpleNamespace(
            status="completed", config_snapshot={"contextRuntime": {"registry": True}}
        ),
        transaction=_fake_tx,
        private=SimpleNamespace(
            open=lambda _rid, _k, _raw: {
                "refs": [{"kind": "semantic_open"}],
                "recommendation": {"fields": {"name": "GMV"}},
            }
        ),
    )
    assert semantic_results.list_results(fake_store, ctx, row.run_id) == {"items": []}


class _EmptyScalars:
    def all(self):
        return []

    def __iter__(self):
        return iter(())


class _FakeControlStore:
    def __init__(self, run):
        self.session = SimpleNamespace(id=uuid4())
        self.run = run
        self.scheduler = None
        self.distributed = False
        self.ready = True
        self.commands = {}
        self.outbox_calls = 0

    @contextmanager
    def transaction(self, *, admission=False):
        yield self

    def command(self, _tx, _ctx, request_id, _payload):
        return self.commands.get(request_id)

    def lock(self, _tx, _run_id, _ctx):
        return self.session, self.run

    def outbox(self, _tx, _session, run, _events):
        self.outbox_calls += 1
        run.version += 1

    def record_command(self, _tx, _ctx, request_id, _kind, _payload, _sid, _rid, result):
        self.commands[request_id] = SimpleNamespace(response=result)

    def scalar(self, _query):
        return None

    def scalars(self, _query):
        return _EmptyScalars()


def test_control_pause_tolerates_progress_drift_and_is_idempotent():
    run = SimpleNamespace(
        id=uuid4(),
        version=8,
        status="running",
        control_intent=None,
        recovery_status="ready",
        cleanup_status="none",
        execution_epoch=uuid4(),
        reason_code=None,
    )
    store = _FakeControlStore(run)
    ctx = _trusted_context()

    # Stale expectedVersion=1 while run.version=8 succeeds
    cmd1 = ControlCommand(requestId=uuid4(), expectedVersion=1)
    r1 = commands.control(store, run.id, "pause", cmd1, ctx)
    assert r1["version"] == 9
    assert run.control_intent == "pause"
    assert store.outbox_calls == 1

    # Duplicate pause with new requestId is idempotent and does not bump outbox
    cmd2 = ControlCommand(requestId=uuid4(), expectedVersion=1)
    r2 = commands.control(store, run.id, "pause", cmd2, ctx)
    assert r2["code"] == "pause_requested"
    assert r2["version"] == 9
    assert store.outbox_calls == 1

    # Ahead expectedVersion > run.version still raises 409 version_conflict
    cmd_ahead = ControlCommand(requestId=uuid4(), expectedVersion=99)
    with pytest.raises(ModelError) as exc_info:
        commands.control(store, run.id, "pause", cmd_ahead, ctx)
    assert (exc_info.value.status, exc_info.value.code) == (409, "version_conflict")


def test_control_cancel_tolerates_progress_drift_and_preserves_resume_optimistic_lock():
    run = SimpleNamespace(
        id=uuid4(),
        version=12,
        status="running",
        control_intent=None,
        recovery_status="ready",
        cleanup_status="none",
        execution_epoch=uuid4(),
        reason_code=None,
        finished_at=None,
    )
    store = _FakeControlStore(run)
    ctx = _trusted_context()

    # Stale expectedVersion=1 cancels active run
    c1 = commands.control(
        store, run.id, "cancel", ControlCommand(requestId=uuid4(), expectedVersion=1), ctx
    )
    assert c1["status"] == "cancelling"
    assert store.outbox_calls == 1

    # Duplicate cancel while already cancelling is idempotent
    c2 = commands.control(
        store, run.id, "cancel", ControlCommand(requestId=uuid4(), expectedVersion=1), ctx
    )
    assert c2["status"] == "cancelling"
    assert c2["code"] == "cancel_requested"
    assert store.outbox_calls == 1

    # Terminal run rejects cancel with 409 run_terminal
    run.status = "completed"
    with pytest.raises(ModelError) as term_exc:
        commands.control(
            store, run.id, "cancel", ControlCommand(requestId=uuid4(), expectedVersion=1), ctx
        )
    assert (term_exc.value.status, term_exc.value.code) == (409, "run_terminal")

    # Paused run still enforces strict optimistic lock on resume & state_conflict on pause
    run.status = "paused"
    with pytest.raises(ModelError) as res_exc:
        commands.control(
            store, run.id, "resume", ControlCommand(requestId=uuid4(), expectedVersion=1), ctx
        )
    assert (res_exc.value.status, res_exc.value.code) == (409, "version_conflict")

    # Stale-version pause on non-running -> 409 version_conflict; current -> state_conflict
    with pytest.raises(ModelError) as pause_stale_exc:
        commands.control(
            store,
            run.id,
            "pause",
            ControlCommand(requestId=uuid4(), expectedVersion=1),
            ctx,
        )
    assert (pause_stale_exc.value.status, pause_stale_exc.value.code) == (409, "version_conflict")

    with pytest.raises(ModelError) as pause_state_exc:
        commands.control(
            store,
            run.id,
            "pause",
            ControlCommand(requestId=uuid4(), expectedVersion=run.version),
            ctx,
        )
    assert (pause_state_exc.value.status, pause_state_exc.value.code) == (409, "state_conflict")


def test_capture_rls_scope_prefers_geo_area_dimension_before_order_header():
    from compass_agent.data_connections.legacy import LegacyScopeCheck
    from compass_agent.tools.builtin.database_query import capture_rls_scope

    binding = SimpleNamespace(scope_check=LegacyScopeCheck(tenant_id=101, role="ro"))
    executed: list[str] = []

    class _GeoAreaCursor:
        def __init__(self):
            self.step = 0

        async def execute(self, query, _params=None):
            self.step += 1
            executed.append(str(query))

        async def fetchall(self):
            if self.step == 1:
                return [
                    ("core.order_header", "core", True, ["sec.allowed(tenant_id, region_id)"], True)
                ]
            return [(1,), (2,)]

        async def fetchone(self):
            return (False,)

    allowed, scope = source_access.run_async(
        capture_rls_scope(_GeoAreaCursor(), binding, ["core.order_header"])
    )
    assert allowed == {"core.order_header"}
    assert scope["mode"] == "guard"
    assert scope["regionIds"] == [1, 2]
    assert any("geo_area" in q for q in executed)
    assert not any("order_header" in q for q in executed)


def test_control_cross_epoch_duplicate_request_id_and_concurrent_resume():
    epoch1, epoch2 = uuid4(), uuid4()
    run = SimpleNamespace(
        id=uuid4(),
        version=15,
        status="running",
        control_intent=None,
        recovery_status="ready",
        cleanup_status="none",
        execution_epoch=epoch2,
        reason_code=None,
        finished_at=None,
    )
    store = _FakeControlStore(run)
    ctx = _trusted_context()

    # Cross-epoch stale expectedVersion=1 pause succeeds after epoch changed epoch1 -> epoch2
    assert epoch1 != epoch2
    req_id = uuid4()
    cmd = ControlCommand(requestId=req_id, expectedVersion=1)
    first = commands.control(store, run.id, "pause", cmd, ctx)
    assert first["version"] == 16
    # Exact same requestId replays cached receipt without bumping outbox
    replay = commands.control(store, run.id, "pause", cmd, ctx)
    assert replay == first
    assert store.outbox_calls == 1

    # Cross-epoch stale expectedVersion=1 cancel also succeeds
    run.execution_epoch = uuid4()
    c_req = uuid4()
    c_cmd = ControlCommand(requestId=c_req, expectedVersion=1)
    canceled = commands.control(store, run.id, "cancel", c_cmd, ctx)
    assert canceled["status"] == "cancelling"
    assert commands.control(store, run.id, "cancel", c_cmd, ctx) == canceled

    # Concurrent resume: first matching caller succeeds; second gets 409 version_conflict
    run.status = "paused"
    run.execution_epoch = None
    cur_ver = run.version
    res1 = commands.control(
        store,
        run.id,
        "resume",
        ControlCommand(requestId=uuid4(), expectedVersion=cur_ver),
        ctx,
    )
    assert res1["version"] == cur_ver + 1
    with pytest.raises(ModelError) as exc_info:
        commands.control(
            store,
            run.id,
            "resume",
            ControlCommand(requestId=uuid4(), expectedVersion=cur_ver),
            ctx,
        )
    assert (exc_info.value.status, exc_info.value.code, exc_info.value.current_version) == (
        409,
        "version_conflict",
        cur_ver + 1,
    )


def test_history_command_behavior_isolates_503_from_prior_turn(monkeypatch):
    from compass_agent.runtime.store import RuntimeStore
    from compass_agent.schemas import TrustedContext

    trusted = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )
    run_id = uuid4()
    session_id = uuid4()
    old_bad = SimpleNamespace(id=uuid4(), config_snapshot={"contextRuntime": True})
    old_good = SimpleNamespace(id=uuid4(), config_snapshot={"contextRuntime": True})
    cur_run = SimpleNamespace(
        id=run_id,
        session_id=session_id,
        ordinal=3,
        config_snapshot={
            "contextRuntime": True,
            "context": trusted.model_dump(mode="json"),
            "command": {
                "requestId": str(uuid4()),
                "question": "新问题",
                "selection": {"mode": "fixed", "provider_id": str(uuid4())},
            },
        },
    )
    session_obj = SimpleNamespace(id=session_id, context_start_ordinal=1)
    msg_map = {
        old_bad.id: [
            SimpleNamespace(public_content={"text": "旧问题1"}),
            SimpleNamespace(
                public_content={"text": "旧回答1"}, source_refs=[{"kind": "semantic_open"}]
            ),
        ],
        old_good.id: [
            SimpleNamespace(public_content={"text": "旧问题2"}),
            SimpleNamespace(public_content={"text": "旧回答2"}, source_refs=[{"kind": "metadata"}]),
        ],
    }

    class _FakeScalars:
        def __init__(self, items):
            self._items = items

        def all(self):
            return list(self._items)

    class _FakeTx:
        def __init__(self):
            self.call = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def begin(self):
            return self

        def get(self, _cls, key):
            return cur_run if key == run_id else session_obj

        def scalars(self, _stmt):
            self.call += 1
            if self.call == 1:
                return _FakeScalars([old_good, old_bad])
            if self.call == 2:
                return _FakeScalars(msg_map[old_bad.id])
            return _FakeScalars(msg_map[old_good.id])

    def _fake_allows(_store, _trusted, refs):
        if refs and refs[0]["kind"] == "semantic_open":
            raise ModelError("source_authorization_unavailable", 503)
        return True

    import compass_agent.runtime.store as store_mod

    monkeypatch.setattr(store_mod, "Session", lambda _engine: _FakeTx())
    monkeypatch.setattr(source_access, "allows", _fake_allows)
    monkeypatch.setattr(source_access, "final_text", lambda _s, _tx, _rid: "最终回答2")
    monkeypatch.setattr(
        source_access, "assistant_message", lambda _tx, _rid: SimpleNamespace(source_refs=[])
    )

    fake_store = SimpleNamespace(engine=None)
    cmd = RuntimeStore.history_command(fake_store, run_id)  # type: ignore[arg-type]
    assert len(cmd.history) == 1
    assert cmd.history[0].question == "旧问题2"
    assert cmd.history[0].answer == "最终回答2"


def test_run_service_source_error_vs_real_model_error_behavior():
    from compass_agent.harness.autonomy import AutonomyLimits
    from compass_agent.runtime.control import OwnerKey, RunRegistry
    from compass_agent.runtime.service import RunService
    from compass_agent.schemas import AnalysisRunInput, TrustedContext

    ctx = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )
    command = AnalysisRunInput.model_validate(
        {
            "requestId": str(uuid4()),
            "question": "统计总订单数",
            "selection": {"mode": "fixed", "provider_id": str(uuid4())},
        }
    )

    class _StubService(RunService):
        def __init__(self, to_raise):
            self._to_raise = to_raise
            self.autonomy_limits = AutonomyLimits()
            self.autonomy_profiles = None

        async def _discover_tools(self, context, control, journal):
            del context, control, journal
            raise self._to_raise

    async def _invoke(err):
        control = RunRegistry().register(OwnerKey.from_context(ctx), lifetime_s=10)
        emitted = []
        result = await _StubService(err)._run(command, ctx, control, emitted.append, verifiers=())
        return result, emitted

    # 1. source_access_denied -> errorCode=internal_error + _failure_reason=database_access_denied
    res_denied, _ = source_access.run_async(
        _invoke(ModelError("source_access_denied", 403, reason_code="database_access_denied"))
    )
    assert isinstance(res_denied, RunFailed)
    assert res_denied.error_code == "internal_error"
    assert res_denied._failure_reason == "database_access_denied"

    # 2. source_authorization_unavailable -> errorCode=internal_error + _failure_reason preserved
    res_unavail, _ = source_access.run_async(
        _invoke(ModelError("source_authorization_unavailable", 503))
    )
    assert isinstance(res_unavail, RunFailed)
    assert res_unavail.error_code == "internal_error"
    assert res_unavail._failure_reason == "source_authorization_unavailable"

    # 3. Real upstream model error -> stays model_failed with no override
    res_model, _ = source_access.run_async(_invoke(ModelError("model_unavailable_upstream", 502)))
    assert isinstance(res_model, RunFailed)
    assert res_model.error_code == "model_failed"
    assert res_model._failure_reason is None


def test_record_sources_search_mode_overflow_writes_source_set_blocked(monkeypatch):
    epoch = uuid4()
    fake_store = SimpleNamespace(require_epoch=lambda _r, _e: None)
    fake_msg = SimpleNamespace(source_refs=[])
    fake_run = SimpleNamespace(
        id=uuid4(),
        config_snapshot={
            "contextRuntime": True,
            "searchSnapshot": {"tenantId": "t1", "workspaceId": "w1"},
        },
    )
    monkeypatch.setattr(source_access, "assistant_message", lambda _tx, _rid: fake_msg)
    monkeypatch.setattr(source_access, "MAX_SEARCH_REFS", 3)
    incoming = [{"kind": "document", "document_id": f"d-{i}"} for i in range(5)]
    source_access.record_sources_locked(fake_store, None, fake_run, incoming, epoch)
    assert fake_msg.source_refs == [{"kind": "source_set_blocked"}]
