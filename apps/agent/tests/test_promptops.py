"""Verify publication, read isolation and import/edit races through the actual Agent routes."""

import base64
from typing import Literal
from uuid import uuid4

import pytest
from compass_agent.api import promptops
from compass_agent.database import Base
from compass_agent.main import app
from compass_agent.promptops import catalog, starter_catalog
from compass_agent.promptops.entities import PROMPT_TABLES, PromptHead
from compass_agent.promptops.errors import PromptError
from compass_agent.promptops.reader import PromptReader
from compass_agent.schemas import PlatformScope, TrustedContext
from compass_agent.settings import get_settings
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from .test_models import CHAT

FINANCE = "tasks/business_report/scenes/weekly/finance.md"
REPORT = "tasks/business_report/scenes/weekly/report.md"


def headers(actor, purpose: Literal["promptops_manage", "manage"] = "promptops_manage"):
    context = TrustedContext(
        actor_user_id=actor, purpose=purpose, scope=PlatformScope(kind="platform")
    )
    encoded = base64.urlsafe_b64encode(context.model_dump_json().encode()).decode()
    return {"Authorization": "Bearer promptops-test-credential", "X-Compass-Context": encoded}


@pytest.fixture
def system(monkeypatch):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    tables = [Base.metadata.tables[name] for name in PROMPT_TABLES]
    Base.metadata.create_all(engine, tables=tables)
    with Session(engine) as tx, tx.begin():
        tx.add(PromptHead(id=1, generation=None, last_snapshot_no=0))
    monkeypatch.setattr(promptops, "get_engine", lambda: engine)
    monkeypatch.setattr(get_settings(), "compass_agent_service_token", "promptops-test-credential")
    client = TestClient(app, base_url="http://testserver/v1/promptops/")
    client.headers.update(headers(uuid4()))
    yield client, engine
    client.close()
    engine.dispose()


def post(client, route, **data):
    value = client.post(route, json=data)
    assert value.status_code == 200, value.text[:900]
    return value.json()


def publish(client, action, **data):
    preview = post(client, "release-preview", action=action, **data)
    assert preview["errors"] == []
    cmd = dict(
        action=action,
        **data,
        confirmation_hash=preview["confirmation_hash"],
        note="已核对",
        request_id=str(uuid4()),
    )
    first = post(client, "releases", **cmd)
    assert post(client, "releases", **cmd) == first
    return first


def save(client, path, body):
    detail = client.get("file", params={"path": path}).json()
    return post(
        client,
        "file-draft",
        path=path,
        body=body,
        expected_edit_rev=detail["edit_rev"],
        base_epoch=detail["active_epoch"],
        request_id=str(uuid4()),
    )


def import_bundled(client):
    preview = post(client, "import-preview")
    return post(
        client,
        "import",
        request_id=str(uuid4()),
        package_digest=preview["package_digest"],
        confirmation_hash=preview["confirmation_hash"],
    )


def first_release(client):
    assert import_bundled(client)["adopted"] == len(catalog.bundled())
    return publish(client, "all")


def test_grouped_showcases_follow_publication_and_snapshot_restore(system):
    import json

    client, engine = system
    path = "support/starters/analysis.json"
    first = first_release(client)

    def groups():
        with Session(engine) as tx:
            cards = starter_catalog.starter_cards(tx, CHAT)
            return {g.title: [s.question for s in g.suggestions] for g in cards.analysis}

    original = groups()
    assert original["第 32 课 · 跨会话记忆"] == [
        catalog.bundled()[f"support/starters/analysis/lesson32-{step}.md"].strip()
        for step in ("save", "use", "forget", "verify")
    ]
    assert original["第 33 课 · 分层记忆抽取与存储架构"] == [
        catalog.bundled()[f"support/starters/analysis/lesson33-{step}.md"].strip()
        for step in ("save-v1", "supersede-v2", "async-extract", "priority-guard")
    ]
    assert original["第 34 课 · 多源记忆的自适应检索与应用"] == [
        catalog.bundled()[f"support/starters/analysis/lesson34-{step}.md"].strip()
        for step in ("fulfillment", "inventory", "promotion", "cron")
    ]
    body = json.loads(catalog.bundled()[path])
    body["questions"]["pos-first-report-brief"] = "在线调整后的经营报告问题"
    save(client, path, json.dumps(body, ensure_ascii=False))
    assert groups() == original
    published = publish(client, "file", path=path)
    assert "在线调整后的经营报告问题" in str(groups())
    assert client.get("file", params={"path": path}).json()["kind"] == "json"
    publish(client, "restore", snapshot_no=1)
    assert groups() == original
    with Session(engine) as tx:
        assert (
            PromptReader.load_exact(tx, first["generation"], [path])[0].body
            == catalog.bundled()[path]
        )
        assert (
            "在线调整后的经营报告问题"
            in PromptReader.load_exact(tx, published["generation"], [path])[0].body
        )


