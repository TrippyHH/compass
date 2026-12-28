"""真实握手、数据库隔离、目录流转与在途下架。仅使用临时测试凭据。"""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.api import plugins as api
from compass_agent.models.errors import ModelError
from compass_agent.schemas import (
    McpConnectionDelete,
    PlatformScope,
    PluginDraft,
    PluginOperation,
    PluginProbe,
)
from compass_agent.schemas import (
    PluginConnectionInput as Input,
)
from compass_agent.tools.contracts import ToolRejected
from compass_agent.tools.mcp.client import EndpointPolicy
from compass_agent.tools.mcp.entities import McpConnection
from compass_agent.tools.mcp.repository import McpRepository, owner_key
from compass_agent.tools.mcp.service import McpRun
from sqlalchemy.orm import Session

from tests.test_database_tools_integration import targets as targets
from tests.test_generic_database_integration import data_source as data_source
from tests.test_l28_runtime_integration import PLUGINS as A
from tests.test_l28_runtime_integration import connect, endpoint
from tests.test_mcp_tools import catalog_server

B = A.model_copy(update={"actor_user_id": uuid4()})
OTHER = B.model_copy(update={"scope": A.scope.model_copy(update={"tenant_id": uuid4()})})
ADMIN = A.model_copy(update={"purpose": "plugin_review"})
PLATFORM = ADMIN.model_copy(update={"scope": PlatformScope(kind="platform")})


def op(item, **kw):
    return PluginOperation(revision=item.revision, **kw)


def test_isolated_encrypted_personal_connections_and_quality(data_source):
    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    def ciphertext(c):
        with Session(engine) as tx:
            row = tx.get(McpConnection, c.id)
            assert row
            return row.token_ciphertext

    async def scenario():
        async with endpoint() as server:
            port, secret = server
            url = f"http://127.0.0.1:{port}/mcp"
            probe = PluginProbe.model_validate(dict(endpoint=url, authType="bearer", token=secret))
            assert (await api.probe(A, repo, probe)).passed
            assert not api.connections(A, repo).items
            bad = await api.create_connection(
                A,
                repo,
                Input.model_validate(
                    dict(name="无效", endpoint=url, authType="bearer", token="invalid")
                ),
            )
            assert not bad.enabled and bad.check_status == "failed" and not ciphertext(bad)
            c = await connect(repo, server)
            encrypted = ciphertext(c)
            assert encrypted and secret not in encrypted
            assert secret not in api.connections(A, repo).model_dump_json()
            assert [config.id for config in repo.load(owner_key(A))] == [c.id]
            for viewer in [
                B,
                OTHER,
                A.model_copy(
                    update={"scope": A.scope.model_copy(update={"workspace_id": uuid4()})}
                ),
            ]:
                assert not api.connections(viewer, repo).items
                with pytest.raises(ModelError) as err:
                    await api.update_connection(
                        c.id, viewer, repo, Input(revision=c.revision, enabled=False)
                    )
                assert err.value.status == 404
                with pytest.raises(ModelError):
                    await api.probe(viewer, repo, PluginProbe(connection_id=c.id))
                with pytest.raises(ModelError):
                    repo.load(owner_key(viewer), c.id)
            old = c
            c = await api.update_connection(
                c.id,
                A,
                repo,
                Input.model_validate(
                    dict(revision=c.revision, name="改名", token="", loadingMode="auto")
                ),
            )
            assert c.has_token and ciphertext(c) == encrypted and c.loading_mode == "auto"
            with pytest.raises(ModelError) as err:
                await api.update_connection(
                    c.id, A, repo, Input(revision=old.revision, enabled=False)
                )
            assert err.value.status == 409
            repo.warn_drift(repo.load(owner_key(A))[0], ["changed"])
            assert any(item.last_sync_warning for item in api.connections(A, repo).items)
            assert (await api.probe(A, repo, PluginProbe(connection_id=c.id))).passed
            c = next(item for item in api.connections(A, repo).items if item.id == c.id)
            assert not c.last_sync_warning
            c = await api.update_connection(
                c.id,
                A,
                repo,
                Input(revision=c.revision, endpoint="http://127.0.0.1:1/mcp", auth_type="none"),
            )
            assert not c.enabled and not c.has_token and c.check_status == "failed"
            assert not repo.load(owner_key(A))
            api.delete_connection(c.id, A, repo, McpConnectionDelete(revision=c.revision))
        async with catalog_server("schema") as fixture:
            url = fixture[0]
            invalid = await api.create_connection(A, repo, Input(name="不合法", endpoint=url))
            assert not invalid.enabled and invalid.check_status == "failed"
            draft = api.create_draft(
                A,
                repo,
                PluginDraft(name="失败样本", slug="invalid", summary="质检拒绝测试", endpoint=url),
            )
            draft = await api.check_item(draft.id, A, repo, op(draft))
            assert draft.last_check and not draft.last_check.passed
            with pytest.raises(ModelError):
                await api.submit_item(draft.id, A, repo, op(draft))

    asyncio.run(scenario())


