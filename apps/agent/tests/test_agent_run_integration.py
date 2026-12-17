"""Real Retail PostgreSQL acceptance for the Lesson 15 execution kernel."""

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID

import psycopg
import pytest
from compass_agent.runtime.control import OwnerKey, RunControl, RunRegistry
from compass_agent.runtime.service import RunService
from compass_agent.schemas import (
    AnalysisFileNone,
    RunCompleted,
    ToolCall,
    ToolCallFunction,
)
from compass_agent.tools.builtin.database import DatabaseResult, query_database
from compass_agent.tools.builtin.retail.handler import (
    PreparedRetailCall,
    RetailBinding,
    RetailQueryResult,
    prepare_retail_call,
    query_retail,
    supports_bounded_cancel,
)
from compass_agent.tools.contracts import StopRequested
from psycopg.conninfo import conninfo_to_dict
from pydantic import SecretStr

from .test_agent_run import CHAT, FakeRouting, run_command, selected_route
from .test_run_autonomy import (
    ScriptedModels,
    channel,
    complete,
    definition,
    output,
    select,
    tool,
)

RELEASE = "retail-dev-20261022b"
CONTENT_HASH = "86fd2d541b88d304755bf134156be1bf8ad17b98dd6c378826bda0955d8bc18f"
TENANT_ID = UUID("10000000-0000-0000-0000-000000000001")
WORKSPACE_ID = UUID("20000000-0000-0000-0000-000000000002")
ACTOR_ID = UUID("30000000-0000-0000-0000-000000000003")
OWNER = OwnerKey(actor_user_id=ACTOR_ID, tenant_id=TENANT_ID, workspace_id=WORKSPACE_ID)
PERIOD = {"start": "2025-11-17", "end": "2025-11-24"}
COMPARE_TO = {"start": "2025-11-24", "end": "2025-12-01"}

AD_HOC_SQL = """
    WITH products AS (
        SELECT tenant_id, spu_id, spu_code, spu_name
        FROM core.spu WHERE spu_code IN ('101-P037', '101-P062')
    )
    SELECT p.spu_name AS product, count(k.sku_id) AS variants
    FROM products p JOIN core.sku k USING (tenant_id, spu_id)
    GROUP BY p.spu_code, p.spu_name ORDER BY p.spu_code DESC LIMIT 1
"""


@dataclass(frozen=True, slots=True)
class RetailTarget:
    database: str
    binding: RetailBinding
    admin_dsn: SecretStr = field(repr=False)


def _required_target() -> RetailTarget:
    readonly_url = os.environ.get("AGENT_RETAIL_TEST_DATABASE_URL", "")
    admin_url = os.environ.get("AGENT_RETAIL_TEST_ADMIN_URL", "")
    if not readonly_url or not admin_url:
        pytest.fail(
            "Explicit AGENT_RETAIL_TEST_DATABASE_URL and "
            "AGENT_RETAIL_TEST_ADMIN_URL credentials required"
        )
    try:
        readonly = conninfo_to_dict(readonly_url)
        admin = conninfo_to_dict(admin_url)
    except psycopg.Error:
        pytest.fail("AGENT_RETAIL_TEST_* values must be valid PostgreSQL connection strings")

    required = ("dbname", "host", "user", "password")
    if any(not readonly.get(name) for name in required) or any(
        not admin.get(name) for name in required
    ):
        pytest.fail("AGENT_RETAIL_TEST_* credentials must explicitly name host, database and login")

    database = str(readonly["dbname"])
    admin_database = str(admin["dbname"])
    if not database.startswith("compass_retail_test_") or not admin_database.startswith(
        "compass_retail_test_"
    ):
        pytest.fail("Dedicated compass_retail_test_* databases required")

    readonly_endpoint = (readonly["host"], readonly.get("port", "5432"), database)
    admin_endpoint = (admin["host"], admin.get("port", "5432"), admin_database)
    if readonly_endpoint != admin_endpoint:
        pytest.fail("AGENT_RETAIL_TEST_* credentials must target the same dedicated database")

    role = str(readonly["user"])
    if not role.endswith("_a_east"):
        pytest.fail("AGENT_RETAIL_TEST_DATABASE_URL must use the published a_east profile")
    if role == str(admin["user"]):
        pytest.fail("Retail runtime and management credentials must use separate roles")
    if not supports_bounded_cancel():
        pytest.fail("Retail integration acceptance requires libpq 17+ cancel_safe support")

    return RetailTarget(
        database=database,
        binding=RetailBinding(
            tenant_id=TENANT_ID,
            workspace_id=WORKSPACE_ID,
            role=role,
            retail_tenant_id=101,
            dsn=SecretStr(readonly_url),
        ),
        admin_dsn=SecretStr(admin_url),
    )