def test_lesson30_publishes_original_dashboard_questions_in_course_order(system, monkeypatch):
    client, engine = system
    title = "第 30 课 · 高管经营看板与复盘报告"
    # Digests of the user messages in the three completed dashboard runs, in teaching order.
    accepted = {
        "overview": "3a7091663d3d138d1a1c70afe4af438178101bfb1e62d0073d3eac1ef2c70162",
        "channels": "5130a2ec57a720cd410171260423d8403878f4af09f37abd964b9e544cc175d4",
        "inventory": "8852c160d77dfa0c4a272a4f56a02e5221d299e3a141bbd784d8f44e0c4afa71",
    }
    paths = {f"support/starters/analysis/lesson30-{case}.md" for case in accepted}
    previous = {k: v for k, v in catalog.bundled().items() if k not in paths}
    earlier_groups = [g for g in starter_catalog.ANALYSIS_SHOWCASES if g["title"] != title]
    with monkeypatch.context() as prior:
        prior.setattr(catalog, "bundled", lambda: previous)
        prior.setattr(starter_catalog, "ANALYSIS_SHOWCASES", earlier_groups)
        first_release(client)

    def suggestions():
        with Session(engine) as tx:
            groups = starter_catalog.starter_cards(tx, CHAT).analysis
            return [item for group in groups if group.title == title for item in group.suggestions]

    import_bundled(client)
    assert suggestions() == []
    publish(client, "all")
    visible = suggestions()
    assert [catalog.digest_text(item.question) for item in visible] == list(accepted.values())
    for item in visible:
        assert item.constraints is not None and item.constraints.tool_selection is not None
        assert item.constraints.tool_selection.skill_ids == [
            "builtin:executive_dashboard_and_report"
        ]


def test_published_generations_scope_template_and_restore(system):
    client, engine = system
    with Session(engine) as tx, pytest.raises(PromptError, match="baseline_unavailable"):
        PromptReader.pin_current(tx)
    initial = first_release(client)
    assert initial["snapshot_no"] == 1
    all_files = client.get("tree", params={"limit": 200}).json()
    assert sorted(catalog.bundled()) == [r["path"] for r in all_files["items"]]
    assert client.get("tree", params={"q": "周报"}).json()["items"]
    for path in (FINANCE, REPORT):
        save(client, path, "该期报表使用 {{period}}，单位为 {{unit}}。")
    second = publish(client, "file", path=FINANCE)
    assert second["version"] == 2 and second["snapshot_no"] is None
    assert client.get("file", params={"path": REPORT}).json()["has_draft"] is True
    third = publish(client, "all")
    restored = publish(client, "restore", snapshot_no=1)
    assert [third["snapshot_no"], restored["snapshot_no"]] == [2, 3]
    with Session(engine) as tx:
        assert PromptReader.pin_current(tx) == restored["generation"]
        latest = PromptReader.load_exact(tx, restored["generation"], [FINANCE, REPORT])
        assert [r.version for r in latest] == [1, 1]
        assert [
            r.version
            for r in PromptReader.load_exact(tx, second["generation"], [REPORT, FINANCE, FINANCE])
        ] == [1, 2, 2]
        assert [
            r.version for r in PromptReader.load_exact(tx, third["generation"], [FINANCE, REPORT])
        ] == [2, 2]
    assert (
        client.get("file", params={"path": FINANCE, "version": 2})
        .json()["body"]
        .startswith("该期报表")
    )
    assert client.get("snapshot", params={"snapshot_no": 2}).json()["snapshot_no"] == 2
    assert (
        post(
            client,
            "render-preview",
            path=FINANCE,
            body="{{period}}",
            variables={"period": "{{literal}}"},
        )["rendered"]
        == "{{literal}}"
    )


def test_optimistic_save_isolated_file_publication_and_atomic_invalid_draft(system):
    client, _ = system
    first_release(client)
    saved = save(client, FINANCE, "财务版")
    stale = client.post(
        "file-draft",
        json={
            "path": FINANCE,
            "body": "过期改动",
            "base_epoch": 1,
            "expected_edit_rev": saved["edit_rev"] - 1,
            "request_id": str(uuid4()),
        },
    )
    assert stale.status_code == 409
    preview = post(client, "release-preview", action="file", path=FINANCE)
    save(client, REPORT, "独立文件")
    publish(client, "file", path=REPORT)
    cmd = dict(
        action="file",
        path=FINANCE,
        confirmation_hash=preview["confirmation_hash"],
        request_id=str(uuid4()),
        note="定向发布",
    )
    result = post(client, "releases", **cmd)
    assert result["version"] == 2
    assert client.post("releases", json={**cmd, "note": "改变命令"}).status_code == 409
    save(client, REPORT, "不完整 {{ ")
    save(client, FINANCE, "新草稿")
    batch = post(client, "release-preview", action="all")
    assert batch["errors"]
    failed = client.post(
        "releases",
        json={
            "action": "all",
            "confirmation_hash": batch["confirmation_hash"],
            "request_id": str(uuid4()),
            "note": "整体发布",
        },
    )
    assert failed.status_code == 422
    assert client.get("tree").json()["generation"] == result["generation"]
    assert client.get("file", params={"path": FINANCE}).json()["draft_body"] == "新草稿"


