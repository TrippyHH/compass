"""目录与个人配置分离。远端握手不占用数据库锁，写入时重新比较版本。"""

import logging
from datetime import UTC, datetime
from typing import NoReturn
from uuid import uuid4

from pydantic import SecretStr, ValidationError
from sqlalchemy import or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from compass_agent.models.errors import ModelError
from compass_agent.plugins.admission import run_plugin_quality_gate, safe_label
from compass_agent.plugins.entities import PluginCatalogItem as Item
from compass_agent.schemas import McpConnectionSave, PluginConnection, PluginItem, PluginReport
from compass_agent.tools.mcp.entities import McpConnection as Conn
from compass_agent.tools.mcp.repository import owner_key

logger = logging.getLogger(__name__)


def fail() -> NoReturn:
    raise ModelError("validation_failed", 422)


def check_revision(row, revision):
    if row is None:
        raise ModelError("not_found", 404)
    if row.revision != revision:
        raise ModelError("version_conflict", 409)


def visible(tenant):
    return or_(Item.visibility == "platform_public", Item.owner_tenant_id == tenant)


def reviewable(context, row):
    return context.purpose == "plugin_review" and (
        row.visibility == "platform_public"
        if context.scope.kind == "platform"
        else row.visibility == "tenant_private" and row.owner_tenant_id == context.scope.tenant_id
    )


def owned(context, row):
    return (
        context.scope.kind == "tenant"
        and row.owner_tenant_id == context.scope.tenant_id
        and row.created_by_user_id == context.actor_user_id
    )


def item_view(context, row, connection=None):
    return PluginItem(
        id=row.id,
        name=row.name,
        slug=row.slug,
        summary=row.summary,
        source=row.source,
        asset_type=row.asset_type,
        endpoint=row.endpoint,
        auth_type=row.auth_type,
        visibility=row.visibility,
        status=row.status,
        revision=row.revision,
        review_comment=row.review_comment,
        connection_id=connection,
        last_check=row.last_check_json,
        discovered_tools=row.discovered_tools_json,
        can_edit=owned(context, row) and row.status == "draft",
        can_review=reviewable(context, row),
    )


def connection_view(repo, row, available=True):
    data = dict(row.last_check_json or {})
    warning = data.pop("lastSyncWarning", None)
    return PluginConnection(
        **repo.view(row).model_dump(),
        source=row.source,
        catalog_item_id=row.catalog_item_id,
        auth_type=row.auth_type,
        loading_mode=row.loading_mode,
        check_status=row.check_status,
        last_check=PluginReport.model_validate(data) if data else None,
        last_sync_warning=warning,
        available=available,
    )


def personal(tx, repo, owner, identifier):
    row = tx.scalar(repo.query(owner).where(Conn.id == identifier))
    if not row:
        raise ModelError("not_found", 404)
    return row


def published(tx, identifier, tenant, lock=False):
    query = select(Item).where(Item.id == identifier, Item.status == "published", visible(tenant))
    item = tx.scalar(query.with_for_update() if lock else query)
    if not item:
        raise ModelError("not_found", 404)
    return item


async def save_connection(repo, owner, cmd, policy, identifier=None, *, probe=False):
    with Session(repo.engine, expire_on_commit=False) as tx:
        old = personal(tx, repo, owner, identifier) if identifier else None
        if old:
            check_revision(old, cmd.revision)
            if cmd.catalog_item_id is not None and cmd.catalog_item_id != old.catalog_item_id:
                fail()
        elif cmd.revision:
            fail()
        catalog_id = old.catalog_item_id if old else cmd.catalog_item_id
        item = published(tx, catalog_id, owner[0]) if catalog_id else None
    endpoint = cmd.endpoint or (old.endpoint if old else item.endpoint if item else None)
    name = cmd.name or (old.name if old else item.name if item else None)
    auth = cmd.auth_type or (old.auth_type if old else item.auth_type if item else "none")
    if cmd.endpoint is not None and not cmd.endpoint.strip():
        fail()
    if not endpoint or not name or not safe_label(name) or not name.strip():
        fail()
    if item and (item.endpoint, item.auth_type) != (endpoint, auth):
        fail()
    changed = not old or endpoint != old.endpoint or auth != old.auth_type
    # 地址变更必须重新输入密钥，绝不能把旧主机的凭据转交给新主机。
    token = cmd.token if auth == "bearer" and cmd.token and cmd.token.get_secret_value() else None
    if old and not changed and not token and old.token_ciphertext:
        token = SecretStr(
            repo.secrets.open(old.token_ciphertext, repo.purpose(owner, old.id))["token"]
        )
    enabled = cmd.enabled if cmd.enabled is not None else (old.enabled if old else True)
    if changed or cmd.token or probe or (old and old.check_status != "passed" and enabled):
        report = await run_plugin_quality_gate(endpoint, auth, token, policy)
        data = report.model_dump(mode="json", by_alias=True)
        status = "passed" if report.passed else "failed"
        enabled = enabled and report.passed
    else:
        assert old
        data = old.last_check_json
        status = old.check_status

    def value(key, default):
        arg = getattr(cmd, key)
        if arg is not None:
            return arg
        if old:
            return old.tools[key] if key in old.tools else getattr(old, key)
        return default

    try:
        command = McpConnectionSave(
            name=name,
            endpoint=endpoint,
            revision=cmd.revision,
            required=value("required", False),
            max_inflight=value("max_inflight", 1),
            selected_tools=value("selected_tools", "all"),
            tool_policies=value("tool_policies", []),
        )
    except ValidationError:
        fail()
    if (
        data
        and status == "passed"
        and (cmd.selected_tools is not None or cmd.tool_policies is not None)
    ):
        found = {t["name"] for t in data["tools"]}
        if (command.selected_tools != "all" and not set(command.selected_tools) <= found) or any(
            t.name not in found for t in command.tool_policies
        ):
            fail()
    try:
        with Session(repo.engine) as tx, tx.begin():
            tx.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": "mcp-owner:" + ":".join(map(str, owner))},
            )
            if item:
                check_revision(published(tx, item.id, owner[0], True), item.revision)
            rows = list(tx.scalars(repo.query(owner).with_for_update()))
            if old:
                row = next((r for r in rows if r.id == old.id), None)
                check_revision(row, cmd.revision)
                assert row
            else:
                if len(rows) >= 8 or (
                    catalog_id and any(r.catalog_item_id == catalog_id for r in rows)
                ):
                    fail()
                row = Conn(
                    id=uuid4(),
                    tenant_id=owner[0],
                    workspace_id=owner[1],
                    actor_user_id=owner[2],
                    revision=0,
                    source="catalog" if catalog_id else "custom",
                    catalog_item_id=catalog_id,
                    transport="streamable_http",
                    token_ciphertext="",
                )
                tx.add(row)
            if changed or (cmd.token and cmd.token.get_secret_value()):
                row.token_ciphertext = (
                    repo.secrets.seal(
                        repo.purpose(owner, row.id), {"token": token.get_secret_value()}
                    )
                    if token and status == "passed"
                    else ""
                )
            row.name, row.endpoint, row.auth_type = name, endpoint, auth
            row.loading_mode = value("loading_mode", "deferred")
            row.check_status, row.last_check_json, row.enabled = status, data, enabled
            row.required, row.max_inflight = command.required, command.max_inflight
            row.tools = {
                "selected_tools": command.selected_tools,
                "tool_policies": [p.model_dump() for p in command.tool_policies],
            }
            row.revision += 1
            tx.flush()
            logger.info("plugins.connection.mutation id=%s check_status=%s", row.id, status)
            return connection_view(repo, row)
    except IntegrityError:
        raise ModelError("alias_conflict", 409) from None


