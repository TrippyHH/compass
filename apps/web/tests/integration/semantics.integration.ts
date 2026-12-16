import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
vi.mock("server-only", () => ({}));
import pg from "pg";
import { randomUUID } from "node:crypto";
import { provision } from "../../scripts/db-provision.mjs";
import { migrate } from "../../scripts/db-migrate.mjs";
import { seedTeaching, fixtureId } from "../../scripts/db-seed.mjs";
import {
  installRetailSemanticsV1,
  publishRetailSemanticsV2,
  publishRetailSemanticsV3,
} from "../../scripts/retail-semantic-release.mjs";
import type { SqlClient } from "../../src/server/platform/db";
import {
  approveBusinessRevision,
  approveDataRevision,
  archiveAsset,
  batchUpdateAssetGrants,
  compileAggregateBinding,
  createOrUpdateDraft,
  getAssetDetail,
  getWorkspaceBinding,
  listCatalogAssets,
  opBinding,
  opContext,
  opGlossary,
  opManifest,
  opResolve,
  opSearch,
  opVerifyAccess,
  publishApprovedRevision,
  recordBindingTrial,
  resolveSemanticActor,
  returnRevision,
  reviewRevision,
  revokeSemanticTarget,
  rollbackPartitionRelease,
  saveAndPublishAsset,
  setScopeGrant,
  setScopeMembership,
  submitRevision,
  upsertExecutionBinding,
} from "../../src/server/modules/semantic/public";

// 第 22 课 Web 语义治理真 PostgreSQL 17 集成测试（隔离临时库，测完自动清理）
let admin: pg.Client;
let adminUrl: URL;
let runtimeUrl: URL;
let managementUrl: URL;
let testDbName = "";
let testMigrationUrl = "";
let testRuntimeUrl = "";

const T101 = fixtureId(10);
const W101 = fixtureId(20);
const T102 = fixtureId(11);
const W102 = fixtureId(22);
const U_PLATFORM = fixtureId(1);
const U_ADMIN_101 = fixtureId(2);
const U_ANALYST_101 = fixtureId(3);
const U_VIEWER_101 = fixtureId(4);
const U_AUDITOR_101 = fixtureId(5);
const U_ADMIN_102 = fixtureId(6);

async function withRuntimeTx<T>(work: (client: SqlClient) => Promise<T>): Promise<T> {
  const client = new pg.Client({ connectionString: testRuntimeUrl });
  await client.connect();
  try {
    await client.query("BEGIN");
    const out = await work(client as unknown as SqlClient);
    await client.query("COMMIT");
    return out;
  } catch (error) {
    await client.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await client.end();
  }
}

beforeAll(async () => {
  const adminValue = process.env.WEB_TEST_ADMIN_URL;
  const runtimeValue = process.env.WEB_TEST_DATABASE_URL;
  const migrationValue = process.env.WEB_TEST_MIGRATION_DATABASE_URL;
  if (!adminValue || !runtimeValue || !migrationValue) {
    throw new Error("Explicit WEB_TEST_ADMIN_URL / WEB_TEST_DATABASE_URL / WEB_TEST_MIGRATION_DATABASE_URL required.");
  }
  adminUrl = new URL(adminValue);
  runtimeUrl = new URL(runtimeValue);
  managementUrl = new URL(migrationValue);
  admin = new pg.Client({ connectionString: adminUrl.href });
  await admin.connect();

  testDbName = `compass_web_test_sem_${randomUUID().slice(0, 8)}`;
  const mig = new URL(managementUrl);
  const rt = new URL(runtimeUrl);
  mig.pathname = rt.pathname = `/${testDbName}`;
  testMigrationUrl = mig.href;
  testRuntimeUrl = rt.href;

  process.env.WEB_PROVISION_DATABASE_URL = adminUrl.href;
  process.env.WEB_MIGRATION_DATABASE_URL = testMigrationUrl;
  process.env.WEB_DATABASE_URL = testRuntimeUrl;

  await provision();
  await migrate({ url: testMigrationUrl });
  await seedTeaching("Compass-L22-Test-Pass!1", testMigrationUrl);
  await installRetailSemanticsV1(testMigrationUrl);
  await publishRetailSemanticsV2(testMigrationUrl);
  await publishRetailSemanticsV3(testMigrationUrl);
}, 30_000);