@pytest.fixture(scope="module")
def retail_target() -> RetailTarget:
    return _required_target()


def _channel_call(call_id: str) -> ToolCall:
    return ToolCall(
        id=call_id,
        function=ToolCallFunction(
            name="retail_sales",
            arguments=json.dumps(
                {"dimension": "channel", "period": PERIOD, "compareTo": COMPARE_TO}
            ),
        ),
    )


def _product_call(call_id: str, channel_code: str, **extra: str) -> ToolCall:
    return ToolCall(
        id=call_id,
        function=ToolCallFunction(
            name="retail_sales",
            arguments=json.dumps(
                {
                    "dimension": "product",
                    "period": PERIOD,
                    "compareTo": COMPARE_TO,
                    "channelCode": channel_code,
                    **extra,
                }
            ),
        ),
    )


def _prepare(target: RetailTarget, call: ToolCall) -> PreparedRetailCall:
    prepared = prepare_retail_call(call, target.binding)
    assert prepared.safe_error is None
    return prepared


async def _perform(control: RunControl, target: RetailTarget, call: ToolCall) -> RetailQueryResult:
    prepared = _prepare(target, call)
    return await control.perform(lambda: query_retail(prepared, control))


def _complete(control: RunControl) -> None:
    terminal = control.commit(
        RunCompleted(
            status="completed",
            finalAnswer="Retail PostgreSQL acceptance completed",
            file=AnalysisFileNone(status="none"),
        )
    )
    assert terminal.status == "completed"


async def _assert_published_sample(target: RetailTarget) -> None:
    connection = await psycopg.AsyncConnection.connect(
        target.admin_dsn.get_secret_value(), autocommit=True, connect_timeout=5
    )
    try:
        cursor = await connection.execute(
            """
            SELECT r.release_id, g.input_sha256, r.status
            FROM ops.dataset_release AS r
            JOIN ops.generation_run AS g USING (release_id)
            WHERE g.stage = 'IMPORT' AND g.status = 'SUCCEEDED'
            """
        )
        rows = await cursor.fetchall()
        assert rows == [(RELEASE, CONTENT_HASH, "PUBLISHED")]
        current = await (await connection.execute("SELECT current_database()")).fetchone()
        assert current == (target.database,)
    finally:
        await connection.close()


def test_published_retail_channel_then_product_path(retail_target: RetailTarget) -> None:
    async def scenario() -> None:
        await _assert_published_sample(retail_target)

        registry = RunRegistry()
        control = registry.register(OWNER)
        rejected = prepare_retail_call(
            _product_call("call_sql_rejected", "POS", sql="SELECT pg_sleep(30)"),
            retail_target.binding,
        )
        assert rejected.safe_error == "invalid_parameters"
        assert rejected.statement is None and rejected.binding is None
        rejection = await control.perform(lambda: query_retail(rejected, control))
        assert rejection.status == "error" and rejection.error_code == "invalid_parameters"

        channels = await _perform(control, retail_target, _channel_call("call_channels"))
        assert channels.status == "ok"
        assert channels.base_covered and channels.comparison_covered
        assert channels.rows[0].code == "JD"
        assert (
            channels.rows[0].paid_cent,
            channels.rows[0].compare_paid_cent,
            channels.rows[0].delta_cent,
        ) == (32_955, 257_370, 224_415)

        selected_channel = channels.rows[0].code
        products = await _perform(
            control,
            retail_target,
            _product_call("call_products", selected_channel),
        )
        assert products.status == "ok"
        assert products.base_covered and products.comparison_covered
        assert [(row.code, row.delta_cent) for row in products.rows] == [
            ("101-P062", 153_375),
            ("101-P063", 34_200),
            ("101-P037", 32_560),
            ("101-P088", 29_925),
            ("101-P087", -28_405),
            ("101-P115", 5_100),
            ("101-P114", -2_340),
        ]
        assert sum(row.paid_cent for row in products.rows) == channels.rows[0].paid_cent
        assert sum(row.compare_paid_cent or 0 for row in products.rows) == (
            channels.rows[0].compare_paid_cent
        )
        _complete(control)

    asyncio.run(scenario())


async def _wait_for_blocked_backend(
    observer: psycopg.AsyncConnection, application_name: str
) -> int:
    deadline = asyncio.get_running_loop().time() + 3
    while asyncio.get_running_loop().time() < deadline:
        cursor = await observer.execute(
            """
            SELECT pid, state, wait_event_type, query
            FROM pg_stat_activity
            WHERE datname = current_database() AND application_name = %s
            """,
            (application_name,),
        )
        rows = await cursor.fetchall()
        if len(rows) == 1 and rows[0][1:3] == ("active", "Lock") and "WITH latest AS" in rows[0][3]:
            return int(rows[0][0])
        await asyncio.sleep(0.05)
    pytest.fail("Retail product connection did not reach the controlled database lock")


