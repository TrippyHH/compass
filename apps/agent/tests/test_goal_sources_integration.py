"""在隔离的业务库、真实授权和 OpenSandbox 上验收两次恢复。"""

import os
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import psycopg
import pytest
from compass_agent.context_runtime import source_access
from compass_agent.data_connections.connections import DataConnections
from compass_agent.goal import anchor, controller, evidence, ledger, service
from compass_agent.runtime.store import RuntimeStore
from compass_agent.schemas import DataConnectionSave, GoalAction, TenantScope
from compass_agent.settings import Settings
from compass_agent.tools.artifacts import ArtifactStore
from compass_agent.tools.builtin.database_query.handler import registration
from compass_agent.tools.builtin.python_analysis import python_analysis_tool
from compass_agent.tools.contracts import (
    InProcessBinding,
    SandboxBinding,
    ToolExecutionResult,
    ToolRejected,
)
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from tests.test_agent_run import CHAT
from tests.test_database_tools_integration import db
from tests.test_database_tools_integration import targets as targets
from tests.test_generic_database_integration import data_source as data_source
from tests.test_goal import bind, operation
from tests.test_tool_results import turn
from tests.test_tool_runtime_integration import real_backend, release_test_volume


@pytest.fixture
def business(data_source):
    engine, original, generic = data_source
    scope = CHAT.scope
    assert isinstance(scope, TenantScope)
    admin = urlsplit(os.environ["AGENT_TEST_ADMIN_URL"])
    address = urlsplit(os.environ["DATABASE_URL"])
    assert address.path.startswith("/compass_agent_test_")
    settings = Settings(
        compass_model_encryption_key=original.key,
        compass_retail_allowed_endpoints=f"{admin.hostname}:{admin.port or 5432}",
    )
    store = RuntimeStore(engine, Fernet.generate_key().decode(), settings=settings)
    store.ready = True
    store.context_enabled = False
    # 同一测试库放两个连接。库存表撤权与销售连接换版分开验证，报告只依赖未撤权的日表。
    retail = DataConnectionSave.model_validate(
        dict(
            name="销售",
            engine="postgresql",
            host=admin.hostname,
            port=admin.port or 5432,
            database_name=address.path[1:],
            role=generic.role,
            sslmode="disable",
            retail_tenant_id=101,
            password=conninfo_to_dict(generic.dsn.get_secret_value())["password"],
            revision=0,
        )
    )
    conns = DataConnections(engine, settings)
    conns.save_connection(scope, retail, None)
    reader = sql.Identifier(generic.role)
    with psycopg.connect(
        db.dsn(urlunsplit(admin._replace(path=address.path))), autocommit=True
    ) as tx:
        tx.execute("CREATE TABLE analytics_978.stock (private_stock integer)")
        tx.execute(sql.SQL("GRANT SELECT ON analytics_978.stock TO {}").format(reader))
        tx.execute("CREATE SCHEMA core")
        tx.execute("CREATE SCHEMA sec")
        tx.execute(
            "CREATE FUNCTION sec.allowed(t smallint,r bigint) RETURNS boolean "
            "LANGUAGE sql STABLE AS $$ SELECT t=101 AND (r IS NULL OR r=1) $$"
        )
        tx.execute(sql.SQL("GRANT USAGE ON SCHEMA core,sec TO {}").format(reader))
        # 使用正式零售查询的行级权限策略，另放一个无权读取的地区，防止绕过 RLS 假通过。
        for name in ("channel", "channel_product_daily", "sku", "spu"):
            table = sql.Identifier("core", name)
            tx.execute(
                sql.SQL(
                    "CREATE TABLE {} (tenant_id smallint, region_id bigint, amount integer)"
                ).format(table)
            )
            tx.execute(sql.SQL("INSERT INTO {} VALUES (101,1,18),(101,2,999)").format(table))
            tx.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table))
            tx.execute(
                sql.SQL(
                    "CREATE POLICY scoped ON {} FOR SELECT USING (sec.allowed(tenant_id,region_id))"
                ).format(table)
            )
            tx.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(table, reader))
        yield store, conns, retail, generic, tx