def test_strict_admin_boundary_and_conflicting_import(system, monkeypatch):
    client, _ = system
    assert client.get("tree", headers=headers(uuid4(), "manage")).status_code == 403
    assert client.get("tree", headers={"Authorization": "Bearer untrusted"}).status_code == 401
    first_release(client)
    save(client, REPORT, "在线编辑")
    source = dict(catalog.bundled())
    source[REPORT] = "包内新修改"
    monkeypatch.setattr(catalog, "bundled", lambda: source)
    check = post(client, "import-preview", path=REPORT)
    assert (
        check["items"][0]["state"] == "conflict" and check["items"][0]["online_body"] == "在线编辑"
    )
    cmd = {
        "request_id": str(uuid4()),
        "package_digest": check["package_digest"],
        "confirmation_hash": check["confirmation_hash"],
    }
    assert client.post("import", json=cmd).status_code == 409
    post(client, "import", **cmd, choices=[{"path": REPORT, "choice": "online"}])
    assert client.get("file", params={"path": REPORT}).json()["draft_body"] == "在线编辑"
    assert post(client, "import-preview", path=REPORT)["items"][0]["state"] == "online"
    new_path = "自定义/复核.md"
    new = {
        "path": new_path,
        "expected_edit_rev": 0,
        "base_epoch": 0,
        "body": "{{unit}}",
        "request_id": str(uuid4()),
    }
    post(client, "file-draft", **new)
    assert client.get("file", params={"path": new_path}).json()["used"] is False
    publish(client, "file", path=new_path)
    assert (
        client.post(
            "file-draft", json={**new, "path": "../x.md", "request_id": str(uuid4())}
        ).status_code
        == 422
    )
    assert (
        client.get("file", params={"path": new_path}).headers["cache-control"]
        == "private, no-store"
    )


def test_memory_governance_switches_only_on_full_publication_and_rolls_back(system, monkeypatch):
    from compass_agent.memory.binding import APPLICATION_PATH, pin_memory
    from compass_agent.promptops.sync import synchronize

    client, engine = system
    previous = {p: b for p, b in catalog.bundled().items() if p != APPLICATION_PATH}
    policy_path = "shared/fragments/memory-policy.md"
    previous[policy_path] = "旧版记忆说明"
    refs, allowed = catalog.usages()
    refs.pop(APPLICATION_PATH)
    with monkeypatch.context() as prior:
        prior.setattr(catalog, "bundled", lambda: previous)
        prior.setattr(catalog, "usages", lambda: (refs, allowed))
        original = first_release(client)

    def governance(name):
        response = client.get("file", params={"path": f"tools/{name}.json"})
        assert response.status_code == 200
        return response.json()["governance"]

    assert governance("memory_search")["channel"] == "scene_routed"
    assert governance("memory_save")["channel"] == "always_on"
    import_bundled(client)
    preview = post(client, "release-preview", action="file", path=APPLICATION_PATH)
    assert preview["errors"]
    save(client, policy_path, previous[policy_path])
    mixed = post(client, "release-preview", action="all")
    assert any(policy_path in issue for issue in mixed["errors"])
    save(client, policy_path, catalog.bundled()[policy_path] + "\n保留在线修订。")
    current = publish(client, "all")
    for name in ("memory_search", "memory_get"):
        assert governance(name) == {
            "channel": "always_on",
            "pack": "core_base",
            "effect": "read_only",
            "approval": "none",
        }
    for name in ("memory_save", "memory_forget"):
        assert governance(name)["channel"] == "scene_routed"
        assert governance(name)["effect"] == "local_artifact"
    restored = publish(client, "restore", snapshot_no=1)
    assert governance("memory_search")["channel"] == "scene_routed"
    assert governance("memory_forget")["channel"] == "always_on"

    with Session(engine) as tx, pytest.raises(PromptError, match="source_conflict"):
        synchronize(tx)

    with Session(engine) as tx:
        for receipt, enabled in ((original, False), (current, True), (restored, False)):
            number = receipt["generation"]
            info = PromptReader.describe(tx, number)
            binding = {
                "generation": number,
                "manifestDigest": info.manifest_digest,
                "policyVersion": info.policy_version,
                "policyDigest": info.policy_digest,
            }
            paths = PromptReader.published_paths(tx, number)
            pin_memory(tx, binding, paths, ordinary_chat=True, extension=True)
            assert binding["memoryVersion"] == 2
            assert (binding.get("memoryReadPolicy") == 1) is enabled
            assert (binding.get("memoryWritePolicy") == 1) is enabled