afterAll(async () => {
  if (admin) {
    if (testDbName) {
      await admin.query(`DROP DATABASE IF EXISTS "${testDbName}" WITH (FORCE)`);
    }
    await admin.end();
  }
});

describe("Lesson 22 Web Semantic Governance (Real PG17)", () => {
  it("enforces multi-tenant isolation, personal ownership, glossary projection, and batch asset grants", async () => {
    await withRuntimeTx(async (client) => {
      const actor101 = await resolveSemanticActor(client, U_ANALYST_101, T101, W101);
      const actor102 = await resolveSemanticActor(client, U_ADMIN_102, T102, W102);
      const admin101 = await resolveSemanticActor(client, U_ADMIN_101, T101, W101);

      // 1. 清单钉住与上下文投影：101 销售分析师可见平台订单数、销售支付 GMV、个人指标；不可见 102 资产
      const manifest101 = await opManifest(client, actor101);
      expect(manifest101.hasRegistry).toBe(true);
      expect(manifest101.runFacts.tenantName).toBe("远山零售");

      const ctx101 = await opContext(client, actor101, { question: "上月销售额和下单数是多少" });
      expect(ctx101.terms.length).toBeGreaterThanOrEqual(5);
      expect(ctx101.matchedAssets.length).toBeGreaterThanOrEqual(1);
      expect(ctx101.matchedAssets.length).toBeLessThanOrEqual(8);

      // 2. 共享词表模式仅返回非个人共享术语
      const glossary = await opGlossary(client, actor101, {});
      expect(glossary.terms.every((t) => t.kind === "term" && t.usageScopeKind !== "personal")).toBe(true);

      // 3. 平台公共指标对 101 与 102 均可检索，且 101 个人指标对 101 租户管理员和 102 均不可编辑/不可见
      const search102 = await opSearch(client, actor102, { query: "下单订单数", kinds: ["metric"] });
      expect(search102.items.some((i) => i.code === "sales.order_count")).toBe(true);

      const personalSearchAdmin = await opSearch(client, admin101, {
        query: "个人渠道净现金流",
        kinds: ["metric"],
      });
      expect(personalSearchAdmin.items).toHaveLength(0);

      const personalSearchSelf = await opSearch(client, actor101, {
        query: "个人渠道净现金流",
        kinds: ["metric"],
      });
      expect(personalSearchSelf.items).toHaveLength(1);
      const personalMetricId = personalSearchSelf.items[0].assetId;

      // 租户管理员试图编辑他人个人指标必须被拒（AC-11）
      await expect(
        saveAndPublishAsset(client, admin101, {
          requestKey: `admin-tamper-${randomUUID()}`,
          assetId: personalMetricId,
          kind: "metric",
          code: "personal.channel_net_cash",
          domain: "sales",
          name: "被篡改个人指标",
          summary: "不应成功",
          unit: "cny_cent",
          definition: { formula: "1", grain: "x", eventTimeField: "t" },
        }),
      ).rejects.toMatchObject({ code: "forbidden" });

      // 4. 批量资产授权：默认 101 销售分析师看不到财务确认收入，管理员按成员授予后可见，撤销后再度不可见
      const revBefore = await opSearch(client, actor101, { query: "确认收入", kinds: ["metric"] });
      expect(revBefore.items.some((i) => i.code === "finance.recognized_revenue")).toBe(false);

      const adminRevSearch = await opSearch(client, admin101, { query: "确认收入", kinds: ["metric"] });
      const revMetricId = adminRevSearch.items.find((i) => i.code === "finance.recognized_revenue")!.assetId;

      await batchUpdateAssetGrants(client, admin101, {
        mode: "member",
        targetIds: [U_ANALYST_101],
        assetIds: [revMetricId],
        active: true,
        requestKey: `grant-rev-${randomUUID()}`,
      });
      const revAfterGrant = await opSearch(client, actor101, { query: "确认收入", kinds: ["metric"] });
      expect(revAfterGrant.items.some((i) => i.code === "finance.recognized_revenue")).toBe(true);

      // 撤销授权后立即从可见视图消失
      await batchUpdateAssetGrants(client, admin101, {
        mode: "member",
        targetIds: [U_ANALYST_101],
        assetIds: [revMetricId],
        active: false,
        requestKey: `revoke-rev-${randomUUID()}`,
      });
      const revAfterRevoke = await opSearch(client, actor101, { query: "确认收入", kinds: ["metric"] });
      expect(revAfterRevoke.items.some((i) => i.code === "finance.recognized_revenue")).toBe(false);
    });
  });

  it("enforces compile validation, separation of duties, trial gate, CAS publish, canary, rollback, and revocation", async () => {
    await withRuntimeTx(async (client) => {
      // 授予 101 销售分析师建草稿与查询权，授予 viewer 业务审批职责、auditor 数据审批职责（严格三人分离）
      await client.query(
        `UPDATE web.workspace_member
         SET permission_keys = ARRAY['module.analysis','semantics.read','semantics.draft','semantics.query']
         WHERE tenant_id = $1 AND workspace_id = $2 AND role_key = 'analyst'`,
        [T101, W101],
      );
      await client.query(
        `UPDATE web.workspace_member
         SET permission_keys = ARRAY['module.reports','semantics.read','semantics.approve']
         WHERE tenant_id = $1 AND workspace_id = $2 AND role_key = 'viewer'`,
        [T101, W101],
      );
      await client.query(
        `UPDATE web.workspace_member
         SET permission_keys = ARRAY['module.admin.overview','semantics.read','semantics.approve']
         WHERE tenant_id = $1 AND workspace_id = $2 AND role_key = 'auditor'`,
        [T101, W101],
      );

      const admin101 = await resolveSemanticActor(client, U_ADMIN_101, T101, W101);
      const salesScope = (
        await client.query<{ scope_id: string }>(
          "SELECT scope_id FROM web.semantic_scopes WHERE tenant_id = $1 AND kind = 'department' AND department_key = 'sales'",
          [T101],
        )
      ).rows[0].scope_id;
      const tenantScope = (
        await client.query<{ scope_id: string }>(
          "SELECT scope_id FROM web.semantic_scopes WHERE tenant_id = $1 AND kind = 'tenant'",
          [T101],
        )
      ).rows[0].scope_id;

      await setScopeGrant(client, admin101, { scopeId: salesScope, userId: U_ANALYST_101, duty: "maintain", active: true });
      await setScopeGrant(client, admin101, { scopeId: salesScope, userId: U_VIEWER_101, duty: "approve_business", active: true });
      await setScopeGrant(client, admin101, { scopeId: salesScope, userId: U_AUDITOR_101, duty: "approve_data", active: true });
      await setScopeMembership(client, admin101, { scopeId: salesScope, userId: U_VIEWER_101, active: true });

      const author = await resolveSemanticActor(client, U_ANALYST_101, T101, W101);
      const bizReviewer = await resolveSemanticActor(client, U_VIEWER_101, T101, W101);
      const dataReviewer = await resolveSemanticActor(client, U_AUDITOR_101, T101, W101);
      const actor102 = await resolveSemanticActor(client, U_ADMIN_102, T102, W102);

      // 1. 受控聚合编译器拒绝非法标识符，允许白名单表列编译
      expect(() =>
        compileAggregateBinding({
          table: "retail_course.order_header; DROP TABLE x",
          measureColumn: "order_id",
          aggregation: "count",
          timeColumn: "ordered_at",
          unit: "order",
        }),
      ).toThrow();
      const compiled = compileAggregateBinding({
        table: "retail_course.order_header",
        measureColumn: "payable_cent",
        aggregation: "sum",
        timeColumn: "ordered_at",
        unit: "cny_cent",
        dimensions: [{ key: "channel", column: "channel_id" }],
      });
      expect(compiled.sqlBody).toContain("$1::jsonb");
      expect(compiled.targetHash).toMatch(/^[0-9a-f]{64}$/);

      // 2. 创建草稿（缺公式时送审必须被 422 阻断）
      const badDraft = await createOrUpdateDraft(client, author, {
        requestKey: `bad-draft-${randomUUID()}`,
        kind: "metric",
        code: "sales.canary_payable",
        domain: "sales",
        ownerScopeId: salesScope,
        usageScopeId: salesScope,
        name: "应付金额（灰度测试）",
        summary: "测试指标",
        unit: "cny_cent",
        definition: { grain: "order_header" },
      });
      await expect(
        submitRevision(client, author, badDraft.versionId, {
          requestKey: `bad-submit-${randomUUID()}`,
          expectedContentHash: badDraft.contentHash,
        }),
      ).rejects.toMatchObject({ code: "validation_failed" });

      // 补齐公式与业务时钟后创建合法修订，并挂接工作区绑定
      const goodDraft = await createOrUpdateDraft(client, author, {
        requestKey: `good-draft-${randomUUID()}`,
        assetId: badDraft.assetId,
        expectedContentHash: badDraft.contentHash,
        kind: "metric",
        code: "sales.canary_payable",
        domain: "sales",
        ownerScopeId: salesScope,
        usageScopeId: salesScope,
        name: "应付金额（灰度测试）",
        summary: "按 ordered_at 统计订单应付金额",
        unit: "cny_cent",
        definition: {
          formula: "SUM(order_header.payable_cent)",
          grain: "order_header",
          eventTimeField: "order_header.ordered_at",
          allowedDimensions: ["total", "day", "channel"],
        },
      });

      const fakeConnId = randomUUID();
      const binding = await upsertExecutionBinding(client, admin101, {
        requestKey: `bind-${randomUUID()}`,
        versionId: goodDraft.versionId,
        mode: "aggregate",
        connectionId: fakeConnId,
        compileSpec: {
          table: "retail_course.order_header",
          measureColumn: "payable_cent",
          aggregation: "sum",
          timeColumn: "ordered_at",
          unit: "cny_cent",
          dimensions: [{ key: "channel", column: "channel_id" }],
        },
      });

      // 跨工作区访问绑定返回 404
      await expect(getWorkspaceBinding(client, actor102, binding.bindingId, false)).rejects.toMatchObject({
        code: "not_found",
      });

      // 送审 -> 作者自审被拒 -> 越级数据审批被拒 -> 业务专家通过 -> 未试算数据审批被 422 阻断
      await submitRevision(client, author, goodDraft.versionId, {
        requestKey: `sub-${randomUUID()}`,
        expectedContentHash: goodDraft.contentHash,
        bindingId: binding.bindingId,
      });
      await expect(
        approveBusinessRevision(client, author, goodDraft.versionId, { requestKey: `self-biz-${randomUUID()}` }),
      ).rejects.toMatchObject({ code: "forbidden" });
      await expect(
        approveDataRevision(client, dataReviewer, goodDraft.versionId, { requestKey: `skip-biz-${randomUUID()}` }),
      ).rejects.toMatchObject({ code: "conflict" });

      await approveBusinessRevision(client, bizReviewer, goodDraft.versionId, {
        requestKey: `ok-biz-${randomUUID()}`,
        comment: "口径含义准确",
      });
      // 同一业务审批人试图兼任数据审批被拒
      await expect(
        approveDataRevision(client, bizReviewer, goodDraft.versionId, { requestKey: `same-rev-${randomUUID()}` }),
      ).rejects.toMatchObject({ code: "validation_failed" }); // 先触发未试算阻断或职责分离
      // 未通过试算的数据审批被阻断
      await expect(
        approveDataRevision(client, dataReviewer, goodDraft.versionId, { requestKey: `no-trial-${randomUUID()}` }),
      ).rejects.toMatchObject({ code: "validation_failed" });

      // 记录通过的独立预期试算回执 -> 数据负责人批准通过
      await recordBindingTrial(client, admin101, binding.bindingId, {
        expectedTargetHash: binding.targetHash,
        params: { start: "2025-09-01", end: "2025-10-01", as_of: "2026-04-01T00:00:00+08:00" },
        expectedValue: 10000,
        actualValue: 10000,
        actualStatus: "OK",
        rowCount: 1,
      });
      await approveDataRevision(client, dataReviewer, goodDraft.versionId, {
        requestKey: `ok-data-${randomUUID()}`,
        comment: "试算通过",
      });

      // 读取当前分区 generation，用过期 generation 发布必须报 409 CAS 冲突
      const headBefore = (
        await client.query<{ generation: string; stable_release_id: string }>(
          "SELECT generation, stable_release_id FROM web.semantic_release_head WHERE partition_scope_id = $1",
          [tenantScope],
        )
      ).rows[0];
      const genNow = Number(headBefore.generation);
      await expect(
        publishApprovedRevision(client, admin101, goodDraft.versionId, {
          requestKey: `stale-pub-${randomUUID()}`,
          expectedGeneration: genNow - 1,
          channel: "canary",
          audience: { userIds: [U_ANALYST_101] },
        }),
      ).rejects.toMatchObject({ code: "conflict" });

      // 灰度仅放量给 U_ANALYST_101：分析师可见且可解析该指标，U_VIEWER_101 仍看不到灰度指标
      const canary = await publishApprovedRevision(client, admin101, goodDraft.versionId, {
        requestKey: `canary-pub-${randomUUID()}`,
        expectedGeneration: genNow,
        channel: "canary",
        audience: { userIds: [U_ANALYST_101] },
      });
      const resAnalyst = await opResolve(client, author, {
        mention: "应付金额（灰度测试）",
        parameters: { start: "2025-09-01", end: "2025-10-01" },
      });
      expect(resAnalyst.status).toBe("resolved");
      if (resAnalyst.status === "resolved") {
        expect(resAnalyst.binding.bindingId).toBe(binding.bindingId);
        expect(resAnalyst.previousEqualWindow).toEqual({ start: "2025-08-02", end: "2025-09-01" });
      }
      const resViewer = await opResolve(client, bizReviewer, {
        mention: "应付金额（灰度测试）",
        parameters: { start: "2025-09-01", end: "2025-10-01" },
      });
      expect(resViewer.status).toBe("no_match");

      // 撤销绑定后，实时 opBinding 与 opVerifyAccess 立即拒绝
      await revokeSemanticTarget(client, admin101, {
        requestKey: `rev-bind-${randomUUID()}`,
        partitionScopeId: tenantScope,
        targetKind: "binding",
        targetId: binding.bindingId,
        reason: "演练实时撤权",
      });
      await expect(
        opBinding(client, author, {
          assetId: goodDraft.assetId,
          versionId: goodDraft.versionId,
          bindingId: binding.bindingId,
        }),
      ).rejects.toMatchObject({ code: "forbidden" });
      const verifyAfter = await opVerifyAccess(client, author, {
        refs: [
          {
            kind: "semantic_binding",
            assetId: goodDraft.assetId,
            versionId: goodDraft.versionId,
            bindingId: binding.bindingId,
          },
        ],
      });
      expect(verifyAfter.allAllowed).toBe(false);

      // 回滚稳定版并清空灰度指针
      const rb = await rollbackPartitionRelease(client, admin101, {
        requestKey: `rb-${randomUUID()}`,
        partitionScopeId: tenantScope,
        targetReleaseId: headBefore.stable_release_id,
        expectedGeneration: canary.generation,
        clearCanary: true,
        reason: "验证回滚与清空灰度",
      });
      expect(rb.generation).toBe(canary.generation + 1);
    });
  });

  it("handles disambiguation choices, query_forbidden, immediate publish, and archive reference check", async () => {
    await withRuntimeTx(async (client) => {
      const admin101 = await resolveSemanticActor(client, U_ADMIN_101, T101, W101);
      const viewer101 = await resolveSemanticActor(client, U_VIEWER_101, T101, W101);

      // 1. 管理员同时可见 支付 GMV / 现金流净 GMV / 确认收入，问含糊「销售额」必须返回 needs_clarification（≤3 项）
      const ambig = await opResolve(client, admin101, {
        mention: "销售额",
        parameters: { start: "2025-09-01", end: "2025-10-01" },
      });
      expect(ambig.status).toBe("needs_clarification");
      if (ambig.status === "needs_clarification") {
        expect(ambig.choices.length).toBeGreaterThanOrEqual(2);
        expect(ambig.choices.length).toBeLessThanOrEqual(3);
      }

      // 2. 无 semantics.query 权限的 viewer 指定「现金流净 GMV」必须返回 query_forbidden
      const noQuery = await opResolve(client, viewer101, {
        mention: "现金流净 GMV",
        parameters: { start: "2025-09-01", end: "2025-10-01" },
      });
      expect(noQuery.status).toBe("query_forbidden");

      // 3. 管理页新建资产保存即生效，随后归档从清单移除且保留历史
      const created = await saveAndPublishAsset(client, admin101, {
        requestKey: `pub-now-${randomUUID()}`,
        kind: "term",
        code: "term.quick_demo",
        domain: "sales",
        name: "即时发布测试词条",
        summary: "保存后立即进入有效清单",
        definition: { examples: ["测试"] },
      });
      const listAfterCreate = await listCatalogAssets(client, admin101, {
        kind: "term",
        q: "即时发布测试词条",
      });
      expect(listAfterCreate.items.some((i) => i.assetId === created.assetId)).toBe(true);

      await archiveAsset(client, admin101, created.assetId, {
        requestKey: `arch-now-${randomUUID()}`,
        expectedContentHash: created.contentHash,
      });
      const listAfterArchive = await listCatalogAssets(client, admin101, {
        kind: "term",
        q: "即时发布测试词条",
      });
      expect(listAfterArchive.items.some((i) => i.assetId === created.assetId)).toBe(false);
    });
  });

  it("ensures platform admin actor resolves cleanly", async () => {
    await withRuntimeTx(async (client) => {
      const platform = await resolveSemanticActor(client, U_PLATFORM, T101, W101);
      expect(platform.isPlatformAdmin).toBe(true);
    });
  });

  it("enforces cross-tenant governance isolation, draft privacy, canary promotion, and scopeFilter", async () => {
    await withRuntimeTx(async (client) => {
      const admin101 = await resolveSemanticActor(client, U_ADMIN_101, T101, W101);
      const analyst101 = await resolveSemanticActor(client, U_ANALYST_101, T101, W101);
      const admin102 = await resolveSemanticActor(client, U_ADMIN_102, T102, W102);

      // 1. 个人未送审草稿严禁被同租户管理员或跨租户管理员通过 detail/review 读取（P0-7）
      const personalDraft = await createOrUpdateDraft(client, analyst101, {
        requestKey: `priv-draft-${randomUUID()}`,
        kind: "metric",
        code: "personal.secret_margin",
        domain: "sales",
        name: "个人私有毛利草稿",
        summary: "仅本人可见的草稿",
        unit: "cny_cent",
        definition: {
          formula: "a - b",
          grain: "order",
          eventTimeField: "ordered_at",
        },
      });
      await expect(getAssetDetail(client, admin101, personalDraft.assetId)).rejects.toMatchObject({
        code: "not_found",
      });
      await expect(reviewRevision(client, admin101, personalDraft.versionId)).rejects.toMatchObject({
        code: "not_found",
      });
      await expect(reviewRevision(client, admin102, personalDraft.versionId)).rejects.toMatchObject({
        code: "not_found",
      });

      // 2. 送审后：跨租户管理员审批/退回/撤销/回滚一律 404，同租户无权 viewer 退回 403（P0-5）
      await submitRevision(client, analyst101, personalDraft.versionId, {
        requestKey: `priv-sub-${randomUUID()}`,
        expectedContentHash: personalDraft.contentHash,
      });
      await expect(
        approveBusinessRevision(client, admin102, personalDraft.versionId, {
          requestKey: `xt-biz-${randomUUID()}`,
        }),
      ).rejects.toMatchObject({ code: "not_found" });
      await expect(
        returnRevision(client, admin102, personalDraft.versionId, {
          requestKey: `xt-ret-${randomUUID()}`,
          comment: "跨租户越权退回",
        }),
      ).rejects.toMatchObject({ code: "not_found" });
      // 移除 viewer 的审批权限后验证无权成员退回被拒
      await client.query(
        `UPDATE web.workspace_member
         SET permission_keys = ARRAY['module.reports','semantics.read']
         WHERE tenant_id = $1 AND workspace_id = $2 AND role_key = 'viewer'`,
        [T101, W101],
      );
      const plainViewer = await resolveSemanticActor(client, U_VIEWER_101, T101, W101);
      await expect(
        returnRevision(client, plainViewer, personalDraft.versionId, {
          requestKey: `unpriv-ret-${randomUUID()}`,
          comment: "无权退回",
        }),
      ).rejects.toMatchObject({ code: "forbidden" });

      // 3. 跨租户回滚与撤销分区必须被拒绝（P0-5）
      const t101Scope = (
        await client.query<{ scope_id: string }>(
          "SELECT scope_id FROM web.semantic_scopes WHERE tenant_id = $1 AND kind = 'tenant'",
          [T101],
        )
      ).rows[0].scope_id;
      const t101Head = (
        await client.query<{ stable_release_id: string; generation: string }>(
          "SELECT stable_release_id, generation FROM web.semantic_release_head WHERE partition_scope_id = $1",
          [t101Scope],
        )
      ).rows[0];
      await expect(
        rollbackPartitionRelease(client, admin102, {
          requestKey: `xt-rb-${randomUUID()}`,
          partitionScopeId: t101Scope,
          targetReleaseId: t101Head.stable_release_id,
          expectedGeneration: Number(t101Head.generation),
          reason: "跨租户回滚",
        }),
      ).rejects.toMatchObject({ code: "not_found" });
      await expect(
        revokeSemanticTarget(client, admin102, {
          requestKey: `xt-rev-${randomUUID()}`,
          partitionScopeId: t101Scope,
          targetKind: "release",
          targetId: t101Head.stable_release_id,
          reason: "跨租户撤销",
        }),
      ).rejects.toMatchObject({ code: "not_found" });

      // 4. opSearch scopeFilter: all / shared / personal 均生效（P1）
      const allSearch = await opSearch(client, analyst101, { query: "", kinds: ["metric"], scopeFilter: "all" });
      const sharedSearch = await opSearch(client, analyst101, { query: "", kinds: ["metric"], scopeFilter: "shared" });
      const personalSearch = await opSearch(client, analyst101, { query: "", kinds: ["metric"], scopeFilter: "personal" });
      expect(allSearch.total).toBeGreaterThanOrEqual(sharedSearch.total);
      expect(sharedSearch.items.every((i) => i.usageScopeKind !== "personal")).toBe(true);
      expect(personalSearch.items.every((i) => i.usageScopeKind === "personal")).toBe(true);
      expect(personalSearch.total).toBeGreaterThanOrEqual(1);

      // 5. compileAggregateBinding 拒绝空 IN 列表并强制 c.tid IS NOT NULL（P1）
      expect(() =>
        compileAggregateBinding({
          table: "retail_course.order_header",
          measureColumn: "payable_cent",
          aggregation: "sum",
          timeColumn: "ordered_at",
          unit: "cny_cent",
          staticWhere: [{ column: "status", op: "IN", value: [] }],
        }),
      ).toThrow();
      const safeCompiled = compileAggregateBinding({
        table: "retail_course.order_header",
        measureColumn: "payable_cent",
        aggregation: "sum",
        timeColumn: "ordered_at",
        unit: "cny_cent",
      });
      expect(safeCompiled.sqlBody).toContain("c.tid IS NOT NULL");
      expect(safeCompiled.sqlBody).not.toContain("c.tid IS NULL");
    });
  });
});
