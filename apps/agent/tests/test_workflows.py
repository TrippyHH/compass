import asyncio
import base64
import os
import shutil
from datetime import date
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from compass_agent.main import app
from compass_agent.runtime import retail
from compass_agent.runtime.control import OwnerKey, RunControl
from compass_agent.schemas import (
    TenantScope,
    TrustedContext,
    WorkflowAssetPatch,
)
from compass_agent.workflows.assets import WorkflowAssetError, WorkflowAssets
from compass_agent.workflows.drafts import WorkflowDrafts
from compass_agent.workflows.profiles import (
    Periods,
    direct_budget_intent,
    parse_periods,
    weekly_intent,
)
from compass_agent.workflows.script import WorkflowScriptError, execute_script
from compass_agent.workflows.service import HybridWorkflows
from fastapi.testclient import TestClient

TOKEN = "agent-test-service-token"
DIGEST = "a" * 64


def context_for(
    *, tenant_id: UUID | None = None, workspace_id: UUID | None = None
) -> TrustedContext:
    return TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(
            kind="tenant",
            tenant_id=tenant_id or uuid4(),
            workspace_id=workspace_id or uuid4(),
        ),
        purpose="chat",
    )


def binding_for(context: TrustedContext) -> retail.RetailBinding:
    scope = context.scope
    assert isinstance(scope, TenantScope)
    return retail.RetailBinding(
        tenant_id=scope.tenant_id,
        workspace_id=scope.workspace_id,
        retail_tenant_id=101,
        release="retail-dev-test",
        digest=DIGEST,
        role="retail_a_east",
        schema="core",
    )


def result(
    *,
    dimension: str,
    paid: int,
    compare: int | None = None,
    rows: tuple[retail.RetailRow, ...] = (),
    status: str = "ok",
) -> retail.RetailQueryResult:
    baseline = retail.DateRange(date(2025, 11, 17), date(2025, 11, 24))
    current = retail.DateRange(date(2025, 11, 24), date(2025, 12, 1))
    return retail.RetailQueryResult(
        status=status,  # type: ignore[arg-type]
        dimension=dimension,  # type: ignore[arg-type]
        period=baseline,
        compare=current if compare is not None else None,
        channel_code="POS" if dimension == "product" else None,
        rows=rows,
        total_paid_cent=paid,
        total_compare_paid_cent=compare,
    )


def channel_rows(delta: int) -> tuple[retail.RetailRow, ...]:
    return (retail.RetailRow("POS", "门店", 1_200_000, 1_200_000 + delta, delta),)


class FakeRetail:
    def __init__(self) -> None:
        self.calls = 0

    def binding_for(self, context: TrustedContext) -> retail.RetailBinding:
        return binding_for(context)

    async def query(self, prepared, control=None):
        self.calls += 1
        params = prepared.params
        if params.compare is None:
            paid = 100_000 if params.period.start == date(2025, 11, 17) else 120_000
            return result(
                dimension="channel",
                paid=paid,
                rows=(retail.RetailRow("POS", "门店", paid, None, None),),
            )
        if params.dimension == "channel":
            return result(
                dimension="channel",
                paid=1_200_000,
                compare=900_000,
                rows=channel_rows(-300_000),
            )
        return result(
            dimension="product",
            paid=300_000,
            compare=200_000,
            rows=(
                retail.RetailRow("SPU1", "外套", 200_000, 100_000, -100_000),
                retail.RetailRow("SPU2", "跑鞋", 100_000, 80_000, -20_000),
            ),
        )


def periods() -> Periods:
    return Periods(date(2025, 11, 17), date(2025, 11, 24), date(2025, 11, 24), date(2025, 12, 1))


def control() -> RunControl:
    return RunControl(owner=OwnerKey(uuid4(), uuid4(), uuid4()), deadline_seconds=180)


