"""重放服务端私有只读计划。刷新不请求模型，也不接受客户端传入的 SQL。"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from compass_agent.dashboards import assets as service
from compass_agent.dashboards.tables import assets
from compass_agent.data_connections.transport import read_database
from compass_agent.models.errors import ModelError
from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.tools.builtin.database_query import parse_read_sql


class RefreshControl:
    phase_deadline: float | None = None
    cleanup_confirmed = True
    stop_reason = None

    def __init__(self):
        self.id = uuid4()
        self.deadline_at = asyncio.get_running_loop().time() + 12

    @property
    def remaining(self):
        return max(0.0, self.deadline_at - asyncio.get_running_loop().time())

    def mark_cleanup_unconfirmed(self):
        self.cleanup_confirmed = False

    async def perform(self, operation, *, timeout_s=None):
        async with asyncio.timeout(timeout_s or self.remaining):
            return await operation()

    def require_running(self):
        task = asyncio.current_task()
        if task and task.cancelling():
            raise asyncio.CancelledError


async def recalculate(binding, plan):
    sql, relations = parse_read_sql(plan["sql"])
    if not relations:
        raise ValueError("无可重算来源")

    async def read(cursor):
        await cursor.execute("SET LOCAL search_path = pg_catalog")
        await cursor.execute("SET LOCAL statement_timeout = '8s'")
        # 计划由获授权的 database_query 封存，语法再次通过只读 AST 检查。
        await cursor.execute("SELECT row_to_json(t)::text FROM (" + sql + ") t LIMIT 20001")
        import json

        rows = []
        size = 0
        for (raw,) in await cursor.fetchall():
            size += len(raw.encode())
            if size > 2097152 or len(rows) >= 20000:
                raise ValueError("刷新结果过大")
            rows.append(json.loads(raw))
        return rows

    async with asyncio.timeout(12):
        return await read_database(binding, RefreshControl(), read)


def refresh(store, tx, ctx, row, links, access, dates=None):
    import re

    if not all(access(b) for b in row["bindings_json"].values()):
        raise ModelError("forbidden", 403)
    plan = store.private.open(row["source_run_id"], "dashboard", row["plan_ciphertext"])
    now = datetime.now(UTC)
    failed = []
    spec = row["spec_json"]
    for dataset, query in plan["plans"].items():
        try:
            with tx.begin_nested():
                ref = row["bindings_json"][dataset]["reference"]
                data = asyncio.run(recalculate(links[ref["connection"]], query))
                if spec["category"] == "channels" and plan["learned"].get("exclude_test"):
                    data = [
                        r
                        for r in data
                        if "channel" in r
                        and not re.search("测试|内购|test", str(r["channel"]), re.I)
                    ]
                service.store_rows(
                    tx, row["id"], dataset, data, now, service.dimensions(spec), replace_dates=dates
                )
        except Exception:
            failed.append(dataset)
    total = len(plan["plans"])
    changed = len(failed) < total
    health = "healthy" if not failed else "partial_failed" if changed else "refresh_failed"
    fields = dict(
        updated_at=now,
        refresh_health=health,
        validation_warnings_json=["部分数据集未更新，保留上次结果。"] if failed else [],
    )
    if changed:
        fields.update(refreshed_at=now, query_revision=row["query_revision"] + 1)
    tx.execute(update(assets).filter_by(id=row["id"]).values(**fields))
    current = service.load(tx, ctx, row["id"])
    if changed:
        card = service.detail(tx, current, access, True)["cards"][0]
        tx.execute(
            update(assets)
            .filter_by(id=row["id"])
            .values(summary_json=dict(label=card["title"], value=card["value"]))
        )
    return service.load(tx, ctx, row["id"])


def run_due(runtime):
    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo("Asia/Shanghai")).date()
    midnight = datetime.combine(today, datetime.min.time(), tzinfo=ZoneInfo("Asia/Shanghai"))
    with Session(runtime.store.engine) as tx, tx.begin():
        tx.execute(
            delete(assets).where(
                assets.c.status.in_(["draft", "archived"]), assets.c.expires_at < now
            )
        )
        # 行锁与更新时间在一个事务提交，多 Agent 并发或重启不会重复提交同一天结果。
        row = (
            tx.execute(
                select(assets)
                .filter_by(status="published", daily=True)
                .where(assets.c.updated_at < midnight)
                .order_by(assets.c.updated_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .first()
        )
        if not row:
            return False
        ctx = TrustedContext(
            actor_user_id=row["created_by_user_id"],
            purpose="asset_read",
            scope=TenantScope(
                kind="tenant", tenant_id=row["tenant_id"], workspace_id=row["workspace_id"]
            ),
        )
        try:
            grants = asyncio.run(runtime.access.capabilities(ctx))
            if not grants.get("boards") or not grants.get("asset_write"):
                raise ModelError("forbidden", 403)
            links = service.source_map(runtime.store, ctx)
            yesterday = today - timedelta(days=1)
            refresh(
                runtime.store,
                tx,
                ctx,
                row,
                links,
                lambda b: service.permitted(ctx, links, b, grants),
                (yesterday, yesterday),
            )
        except ModelError:
            tx.execute(
                update(assets)
                .filter_by(id=row["id"])
                .values(refresh_health="refresh_failed", updated_at=now)
            )
        return True


async def worker(runtime):
    while True:
        try:
            if await asyncio.to_thread(run_due, runtime):
                continue
        except Exception:
            logging.getLogger(__name__).warning("dashboard.refresh_retry")
        await asyncio.sleep(60)
