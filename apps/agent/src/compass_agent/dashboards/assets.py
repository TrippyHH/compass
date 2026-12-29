"""已验证草稿、预计算层和按当前读者权限生成的资产投影。"""

import math
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4, uuid5

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from compass_agent.dashboards import evolution
from compass_agent.dashboards.tables import assets, points, reports, snapshots
from compass_agent.data_connections.connections import DataConnections
from compass_agent.models.errors import ModelError
from compass_agent.promptops.catalog import canonical_hash
from compass_agent.runtime.entities import AgentRun
from compass_agent.settings import get_settings

RATIOS = {
    "gross_margin": ("gross_profit", "gmv"),
    "net_roi": ("net_profit", "ad_spend"),
    "refund_rate": ("refunds", "orders"),
    "complaint_rate": ("complaints", "orders"),
    "stockout_rate": ("stockouts", "items"),
}


def scope(ctx):
    return dict(tenant_id=ctx.scope.tenant_id, workspace_id=ctx.scope.workspace_id)


def source_map(store, ctx):
    # 过滤请求只读主库的连接授权、角色及修订号，不能在每次切换视图时查询业务库。
    return {
        str(b.connection_id or b.workspace_id): b
        for b in DataConnections(store.engine, store.source_settings).bindings_for_run(ctx.scope)
    }


def permitted(ctx, links, binding, grants):
    ref = binding["reference"]
    current = links.get(ref.get("connection"))
    return bool(
        current
        and ref.get("kind") in {"retail", "semantic_open", "metadata"}
        and ref.get("tenant") == str(ctx.scope.tenant_id)
        and ref.get("workspace") == str(ctx.scope.workspace_id)
        and ref.get("role") == current.role
        and ref.get("revision") == current.revision
        and grants.get("semantic_read")
    )


def store_rows(tx, identifier, key, rows, now, dimensions, *, replace_dates=None):
    if not rows:
        raise ValueError("缺少有效聚合行")
    fields = dict(dashboard_id=identifier, dataset_id=key)
    if not rows[0].get("date"):
        tx.execute(delete(snapshots).filter_by(**fields))
        tx.execute(
            insert(snapshots).values(
                id=uuid4(),
                **fields,
                as_of_date=now.date(),
                schema_json=list(rows[0]),
                rows_json=rows,
                row_count=len(rows),
                updated_at=now,
            )
        )
        return
    records = []
    for row in rows:
        day = date.fromisoformat(str(row["date"])[:10])
        if replace_dates and not replace_dates[0] <= day <= replace_dates[1]:
            continue
        dims = {k: str(v) for k, v in row.items() if k in dimensions and k != "date"}
        metrics = {k: v for k, v in row.items() if k not in dims and k != "date"}
        records.append(
            dict(
                **fields,
                stat_date=day,
                dims_json=dims,
                dims_hash=canonical_hash(dims)[:32],
                metrics_json=metrics,
                updated_at=now,
            )
        )
    if not records:
        raise ValueError("刷新范围无数据")
    latest = max(r["stat_date"] for r in records)
    cutoff = latest - timedelta(days=get_settings().compass_dashboard_default_retention_days - 1)
    tx.execute(delete(points).filter_by(**fields).where(points.c.stat_date < cutoff))
    if not replace_dates:
        replace_dates = (min(r["stat_date"] for r in records), latest)
    if replace_dates:
        # 整日替换才能移除重跑后消失的渠道。与写入处在同一事务内，失败保留旧数据。
        tx.execute(
            delete(points).filter_by(**fields).where(points.c.stat_date.between(*replace_dates))
        )
    tx.execute(insert(points), [r for r in records if r["stat_date"] >= cutoff])


def dimensions(spec):
    return {"region", "channel", "category", *(c["dimension"] for c in spec["cards"])}


def check_hash(spec, body, bindings, receipt):
    if canonical_hash(dict(spec=spec, report=body, bindings=bindings)) != receipt:
        raise ModelError("request_conflict", 409)


def invalidate_draft(store, ctx, run_id):
    # 修订一旦开始，旧回执不再代表本次意图。即使下一次沙箱调用失败也不能回退发布旧稿。
    with Session(store.engine) as tx, tx.begin():
        tx.execute(
            update(assets)
            .filter_by(
                **scope(ctx),
                created_by_user_id=ctx.actor_user_id,
                source_run_id=run_id,
                status="draft",
            )
            .values(status="archived")
        )