def test_parse_periods_and_intents() -> None:
    value = parse_periods("比较 2025-11-10 至 2025-11-17 和 2025-11-17 至 2025-11-24")
    assert value.baseline_start == date(2025, 11, 10)
    assert value.current_end == date(2025, 11, 24)
    assert parse_periods("没有日期").baseline_start == date(2025, 11, 17)
    assert direct_budget_intent("为活动生成广告预算调整提案")
    assert weekly_intent("按标准复盘方法生成例会周报")
    assert not direct_budget_intent("解释指标变化")


def test_asset_save_dedupe_list_patch_and_scope(engine) -> None:
    service = WorkflowAssets(engine)
    context = context_for()
    first = service.save(
        context,
        name="渠道诊断",
        source="return {status: 'ok'}\r\n",
        entry_contract="channel_overview@1",
    )
    assert first.name == "渠道诊断"
    duplicate = service.save(
        context,
        name="另一个名字",
        source="return {status: 'ok'}\n",
        entry_contract="channel_overview@1",
    )
    assert duplicate.asset_id == first.asset_id
    assert duplicate.name == "渠道诊断"
    page = service.list(context)
    assert [item.asset_id for item in page.items] == [first.asset_id]
    renamed = service.patch(
        context,
        first.asset_id,
        WorkflowAssetPatch(name="新名称", metadata_revision=first.metadata_revision),
    )
    assert renamed.name == "新名称"
    assert renamed.metadata_revision == 2
    with pytest.raises(WorkflowAssetError) as conflict:
        service.patch(
            context,
            first.asset_id,
            WorkflowAssetPatch(name="过期", metadata_revision=1),
        )
    assert conflict.value.code == "conflict"
    other = context_for()
    with pytest.raises(WorkflowAssetError) as missing:
        service.get(other, first.asset_id)
    assert missing.value.code == "not_found"
    disabled = service.patch(
        context,
        first.asset_id,
        WorkflowAssetPatch(status="disabled", metadata_revision=2),
    )
    assert disabled.status == "disabled"
    assert service.list(context, active_only=True).items == []


def test_drafts_are_owner_scoped_and_expire(engine) -> None:
    drafts = WorkflowDrafts(ttl_seconds=1)
    context = context_for()
    draft = drafts.offer(
        context,
        name="渠道诊断",
        entry_contract="channel_overview@1",
        script_source="return {status: 'ok'}",
        args={"baseline": {}},
    )
    assert drafts.get(context, draft.draft_id).name == "渠道诊断"
    with pytest.raises(WorkflowAssetError):
        drafts.get(context_for(), draft.draft_id)
    import time

    time.sleep(1.1)
    with pytest.raises(WorkflowAssetError):
        drafts.get(context, draft.draft_id)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_runner_supports_parallel_and_rejects_invalid_script() -> None:
    async def dispatch(profile, value):
        return {"status": "ok", "evidenceRef": f"ev-{profile}", "evidenceRefs": [f"ev-{profile}"]}

    async def scenario():
        value = await execute_script(
            """const [a, b] = await parallel([
              () => agent("channel_compare", {}),
              () => agent("product_breakdown", {}),
            ]);
            return {status: "ok", evidenceRefs: [a.evidenceRef, b.evidenceRef]};""",
            {},
            dispatch,
            timeout=20,
        )
        assert value["evidenceRefs"] == ["ev-channel_compare", "ev-product_breakdown"]
        with pytest.raises(WorkflowScriptError):
            await execute_script("return {", {}, dispatch, timeout=20)

    asyncio.run(scenario())


def test_dynamic_workflow_runs_profiles_and_creates_draft(engine) -> None:
    context = context_for()
    assets = WorkflowAssets(engine)
    drafts = WorkflowDrafts()
    service = HybridWorkflows(assets=assets, drafts=drafts, retail_service=cast(Any, FakeRetail()))

    async def scenario():
        outcome = await service.run_dynamic(context, control(), periods())
        assert outcome.status == "ok"
        assert "渠道异动诊断" in outcome.report
        assert outcome.draft is not None
        saved = assets.save(
            context,
            name="渠道异动诊断",
            source=outcome.source,
            entry_contract=outcome.entry_contract,
        )
        reused = await service.run_dynamic(context, control(), periods(), asset=saved)
        assert reused.workflow.mode == "reused"
        assert reused.workflow.asset_id == saved.asset_id
        assert reused.draft is None

    asyncio.run(scenario())