def test_marketplace_revision_visibility_and_live_disable(data_source, monkeypatch):
    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    async def scenario():
        async with endpoint() as server:
            c = await connect(repo, server)
            item = api.create_draft(A, repo, PluginDraft(connection_id=c.id))
            assert (
                item.name == c.name
                and item.endpoint == c.endpoint
                and server[1] not in item.model_dump_json()
            )
            assert not api.catalog(B, repo).items
            item = await api.check_item(item.id, A, repo, op(item))
            assert item.last_check and item.last_check.probe_status == "auth_probe_skipped"
            item = await api.submit_item(item.id, A, repo, op(item))
            with pytest.raises(ModelError):
                await api.review_item(item.id, B, repo, op(item, action="approve"))
            item = await api.review_item(
                item.id, ADMIN, repo, op(item, action="reject", comment="补充说明")
            )
            assert item.status == "draft"
            item = api.update_draft(
                item.id, A, repo, PluginDraft(revision=item.revision, summary="内部经营活动查询")
            )
            assert not item.last_check
            item = await api.check_item(
                item.id,
                A,
                repo,
                PluginOperation.model_validate(dict(revision=item.revision, token=server[1])),
            )
            item = await api.submit_item(item.id, A, repo, op(item))
            approve = op(item, action="approve")
            item = await api.review_item(item.id, ADMIN, repo, approve)
            with pytest.raises(ModelError) as err:
                await api.review_item(item.id, ADMIN, repo, approve)
            assert err.value.status == 409
            assert not api.marketplace(OTHER, repo).items
            assert api.marketplace(B, repo).items[0].id == item.id
            direct = Input.model_validate(dict(catalogItemId=item.id, token=server[1]))
            foreign = await api.create_connection(B, repo, direct)
            assert foreign.enabled
            owner = owner_key(B)
            run = await McpRun(repo, EndpointPolicy(""), owner).open()
            try:
                entry = run.entries[0]
                check = entry.revalidate
                assert check
                from typing import Any

                ctx: Any = SimpleNamespace(owner=owner, require_running=lambda: None)
                await check(ctx)
                item = await api.disable_item(item.id, ADMIN, repo, op(item))
                assert not repo.load(owner) and not repo.load_enabled_modes(owner)
                assert (
                    not api.marketplace(B, repo).items
                    and not api.connections(B, repo).items[0].available
                )
                with pytest.raises(ToolRejected):
                    await check(ctx)
                with pytest.raises(ModelError):
                    await api.create_connection(A, repo, direct)
                item = await api.review_item(item.id, ADMIN, repo, op(item, action="restore"))
                assert repo.current(run.sessions[foreign.id].config)
                # 在远端调用发出后下架。用事件控制时序，避免依赖固定等待时间。
                issued = asyncio.Event()

                async def blocked(*args):
                    issued.set()
                    await asyncio.Event().wait()

                monkeypatch.setattr(run.sessions[foreign.id], "call", blocked)
                ctx.control = SimpleNamespace(remaining=8)
                ctx.call_id = "disable_during_call"
                assert entry.binding
                future = asyncio.create_task(run.execute(entry.binding, {}, ctx))
                await asyncio.wait_for(issued.wait(), 3)
                await api.disable_item(item.id, ADMIN, repo, op(item))
                rejected = await asyncio.wait_for(future, 3)
                assert rejected.reason_code == "tool_config_changed" and not rejected.payload
            finally:
                await run.close()
            public = api.create_draft(
                A,
                repo,
                PluginDraft(connection_id=c.id, slug="public_demo", visibility="platform_public"),
            )
            public = await api.check_item(public.id, A, repo, op(public))
            public = await api.submit_item(public.id, A, repo, op(public))
            with pytest.raises(ModelError):
                await api.review_item(public.id, ADMIN, repo, op(public, action="approve"))
            await api.review_item(public.id, PLATFORM, repo, op(public, action="approve"))
            assert api.marketplace(OTHER, repo).items[0].id == public.id

    asyncio.run(scenario())
