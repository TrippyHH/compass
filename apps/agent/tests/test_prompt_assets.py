"""PromptOps 资产收敛、结构化校验、双 CAS 发布、历史恢复与显式同步单元测试。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from compass_agent.database import Base
from compass_agent.promptops.catalog import (
    VARIABLES,
    bundled_files,
    code_scenes,
    code_tool_definitions,
    required_paths,
    validate_asset_body,
)
from compass_agent.promptops.entities import (
    PromptFile,
    PromptGeneration,
    PromptHead,
    PromptVersion,
)
from compass_agent.promptops.errors import (
    IncompatibleGeneration,
    IncompleteGeneration,
    NoPublishedBaseline,
    PromptOpsError,
)
from compass_agent.promptops.imports import ImportChoice
from compass_agent.promptops.paths import canonical_hash, normalize_path, portable_key, sha256_text
from compass_agent.promptops.reader import PromptReader
from compass_agent.promptops.service import PromptOpsService, ReleaseTarget
from compass_agent.promptops.structured import (
    apply_tool_asset,
    strip_schema_descriptions,
    validate_scenes,
    validate_tool,
)
from compass_agent.promptops.sync import apply_sync, compute_sync_plan
from compass_agent.promptops.template import render_template, validate_template_variables
from compass_agent.runtime.entities import AgentRun, AgentRunJob, AgentSession, AgentTenantSchedule
from compass_agent.scheduler.entities import RuntimeControl
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ACTOR_A = UUID("11111111-1111-4111-8111-111111111111")
ACTOR_B = UUID("22222222-2222-4222-8222-222222222222")


def _make_engine(tmp_path: Path):
    """创建带完整 PromptOps + Runtime 表的 SQLite 隔离库并初始化单例 prompt_head。"""
    db_file = tmp_path / "promptops.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db_file}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(PromptHead(id=1, generation=None, last_snapshot_no=0))
        session.add(RuntimeControl(key="execution", mode="internal", policy_sha256="old-policy"))
        session.commit()
    return engine


def _bootstrap_s001(svc: PromptOpsService) -> dict:
    """执行标准首次随包导入 + S001 整体发布并返回回执。"""
    preview = svc.import_preview()
    svc.commit_import(
        package_digest=preview["packageDigest"],
        choices=[],
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    rel_preview = svc.release_preview(ReleaseTarget(kind="all"))
    assert rel_preview["canCommit"] is True, rel_preview["issues"]
    return svc.commit_release(
        target=ReleaseTarget(kind="all"),
        confirmation_hash=rel_preview["confirmationHash"],
        note="首次基线发布 S001",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )


# ------------------------------------------------------------------
# 1. 路径归一化、模板解析与单遍字面渲染
# ------------------------------------------------------------------


def test_normalize_path_and_portable_key():
    assert normalize_path("tasks/business_report/scenes/weekly/财务周报.md").endswith(".md")
    assert normalize_path("tools/database_query.json") == "tools/database_query.json"
    assert portable_key("tasks/Finance.md") == portable_key("tasks/finance.md")

    for bad in (
        "",
        "/abs/path.md",
        "dir\\file.md",
        "tasks/../secret.md",
        "tasks/no_ext.txt",
        "tasks/ space.md",
        "tasks/ctrl\x00.md",
    ):
        with pytest.raises(PromptOpsError) as exc_info:
            normalize_path(bad)
        assert exc_info.value.status == 422


def test_template_single_pass_literal_and_errors():
    # 替换值中自带 {{unit}} 时不得做二次展开（杜绝提示词注入）
    allowed = {"period": VARIABLES["period"], "unit": VARIABLES["unit"]}
    rendered = render_template(
        "期间：{{period}}，单位：{{unit}}",
        {"period": "包含 {{unit}} 的字面值", "unit": "元"},
        allowed,
        path="tasks/business_report/scenes/weekly/finance.md",
    )
    assert rendered == "期间：包含 {{unit}} 的字面值，单位：元"

    # 捕获不配对、嵌套、非法表达式、未知变量
    for bad_body, expected_code in [
        ("缺少结束 {{period", "unclosed_placeholder"),
        ("孤立右括号 period}}", "unmatched_close"),
        ("嵌套 {{a {{b}}}}", "nested_placeholder"),
        ("非法表达式 {{a.b}}", "invalid_variable_name"),
        ("未知变量 {{unknown_var}}", "unknown_variable"),
    ]:
        issues = validate_template_variables(bad_body, allowed, path="demo.md")
        assert any(i.code == expected_code for i in issues), (bad_body, issues)

    # 整数变量类型检查
    with pytest.raises(PromptOpsError) as exc_info:
        render_template(
            "上限 {{tool_limit}}", {"tool_limit": "abc"}, {"tool_limit": VARIABLES["tool_limit"]}
        )
    assert exc_info.value.code == "invalid_variable_value"


# ------------------------------------------------------------------
# 2. 结构化工具 JSON 与 40 场景 JSON 契约校验（AC-A1..A4）
# ------------------------------------------------------------------


def test_validate_tool_protects_schema_and_real_description_param():
    tools = code_tool_definitions()
    cw = tools["create_workflow"]
    bundled = bundled_files()
    cw_raw = bundled["tools/create_workflow.json"].body
    cw_json = json.loads(cw_raw)

    # create_workflow 拥有名为 "description" 的真实业务参数，strip_schema_descriptions 不得误删它
    stripped = strip_schema_descriptions(cw_json["parameters"])
    assert "description" in stripped["properties"]
    assert "description" not in stripped["properties"]["parameters"]

    # 仅修改工具说明、参数注释与合法示例 -> 校验通过并叠加到 ToolDefinition
    cw_json["description"] = "已修订的工作流创建说明"
    cw_json["parameters"]["properties"]["name"]["description"] = "工作流可读名称"
    cw_json["examples"] = [
        {
            "description": "创建示例工作流",
            "arguments": {
                "name": "渠道对比",
                "description": "比较两周渠道实付",
                "parameters": {"type": "object", "properties": {}},
                "scriptSource": "return { status: 'ok', result: {} };",
                "args": {},
            },
        }
    ]
    parsed, issues = validate_tool(
        "tools/create_workflow.json", json.dumps(cw_json, ensure_ascii=False), cw
    )
    assert issues == [] and parsed is not None
    applied = apply_tool_asset(cw, parsed)
    assert "已修订的工作流创建说明" in applied.function.description
    assert "创建示例工作流" in applied.function.description
    assert applied.function.parameters["properties"]["name"]["description"] == "工作流可读名称"

    # 删除名为 description 的真实业务参数 -> 必须拒绝（tool_schema_immutable）
    tampered_param = json.loads(cw_raw)
    del tampered_param["parameters"]["properties"]["description"]
    _, bad_issues = validate_tool("tools/create_workflow.json", json.dumps(tampered_param), cw)
    assert any(i.code == "tool_schema_immutable" for i in bad_issues)

    # 篡改工具名称 -> 拒绝
    tampered_name = json.loads(cw_raw)
    tampered_name["name"] = "hacked_tool"
    _, name_issues = validate_tool("tools/create_workflow.json", json.dumps(tampered_name), cw)
    assert any(i.code == "tool_schema_immutable" for i in name_issues)

    # 非法示例参数（不满足 Schema 约束） -> 拒绝
    db_tool = tools["database_query"]
    bad_example = json.loads(bundled["tools/database_query.json"].body)
    bad_example["examples"] = [{"description": "非法操作", "arguments": {"op": "drop_table"}}]
    _, ex_issues = validate_tool("tools/database_query.json", json.dumps(bad_example), db_tool)
    assert any(i.code == "invalid_tool_example_arguments" for i in ex_issues)

    # 合并长度超出 2000 字符 -> 拒绝
    too_long = json.loads(bundled["tools/database_query.json"].body)
    too_long["description"] = "超" * 2005
    _, len_issues = validate_tool("tools/database_query.json", json.dumps(too_long), db_tool)
    assert any(i.code == "tool_description_too_long" for i in len_issues)


def test_validate_scenes_locks_fixed_routing_fields():
    bundled = bundled_files()
    raw = json.loads(bundled["support/routing/scenes.json"].body)
    assert len(raw["scenes"]) == len(code_scenes()) == 40

    # 编辑描述与识别示例允许通过
    raw["scenes"][0]["description"] = "在线补充后的场景描述"
    raw["scenes"][0]["examples"] = ["帮我核对本周 POS 实付金额"]
    _, ok_issues = validate_scenes(
        "support/routing/scenes.json", json.dumps(raw, ensure_ascii=False), code_scenes()
    )
    assert ok_issues == []

    # 篡改固定路由字段 task_type -> 拒绝
    raw["scenes"][0]["task_type"] = "dashboard"
    _, bad_issues = validate_scenes(
        "support/routing/scenes.json", json.dumps(raw, ensure_ascii=False), code_scenes()
    )
    assert any(i.code == "scene_catalog_immutable" for i in bad_issues)


def test_bundled_files_are_complete_and_clean():
    bundled = bundled_files()
    req = required_paths()
    assert req.issubset(set(bundled))
    # 确认旧拆分碎片文件不再存在于随包目录中
    assert "shared/stages/query.md" not in bundled
    assert "shared/tools/database-query.md" not in bundled
    for path, item in bundled.items():
        assert validate_asset_body(path, item.body) == []


# ------------------------------------------------------------------
# 3. 完整管理生命周期：导入、首发、单发隔离、双 CAS、快照恢复、Reader
# ------------------------------------------------------------------


def test_full_lifecycle_fail_closed_single_release_cas_and_restore(tmp_path: Path):
    engine = _make_engine(tmp_path)
    svc = PromptOpsService(engine)

    # 首发前 Fail-Closed 且禁止单文件发布
    with Session(engine) as session:
        with pytest.raises(NoPublishedBaseline):
            svc.reader.pin_current(session)
    with pytest.raises(PromptOpsError) as exc_info:
        svc.release_preview(ReleaseTarget(kind="file", path="shared/fragments/base.md"))
    assert exc_info.value.code == "initial_release_required"

    # 随包导入只写草稿（且幂等重放返回相同回执）
    imp_preview = svc.import_preview()
    assert imp_preview["counts"]["added"] == len(bundled_files())
    req_id = uuid4()
    r1 = svc.commit_import(
        package_digest=imp_preview["packageDigest"],
        choices=[],
        request_id=req_id,
        actor_id=ACTOR_A,
    )
    r2 = svc.commit_import(
        package_digest=imp_preview["packageDigest"],
        choices=[],
        request_id=req_id,
        actor_id=ACTOR_A,
    )
    assert r1 == r2
    with Session(engine) as session:
        with pytest.raises(NoPublishedBaseline):
            svc.reader.pin_current(session)

    # 相同 request_id 传不同载荷 -> 409 request_id_conflict
    with pytest.raises(PromptOpsError) as conflict_exc:
        svc.commit_import(
            package_digest=imp_preview["packageDigest"],
            choices=[
                ImportChoice(
                    path="shared/fragments/base.md", expected_edit_rev=1, resolution="keep_online"
                )
            ],
            request_id=req_id,
            actor_id=ACTOR_A,
        )
    assert conflict_exc.value.status == 409
    assert conflict_exc.value.code == "request_id_conflict"

    # 整体首发 S001
    rel_preview = svc.release_preview(ReleaseTarget(kind="all"))
    assert rel_preview["canCommit"] is True
    assert rel_preview["nextSnapshotLabel"] == "S001"
    s1 = svc.commit_release(
        target=ReleaseTarget(kind="all"),
        confirmation_hash=rel_preview["confirmationHash"],
        note="首次基线 S001",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert s1["snapshotNo"] == 1
    assert s1["generation"] == 1

    # PromptReader 精确读、逻辑成员读、工具叠加读、启动卡片读
    with Session(engine) as session:
        gen = svc.reader.pin_current(session)
        assert gen == 1
        logical = svc.reader.load_logical(
            session, gen, ("shared/stages/query.md", "shared/fragments/base.md")
        )
        assert logical["shared/stages/query.md"].asset_path == "shared/execution.json"
        assert logical["shared/fragments/base.md"].asset_path == "shared/fragments/base.md"
        wire_tool, ver_prompt = svc.reader.tool_text(
            session, gen, "database_query", code_tool_definitions()["database_query"]
        )
        assert ver_prompt.path == "tools/database_query.json"
        assert "调用示例" in wire_tool.function.description

    chat_starters = svc.starter_cards(purpose="chat")
    assert chat_starters["generation"] == 1 and len(chat_starters["cards"]) > 0
    test_starters = svc.starter_cards(purpose="test")
    assert test_starters["generation"] == 1 and len(test_starters["presets"]) == 4

    # 同时编辑 finance 与 report；先预览 finance，再抢先单发 report，
    # 最后提交 finance 仍应成功继承 report@v2
    fin_path = "tasks/business_report/scenes/weekly/finance.md"
    rep_path = "tasks/business_report/scenes/weekly/report.md"
    fin_detail = svc.file_detail(fin_path)
    rep_detail = svc.file_detail(rep_path)

    svc.save_draft(
        path=fin_path,
        body=fin_detail["body"]
        + "\n\n补充：财务周报需单独列示已核对实付（{{period}} / {{unit}}）。\n",
        expected_edit_rev=fin_detail["editRev"],
        base_epoch=fin_detail["activeEpoch"],
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    svc.save_draft(
        path=rep_path,
        body=rep_detail["body"]
        + "\n\n补充：经营周报面向 {{audience}}（{{period}} / {{unit}}）。\n",
        expected_edit_rev=rep_detail["editRev"],
        base_epoch=rep_detail["activeEpoch"],
        request_id=uuid4(),
        actor_id=ACTOR_B,
    )

    # 先预览 finance 单发
    fin_rel_preview = svc.release_preview(ReleaseTarget(kind="file", path=fin_path))
    assert fin_rel_preview["canCommit"] is True

    # 管理员 B 抢先单发 report.md -> generation=2
    rep_rel_preview = svc.release_preview(ReleaseTarget(kind="file", path=rep_path))
    rep_rel = svc.commit_release(
        target=ReleaseTarget(kind="file", path=rep_path),
        confirmation_hash=rep_rel_preview["confirmationHash"],
        note="单发 report v2",
        request_id=uuid4(),
        actor_id=ACTOR_B,
    )
    assert rep_rel["version"] == 2 and rep_rel["snapshotNo"] is None

    # 管理员 A 提交之前预览的 finance.md 单发 -> 必须成功并继承 report@v2！
    fin_rel = svc.commit_release(
        target=ReleaseTarget(kind="file", path=fin_path),
        confirmation_hash=fin_rel_preview["confirmationHash"],
        note="单发 finance v2",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert fin_rel["version"] == 2 and fin_rel["generation"] == 3
    with Session(engine) as session:
        manifest_g3 = svc.reader.manifest_at(session, 3)
        assert manifest_g3[fin_path] == 2 and manifest_g3[rep_path] == 2

    # 双重 CAS 验证：用过期的 edit_rev 或 base_epoch 保存草稿 -> 409
    with pytest.raises(PromptOpsError) as cas_exc:
        svc.save_draft(
            path=fin_path,
            body="过期编辑",
            expected_edit_rev=fin_detail["editRev"],
            base_epoch=fin_detail["activeEpoch"],
            request_id=uuid4(),
            actor_id=ACTOR_A,
        )
    assert cas_exc.value.status == 409

    # 大小写路径碰撞拦截
    with pytest.raises(PromptOpsError) as case_exc:
        svc.save_draft(
            path="tasks/business_report/scenes/weekly/FINANCE.md",
            body="大小写碰撞测试",
            expected_edit_rev=0,
            base_epoch=0,
            request_id=uuid4(),
            actor_id=ACTOR_A,
        )
    assert case_exc.value.code == "path_case_collision"

    # 仅单发差异也能整体发布形成 S002（文件不升版）
    s2_preview = svc.release_preview(ReleaseTarget(kind="all"))
    assert s2_preview["noChange"] is False and s2_preview["nextSnapshotNo"] == 2
    s2 = svc.commit_release(
        target=ReleaseTarget(kind="all"),
        confirmation_hash=s2_preview["confirmationHash"],
        note="整库快照 S002",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert s2["snapshotNo"] == 2

    # 再次无改动整体发布 -> noChange=True，不新增快照
    noop_preview = svc.release_preview(ReleaseTarget(kind="all"))
    assert noop_preview["noChange"] is True
    noop_res = svc.commit_release(
        target=ReleaseTarget(kind="all"),
        confirmation_hash=noop_preview["confirmationHash"],
        note="无改动测试",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert noop_res["noChange"] is True and noop_res["snapshotNo"] == 2

    # 在 finance.md 上留存一份未发布草稿，再恢复整库快照 S001 -> 生成 S003，原草稿保留且标为 stale
    fin_after = svc.file_detail(fin_path)
    svc.save_draft(
        path=fin_path,
        body="待合并的本地草稿 {{period}} {{unit}}",
        expected_edit_rev=fin_after["editRev"],
        base_epoch=fin_after["activeEpoch"],
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    restore_preview = svc.release_preview(ReleaseTarget(kind="restore", snapshot_no=1))
    assert restore_preview["canCommit"] is True and restore_preview["nextSnapshotLabel"] == "S003"
    s3 = svc.commit_release(
        target=ReleaseTarget(kind="restore", snapshot_no=1),
        confirmation_hash=restore_preview["confirmationHash"],
        note="恢复到 S001",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert s3["snapshotNo"] == 3
    fin_restored = svc.file_detail(fin_path)
    assert fin_restored["activeVersion"] == 1
    assert fin_restored["draftBody"] == "待合并的本地草稿 {{period}} {{unit}}"
    assert fin_restored["draftStatus"] == "stale"

    # 历史版本恢复到草稿 + 再发布分配 v3（不覆盖 v1/v2）
    svc.draft_from_version(
        path=fin_path,
        version=2,
        expected_edit_rev=fin_restored["editRev"],
        base_epoch=fin_restored["activeEpoch"],
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    v3_preview = svc.release_preview(ReleaseTarget(kind="file", path=fin_path))
    v3 = svc.commit_release(
        target=ReleaseTarget(kind="file", path=fin_path),
        confirmation_hash=v3_preview["confirmationHash"],
        note="从 v2 恢复后新发 v3",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert v3["version"] == 3


def test_reader_integrity_checks_and_legacy_snapshot_restore(tmp_path: Path):
    engine = _make_engine(tmp_path)
    svc = PromptOpsService(engine)
    now = datetime.now(UTC)

    # 构造一份旧格式拆分快照 S001（含旧路径 shared/stages/query.md 与 standalone finance.md）
    legacy_query = "历史定制版查询阶段指令：优先核对最新 report_version。"
    legacy_finance = "# 历史财务周报\n\n期间：{{period}}，单位：{{unit}}。\n"
    legacy_manifest = {
        "shared/stages/query.md": 1,
        "tasks/business_report/scenes/weekly/finance.md": 1,
    }
    with Session(engine) as session:
        for p, body in [
            ("shared/stages/query.md", legacy_query),
            ("tasks/business_report/scenes/weekly/finance.md", legacy_finance),
        ]:
            session.add(
                PromptFile(
                    path=p,
                    portable_key=portable_key(p),
                    origin="bundled",
                    edit_rev=1,
                    max_version=1,
                    active_epoch=1,
                    draft_body=None,
                    draft_base_version=None,
                    draft_base_epoch=None,
                    last_import_body="旧默认正文",
                    last_import_hash=sha256_text("旧默认正文"),
                    updated_by=ACTOR_A,
                    updated_at=now,
                )
            )
            session.add(
                PromptVersion(
                    path=p,
                    version=1,
                    body=body,
                    byte_count=len(body.encode("utf-8")),
                    sha256=sha256_text(body),
                    created_by=ACTOR_A,
                    created_at=now,
                    note="旧结构快照",
                )
            )
        gen = PromptGeneration(
            parent_id=None,
            manifest=legacy_manifest,
            manifest_digest=canonical_hash(legacy_manifest),
            policy_version="l21-v1",
            policy_digest="legacy-policy",
            action="all",
            snapshot_no=1,
            restored_from_id=None,
            created_by=ACTOR_A,
            created_at=now,
            note="旧格式 S001",
        )
        session.add(gen)
        session.flush()
        head = session.get(PromptHead, 1)
        assert head is not None
        head.generation = gen.id
        head.last_snapshot_no = 1
        session.commit()

    # PromptReader 仍可直接读取绑定旧格式代次的逻辑路径
    with Session(engine) as session:
        loaded = svc.reader.load_logical(session, 1, ("shared/stages/query.md",))
        assert loaded["shared/stages/query.md"].text == legacy_query

    # AC-A7：恢复旧格式 S001 自动转换到当前结构并补齐其余 32 项必需资产，保留原 S001 不变
    preview = svc.release_preview(ReleaseTarget(kind="restore", snapshot_no=1))
    assert preview["canCommit"] is True, preview["issues"]
    assert preview["convertedFromLegacy"] is True
    res = svc.commit_release(
        target=ReleaseTarget(kind="restore", snapshot_no=1),
        confirmation_hash=preview["confirmationHash"],
        note="从旧结构 S001 转换恢复",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    assert res["snapshotNo"] == 2 and res["convertedFromLegacy"] is True
    with Session(engine) as session:
        new_gen = int(res["generation"])
        loaded_new = svc.reader.load_logical(
            session,
            new_gen,
            ("shared/stages/query.md", "tasks/business_report/scenes/weekly/finance.md"),
        )
        assert loaded_new["shared/stages/query.md"].asset_path == "shared/execution.json"
        assert loaded_new["shared/stages/query.md"].text == legacy_query
        assert loaded_new["tasks/business_report/scenes/weekly/finance.md"].text == legacy_finance

        # 验证损坏清单摘要与损坏正文 SHA-256 均触发 IncompleteGeneration
        bad_reader = PromptReader()
        with pytest.raises(IncompatibleGeneration):
            bad_reader.load_exact(session, new_gen, ("tasks/nonexistent.md",))
        ver = session.get(PromptVersion, ("shared/execution.json", 1))
        assert ver is not None
        ver.body = ver.body + "tampered"
        session.flush()
        with pytest.raises(IncompleteGeneration):
            bad_reader.load_exact(session, new_gen, ("shared/execution.json",))
        session.rollback()


# ------------------------------------------------------------------
# 4. 显式同步 CLI（AC-A6：保留在线编辑、迁移草稿、幂等、拒绝双冲突与活跃租约）
# ------------------------------------------------------------------


def test_sync_preserves_online_edits_is_idempotent_and_guards_leases(tmp_path: Path):
    engine = _make_engine(tmp_path)
    svc = PromptOpsService(engine)
    _bootstrap_s001(svc)

    # 在线修改一个独立文件并单发（last_import_body 仍等于源码 -> 同步应保留线上修改）
    fin_path = "tasks/business_report/scenes/weekly/finance.md"
    fin_detail = svc.file_detail(fin_path)
    custom_fin = fin_detail["body"] + "\n\n在线定制财务说明 {{period}} {{unit}}。\n"
    svc.save_draft(
        path=fin_path,
        body=custom_fin,
        expected_edit_rev=fin_detail["editRev"],
        base_epoch=fin_detail["activeEpoch"],
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )
    rel_p = svc.release_preview(ReleaseTarget(kind="file", path=fin_path))
    svc.commit_release(
        target=ReleaseTarget(kind="file", path=fin_path),
        confirmation_hash=rel_p["confirmationHash"],
        note="在线修订财务周报",
        request_id=uuid4(),
        actor_id=ACTOR_A,
    )

    # 首次同步检查：当前已经是最新结构与策略，应当 already_synced=True（零多余版本）
    with Session(engine) as session:
        plan = compute_sync_plan(session)
        assert plan.already_synced is True
        assert fin_path in plan.preserved_online_paths

    # 插入一条处于 leased 状态的运行任务 -> --reset-runtime-policy 必须拒绝
    now = datetime.now(UTC)
    tenant_id = uuid4()
    session_id = uuid4()
    run_id = uuid4()
    with Session(engine) as session:
        session.add(AgentTenantSchedule(tenant_id=tenant_id))
        session.add(
            AgentSession(
                id=session_id,
                tenant_id=tenant_id,
                workspace_id=uuid4(),
                owner_user_id=ACTOR_A,
                title="test",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            AgentRun(
                id=run_id,
                session_id=session_id,
                request_id=uuid4(),
                ordinal=1,
                status="running",
                config_snapshot={},
                public_view={},
                created_at=now,
            )
        )
        session.add(
            AgentRunJob(
                run_id=run_id,
                tenant_id=tenant_id,
                status="leased",
                worker_id="w1",
                worker_boot_id=uuid4(),
                lease_expires_at=now + timedelta(seconds=30),
                claim_count=1,
            )
        )
        session.commit()

    backup_dir = tmp_path / "backups"
    with pytest.raises(PromptOpsError) as lease_exc:
        apply_sync(engine, backup_dir=backup_dir, reset_runtime_policy=True)
    assert lease_exc.value.code == "active_execution_leases_exist"

    # 清除租约后执行 apply_sync + reset_runtime_policy，
    # 确认写出备份并重置 policy_sha256，且不新建多余版本
    with Session(engine) as session:
        job = session.get(AgentRunJob, run_id)
        assert job is not None
        job.status = "done"
        job.worker_id = None
        job.worker_boot_id = None
        job.lease_expires_at = None
        session.commit()

    res = apply_sync(engine, backup_dir=backup_dir, reset_runtime_policy=True)
    assert res["status"] == "already_synced"
    assert Path(res["backupPath"]).is_file()
    with Session(engine) as session:
        ctrl = session.get(RuntimeControl, "execution")
        assert ctrl is not None and ctrl.policy_sha256 is None

    # 制造“源码与线上双冲突”（篡改 last_import_body != 源码 且 != 线上）-> 必须拒绝覆盖
    with Session(engine) as session:
        frow = session.get(PromptFile, fin_path)
        assert frow is not None
        frow.last_import_body = "古老的第三方基线"
        frow.last_import_hash = sha256_text("古老的第三方基线")
        session.commit()

    with pytest.raises(PromptOpsError) as dual_exc:
        apply_sync(engine, backup_dir=backup_dir)
    assert dual_exc.value.code == "sync_dual_conflict"
    assert fin_path in dual_exc.value.detail["conflicts"]