def test_budget_proposal_waits_for_human(engine) -> None:
    service = HybridWorkflows(
        assets=WorkflowAssets(engine),
        drafts=WorkflowDrafts(),
        retail_service=cast(Any, FakeRetail()),
    )
    context = context_for()

    async def scenario():
        outcome = await service.run_budget(context, control(), periods())
        assert outcome.proposal is not None
        assert outcome.wait_id is not None
        assert outcome.proposal.adjustment_cent == -5000
        assert outcome.proposal.channel_code == "POS"

    asyncio.run(scenario())


def test_weekly_review_handles_two_periods_and_gap(engine) -> None:
    service = HybridWorkflows(
        assets=WorkflowAssets(engine),
        drafts=WorkflowDrafts(),
        retail_service=cast(Any, FakeRetail()),
    )
    context = context_for()

    async def scenario():
        outcome = await service.run_weekly(context, control(), periods())
        assert outcome.status == "ok"
        assert "本周概览" in outcome.report
        assert "渠道变化" in outcome.report
        gap = await service.run_weekly(
            context,
            control(),
            Periods(
                date(2025, 1, 1),
                date(2025, 1, 8),
                date(2025, 1, 8),
                date(2025, 1, 15),
            ),
        )
        assert gap.status in {"ok", "needs_data"}

    asyncio.run(scenario())


def headers_for(context: TrustedContext) -> dict[str, str]:
    raw = context.model_dump_json().encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {"Authorization": f"Bearer {TOKEN}", "X-Compass-Context": encoded}


def test_workflow_api_assets_and_drafts(engine) -> None:
    context = context_for()
    assets = WorkflowAssets(engine)
    drafts = WorkflowDrafts()
    previous_assets = getattr(app.state, "workflow_assets", None)
    previous_drafts = getattr(app.state, "workflow_drafts", None)
    app.state.workflow_assets = assets
    app.state.workflow_drafts = drafts
    try:
        with TestClient(app) as client:
            draft = drafts.offer(
                context,
                name="渠道诊断",
                entry_contract="channel_overview@1",
                script_source="return {status: 'ok'}",
                args={"baseline": {}},
            )
            detail = client.get(
                f"/v1/analysis/workflows/drafts/{draft.draft_id}", headers=headers_for(context)
            )
            assert detail.status_code == 200
            assert detail.json()["name"] == "渠道诊断"
            confirmed = client.post(
                f"/v1/analysis/workflows/drafts/{draft.draft_id}/confirm",
                headers=headers_for(context),
                json={"name": "保存后的名称"},
            )
            assert confirmed.status_code == 200
            asset = confirmed.json()
            listing = client.get("/v1/analysis/workflows", headers=headers_for(context))
            assert listing.status_code == 200
            assert listing.json()["items"][0]["asset_id"] == asset["asset_id"]
            patched = client.patch(
                f"/v1/analysis/workflows/{asset['asset_id']}",
                headers=headers_for(context),
                json={"name": "改名", "metadata_revision": 1},
            )
            assert patched.status_code == 200
            assert patched.json()["name"] == "改名"
            other = context_for()
            assert (
                client.get(
                    f"/v1/analysis/workflows/{asset['asset_id']}",
                    headers=headers_for(other),
                ).status_code
                == 404
            )
    finally:
        app.state.workflow_assets = previous_assets
        app.state.workflow_drafts = previous_drafts


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_runner_works_on_windows_selector_loop() -> None:
    policy_type = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if os.name != "nt" or policy_type is None:
        pytest.skip("Windows Selector loop only")

    async def scenario():
        async def dispatch(profile: str, value: dict) -> dict:
            raise AssertionError("no child expected")

        return await execute_script("return { status: 'ok', evidenceRefs: [] };", {}, dispatch)

    old = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(policy_type())
    try:
        value = asyncio.run(scenario())
    finally:
        asyncio.set_event_loop_policy(old)
    assert value == {"status": "ok", "evidenceRefs": []}
