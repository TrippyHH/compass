"""第 21 课 Context Runtime 核心测试：80 例组装矩阵、20 例交付语义与 Journal 密封重放。"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from compass_agent.context_runtime.classifier import (
    default_deliverable_for_scene,
    from_managed_flash,
    from_managed_jev,
    load_routing_assets,
    managed_decision_input,
    managed_flash_input,
    scene_criteria,
)
from compass_agent.context_runtime.contracts import (
    AccessRef,
    ContextLimit,
    ContextPhase,
    ContextRequest,
    TaskType,
)
from compass_agent.context_runtime.delivery import (
    SINGLE_ARTIFACT_LIMIT_BYTES,
    build_repair_message,
    format_safe_csv,
    sanitize_filename,
    validate_dashboard_delivery,
    validate_report_delivery,
)
from compass_agent.context_runtime.model_step import call_model, observe
from compass_agent.context_runtime.pipeline import input_budget, pin, prepare_input
from compass_agent.context_runtime.profiles import (
    enumerate_usages,
    parse_scope_profiles,
)
from compass_agent.context_runtime.semantics import MetricDictionary
from compass_agent.context_runtime.source_access import SourceAccessChecker
from compass_agent.data_connections.retail_access_refs import extract_query_lineage
from compass_agent.database import Base
from compass_agent.llm.contracts import AgentCallResponse
from compass_agent.models.errors import ModelError
from compass_agent.promptops.catalog import code_tool_definitions
from compass_agent.promptops.entities import PromptHead
from compass_agent.promptops.service import PromptOpsService, ReleaseTarget
from compass_agent.runtime.entities import AgentStep
from compass_agent.runtime.journal import ExecutionJournal
from compass_agent.runtime.store import RuntimeStore
from compass_agent.schemas import (
    ChatMessage,
    DecisionAnswer,
    GenerateInput,
    TenantScope,
    TrustedContext,
)
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ACTOR = UUID("11111111-1111-4111-8111-111111111111")
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
WS_GENERAL = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
WS_FINANCE = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
TENANT_B = UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd")


def _make_seeded_engine(tmp_path: Path):
    """创建已发布 S001 基线的 SQLite 隔离库并返回 (engine, service)。"""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'ctx.sqlite'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(PromptHead(id=1, generation=None, last_snapshot_no=0))
        session.commit()
    svc = PromptOpsService(engine)
    imp = svc.import_preview()
    svc.commit_import(
        package_digest=imp["packageDigest"],
        choices=[],
        request_id=uuid4(),
        actor_id=ACTOR,
    )
    rel = svc.release_preview(ReleaseTarget(kind="all"))
    svc.commit_release(
        target=ReleaseTarget(kind="all"),
        confirmation_hash=rel["confirmationHash"],
        note="测试首发 S001",
        request_id=uuid4(),
        actor_id=ACTOR,
    )
    return engine, svc


# ------------------------------------------------------------------
# 1. 80 例上下文装配矩阵（4 任务 × 5 阶段 × 4 权限/范围组合 = 80/80）
# ------------------------------------------------------------------

_TASKS: tuple[TaskType, ...] = ("business_qa", "data_analysis", "dashboard", "business_report")
_PHASES: tuple[ContextPhase, ...] = ("identify", "plan", "query", "analyze", "generate")
_SCENARIOS = (
    # (label, workspace_id, has_db, grants)
    ("general_full", WS_GENERAL, True, {"analysis": True, "plugins": True, "automations": True}),
    ("finance_full", WS_FINANCE, True, {"analysis": True, "plugins": True, "automations": True}),
    (
        "no_db_binding",
        WS_GENERAL,
        False,
        {"analysis": True, "plugins": False, "automations": False},
    ),
    (
        "no_analysis_grant",
        WS_GENERAL,
        True,
        {"analysis": False, "plugins": False, "automations": False},
    ),
)


def test_context_assembly_80_case_matrix(tmp_path: Path):
    engine, svc = _make_seeded_engine(tmp_path)
    tools = code_tool_definitions()
    scope_profiles = parse_scope_profiles(
        json.dumps(
            [
                {
                    "name": "finance-workspace",
                    "tenantId": str(TENANT_A),
                    "workspaceId": str(WS_FINANCE),
                    "audience": "财务管理部",
                    "defaultUnit": "万元",
                    "reportTemplatePath": "tasks/business_report/scenes/weekly/finance.md",
                }
            ]
        )
    )

    passed = 0
    with Session(engine) as tx:
        for task in _TASKS:
            for phase in _PHASES:
                for label, ws_id, has_db, grants in _SCENARIOS:
                    ctx_req = ContextRequest(
                        run_id=uuid4(),
                        step_key=f"{task}:{phase}:{label}",
                        tenant_id=TENANT_A,
                        workspace_id=ws_id,
                        scope_profile=label,
                        task=task,
                        scene="SC-01",
                        phase=phase,
                        generation=1,
                        binding_version=1,
                        deliverable=task,
                        period="2025-11-17 至 2025-11-23",
                    )
                    prepared = prepare_input(
                        tx,
                        svc.reader,
                        ctx_req,
                        history_messages=[
                            ChatMessage(role="user", content="上轮：查询华东渠道本周表现"),
                            ChatMessage(
                                role="assistant", content="上轮答复：POS 渠道实付 1.4 万元"
                            ),
                        ],
                        current_question=ChatMessage(role="user", content="请生成本次分析结论"),
                        available_tools=tools,
                        capability_grants=grants,
                        has_database_binding=has_db,
                        scope_profiles=scope_profiles,
                        tools_supported=(phase != "identify"),
                    )
                    rcpt = prepared.receipt
                    sys_text = prepared.request.messages[0].content or ""

                    # 核心不变量检查
                    assert rcpt["generation"] == 1
                    assert rcpt["task"] == task
                    assert rcpt["phase"] == phase
                    used_paths = {item["path"] for item in rcpt["promptsUsed"]}
                    assert "shared/fragments/base.md" in used_paths
                    assert f"tasks/{task}/system.md" in used_paths

                    # identify 阶段绝不暴露任何执行工具
                    if phase == "identify":
                        assert prepared.request.tools == []
                        assert rcpt["toolsSelected"] == []

                    # 缺少数据连接绑定时，database_query 与 metric-check Skill 必须同时被剔除
                    if not has_db:
                        assert "database_query" not in rcpt["toolsSelected"]
                        assert "metric-check" not in rcpt["skillsSelected"]

                    # 撤销 analysis 授权时，所有需要 analysis 授权的业务 Skill 必须被剔除
                    if not grants["analysis"]:
                        assert rcpt["skillsSelected"] == []

                    # 财务工作空间替换槽命中 finance.md，通用工作空间命中 report.md
                    if task == "business_report":
                        if ws_id == WS_FINANCE:
                            assert "tasks/business_report/scenes/weekly/finance.md" in used_paths
                            assert "万元" in sys_text
                        else:
                            assert "tasks/business_report/scenes/weekly/report.md" in used_paths
                            assert "经营管理团队" in sys_text

                    # 观测投影满足隐私白名单长度与零敏感正文约束
                    obs = observe(rcpt)
                    assert obs["context_generation"] == 1
                    assert all(len(str(v)) <= 256 for v in obs.values())
                    passed += 1

    assert passed == 80


def test_continuation_prefix_lock_and_budget_compaction(tmp_path: Path):
    engine, svc = _make_seeded_engine(tmp_path)
    long_history = [
        ChatMessage(role="user", content="旧历史问题 " + "甲" * 300),
        ChatMessage(role="assistant", content="旧历史答复 " + "乙" * 300),
        ChatMessage(role="user", content="较新历史问题 " + "丙" * 100),
        ChatMessage(role="assistant", content="较新历史答复 " + "丁" * 100),
    ]
    ctx_req = ContextRequest(
        run_id=uuid4(),
        step_key="compact:test",
        tenant_id=TENANT_A,
        workspace_id=WS_GENERAL,
        scope_profile="default",
        task="data_analysis",
        scene="SC-05",
        phase="query",
        generation=1,
        binding_version=1,
        deliverable="data_analysis",
    )
    with Session(engine) as tx:
        # 紧缩输入 token 预算 -> 应自动裁剪最早的可选历史整组并记录 compaction
        tight = prepare_input(
            tx,
            svc.reader,
            ctx_req,
            history_messages=long_history,
            current_question=ChatMessage(role="user", content="请对比两周渠道实付"),
            model_input_limit=2200,
            max_tokens=200,
        )
        assert tight.receipt["compactionCount"] >= 1
        assert "budget_compaction" in tight.receipt["dropReasons"]

        # 活跃 provider continuation 下超预算 -> 严禁改写前缀，必须直接抛出 ContextLimit
        with pytest.raises(ContextLimit):
            prepare_input(
                tx,
                svc.reader,
                ctx_req,
                history_messages=long_history,
                current_question=ChatMessage(role="user", content="请对比两周渠道实付"),
                continuation_token="sealed-provider-continuation",
                model_input_limit=2200,
                max_tokens=200,
            )


# ------------------------------------------------------------------
# 2. 20 例业务分类、指标语义与四类交付回归
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scene_id", "question", "expected"),
    [
        # 经营问答 5 例
        ("SC-01", "核对 2025-11-17 至 11-23 POS 实付金额是多少元", "business_qa"),
        ("SC-02", "支付 GMV 和确认收入口径区别是什么", "business_qa"),
        ("SC-03", "上海仓 SKU-A 当前可售库存还有多少", "business_qa"),
        ("SC-04", "会员复购率怎么定义", "business_qa"),
        ("SC-05", "本周门店客单价是多少", "business_qa"),
        # 数据分析 5 例
        ("SC-01", "比较两周渠道实付金额，找出变化最大的渠道并拆解原因", "data_analysis"),
        ("SC-02", "归因分析华东区毛利率下滑的主要商品贡献", "data_analysis"),
        ("SC-03", "近 30 天各品类退货率趋势并导出 CSV 明细", "data_analysis"),
        ("SC-04", "对比双十一前后高价值会员留存差额", "data_analysis"),
        ("SC-05", "拆解门店转化率波动与客流贡献", "data_analysis"),
        # 看板创建 5 例
        ("SC-25", "创建一个渠道经营概览看板", "dashboard"),
        ("SC-01", "请生成本周各渠道实付仪表盘 dashboard", "dashboard"),
        ("SC-02", "给我搭一页商品销售健康度看板", "dashboard"),
        ("SC-03", "做一页库存预警监控看板", "dashboard"),
        ("SC-04", "生成门店大促实时表现概览页", "dashboard"),
        # 经营报告 5 例
        ("SC-26", "基于本周 POS 实付数据生成可下载的经营周报 Markdown", "business_report"),
        ("SC-01", "请先做两周渠道对比分析，再输出完整经营报告", "business_report"),
        ("SC-02", "帮我起草本月华东区销售复盘月报", "business_report"),
        ("SC-03", "输出一份面向管理层的库存专题分析报告", "business_report"),
        ("SC-27", "生成财务对账周报并给可下载文件", "business_report"),
    ],
)
def test_20_business_deliverable_classifications(scene_id: str, question: str, expected: str):
    assert default_deliverable_for_scene(scene_id, question) == expected


def test_managed_classifier_uses_published_scenes_and_parses_dual_intent(tmp_path: Path):
    engine, svc = _make_seeded_engine(tmp_path)
    with Session(engine) as tx:
        scenes_data, instructions = load_routing_assets(tx, svc.reader, 1)
    assert len(scene_criteria(scenes_data)) == 40

    sample_in = GenerateInput(messages=[ChatMessage(role="user", content="请生成本周渠道概览看板")])
    jev_in = managed_decision_input(sample_in, scenes_data=scenes_data, instructions=instructions)
    assert set(jev_in.questions) == {"scene", "deliverable"}
    flash_in = managed_flash_input(sample_in, scenes_data=scenes_data, instructions=instructions)
    assert flash_in.output_format == "schema"
    assert "deliverable" in (flash_in.output_schema or {}).get("properties", {})

    # 模拟受管 Flash 返回 JSON
    fake_flash = type(
        "Resp",
        (),
        {
            "status": "completed",
            "text": json.dumps({"scene_id": "SC-25", "deliverable": "dashboard"}),
        },
    )()
    intent, deliv = from_managed_flash(fake_flash, question="请生成看板")
    assert intent.scene_id == "SC-25" and deliv.deliverable == "dashboard"

    # 模拟受管 JEV 返回双问题 Choice
    fake_jev = type(
        "Resp",
        (),
        {
            "status": "completed",
            "answers": {
                "scene": DecisionAnswer(
                    type="choice", choice="SC-26", probabilities={"SC-26": 0.92, "SC-01": 0.08}
                ),
                "deliverable": DecisionAnswer(
                    type="choice",
                    choice="business_report",
                    probabilities={"business_report": 0.95, "business_qa": 0.05},
                ),
            },
        },
    )()
    parsed_jev = from_managed_jev(fake_jev, question="生成周报")
    assert parsed_jev is not None
    assert parsed_jev[0].scene_id == "SC-26" and parsed_jev[1].deliverable == "business_report"


def test_metric_dictionary_recall_ambiguity_dependencies_and_cycle_rejection():
    # 依赖环路必须在加载时直接阻断
    with pytest.raises(ValueError, match="环路"):
        MetricDictionary.from_payload(
            {
                "metrics": [
                    {"metricId": "m_a", "name": "A", "definition": "A", "dependsOn": ["m_b"]},
                    {"metricId": "m_b", "name": "B", "definition": "B", "dependsOn": ["m_a"]},
                ]
            }
        )

    dic = MetricDictionary.from_payload(
        {
            "metrics": [
                {
                    "metricId": "paid_gmv",
                    "name": "实付金额",
                    "aliases": ["实付GMV"],
                    "definition": "剔除取消单后的实际支付总额",
                    "subject": "订单",
                    "grain": "日/渠道",
                    "unit": "元",
                    "binding": "retail-101",
                    "scope": {"tenantId": str(TENANT_A), "workspaceId": str(WS_GENERAL)},
                    "effectiveFrom": "2025-01-01",
                    "effectiveTo": "2026-12-31",
                },
                {
                    "metricId": "gross_margin_v1",
                    "name": "毛利率",
                    "definition": "按含税成本计算的毛利率",
                    "subject": "商品",
                    "grain": "周",
                    "unit": "%",
                    "binding": "retail-101",
                },
                {
                    "metricId": "gross_margin_v2",
                    "name": "毛利率",
                    "definition": "按未税成本计算的财务毛利率",
                    "subject": "商品",
                    "grain": "月",
                    "unit": "%",
                    "binding": "retail-101",
                },
                {
                    "metricId": "secret_cost",
                    "name": "进货成本",
                    "definition": "敏感成本基表指标",
                    "subject": "成本",
                    "grain": "日",
                    "unit": "元",
                    "binding": "cost-restricted",
                },
                {
                    "metricId": "net_profit_rate",
                    "name": "净利率",
                    "definition": "依赖敏感进货成本的派生指标",
                    "subject": "经营",
                    "grain": "月",
                    "unit": "%",
                    "binding": "retail-101",
                    "denominator": "secret_cost",
                },
            ]
        }
    )

    # 1. 唯一命中
    hit = dic.match(
        "查询本周各渠道实付金额",
        tenant_id=TENANT_A,
        workspace_id=WS_GENERAL,
        as_of=date(2025, 11, 20),
        allowed_bindings=frozenset({"retail-101"}),
    )
    assert hit.status == "adopted" and hit.adopted[0].metric_id == "paid_gmv"

    # 2. 跨租户隔离 -> 排除 scope_mismatch
    cross = dic.match(
        "查询实付金额",
        tenant_id=TENANT_B,
        workspace_id=WS_GENERAL,
        as_of=date(2025, 11, 20),
        allowed_bindings=frozenset({"retail-101"}),
    )
    assert cross.status == "gap"
    assert any(e.metric_id == "paid_gmv" and e.reason == "scope_mismatch" for e in cross.excluded)

    # 3. 两个实质不同的毛利率口径 -> 返回 ambiguous 供澄清，绝不私自拍板
    ambig = dic.match(
        "计算本月毛利率",
        tenant_id=TENANT_A,
        workspace_id=WS_GENERAL,
        allowed_bindings=frozenset({"retail-101"}),
    )
    assert ambig.status == "ambiguous" and len(ambig.ambiguous) == 2

    # 4. 派生指标分母未获授权 -> 排除 dependency_unavailable
    dep_denied = dic.match(
        "查看净利率",
        tenant_id=TENANT_A,
        workspace_id=WS_GENERAL,
        allowed_bindings=frozenset({"retail-101"}),
    )
    assert dep_denied.status == "gap"
    assert any(
        e.metric_id == "net_profit_rate" and e.reason == "dependency_unavailable"
        for e in dep_denied.excluded
    )

    # 5. 空路径优雅降级
    empty = MetricDictionary.load("")
    assert empty.empty and empty.digest == "none"


def test_delivery_validation_dashboard_report_csv_and_repair():
    # 1. 合法看板 JSON
    valid_dash = {
        "summary": "本周 POS 实付 14,108.89 元，已附看板快照。",
        "dashboard": {
            "schemaVersion": "1",
            "title": "POS 渠道概览",
            "scopeLabel": "源山总部 · 2025-11-17 至 11-23",
            "asOf": "2025-11-23",
            "widgets": [
                {
                    "id": "w1",
                    "kind": "metric",
                    "title": "POS 实付金额",
                    "value": 14108.89,
                    "unit": "元",
                    "factRefs": ["q_001"],
                }
            ],
        },
    }
    res = validate_dashboard_delivery(
        json.dumps(valid_dash), accepted_fact_ids=frozenset({"q_001"})
    )
    assert res.ok and len(res.artifacts) == 1
    assert res.artifacts[0].media_type == "application/json"

    # 2. 注入 script 或未核实 factRef -> 拒绝
    bad_dash = json.loads(json.dumps(valid_dash))
    bad_dash["dashboard"]["title"] = "<script>alert(1)</script>"
    bad_dash["dashboard"]["widgets"][0]["factRefs"] = ["fabricated_ref"]
    bad = validate_dashboard_delivery(json.dumps(bad_dash), accepted_fact_ids=frozenset({"q_001"}))
    assert not bad.ok and len(bad.errors) >= 2
    repair_msg = build_repair_message("请按要求修正：", bad.errors)
    assert "fabricated_ref" in repair_msg

    # 3. 合法报告 Markdown & 文件名净化
    rep = validate_report_delivery(
        json.dumps(
            {
                "summary": "周报摘要：实付合计 14,108.89 元。",
                "title": "../../POS 经营周报/2025",
                "markdown": "# POS 经营周报\n\n本周 POS 首报实付合计 14,108.89 元，共 7 天数据。\n",
                "factRefs": ["q_001"],
            }
        ),
        accepted_fact_ids=frozenset({"q_001"}),
    )
    assert rep.ok and rep.artifacts[0].media_type == "text/markdown"
    assert ".." not in rep.artifacts[0].filename and rep.artifacts[0].filename.endswith(".md")

    # 4. CSV 防公式注入转义与 512 KiB 限额
    csv_bytes = format_safe_csv(["渠道", "公式测试"], [["POS", "=SUM(A1:A2)"], ["APP", "+100"]])
    csv_text = csv_bytes.decode("utf-8")
    assert "'=SUM(A1:A2)" in csv_text and "'+100" in csv_text
    assert sanitize_filename("   ", ".csv") == "compass-delivery.csv"
    with pytest.raises(ValueError, match="512 KiB"):
        format_safe_csv(
            ["col"], [["x" * 1024] for _ in range((SINGLE_ARTIFACT_LIMIT_BYTES // 1024) + 2)]
        )


# ------------------------------------------------------------------
# 3. Fail-Closed 受理固定、Journal 密封重放与来源读时撤权
# ------------------------------------------------------------------


def test_pin_fail_closed_and_journal_sealed_prepared_context_replay(tmp_path: Path):
    from cryptography.fernet import Fernet

    # 1. 空基线库上 pin 必须 Fail-Closed（503 prompt_baseline_missing）
    empty_engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'empty.sqlite'}")
    Base.metadata.create_all(empty_engine)
    with Session(empty_engine) as tx:
        tx.add(PromptHead(id=1, generation=None, last_snapshot_no=0))
        tx.commit()
    empty_svc = PromptOpsService(empty_engine)
    with Session(empty_engine) as tx:
        with pytest.raises(ModelError) as exc_info:
            pin(tx, empty_svc.reader)
        assert exc_info.value.code == "prompt_baseline_missing"
        assert exc_info.value.status == 503

    # 2. S001 后：Journal.call 首次密封 prepared_context，重放零次新调模型且不重跑 build
    engine, svc = _make_seeded_engine(tmp_path)
    key = Fernet.generate_key().decode()
    store = RuntimeStore(engine, key)
    store.ready = True
    store.context_runtime_enabled = True
    store.prompt_reader = svc.reader

    ctx = TrustedContext(
        actor_user_id=ACTOR,
        scope=TenantScope(kind="tenant", tenant_id=TENANT_A, workspace_id=WS_GENERAL),
        purpose="chat",
    )
    # SQLite 单测绕过 pg_advisory_xact_lock：直接验证 pin + Journal 密封帧
    with Session(engine) as tx:
        pinned = pin(tx, svc.reader)
        assert pinned["generation"] == 1 and pinned["policyVersion"] == "l21-v2"

    # 构造已受理 Run 并通过 ExecutionJournal + call_model 验证首次密封与重放复用
    from datetime import UTC, datetime

    from compass_agent.runtime.entities import AgentRun, AgentSession

    run_id = uuid4()
    session_id = uuid4()
    epoch = uuid4()
    now_ts = datetime.now(UTC)
    with Session(engine) as tx:
        tx.add(
            AgentSession(
                id=session_id,
                tenant_id=TENANT_A,
                workspace_id=WS_GENERAL,
                owner_user_id=ACTOR,
                title="test",
                created_at=now_ts,
                updated_at=now_ts,
            )
        )
        tx.add(
            AgentRun(
                id=run_id,
                session_id=session_id,
                request_id=uuid4(),
                ordinal=1,
                status="running",
                execution_epoch=epoch,
                config_snapshot={"contextRuntime": pinned, "context": ctx.model_dump(mode="json")},
                public_view={"schemaVersion": 1, "run": {"status": "running"}, "objects": {}},
                created_at=now_ts,
            )
        )
        tx.commit()

    class _NoopPublisher:
        def require_owner(self):
            return None

        async def flush(self, _run_id):
            return None

    journal = ExecutionJournal(store, _NoopPublisher(), run_id, epoch)
    build_calls = 0
    dispatch_calls = 0

    def _build(tx: Session):
        nonlocal build_calls
        build_calls += 1
        return prepare_input(
            tx,
            svc.reader,
            ContextRequest(
                run_id=run_id,
                step_key="root/model:step-1",
                tenant_id=TENANT_A,
                workspace_id=WS_GENERAL,
                scope_profile="default",
                task="business_qa",
                scene="SC-01",
                phase="query",
                generation=1,
                binding_version=1,
            ),
            history_messages=[],
            current_question=ChatMessage(role="user", content="核对本周实付金额"),
        )

    async def _dispatch(_req, _rcpt):
        nonlocal dispatch_calls
        dispatch_calls += 1
        return AgentCallResponse(
            call_id=uuid4(),
            provider_id=uuid4(),
            config_version=1,
            kind="generate",
            requested_model="deepseek-flash",
            duration_ms=12,
            status="completed",
            text="已核对：14,108.89 元",
            finish_reason="stop",
        )

    async def _run_twice():
        r1, rcpt1 = await call_model(
            journal,
            step_key="root/model:step-1",
            provider_id=str(uuid4()),
            binding_version=1,
            continuation_token=None,
            build=_build,
            dispatch=_dispatch,
        )
        # 模拟接管重放同一步：build 不应被再次调用，模型派发增量必须为 0！
        r2, rcpt2 = await call_model(
            journal,
            step_key="root/model:step-1",
            provider_id=str(uuid4()),
            binding_version=1,
            continuation_token=None,
            build=_build,
            dispatch=_dispatch,
        )
        return r1, rcpt1, r2, rcpt2

    r1, rcpt1, r2, rcpt2 = asyncio.run(_run_twice())
    assert build_calls == 1 and dispatch_calls == 1
    assert r1.text == r2.text == "已核对：14,108.89 元"
    assert rcpt1["generation"] == rcpt2["generation"] == 1
    with Session(engine) as tx:
        step = tx.query(AgentStep).filter(AgentStep.run_id == run_id).one()
        assert step.prepared_context is not None
    # checkpoint 完整性检查应成功解封 prepared_context
    journal.validate_checkpoint()


def test_source_access_checker_and_sql_lineage(tmp_path: Path):
    engine, _ = _make_seeded_engine(tmp_path)
    checker = SourceAccessChecker(engine)
    ctx_a = TrustedContext(
        actor_user_id=ACTOR,
        scope=TenantScope(kind="tenant", tenant_id=TENANT_A, workspace_id=WS_GENERAL),
        purpose="chat",
    )
    ctx_b = TrustedContext(
        actor_user_id=ACTOR,
        scope=TenantScope(kind="tenant", tenant_id=TENANT_B, workspace_id=WS_GENERAL),
        purpose="chat",
    )

    # SQL 基表与候选列提取
    lineage = extract_query_lineage(
        "SELECT channel_id, SUM(paid_amount_cent) FROM core.channel_product_daily "
        "WHERE report_date = DATE '2025-11-24' GROUP BY channel_id"
    )
    assert lineage.tables == ("core.channel_product_daily",)
    assert "paid_amount_cent" in lineage.candidate_columns
    assert "channel_id" in lineage.candidate_columns

    # 1. refs=None（历史未归因）：允许 history 展示，但禁止 reopen 或 followup 引用
    asyncio.run(checker.authorize_refs(ctx_a, None, purpose="history"))
    with pytest.raises(ModelError) as exc1:
        asyncio.run(checker.authorize_refs(ctx_a, None, purpose="reopen"))
    assert exc1.value.code == "source_access_denied" and exc1.value.status == 403

    # 2. 跨租户凭据 -> 403 source_access_denied
    ref_a = AccessRef(
        tenant_id=str(TENANT_A),
        workspace_id=str(WS_GENERAL),
        binding="metric-dictionary",
        revision="1",
        kind="workspace",
    ).to_dict()
    asyncio.run(checker.authorize_refs(ctx_a, [ref_a], purpose="reopen"))
    with pytest.raises(ModelError) as exc2:
        asyncio.run(checker.authorize_refs(ctx_b, [ref_a], purpose="reopen"))
    assert exc2.value.code == "source_access_denied" and exc2.value.status == 403

    # 3. 一次性来源不得重开持久产物
    eph_ref = AccessRef(
        tenant_id=str(TENANT_A),
        workspace_id=str(WS_GENERAL),
        binding=str(WS_GENERAL),
        revision="1",
        kind="ephemeral",
    ).to_dict()
    with pytest.raises(ModelError) as exc3:
        asyncio.run(checker.authorize_refs(ctx_a, [eph_ref], purpose="reopen"))
    assert exc3.value.code == "source_access_denied" and exc3.value.status == 403

    # 4. 确认无受限来源（[]）放行
    asyncio.run(checker.authorize_refs(ctx_a, [], purpose="download"))


def test_enumerate_usages_matches_resolve_profile_and_input_budget():
    usages = enumerate_usages()
    paths = {u.path for u in usages}
    assert "tasks/business_report/scenes/weekly/finance.md" in paths
    assert "tasks/dashboard/scenes/channel_overview/layout.md" in paths
    assert input_budget(model_input_limit=8192, context_window=16384, output_reserve=2048) == 8160
    assert input_budget(model_input_limit=32000, context_window=8192, output_reserve=2048) == 6112


def test_otel_guarded_exporter_allows_context_and_tool_spans_rejects_leaks():
    """验证 GuardedExporter 放行受管装配与工具回执 Span，并整条丢弃越界或超长 Span。"""
    from types import SimpleNamespace
    from typing import Any

    from compass_agent.observability.export import GuardedExporter
    from compass_agent.observability.observer import Observer
    from compass_agent.observability.privacy import fields as privacy_fields
    from opentelemetry.sdk.trace.export import SpanExportResult

    exported: list = []

    class _MemExporter:
        def export(self, spans):
            exported.extend(spans)
            return SpanExportResult.SUCCESS

        def shutdown(self):
            return None

    settings = SimpleNamespace(
        compass_observability_instance_id="test-l21",
        compass_observability_environment="test",
        compass_observability_sample_ratio=1.0,
        compass_observability_enabled=True,
        capture_observability_content=False,
        compass_observability_content_max_bytes=4096,
        compass_langfuse_base_url=None,
        compass_langfuse_public_key=None,
        compass_langfuse_secret_key=None,
    )
    ctx = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=TENANT_A, workspace_id=WS_GENERAL),
        purpose="chat",
    )
    observer = Observer(settings, exporter=_MemExporter())
    try:
        root = observer.root(uuid4(), ctx, capture_content=False)
        receipt = {
            "generation": 2,
            "policyVersion": "l21-v2",
            "task": "business_qa",
            "scene": "SC-01",
            "phase": "query",
            "deliverable": "qa_text",
            "promptsUsed": [{"path": "tasks/business_qa/system.md", "version": 1}],
            "skillsSelected": ["metric-check"],
            "toolsSelected": ["database_query"],
            "metricStatus": "loaded",
            "tokensBefore": 1200,
            "tokensAfter": 980,
            "tokensLimit": 6112,
            "compactionCount": 1,
            "dropReasons": ["history_trimmed"],
            "latencyMs": 14,
        }
        with root.child("context.assemble") as cspan:
            cspan.set(**observe(receipt))
        with root.child("compass.tool.execute") as tspan:
            tspan.native("type", "tool")
            tspan.set(
                tool_name="database_query",
                tool_operation="query",
                tool_evidence="execution_receipt",
                tool_call_id="call_1",
                status="ok",
            )
        root.complete("completed")
        root.end()
        assert observer.provider is not None
        observer.provider.force_flush()
    finally:
        observer.shutdown()

    names = [s.name for s in exported]
    assert "context.assemble" in names
    assert "compass.tool.execute" in names
    asm_span = next(s for s in exported if s.name == "context.assemble")
    assert asm_span.attributes["langfuse.observation.metadata.context_generation"] == 2
    assert (
        asm_span.attributes["langfuse.observation.metadata.prompts_used"]
        == "tasks/business_qa/system.md@v1"
    )
    tool_span = next(s for s in exported if s.name == "compass.tool.execute")
    assert tool_span.attributes["langfuse.observation.type"] == "tool"
    assert (
        tool_span.attributes["langfuse.observation.metadata.tool_evidence"] == "execution_receipt"
    )

    # 校验包含未登记键或超长属性的异常 Span 会被 GuardedExporter 整条拒绝
    guarded = GuardedExporter(_MemExporter(), "test-l21")
    bad_span: Any = SimpleNamespace(
        name="bad.span",
        instrumentation_scope=SimpleNamespace(name="compass.observability"),
        attributes={"langfuse.observation.metadata.raw_sql": "SELECT * FROM secret"},
        events=(),
    )
    guarded.export([bad_span])
    assert guarded.rejected == 1
    assert "raw_sql" not in privacy_fields({"raw_sql": "SELECT 1"})


def test_history_and_sse_revocation_redacts_messages_deltas_and_artifacts():
    """验证读时撤权统一脱敏历史快照与 SSE 增量，绝不泄露失权正文、增量或产物引用。"""
    from compass_agent.runtime.public_visibility import (
        REVOKED_MESSAGE_TEXT,
        redact_revoked_response,
    )
    from compass_agent.schemas import AgentResponse

    sid = str(uuid4())
    rid = str(uuid4())
    req_id = str(uuid4())
    mid_user = str(uuid4())
    mid_asst = str(uuid4())
    art_id = str(uuid4())
    now = "2026-12-01T00:00:00+00:00"

    snapshot = AgentResponse.model_validate(
        {
            "protocol": "compass.run",
            "version": 2,
            "sessionId": sid,
            "mode": "snapshot",
            "cursors": [{"runId": rid, "seq": "1-0"}],
            "page": {"nextCursor": None},
            "packets": [
                {
                    "packetId": "p1",
                    "runId": rid,
                    "seq": None,
                    "requestId": req_id,
                    "occurredAt": now,
                    "event": {
                        "type": "run.upsert",
                        "payload": {
                            "ordinal": 1,
                            "status": "completed",
                            "version": 1,
                            "reasonCode": None,
                            "recoveryStatus": "ready",
                            "cleanupStatus": "confirmed",
                        },
                    },
                },
                {
                    "packetId": "p2",
                    "runId": rid,
                    "seq": None,
                    "requestId": req_id,
                    "occurredAt": now,
                    "event": {
                        "type": "message.upsert",
                        "payload": {
                            "messageId": mid_user,
                            "ordinal": 1,
                            "role": "user",
                            "status": "completed",
                            "revision": 1,
                            "content": {"text": "查询两区域实付"},
                        },
                    },
                },
                {
                    "packetId": "p3",
                    "runId": rid,
                    "seq": None,
                    "requestId": req_id,
                    "occurredAt": now,
                    "event": {
                        "type": "message.upsert",
                        "payload": {
                            "messageId": mid_asst,
                            "ordinal": 2,
                            "role": "assistant",
                            "status": "completed",
                            "revision": 2,
                            "content": {"text": "东区 120 元，西区 80 元（失权后不可见）"},
                        },
                    },
                },
                {
                    "packetId": "p4",
                    "runId": rid,
                    "seq": None,
                    "requestId": req_id,
                    "occurredAt": now,
                    "event": {
                        "type": "view.upsert",
                        "payload": {
                            "objectId": art_id,
                            "revision": 1,
                            "kind": "artifact",
                            "value": {
                                "id": art_id,
                                "name": "pos-dashboard.json",
                                "mediaType": "application/json",
                                "byteSize": 512,
                                "sha256": "a" * 64,
                                "stepId": str(uuid4()),
                                "toolCallId": "delivery:dashboard",
                                "documentKind": "dashboard",
                                "origin": "model_delivery",
                            },
                        },
                    },
                },
            ],
        }
    )

    redacted = redact_revoked_response(
        snapshot,
        revoked_message_ids=frozenset({mid_asst}),
        revoked_artifact_ids=frozenset({art_id}),
        revoked_run_ids=frozenset({rid}),
    )
    # 用户问题保留，失权助手消息替换为安全提示，失权产物引用直接隐藏
    assert redacted is not None
    msg_events = [p.event for p in redacted.packets if p.event.type == "message.upsert"]
    assert len(msg_events) == 2
    assert msg_events[0].payload.content.text == "查询两区域实付"
    assert msg_events[1].payload.content.text == REVOKED_MESSAGE_TEXT
    assert not any(
        p.event.type == "view.upsert" and p.event.payload.kind == "artifact"
        for p in redacted.packets
    )

    # SSE delta 流中失权 Run 的原始文本增量必须被彻底丢弃（返回 None，调用方仅推进游标）
    delta = AgentResponse.model_validate(
        {
            "protocol": "compass.run",
            "version": 2,
            "sessionId": sid,
            "mode": "delta",
            "cursors": [{"runId": rid, "seq": "2-0"}],
            "page": None,
            "packets": [
                {
                    "packetId": "d1",
                    "runId": rid,
                    "seq": "2-0",
                    "requestId": req_id,
                    "occurredAt": now,
                    "event": {
                        "type": "message.delta",
                        "payload": {"messageId": mid_asst, "revision": 2, "text": "敏感明细 80 元"},
                    },
                }
            ],
        }
    )
    redacted_delta = redact_revoked_response(delta, revoked_run_ids=frozenset({rid}))
    assert redacted_delta is None


def test_p0_retail_lineage_and_snapshot_access_ref_collection():
    """回归验证 P0-1：逗号连接/双引号/长列列表不丢敏，以及 sec.allowed 采集与降级。"""
    from compass_agent.data_connections.retail_access_refs import (
        collect_retail_access_ref,
        extract_query_lineage,
    )
    from compass_agent.data_connections.transport import AuthorizedDatabaseBinding
    from pydantic import SecretStr

    # 1. 构造含 70 个前置占位列 + 末尾 unit_cost_cent 与逗号连接的 SQL，绝不可截断丢列
    filler_cols = ", ".join(f"col_{i}" for i in range(70))
    sql = (
        f'SELECT {filler_cols}, "unit_cost_cent" '
        'FROM "core"."order_header" oh, core.cost_entry ce WHERE oh.tenant_id = ce.tenant_id'
    )
    lineage = extract_query_lineage(sql)
    assert "core.order_header" in lineage.tables
    assert "core.cost_entry" in lineage.tables
    assert "unit_cost_cent" in lineage.candidate_columns

    # 2. 模拟只读快照游标：具备 sec.allowed(smallint,bigint) 时采集 retail_region 细粒度凭据
    binding = AuthorizedDatabaseBinding(
        tenant_id=TENANT_A,
        workspace_id=WS_GENERAL,
        connection_id=uuid4(),
        name="retail-local",
        role="retail_course_l21_101_ro",
        dsn=SecretStr("postgresql://readonly@127.0.0.1:55432/compass_retail"),
        revision=2,
    )

    class _FakeCursor:
        def __init__(self, *, has_sec: bool, region_rows: list[tuple]):
            self.has_sec = has_sec
            self.region_rows = region_rows
            self._rows: list[tuple] = []

        async def execute(self, stmt, params=None):
            text_sql = stmt.as_string() if hasattr(stmt, "as_string") else str(stmt)
            if "information_schema.columns" in text_sql:
                self._rows = [
                    ("tenant_id",),
                    ("region_id",),
                    ("paid_amount_cent",),
                    ("unit_cost_cent",),
                ]
            elif "to_regprocedure" in text_sql:
                assert "smallint,bigint" in text_sql
                self._rows = [(self.has_sec,)]
            elif "SELECT DISTINCT tenant_id, region_id" in text_sql:
                self._rows = list(self.region_rows)
            else:
                self._rows = []

        async def fetchall(self):
            return list(self._rows)

        async def fetchone(self):
            return self._rows[0] if self._rows else None

    ok_cursor = _FakeCursor(has_sec=True, region_rows=[(101, 1), (101, 2)])
    ref_ok = asyncio.run(
        collect_retail_access_ref(
            ok_cursor,
            binding,
            "SELECT paid_amount_cent, unit_cost_cent FROM core.channel_product_daily",
            relations=("core.channel_product_daily",),
        )
    )
    assert ref_ok.kind == "retail_region"
    assert ref_ok.retail_tenant_id == 101
    assert ref_ok.region_ids == (1, 2)
    assert "core.channel_product_daily.unit_cost_cent" in ref_ok.columns

    # 3. 缺失 sec.allowed 或出现 NULL region_id 时必须 Fail-Closed 降级为 ephemeral
    no_sec_ref = asyncio.run(
        collect_retail_access_ref(
            _FakeCursor(has_sec=False, region_rows=[(101, 1)]),
            binding,
            "SELECT paid_amount_cent FROM core.channel_product_daily",
            relations=("core.channel_product_daily",),
        )
    )
    assert no_sec_ref.kind == "ephemeral"

    null_region_ref = asyncio.run(
        collect_retail_access_ref(
            _FakeCursor(has_sec=True, region_rows=[(101, None)]),
            binding,
            "SELECT paid_amount_cent FROM core.channel_product_daily",
            relations=("core.channel_product_daily",),
        )
    )
    assert null_region_ref.kind == "ephemeral"


def test_p0_source_access_fail_closed_download_ephemeral_and_empty_fact_refs(tmp_path: Path):
    """回归验证 P0-2 与 P1-3：缺失/一次性来源全路径拦截，且空事实集仍拒绝伪造 factRefs。"""
    engine, _ = _make_seeded_engine(tmp_path)
    checker = SourceAccessChecker(engine)
    ctx = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=TENANT_A, workspace_id=WS_GENERAL),
        purpose="chat",
    )

    # refs=None 对 download / reopen / followup 全部返回 403 source_access_denied
    for purpose in ("download", "reopen", "followup"):
        with pytest.raises(ModelError) as exc:
            asyncio.run(checker.authorize_refs(ctx, None, purpose=purpose))  # type: ignore[arg-type]
        assert exc.value.code == "source_access_denied" and exc.value.status == 403

    # ephemeral 对 download / reopen / followup / recovery 全部拒绝
    eph = [
        AccessRef(
            tenant_id=str(TENANT_A),
            workspace_id=str(WS_GENERAL),
            binding=str(WS_GENERAL),
            revision="1",
            kind="ephemeral",
        ).to_dict()
    ]
    for purpose in ("download", "reopen", "followup", "recovery"):
        with pytest.raises(ModelError) as exc:
            asyncio.run(checker.authorize_refs(ctx, eph, purpose=purpose))  # type: ignore[arg-type]
        assert exc.value.code == "source_access_denied" and exc.value.status == 403

    # 未执行任何工具（accepted_fact_ids 为空集）时，模型伪造 factRefs 必须被宿主校验拒绝
    forged_dash = json.dumps(
        {
            "summary": "伪造看板摘要",
            "dashboard": {
                "schemaVersion": "1",
                "title": "伪造看板",
                "scopeLabel": "源山总部",
                "asOf": "2025-11-23",
                "widgets": [
                    {
                        "id": "w1",
                        "kind": "metric",
                        "title": "实付",
                        "value": 999,
                        "factRefs": ["call:fabricated"],
                    }
                ],
            },
        }
    )
    verdict_dash = validate_dashboard_delivery(forged_dash, accepted_fact_ids=frozenset())
    assert not verdict_dash.ok and any("fabricated" in e for e in verdict_dash.errors)

    forged_rep = json.dumps(
        {
            "summary": "伪造报告摘要",
            "title": "伪造周报",
            "markdown": "# 伪造周报\n\n这里包含足够长度的伪造经营分析正文内容。\n",
            "factRefs": ["call:fabricated_rep"],
        }
    )
    verdict_rep = validate_report_delivery(forged_rep, accepted_fact_ids=frozenset())
    assert not verdict_rep.ok and any("fabricated_rep" in e for e in verdict_rep.errors)


def test_p1_prompt_reader_thread_safety_and_tool_schema_guard(tmp_path: Path):
    """回归验证 P1-1 与 P1-2：多线程 LRU 安全、非法 description 拦截与 Schema 权威合入。"""
    from concurrent.futures import ThreadPoolExecutor

    from compass_agent.promptops.catalog import code_tool_definitions
    from compass_agent.promptops.reader import PromptReader
    from compass_agent.promptops.structured import apply_tool_asset, validate_tool

    engine, _ = _make_seeded_engine(tmp_path)
    reader = PromptReader(max_cache_entries=4)
    paths_pool = [
        ("tasks/business_qa/system.md", "shared/policies.json"),
        ("tasks/data_analysis/system.md", "shared/execution.json"),
        ("tasks/dashboard/system.md", "shared/tool-guidance.json"),
        ("tasks/business_report/system.md", "support/routing/scenes.json"),
    ]

    def _worker(idx: int) -> int:
        total = 0
        with Session(engine) as tx:
            for step in range(15):
                pair = paths_pool[(idx + step) % len(paths_pool)]
                loaded = reader.load_exact(tx, 1, pair)
                total += len(loaded)
        return total

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(8)))
    assert results == [30] * 8

    # 工具 parameters 内非法非字符串 description 必须被 validate_tool 拦截
    base_tool = code_tool_definitions()["database_query"]
    bad_params = json.loads(json.dumps(base_tool.function.parameters))
    bad_params["description"] = {"evil": 1}
    bad_body = json.dumps(
        {
            "name": base_tool.function.name,
            "description": "合法工具描述",
            "parameters": bad_params,
            "examples": [],
        }
    )
    parsed, issues = validate_tool("tools/database_query.json", bad_body, base_tool)
    assert parsed is None and any(i.code == "tool_schema_immutable" for i in issues)

    # apply_tool_asset 必须以代码 Schema 为唯一结构权威：旧资产即使删掉参数也不能破坏代码 Schema
    stale_asset = {
        "name": base_tool.function.name,
        "description": "线上旧代次工具说明",
        "parameters": {"type": "object", "properties": {}},
        "examples": [],
    }
    applied = apply_tool_asset(base_tool, stale_asset)
    assert applied.function.description == "线上旧代次工具说明"
    assert set(applied.function.parameters.keys()) == set(base_tool.function.parameters.keys())