def save_draft(context, repo, cmd, identifier=None):
    owner = owner_key(context)
    try:
        with Session(repo.engine) as tx, tx.begin():
            now = datetime.now(UTC)
            if identifier:
                row = tx.get(Item, identifier, with_for_update=True)
                if not row or not owned(context, row) or row.status != "draft":
                    raise ModelError("not_found", 404)
                check_revision(row, cmd.revision)
            else:
                if cmd.revision:
                    fail()
                row = Item(
                    id=uuid4(),
                    created_by_user_id=owner[2],
                    owner_tenant_id=owner[0],
                    created_at=now,
                    source="submitted",
                    status="draft",
                    revision=0,
                    visibility="tenant_private",
                    auth_type="none",
                )
            if cmd.connection_id:
                conn = personal(tx, repo, owner, cmd.connection_id)
                if conn.source != "custom" or conn.check_status != "passed":
                    fail()
                row.endpoint, row.auth_type, row.name = conn.endpoint, conn.auth_type, conn.name
                row.summary = f"远程工具 · {conn.name}"
                row.slug = "mcp_" + conn.id.hex[:12]
            for key in ("name", "slug", "endpoint", "auth_type", "visibility", "summary"):
                if getattr(cmd, key) is not None:
                    setattr(row, key, getattr(cmd, key))
            if not (
                row.name
                and 2 <= len(row.name.strip()) <= 80
                and safe_label(row.name)
                and row.slug
                and row.endpoint
                and row.summary
                and safe_label(row.summary)
            ):
                fail()
            row.updated_at = now
            row.revision += 1
            row.last_check_json = None
            row.discovered_tools_json = []
            tx.add(row)
            tx.flush()
            return item_view(context, row)
    except IntegrityError:
        raise ModelError("alias_conflict", 409) from None


async def transition(context, repo, identifier, cmd, action, policy):
    def validate(row):
        if not row:
            raise ModelError("not_found", 404)
        if not (owned(context, row) if action in ("check", "submit") else reviewable(context, row)):
            raise ModelError("forbidden", 403)
        check_revision(row, cmd.revision)
        if action not in paths or row.status != paths[action][0]:
            fail()
        if action in ("approve", "submit") and not (row.last_check_json or {}).get("passed"):
            fail()

    paths = {
        "check": ("draft", "draft"),
        "submit": ("draft", "pending_review"),
        "approve": ("pending_review", "published"),
        "reject": ("pending_review", "draft"),
        "disable": ("published", "disabled"),
        "restore": ("disabled", "published"),
    }
    report = None
    if action == "check":
        with Session(repo.engine) as tx:
            draft = tx.get(Item, identifier)
            validate(draft)
            assert draft
            endpoint, auth = draft.endpoint, draft.auth_type
        report = await run_plugin_quality_gate(
            endpoint, auth, cmd.token, policy, allow_deferred_auth=True
        )
    with Session(repo.engine) as tx, tx.begin():
        row = tx.get(Item, identifier, with_for_update=True)
        validate(row)
        assert row
        if action == "check":
            assert report
            checked = report.model_dump(mode="json", by_alias=True)
            row.last_check_json = checked
            row.discovered_tools_json = checked["tools"]
        if action in ("approve", "reject", "disable", "restore"):
            row.review_comment = cmd.comment
            row.reviewed_by_user_id = context.actor_user_id
        row.status = paths[action][1]
        row.updated_at = datetime.now(UTC)
        row.revision += 1
        logger.info("plugins.catalog.transition id=%s", row.id)
        return item_view(context, row)