def save_draft(store, context, bundle, plans, receipt, session):
    spec, body, bindings = bundle["spec"], bundle["report"], bundle["bindings"]
    check_hash(spec, body, bindings, receipt)
    ctx = context.trusted
    key = uuid5(context.run_id, "dashboard:" + context.call_id)
    now = datetime.now(UTC)
    first = spec["cards"][0]
    with Session(store.engine) as tx, tx.begin():
        run = tx.get(AgentRun, context.run_id)
        if run is None or run.status != "running":
            raise ModelError("request_conflict", 409)
        shared = dict(
            **scope(ctx),
            created_by_user_id=ctx.actor_user_id,
            created_at=now,
            updated_at=now,
            source_run_id=context.run_id,
            source_session_id=run.session_id,
            title=spec["title"],
            status="draft",
            learned_version_id=next(
                (f["id"] for f in session.learned["files"] if f.get("id")), None
            ),
        )
        # 相同调用重放复用已持久化草稿，新的修订则作废旧发布入口。
        if tx.scalar(select(assets.c.id).filter_by(id=key)):
            return key
        tx.execute(
            update(assets)
            .filter_by(**scope(ctx), source_run_id=run.id, status="draft")
            .values(status="archived")
        )
        tx.execute(
            insert(assets).values(
                **shared,
                id=key,
                category=spec["category"],
                spec_json=spec,
                bindings_json=bindings,
                summary_json=dict(label=first["title"], value=first["value"]),
                refreshed_at=now,
                validation_receipt=receipt,
                expires_at=now + timedelta(days=7),
                skill_name=evolution.SKILL,
                skill_version=session.packages["builtin:" + evolution.SKILL].meta.version,
                plan_ciphertext=store.private.seal(
                    run.id, "dashboard", dict(plans=plans, learned=session.learned["rules"])
                ),
            )
        )
        tx.execute(
            insert(reports).values(
                **shared, id=uuid4(), dashboard_id=key, markdown_body=body, excerpt=body[:260]
            )
        )
        for dataset, rows in bundle["datasets"].items():
            store_rows(tx, key, dataset, rows, now, dimensions(spec))
        if session.failures:
            evolution.enqueue(tx, ctx, run.id, preferences(spec), "script_self_heal")
    return key


def preferences(spec):
    if spec["category"] != "channels":
        return ""
    return "；".join(
        "默认净 ROI"
        if c["type"] == "kpi_card" and c["metric"] == "net_roi"
        else "默认双轴"
        if c["type"] == "dual_axis_combo" and c["secondary"] == "net_roi"
        else ""
        for c in spec["cards"]
    )


def load(tx, ctx, key, *, lock=False):
    stmt = select(assets).filter_by(**scope(ctx), id=key)
    row = tx.execute(stmt.with_for_update() if lock else stmt).mappings().first()
    if not row or (not lock and row["status"] != "published"):
        raise ModelError("not_found", 404)
    return row


def report_for(tx, row):
    return (
        tx.execute(
            select(reports).filter_by(
                dashboard_id=row["id"], tenant_id=row["tenant_id"], workspace_id=row["workspace_id"]
            )
        )
        .mappings()
        .one()
    )


def publish(tx, ctx, command, access):
    row = load(tx, ctx, command.draft_id, lock=True)
    now = datetime.now(UTC)
    if row["created_by_user_id"] != ctx.actor_user_id or not all(
        access(b) for b in row["bindings_json"].values()
    ):
        raise ModelError("forbidden", 403)
    if row["status"] == "published":
        return row
    if (
        row["status"] != "draft"
        or row["expires_at"] <= now
        or tx.get(AgentRun, row["source_run_id"]).status != "completed"
    ):
        raise ModelError("request_conflict", 409)
    report = report_for(tx, row)
    check_hash(
        row["spec_json"], report["markdown_body"], row["bindings_json"], row["validation_receipt"]
    )
    # 展示名和归档分类可改，签发时的业务主题、规格和原始报告保持不变。
    changes = dict(status="published", published_at=now, updated_at=now, title=command.title)
    tx.execute(
        update(assets)
        .filter_by(id=row["id"])
        .values(**changes, expires_at=None, daily=command.daily, category=command.category)
    )
    tx.execute(
        update(reports)
        .filter_by(id=report["id"])
        .values(**(changes if command.save_report else {"status": "archived"}))
    )
    if command.benchmark:
        evolution.enqueue(
            tx, ctx, row["source_run_id"], preferences(row["spec_json"]), "curated_exemplar"
        )
    return load(tx, ctx, row["id"])