async def describe(ctx, generic, table):
    tool = registration((generic,))
    assert isinstance(tool.binding, InProcessBinding)
    args = {"op": "describe_table", "schema": "analytics_978", "table": table}
    receipt = await tool.binding.handler(args, replace(ctx, call_id=table))
    assert receipt.status == "ok" and isinstance(receipt.payload, dict), receipt.payload
    assert receipt.source_deps[0]["kind"] == "metadata"
    return receipt


def attach(store, sid, ctx, journal):
    with store.transaction() as tx:
        _, run = store.lock(tx, ctx.run_id)
        run.config_snapshot = {
            **run.config_snapshot,
            "goal": controller.binding(controller.current(tx, sid)),
        }
    journal.goal_bound = True


@pytest.mark.skipif(not os.environ.get("COMPASS_SANDBOX_API_KEY"), reason="需要隔离的 OpenSandbox")
@pytest.mark.anyio
async def test_real_grants_and_report_survive_two_resumes(business):
    store, conns, retail, generic, tx = business
    scope = CHAT.scope
    assert isinstance(scope, TenantScope)
    sid = uuid4()
    backend = real_backend(store.engine)
    writes = []
    sales = []

    async def sale(ctx):
        current = conns.binding_for_run(scope)
        assert current and current.scope_check
        tool = registration((current,))
        prepared = SimpleNamespace(
            tool=tool, args={"op": "query", "sql": "SELECT amount FROM core.channel_product_daily"}
        )

        async def query(args, context):
            sales.append(current.revision)
            assert isinstance(tool.binding, InProcessBinding)
            return await tool.binding.handler(args, context)

        receipt = await evidence.invoke_with_evidence(
            prepared, replace(ctx, call_id="sales"), query
        )
        data = receipt.payload
        assert isinstance(data, dict) and receipt.status == "ok", data
        assert receipt.source_deps[0]["kind"] == "retail"
        assert data.get("result", data)["rows"] == [[18]]
        return data

    async def report(ctx, journal, *, check_revocation=False):
        ctx = replace(ctx, call_id="report")
        meta = await describe(ctx, generic, "daily_fact")
        source_access.record_sources(journal, meta.source_deps)
        assert isinstance(meta.payload, dict)
        code = """import matplotlib.pyplot as plt
result = {"count": len(data["rows"])}
plt.bar(["columns"], [result["count"]])
plt.savefig("/workspace/chart.png")
"""
        tool = python_analysis_tool()
        args = {"source_query_id": meta.payload["resultId"], "code": code}
        tool.authorize(args, ctx)
        prepared = SimpleNamespace(tool=tool, args=args)

        async def produce(args, context):
            assert not writes, "已完成的报告被重复派发至沙箱"
            receipt = await backend.execute(SandboxBinding(), args, context)
            assert receipt.status == "ok" and receipt.cleanup == "confirmed", receipt
            writes.append((receipt.execution_id, context.owner))
            return receipt

        receipt = await evidence.invoke_with_evidence(prepared, ctx, produce)
        assert isinstance(receipt.payload, dict)
        if receipt.payload.get("reused"):
            if check_revocation:
                # 在输入交给工具后撤权，已接受的同一操作应拒绝重放，不能重新执行。
                role = sql.Identifier(generic.role)
                tx.execute(
                    sql.SQL("REVOKE SELECT ON analytics_978.daily_fact FROM {}").format(role)
                )
                try:
                    with pytest.raises(ToolRejected, match="goal_effect_unavailable"):
                        await evidence.invoke_with_evidence(prepared, ctx, produce)
                finally:
                    tx.execute(
                        sql.SQL("GRANT SELECT ON analytics_978.daily_fact TO {}").format(role)
                    )
            [artifact_id] = receipt.payload["result"]["artifacts"]
            return artifact_id
        assert receipt.file and receipt.payload == {"count": 4}
        ref = ArtifactStore().register(receipt.file, ctx)
        accepted = await evidence.accept_effect(
            prepared,
            ctx,
            receipt,
            ToolExecutionResult(
                ctx.call_id,
                "ok",
                "confirmed",
                payload=receipt.payload,
                artifacts=(ref,),
                artifact_status="ready",
            ),
        )
        assert isinstance(accepted.payload, dict) and accepted.payload["evidenceIds"]
        return ref.id

    try:
        # 首次写入在独立 Run 中完成，便于按原始来源授权回读产物。
        with turn(store, sid) as (ctx, journal):
            bind(store, ctx, journal)
            origin = ctx.run_id
            report_id = await report(ctx, journal)
        with turn(store, sid, 2) as (ctx, journal):
            attach(store, sid, ctx, journal)
            stock = await describe(ctx, generic, "stock")
            assert "private_stock" in str(stock.payload)
            saved = ledger.remember(
                journal,
                ctx,
                "query:stock",
                {
                    "title": "敏感库存字段",
                    "sourceRefs": list(stock.source_deps),
                    "result": stock.payload,
                },
            )
            assert saved
            first = await sale(ctx)
            operation(
                ctx,
                journal,
                "record",
                op="record",
                items=[
                    {
                        "type": "conclusion",
                        "key": "stock",
                        "title": "敏感库存结论",
                        "evidenceIds": [saved[0]],
                    },
                    {
                        "type": "todo",
                        "key": "follow",
                        "title": "复核敏感库存",
                        "evidenceIds": [saved[0]],
                    },
                    {
                        "type": "conclusion",
                        "key": "sales",
                        "title": "销售旧确认",
                        "evidenceIds": first["evidenceIds"],
                    },
                ],
            )
            initial = anchor.assemble(journal, ctx.trusted, None)
            assert initial and "敏感库存结论" in initial and "销售旧确认" in initial
        for ordinal in (3, 4):
            for action in ("pause", "resume"):
                state = service.view(store, sid, ctx.trusted)["goal"]
                controller.act(
                    store,
                    ctx.trusted,
                    sid,
                    GoalAction.model_validate(
                        {
                            "action": action,
                            "requestId": uuid4(),
                            "expectedRevision": state["revision"],
                        }
                    ),
                )
                if ordinal == 3 and action == "pause":
                    assert "复核敏感库存" in state["todos"]
                    tx.execute(
                        sql.SQL("REVOKE SELECT ON analytics_978.stock FROM {}").format(
                            sql.Identifier(generic.role)
                        )
                    )
                    assert not source_access.allows(store, ctx.trusted, stock.source_deps)
                    assert "敏感库存" not in str(service.view(store, sid, ctx.trusted))
                    conns.save_connection(
                        scope, retail.model_copy(update={"revision": 1}), scope.workspace_id
                    )
            with turn(store, sid, ordinal) as (ctx, journal):
                attach(store, sid, ctx, journal)
                prompt = anchor.assemble(journal, ctx.trusted, None)
                assert prompt and "敏感库存" not in prompt and "销售旧确认" not in prompt
                assert "敏感库存" not in str(service.view(store, sid, ctx.trusted))
                assert ("连接版本变化" in prompt) == (ordinal == 3)
                data = await sale(ctx)
                assert bool(data.get("reused")) == (ordinal == 4)
                assert await report(ctx, journal, check_revocation=ordinal == 4) == report_id
        assert sales == [1, 2] and len(writes) == 1
        artifact = store.artifact(origin, UUID(report_id), ctx.trusted)
        inspected = await backend.inspect(UUID(writes[0][0]), ctx.owner)
        assert inspected.status == "ok" and inspected.file == artifact.content
        print("TC-06", sales, len(writes), report_id, artifact.sha256)
    finally:
        if writes:
            await release_test_volume(store.engine, backend, *writes[0])
