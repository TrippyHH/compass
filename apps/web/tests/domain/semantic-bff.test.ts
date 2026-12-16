/** 第 22 课 Web BFF 路由、目录注册、错误码与语义契约单元测试。 */
import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import { MODEL_ERRORS, modelErrorMessage } from "@/contracts/model-errors";
import { isModelContract } from "@/contracts/model-contract";
import { PAGE_CATALOG } from "@/lib/page-catalog";
import { isDurableAnalysisRoute } from "@/server/http/durable-analysis-handler";
import { compileAggregateBinding } from "@/server/modules/semantic/public";

describe("Lesson 22 Web semantic BFF & contract integration", () => {
  it("将 admin/data/metrics 标记为已实现并纳入导航目录", () => {
    const page = PAGE_CATALOG.find((p) => p.id === "data-metrics");
    expect(page).toBeDefined();
    expect(page?.path).toBe("admin/data/metrics");
    expect(page?.kind).toBe("implemented");
  });

  it("在 Durable Analysis BFF 放行 semantic-results 路由", () => {
    const req = new Request("http://127.0.0.1:8100/api/web/v1/analysis/runs/00000000-0000-4000-8000-000000000001/semantic-results");
    expect(
      isDurableAnalysisRoute(
        "analysis/runs/00000000-0000-4000-8000-000000000001/semantic-results",
        req,
      ),
    ).toBe(true);
  });

  it("完整映射 8 个语义错误码并能校验 OpenAPI 生成的语义扩展契约", () => {
    const expectedCodes = [
      "semantic_unavailable",
      "semantic_access_denied",
      "semantic_offer_not_found",
      "semantic_offer_expired",
      "semantic_choice_stale",
      "semantic_binding_mismatch",
      "semantic_as_of_out_of_range",
      "semantic_invalid_parameters",
    ] as const;
    for (const code of expectedCodes) {
      expect(Object.hasOwn(MODEL_ERRORS, code)).toBe(true);
      expect(modelErrorMessage(code)).not.toContain("手动重试");
    }

    // 校验 DecisionCommand 支持 choiceId / customDefinition 等第 22 课扩展字段
    expect(
      isModelContract("DecisionCommand", {
        requestId: "11111111-1111-4111-8111-111111111111",
        expectedVersion: 2,
        waitId: "22222222-2222-4222-8222-222222222222",
        proposalId: "33333333-3333-4333-8333-333333333333",
        proposalRevision: 1,
        proposalDigest: "a".repeat(64),
        decisionId: "44444444-4444-4444-8444-444444444444",
        decision: "approve",
        choiceId: "55555555-5555-4555-8555-555555555555:66666666-6666-4666-8666-666666666666",
      }),
    ).toBe(true);

    // 校验 SemanticResultActionRequest 契约
    expect(
      isModelContract("SemanticResultActionRequest", {
        offerId: "77777777-7777-4777-8777-777777777777",
        action: "save",
        requestKey: "save-1",
      }),
    ).toBe(true);
  });

  it("compileAggregateBinding 拒绝非法表名注入并正确生成参数化 SQL 与摘要", () => {
    const compiled = compileAggregateBinding({
      table: "retail_course.channel_product_daily",
      aggregation: "sum",
      measureColumn: "paid_amount_cent",
      timeColumn: "report_date",
      unit: "cny_cent",
      dimensions: [{ key: "channel", column: "channel_id" }],
      filterColumns: [{ key: "channel_id", column: "channel_id" }],
    });
    expect(compiled.sqlBody).toContain("$1::jsonb");
    expect(compiled.sqlBody).toContain("$2::jsonb");
    expect(compiled.targetHash).toMatch(/^[0-9a-f]{64}$/);

    expect(() =>
      compileAggregateBinding({
        table: "retail_course.channel_product_daily; DROP TABLE users;--",
        aggregation: "sum",
        measureColumn: "paid_amount_cent",
        timeColumn: "report_date",
        unit: "cny_cent",
      }),
    ).toThrow();
  });
});
