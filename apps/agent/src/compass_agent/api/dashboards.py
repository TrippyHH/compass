"""工作区看板与归档查询。调用者必须经过受信 BFF 和当前权限回查。"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent import schemas as dto
from compass_agent.api.models import Context
from compass_agent.api.sessions import Runtime
from compass_agent.dashboards import assets as service
from compass_agent.dashboards import evolution
from compass_agent.dashboards.refresh import refresh
from compass_agent.dashboards.tables import assets, jobs, reports
from compass_agent.models.errors import ModelError
from compass_agent.promptops.catalog import bundled, canonical_hash, digest_text

router = APIRouter(prefix="/v1", tags=["dashboards"])


async def grants(context: Context, runtime: Runtime, response: Response):
    if context.scope.kind != "tenant" or context.purpose != "asset_read":
        raise ModelError("forbidden", 403)
    response.headers["Cache-Control"] = "private, no-store"
    return await runtime.access.capabilities(context)


Grants = Annotated[dict, Depends(grants)]


def require(g, *keys):
    if not all(g.get(k) for k in keys):
        raise ModelError("forbidden", 403)


def access(runtime, ctx, g, *, verify_source=True):
    from compass_agent.context_runtime.source_access import allows

    links = service.source_map(runtime.store, ctx)
    verified = {}

    def allowed(binding):
        if not service.permitted(ctx, links, binding, g):
            return False
        if not verify_source:
            return True
        # 打开资产时复核业务库的列权限与行级授权，同一次请求内的重复引用只查一次。
        reference = binding["reference"]
        key = canonical_hash(reference)
        if key not in verified:
            verified[key] = allows(runtime.store, ctx, [reference])
        return verified[key]

    return links, allowed


@router.get("/dashboards", response_model=dto.DashboardList)
def listing(
    runtime: Runtime, context: Context, g: Grants, category: dto.DashboardCategory | None = None
):
    require(g, "boards")
    _, allowed = access(runtime, context, g)
    query = select(assets).filter_by(**service.scope(context), status="published")
    if category:
        query = query.filter_by(category=category)
    with Session(runtime.store.engine) as tx:
        items = [
            service.item(row, service.report_for(tx, row), allowed, g["asset_write"])
            for row in tx.execute(query.order_by(assets.c.published_at.desc())).mappings()
        ]
        return dict(items=items, can_write=g["asset_write"])


@router.get("/dashboards/drafts", response_model=dto.DashboardDrafts)
def drafts(run_id: UUID, runtime: Runtime, context: Context, g: Grants):
    require(g, "boards", "analysis")
    _, allowed = access(runtime, context, g)
    with Session(runtime.store.engine) as tx:
        query = (
            select(assets)
            .filter_by(
                **service.scope(context),
                created_by_user_id=context.actor_user_id,
                source_run_id=run_id,
                status="draft",
            )
            .where(assets.c.expires_at > datetime.now(UTC))
        )
        from compass_agent.runtime.entities import AgentRun

        # 终态之前的中间草稿仅供本轮自愈。展示前重新核对服务端正文和绑定摘要。
        records = tx.execute(
            query.join(AgentRun, AgentRun.id == assets.c.source_run_id).where(
                AgentRun.status == "completed"
            )
        ).mappings()
        items = []
        for r in records:
            service.check_hash(
                r["spec_json"],
                service.report_for(tx, r)["markdown_body"],
                r["bindings_json"],
                r["validation_receipt"],
            )
            items.append(service.detail(tx, r, allowed, g["asset_write"]))
        status = tx.scalar(
            select(jobs.c.status)
            .filter_by(
                **service.scope(context), source_run_id=run_id, actor_user_id=context.actor_user_id
            )
            .where(jobs.c.signal_source != "admin_rollback")
            .order_by(jobs.c.created_at.desc())
            .limit(1)
        )
        return dict(items=items, can_write=g["asset_write"], evolution=status)


@router.post("/dashboards/publish", response_model=dto.DashboardDetail)
def publish(body: dto.DashboardPublish, runtime: Runtime, context: Context, g: Grants):
    require(g, "boards", "analysis", "asset_write")
    if body.save_report:
        require(g, "reports")
    _, allowed = access(runtime, context, g)
    with Session(runtime.store.engine) as tx, tx.begin():
        row = service.publish(tx, context, body, allowed)
        return service.detail(tx, row, allowed, True)


@router.get("/dashboards/{key}", response_model=dto.DashboardDetail)
def board(key: UUID, runtime: Runtime, context: Context, g: Grants):
    return query_board(key, runtime, context, g, None)


@router.post("/dashboards/{key}/query", response_model=dto.DashboardDetail)
def query_board(
    key: UUID, runtime: Runtime, context: Context, g: Grants, body: dto.DashboardQuery | None
):
    require(g, "boards")
    # 日期与维度联动仅使用主库预计算和当前绑定，不触发业务库查询。
    _, allowed = access(runtime, context, g, verify_source=body is None)
    with Session(runtime.store.engine) as tx:
        return service.detail(tx, service.load(tx, context, key), allowed, g["asset_write"], body)


@router.post("/dashboards/{key}/refresh", response_model=dto.DashboardDetail)
def refresh_board(
    key: UUID, runtime: Runtime, context: Context, g: Grants, body: dto.DashboardQuery | None = None
):
    require(g, "boards", "analysis", "asset_write")
    links, allowed = access(runtime, context, g)
    with Session(runtime.store.engine) as tx, tx.begin():
        row = service.load(tx, context, key, lock=True)
        if row["status"] != "published":
            raise ModelError("not_found", 404)
        dates = (body.start, body.end) if body and body.start and body.end else None
        current = refresh(runtime.store, tx, context, row, links, allowed, dates)
        result = service.detail(tx, current, allowed, True)
    if current["refresh_health"] == "refresh_failed":
        raise ModelError("unavailable", 503)
    return result


def entry(row, report, kind, masked):
    title = (
        row["title"] + {"reports": " · 复盘报告", "charts": " · 图表", "data": " · 数据结果"}[kind]
    )
    return dict(
        id=report["id"] if kind == "reports" else row["id"],
        dashboard_id=row["id"],
        kind=kind,
        title=title,
        category=row["category"],
        published_at=row["published_at"],
        source_session_id=row["source_session_id"],
        excerpt="" if masked or kind != "reports" else report["excerpt"],
    )


@router.get("/reports", response_model=dto.ReportList)
def archive(
    runtime: Runtime,
    context: Context,
    g: Grants,
    kind: Literal["all", "reports", "charts", "data"] = "all",
    q: str = Query("", max_length=160),
    page: int = Query(1, ge=1),
    category: dto.DashboardCategory | None = None,
):
    require(g, "reports")
    _, allowed = access(runtime, context, g)
    query = select(assets).filter_by(**service.scope(context), status="published")
    if category:
        query = query.filter_by(category=category)
    records = []
    with Session(runtime.store.engine) as tx:
        for row in tx.execute(query.order_by(assets.c.published_at.desc())).mappings():
            report = service.report_for(tx, row)
            masked = not all(allowed(b) for b in row["bindings_json"].values())
            for view in ("reports", "charts", "data"):
                if kind not in ("all", view) or (
                    view == "reports" and report["status"] != "published"
                ):
                    continue
                item = entry(row, report, view, masked)
                if q.casefold() in (item["title"] + " " + item["excerpt"]).casefold():
                    records.append(item)
    return dict(items=records[(page - 1) * 20 : page * 20], total=len(records))


@router.get("/reports/{key}", response_model=dto.ReportDetail)
def read_report(
    key: UUID,
    runtime: Runtime,
    context: Context,
    g: Grants,
    kind: Literal["reports", "charts", "data"] = "reports",
):
    require(g, "reports")
    _, allowed = access(runtime, context, g)
    with Session(runtime.store.engine) as tx:
        dashboard = (
            tx.scalar(
                select(reports.c.dashboard_id).filter_by(
                    **service.scope(context), id=key, status="published"
                )
            )
            if kind == "reports"
            else key
        )
        row = service.load(tx, context, dashboard)
        report = service.report_for(tx, row)
        masked = not all(allowed(b) for b in row["bindings_json"].values())
        detail = service.detail(tx, row, allowed, False)
        return dict(
            **entry(row, report, kind, masked),
            masked=masked,
            cards=detail["cards"],
            markdown_body=report["markdown_body"] if kind == "reports" and not masked else "",
        )


ROOT = "/skills/executive_dashboard_and_report"


@router.get(ROOT + "/scripts")
def scripts(g: Grants):
    require(g, "plugins")
    prefix = "skills/" + evolution.SKILL + "/scripts/"
    return {
        "items": [
            dict(name=k[len(prefix) :], sha256=digest_text(v), source=v)
            for k, v in bundled().items()
            if k.startswith(prefix)
        ]
    }


def governance(tx, context) -> dict:
    return dict(**evolution.view(tx, context), history=evolution.history(tx, context))


@router.get(ROOT + "/learned")
def learned(runtime: Runtime, context: Context, g: Grants):
    require(g, "plugins")
    with Session(runtime.store.engine) as tx:
        return governance(tx, context)


@router.put(ROOT + "/learned")
def edit(body: dto.LearnedEdit, runtime: Runtime, context: Context, g: Grants):
    require(g, "plugins", "skill_admin")
    with Session(runtime.store.engine) as tx, tx.begin():
        evolution.lock(tx, context)
        files = evolution.view(tx, context)["files"]
        if not any(
            f["file_key"] == body.file_key and f["version_no"] == body.expected_version
            for f in files
        ):
            raise ModelError("request_conflict", 409)
        try:
            evolution.save(tx, context, body.file_key, body.content, "admin_edit")
        except ValueError:
            raise ModelError("validation_failed", 422) from None
        return governance(tx, context)


@router.post(ROOT + "/learned/rollback")
def rollback(body: dto.LearnedRollback, runtime: Runtime, context: Context, g: Grants):
    require(g, "plugins", "skill_admin")
    with Session(runtime.store.engine) as tx, tx.begin():
        try:
            evolution.rollback(tx, context, body.file_key, body.version_no)
        except ValueError:
            raise ModelError("not_found", 404) from None
        return governance(tx, context)