async def _wait_for_backend_exit(observer: psycopg.AsyncConnection, pid: int) -> None:
    deadline = asyncio.get_running_loop().time() + 3
    while asyncio.get_running_loop().time() < deadline:
        cursor = await observer.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE pid = %s",
            (pid,),
        )
        if await cursor.fetchone() == (0,):
            return
        await asyncio.sleep(0.05)
    pytest.fail("Canceled Retail backend remained visible in pg_stat_activity")


def test_blocked_retail_query_stops_cleans_up_and_allows_next_query(
    retail_target: RetailTarget,
) -> None:
    async def scenario() -> None:
        admin_url = retail_target.admin_dsn.get_secret_value()
        blocker = await psycopg.AsyncConnection.connect(
            admin_url, autocommit=False, connect_timeout=5
        )
        observer = await psycopg.AsyncConnection.connect(
            admin_url, autocommit=True, connect_timeout=5
        )
        registry = RunRegistry()
        control = registry.register(OWNER)
        task: asyncio.Task[RetailQueryResult] | None = None
        try:
            await blocker.execute("SET LOCAL lock_timeout = '2s'")
            # Lock a product join after the shared identity check has passed.
            await blocker.execute("LOCK TABLE core.sku IN ACCESS EXCLUSIVE MODE")

            task = asyncio.create_task(
                _perform(control, retail_target, _product_call("call_blocked", "JD"))
            )
            application_name = f"compass-run-{control.id}"
            pid = await _wait_for_blocked_backend(observer, application_name)

            accepted = control.request_stop("user")
            assert accepted.status == "accepted"
            with pytest.raises(StopRequested):
                async with asyncio.timeout(10):
                    await task
            terminal = control.commit(
                RunCompleted(
                    status="completed",
                    finalAnswer="late result must not win",
                    file=AnalysisFileNone(status="none"),
                )
            )
            assert terminal.status == "canceled"
            assert terminal.reason == "user" and terminal.cleanup == "confirmed"
            await _wait_for_backend_exit(observer, pid)
        finally:
            if task is not None and not task.done():
                control.request_stop("user")
            await blocker.rollback()
            if task is not None and not task.done():
                try:
                    async with asyncio.timeout(10):
                        await task
                except BaseException:
                    pass
            await blocker.close()
            await observer.close()

        next_registry = RunRegistry()
        next_control = next_registry.register(OWNER)
        result = await _perform(
            next_control,
            retail_target,
            _channel_call("call_after_cancel"),
        )
        assert result.status == "ok" and result.rows[0].code == "JD"
        assert result.rows[0].delta_cent == 224_415
        _complete(next_control)

    asyncio.run(scenario())


def test_controlled_plan_uses_published_retail_and_verified_csv(
    retail_target: RetailTarget,
) -> None:
    def observation(input_, call_id):
        return next(
            json.loads(message.content)
            for message in input_.messages
            if message.role == "tool" and message.tool_call_id == call_id
        )

    def next_step(input_):
        first = observation(input_, "c")
        return output(
            complete("t1", first["queryId"]),
            select("t2"),
            _product_call("p", first["rows"][0]["code"]),
        )

    def submit_step(input_):
        first = observation(input_, "c")
        second = observation(input_, "p")

        def fact(row):
            return {key: row[key] for key in ("code", "paidCent", "comparePaidCent", "deltaCent")}

        return output(
            complete("t2", second["queryId"]),
            tool(
                "submit_analysis",
                "submit",
                kind="product_contribution",
                channelQueryId=first["queryId"],
                productQueryId=second["queryId"],
                channel=fact(first["rows"][0]),
                products=[fact(row) for row in second["rows"][:3]],
            ),
        )

    async def scenario():
        await _assert_published_sample(retail_target)
        models = ScriptedModels(
            [output(definition(), select("t1"), channel()), next_step, submit_step]
        )
        agent = RunService(
            cast(Any, models),
            cast(Any, FakeRouting(selected_route())),
            lambda _: retail_target.binding,
            autonomy_profiles=(),
        )
        control = RunRegistry().register(OWNER)
        events = []
        command = run_command().model_copy(update={"question": "请先列计划：比较渠道并查商品"})
        result = await agent.run(command, CHAT, control, events.append)
        assert result.status == "completed"
        assert "JD" in result.final_answer
        assert "山野·牧野家庭客厅帐篷**（101-P062）" in result.final_answer
        assert "山野·轻眠信封式睡袋**（101-P063）" in result.final_answer
        assert "逐风·晨跑 R100 缓震跑鞋**（101-P037）" in result.final_answer
        assert result.file.status == "ready" and result.file.row_count == 7
        kinds = [event.type for event in events]
        assert kinds.index("stream.extension") < kinds.index("tool.started")
        assert kinds.count("tool.started") == 2

    asyncio.run(scenario())