def aggregate(rows, metric):
    if metric in RATIOS:
        top, bottom = RATIOS[metric]
        base = aggregate(rows, bottom)
        return aggregate(rows, top) / base if base else 0.0
    return math.fsum(float(r.get(metric) or 0) for r in rows)


def project(card, rows, window) -> dict:
    left, right, offset = window
    current = [r for r in rows if not r.get("date") or left <= r["date"] <= right]
    previous = [r for r in rows if r.get("date") and left - offset <= r["date"] <= right - offset]
    value = aggregate(current, card["metric"])
    base = aggregate(previous, card["metric"])
    groups = defaultdict(list)
    series = []
    if card["type"] != "kpi_card":
        for row in current:
            groups[str(row.get(card["dimension"]) or "未分类")].append(row)
        labels = sorted(groups)
        if card["dimension"] == "date" and current and current[0].get("date"):
            labels = [str(left + timedelta(days=i)) for i in range((right - left).days + 1)]
        for label in labels:
            amount = aggregate(groups[label], card["metric"])
            item = {"label": label, "value": amount}
            if card.get("secondary"):
                item["secondary"] = aggregate(groups[label], card["secondary"])
            if card["type"] == "stacked_composition":
                item["share"] = 100 * amount / value if value else 0
            series.append(item)
        if card["type"] == "ranking_table":
            series.sort(key=lambda p: -p["value"])
    return dict(
        card,
        value=value if current else None,
        series=series,
        delta=(value - base) / abs(base) if base and current else None,
    )


def item(row, report, access, write):
    visible = all(access(v) for v in row["bindings_json"].values())
    values = {
        k: row[k]
        for k in (
            "id",
            "category",
            "title",
            "source_session_id",
            "published_at",
            "refreshed_at",
            "refresh_health",
        )
    }
    return dict(
        **values,
        summary=row["summary_json"] if visible else dict(label="受限", value=None),
        can_write=bool(write and visible),
        report_id=report["id"] if report["status"] == "published" else None,
    )


def detail(tx, row, access, write, query=None) -> dict:
    report = report_for(tx, row)
    result = item(row, report, access, write)
    spec = row["spec_json"]
    visible = {k for k, b in row["bindings_json"].items() if access(b)}
    masked = len(visible) != len(row["bindings_json"])
    days = query.days if query else spec["days"]
    filters = query.filters if query else spec["filters"]
    choices = defaultdict(set)
    records = defaultdict(list)
    key = row["id"]
    latest = tx.scalar(
        select(func.max(points.c.stat_date)).where(
            points.c.dashboard_id == key, points.c.dataset_id.in_(visible)
        )
    )
    end = (query.end if query else None) or latest or date.today()
    start = (query.start if query else None) or end - timedelta(days=days - 1)
    if not 0 <= (end - start).days < 365:
        raise ModelError("validation_failed", 422)
    offset = timedelta(days=365 if spec["comparison"] == "yoy" else (end - start).days + 1)
    for r in tx.execute(
        select(points).where(
            points.c.dashboard_id == key,
            points.c.dataset_id.in_(visible),
            points.c.stat_date.between(start - offset, end),
        )
    ).mappings():
        records[r["dataset_id"]].append(
            dict(**r["dims_json"], **r["metrics_json"], date=r["stat_date"])
        )
    for r in tx.execute(
        select(snapshots).where(
            snapshots.c.dashboard_id == key, snapshots.c.dataset_id.in_(visible)
        )
    ).mappings():
        records[r["dataset_id"]].extend(r["rows_json"])
    for rows in records.values():
        for point in rows:
            for field in dimensions(spec) - {"date"}:
                if point.get(field) is not None:
                    choices[field].add(str(point[field]))
    cards = []
    for c in spec["cards"]:
        dataset = c["dataset_id"]
        if dataset not in visible:
            cards.append(dict(c, masked=True, value=None, delta=None, series=[]))
        elif query or row["query_revision"] > 1:
            rows = [
                r for r in records[dataset] if all(str(r.get(k)) == v for k, v in filters.items())
            ]
            cards.append(project(c, rows, (start, end, offset)))
        else:
            cards.append(c)
    return dict(
        **result,
        cards=cards,
        filters={k: sorted(v) for k, v in choices.items()},
        callouts=[]
        if masked or filters or query or row["query_revision"] > 1
        else spec["callouts"],
        warnings=row["validation_warnings_json"] or [],
        excerpt="" if masked else report["excerpt"],
        daily=row["daily"],
        days=days,
    )
