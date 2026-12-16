"""第 21 课 15 个 Agent HTTP 端点契约、鉴权、大小边界与看板撤权集成测试。"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

from compass_agent import main as app_main
from compass_agent.context_runtime.source_access import SourceAccessChecker
from compass_agent.database import Base
from compass_agent.promptops.catalog import bundled_files
from compass_agent.promptops.entities import PromptHead
from compass_agent.runtime.entities import (
    AgentArtifact,
    AgentAttempt,
    AgentRun,
    AgentSession,
    AgentStep,
)
from compass_agent.runtime.store import RuntimeStore
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

TOKEN = "test-promptops-token"
ADMIN_ID = UUID("11111111-1111-4111-8111-111111111111")
TENANT_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
WORKSPACE_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def _headers(context: dict) -> dict[str, str]:
    encoded = (
        base64.urlsafe_b64encode(json.dumps(context).encode("utf-8")).decode("ascii").rstrip("=")
    )
    return {"Authorization": f"Bearer {TOKEN}", "X-Compass-Context": encoded}


def _platform_headers(purpose: str = "promptops_manage") -> dict[str, str]:
    return _headers(
        {"actor_user_id": str(ADMIN_ID), "scope": {"kind": "platform"}, "purpose": purpose}
    )


def _tenant_headers(purpose: str = "chat", *, tenant_id: UUID = TENANT_ID) -> dict[str, str]:
    return _headers(
        {
            "actor_user_id": str(ADMIN_ID),
            "scope": {
                "kind": "tenant",
                "tenant_id": str(tenant_id),
                "workspace_id": str(WORKSPACE_ID),
            },
            "purpose": purpose,
        }
    )


def test_all_15_promptops_starter_and_dashboard_endpoints(tmp_path: Path, monkeypatch):
    engine = create_engine(
        f"sqlite+pysqlite:///{tmp_path / 'api.sqlite'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as tx:
        tx.add(PromptHead(id=1, generation=None, last_snapshot_no=0))
        tx.commit()

    monkeypatch.setenv("COMPASS_AGENT_SERVICE_TOKEN", TOKEN)
    from compass_agent.settings import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr("compass_agent.api.promptops.get_engine", lambda: engine)
    monkeypatch.setattr("compass_agent.api.prompt_starters.get_engine", lambda: engine)

    # 挂载精简测试用 durable_runtime 供 /artifacts/{id}/dashboard 验证来源撤权
    from cryptography.fernet import Fernet

    store = RuntimeStore(engine, Fernet.generate_key().decode())
    store.source_access = SourceAccessChecker(engine)

    class _AllowAccess:
        async def check(self, _ctx, **_kw):
            return None

    app_main.app.state.durable_runtime = SimpleNamespace(store=store, access=_AllowAccess())
    client = TestClient(app_main.app)

    try:
        # 1. 权限边界：非 promptops_manage 目的或 tenant 范围访问管理端 -> 403
        assert client.get("/v1/promptops/tree", headers=_tenant_headers("chat")).status_code == 403
        assert (
            client.get("/v1/promptops/tree", headers=_platform_headers("manage")).status_code == 403
        )
        assert client.get("/v1/promptops/tree").status_code == 401

        # 2. 首发前查询树 & 启动卡片 Fail-Closed（503 prompt_baseline_missing）
        tree0 = client.get("/v1/promptops/tree", headers=_platform_headers())
        assert tree0.status_code == 200 and tree0.json()["hasBaseline"] is False
        assert client.get("/v1/prompt-starters", headers=_tenant_headers("chat")).status_code == 503

        # 3. 随包导入预览 + 提交导入
        imp_prev = client.post(
            "/v1/promptops/import-preview",
            headers=_platform_headers(),
            json={"includeConflictBodies": True},
        )
        package = bundled_files()
        assert {"tools/search_documents.json", "tools/read_document.json"} <= package.keys()
        assert imp_prev.status_code == 200 and imp_prev.json()["total"] == len(package)
        imp_req_id = str(uuid4())
        imp_res = client.post(
            "/v1/promptops/import",
            headers=_platform_headers(),
            json={
                "packageDigest": imp_prev.json()["packageDigest"],
                "choices": [],
                "requestId": imp_req_id,
            },
        )
        assert imp_res.status_code == 200 and imp_res.json()["adopted"] == len(package)

        # 4. 通过 /commands 按 request_id 查回执
        cmd_res = client.get(
            f"/v1/promptops/commands?request_id={imp_req_id}", headers=_platform_headers()
        )
        assert cmd_res.status_code == 200 and cmd_res.json()["action"] == "import"

        # 5. 整体首发预览 + 提交 -> 生成 S001
        rel_prev = client.post(
            "/v1/promptops/release-preview",
            headers=_platform_headers(),
            json={"kind": "all"},
        )
        assert rel_prev.status_code == 200 and rel_prev.json()["canCommit"] is True
        rel_res = client.post(
            "/v1/promptops/releases",
            headers=_platform_headers(),
            json={
                "target": {"kind": "all"},
                "confirmationHash": rel_prev.json()["confirmationHash"],
                "note": "API 首发 S001",
                "requestId": str(uuid4()),
            },
        )
        assert rel_res.status_code == 200 and rel_res.json()["snapshotNo"] == 1

        # 6. 启动卡片投影（chat & test 双白名单）
        chat_cards = client.get("/v1/prompt-starters", headers=_tenant_headers("chat"))
        assert chat_cards.status_code == 200 and chat_cards.json()["generation"] == 1
        test_cards = client.get("/v1/prompt-starters", headers=_platform_headers("test"))
        assert test_cards.status_code == 200 and len(test_cards.json()["presets"]) == 4

        # 7. 读取单文件详情、试填变量预览、保存草稿、查询历史与快照清单
        fin_path = "tasks/business_report/scenes/weekly/finance.md"
        file_res = client.get(f"/v1/promptops/file?path={fin_path}", headers=_platform_headers())
        assert file_res.status_code == 200
        fdetail = file_res.json()

        render_res = client.post(
            "/v1/promptops/render-preview",
            headers=_platform_headers(),
            json={"path": fin_path, "variables": {"period": "2025-11-17 至 11-23", "unit": "元"}},
        )
        assert render_res.status_code == 200 and render_res.json()["valid"] is True

        # 工具 Schema 篡改在保存草稿时即返回 422
        tool_file = client.get(
            "/v1/promptops/file?path=tools/create_workflow.json", headers=_platform_headers()
        ).json()
        bad_tool = json.loads(tool_file["body"])
        bad_tool["name"] = "tampered"
        bad_draft = client.post(
            "/v1/promptops/file-draft",
            headers=_platform_headers(),
            json={
                "path": "tools/create_workflow.json",
                "body": json.dumps(bad_tool),
                "expectedEditRev": tool_file["editRev"],
                "baseEpoch": tool_file["activeEpoch"],
                "requestId": str(uuid4()),
            },
        )
        assert bad_draft.status_code == 422
        assert bad_draft.json()["error"]["code"] == "tool_schema_immutable"

        # 正常保存草稿 + 从历史恢复草稿 + 查历史与快照
        save_res = client.post(
            "/v1/promptops/file-draft",
            headers=_platform_headers(),
            json={
                "path": fin_path,
                "body": fdetail["body"] + "\n修订 {{period}} {{unit}}\n",
                "expectedEditRev": fdetail["editRev"],
                "baseEpoch": fdetail["activeEpoch"],
                "requestId": str(uuid4()),
            },
        )
        assert save_res.status_code == 200

        dfv_res = client.post(
            "/v1/promptops/draft-from-version",
            headers=_platform_headers(),
            json={
                "path": fin_path,
                "version": 1,
                "expectedEditRev": save_res.json()["editRev"],
                "baseEpoch": fdetail["activeEpoch"],
                "requestId": str(uuid4()),
            },
        )
        assert dfv_res.status_code == 200 and dfv_res.json()["sourceVersion"] == 1

        hist_res = client.get(f"/v1/promptops/history?path={fin_path}", headers=_platform_headers())
        assert hist_res.status_code == 200 and len(hist_res.json()["items"]) == 1

        snaps_res = client.get("/v1/promptops/snapshots", headers=_platform_headers())
        assert snaps_res.status_code == 200 and snaps_res.json()["items"][0]["label"] == "S001"
        snap_res = client.get("/v1/promptops/snapshot?snapshot_no=1", headers=_platform_headers())
        assert snap_res.status_code == 200 and snap_res.json()["total"] == len(package)

        # 8. 看板产物重开端点（有效权限返回 DashboardDocumentV1，失权返回 403）
        now_ts = datetime.now(UTC)
        sid, rid, step_id, att_id, art_ok, art_revoked = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        dash_bytes = json.dumps(
            {
                "schemaVersion": "1",
                "title": "POS 看板",
                "scopeLabel": "源山总部",
                "asOf": "2025-11-23",
                "widgets": [{"id": "w1", "kind": "metric", "title": "实付", "value": 14108.89}],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        with Session(engine) as tx:
            tx.add(
                AgentSession(
                    id=sid,
                    tenant_id=TENANT_ID,
                    workspace_id=WORKSPACE_ID,
                    owner_user_id=ADMIN_ID,
                    title="dash",
                    created_at=now_ts,
                    updated_at=now_ts,
                )
            )
            tx.add(
                AgentRun(
                    id=rid,
                    session_id=sid,
                    request_id=uuid4(),
                    ordinal=1,
                    status="completed",
                    config_snapshot={},
                    public_view={},
                    created_at=now_ts,
                    finished_at=now_ts,
                )
            )
            tx.add(
                AgentStep(
                    id=step_id,
                    run_id=rid,
                    node_key="root/model:1",
                    kind="model",
                    ordinal=1,
                    status="completed",
                    definition_snapshot={},
                    input_sha256="0" * 64,
                    accepted_attempt_id=att_id,
                    created_at=now_ts,
                )
            )
            tx.add(
                AgentAttempt(
                    id=att_id,
                    run_id=rid,
                    step_id=step_id,
                    number=1,
                    execution_epoch=uuid4(),
                    status="completed",
                    input_content=b"x",
                    receipt={},
                    budget_receipt={},
                    created_at=now_ts,
                )
            )
            tx.add(
                AgentArtifact(
                    id=art_ok,
                    run_id=rid,
                    attempt_id=att_id,
                    tool_call_id="delivery:dashboard",
                    name="pos-dashboard.json",
                    media_type="application/json",
                    size_bytes=len(dash_bytes),
                    sha256=sha256(dash_bytes).hexdigest(),
                    scope={
                        "sourceRefs": [],
                        "origin": "model_delivery",
                        "documentKind": "dashboard",
                    },
                    content=dash_bytes,
                    created_at=now_ts,
                )
            )
            tx.add(
                AgentArtifact(
                    id=art_revoked,
                    run_id=rid,
                    attempt_id=att_id,
                    tool_call_id="delivery:dashboard-2",
                    name="revoked.json",
                    media_type="application/json",
                    size_bytes=len(dash_bytes),
                    sha256=sha256(dash_bytes).hexdigest(),
                    scope={
                        "sourceRefs": [
                            {
                                "tenantId": str(TENANT_ID),
                                "workspaceId": str(WORKSPACE_ID),
                                "binding": str(WORKSPACE_ID),
                                "revision": "1",
                                "kind": "ephemeral",
                            }
                        ]
                    },
                    content=dash_bytes,
                    created_at=now_ts,
                )
            )
            tx.commit()

        dash_ok = client.get(
            f"/v1/analysis/runs/{rid}/artifacts/{art_ok}/dashboard",
            headers=_tenant_headers("chat"),
        )
        assert dash_ok.status_code == 200 and dash_ok.json()["title"] == "POS 看板"

        dash_denied = client.get(
            f"/v1/analysis/runs/{rid}/artifacts/{art_revoked}/dashboard",
            headers=_tenant_headers("chat"),
        )
        assert (
            dash_denied.status_code == 403
            and dash_denied.json()["error"]["code"] == "source_access_denied"
        )
    finally:
        app_main.app.state.durable_runtime = None
        get_settings.cache_clear()
        engine.dispose()