def test_ad_hoc_sql_discovers_tables_and_publishes_a_real_join(retail_target: RetailTarget):
    def submit_step(input_):
        result = json.loads(input_.messages[-1].content)
        assert result["columns"] == ["product", "variants"]
        assert result["rows"][0][0] == "山野·牧野家庭客厅帐篷"
        assert len(result["rows"]) == 1 and result["rows"][0][1] > 0
        return output(tool("submit_database_result", "publish", resultId=result["resultId"]))

    async def scenario():
        await _assert_published_sample(retail_target)
        models = ScriptedModels(
            [
                output(tool("database_query", "list", op="list_tables")),
                output(
                    tool(
                        "database_query",
                        "describe",
                        op="describe_table",
                        schema="core",
                        table="spu",
                    )
                ),
                output(tool("database_query", "query", op="query", sql=AD_HOC_SQL)),
                submit_step,
            ]
        )
        agent = RunService(
            cast(Any, models),
            cast(Any, FakeRouting(selected_route())),
            lambda _: retail_target.binding,
            autonomy_profiles=(),
        )
        control = RunRegistry().register(OWNER)
        events = []
        command = run_command().model_copy(update={"question": "列出数据表，再执行这条 SQL"})
        result = await agent.run(command, CHAT, control, events.append)
        assert result.status == "completed", result
        assert "山野·牧野家庭客厅帐篷" in result.final_answer
        starts = [event for event in events if event.type == "tool.started"]
        assert [event.payload.tool_kind for event in starts] == ["database_query"] * 3
        assert json.loads(starts[-1].payload.input_preview or "{}") == {
            "op": "query",
            "sql": AD_HOC_SQL,
        }
        finishes = [event for event in events if event.type == "tool.finished"]
        assert [event.payload.status for event in finishes] == ["ok"] * 3
        preview = json.loads(finishes[-1].payload.result_preview or "{}")
        assert preview["rows"][0][0] == "山野·牧野家庭客厅帐篷" and "resultId" not in preview

    asyncio.run(scenario())


def test_ad_hoc_sql_keeps_retail_scope_and_caps_the_preview(retail_target: RetailTarget):
    async def scenario():
        control = RunRegistry().register(OWNER)

        async def run(sql: str):
            return await control.perform(
                lambda: query_database(
                    tool("database_query", "probe", op="query", sql=sql),
                    retail_target.binding,
                    control,
                )
            )

        for unsafe in (
            "SELECT 1; SELECT 2",
            "SELECT * INTO temp_test FROM core.spu",
            "WITH changed AS (DELETE FROM core.spu RETURNING *) SELECT * FROM changed",
            "SELECT pg_catalog.set_config('role', 'postgres', false)",
            "SELECT rolname FROM pg_catalog.pg_roles",
            "SELECT rolname FROM pg_roles",
            "WITH pg_roles AS (SELECT 1 FROM pg_roles) SELECT * FROM pg_roles",
            "SELECT spu_code FROM core.spu FOR UPDATE",
        ):
            assert await run(unsafe) == "invalid_parameters", unsafe
        scope = await run("SELECT DISTINCT tenant_id FROM spu ORDER BY tenant_id")
        assert isinstance(scope, DatabaseResult) and scope.rows == ((101,),)

        async def tables(offset: int):
            return await control.perform(
                lambda: query_database(
                    tool("database_query", "tables", op="list_tables", offset=offset),
                    retail_target.binding,
                    control,
                )
            )

        first_page = await tables(0)
        assert isinstance(first_page, DatabaseResult) and first_page.next_offset == 50
        second_page = await tables(first_page.next_offset)
        assert isinstance(second_page, DatabaseResult) and second_page.rows
        assert set(first_page.rows).isdisjoint(second_page.rows)
        rows = await run("SELECT sku_id FROM core.sku ORDER BY sku_id")
        assert isinstance(rows, DatabaseResult) and len(rows.rows) == 50 and rows.truncated
        assert rows.rows == tuple(sorted(rows.rows))
        aliases = await run("SELECT 1 AS code, 2 AS code")
        assert isinstance(aliases, DatabaseResult)
        assert aliases.columns == ("code", "code") and aliases.rows == ((1, 2),)
        wide = await run("SELECT lpad('汉', 1800, '汉') AS value")
        assert isinstance(wide, DatabaseResult) and wide.truncated and not wide.rows
        assert len(wide.observation().encode()) <= 4096
        _complete(control)

    asyncio.run(scenario())
