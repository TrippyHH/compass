import { expect, it, vi } from "vitest";
import type { MetricView } from "@/contracts/semantic";
import type { Context } from "@/server/modules/semantic/access";
import { registry } from "@/server/modules/semantic/runtime";
import { published } from "@/server/modules/semantic/catalog";

vi.mock("server-only", () => ({}));
vi.mock("@/server/modules/semantic/catalog", async (original) => ({
  ...(await original<typeof import("@/server/modules/semantic/catalog")>()),
  published: vi.fn(),
  releases: async () => [],
}));

function asset(id: string, name: string, enabled: boolean, aliases: string[] = []) {
  return {
    asset_id: id,
    kind: "metric",
    name,
    version_id: id,
    version_no: 1,
    code: "code." + id,
    aliases,
    summary: name,
    definition: {},
    binding_id: enabled ? "available" : null,
  } as unknown as MetricView;
}

async function lookup(question: string, items: MetricView[], read = true) {
  const query = vi.fn(async () => ({ rows: [] }));
  const context = { scopes: [], can: () => read, db: { query } } as unknown as Context;
  vi.mocked(published).mockResolvedValueOnce(items);
  const result = await registry(context, "context", { question });
  if (!("metric_targets" in result)) throw Error("Missing context");
  return { ...result, reads: query.mock.calls.length };
}

it("retains both requested targets without adding a query or expanding the model's request", async () => {
  const context = await lookup("上周支付 ＧＭＶ 和客单价是多少？", [
    asset("a", "支付金额", true, ["支付GMV"]),
    asset("b", "客单价", false),
  ]);
  expect(context.reads).toBe(3); // Original whole question and two separate name resolutions.
  expect(context.metric_targets).toEqual([
    { term: "支付gmv", ids: ["a"] },
    { term: "客单价", ids: ["b"] },
  ]);
  expect(context.requested_metrics).toEqual([{ asset_id: "a", name: "支付金额", code: "code.a" }]);
  expect(context.resolution).toMatchObject({ status: "needs_clarification", option_count: 2 });
});

it("only confirms an empty match in an authorized complete scan", async () => {
  const question = "上周超级会员贡献率是多少？";
  const empty = await lookup(question, []);
  expect(empty.metric_targets).toEqual([]);
  expect(empty.reads).toBe(1);
  expect((await lookup(question, [], false)).metric_targets).toBeUndefined();
  expect((await lookup("x".repeat(2400), [])).metric_targets).toBeUndefined();
  const ambiguous = Array.from({ length: 9 }, (_, i) => asset(String(i), "销售额", false));
  const truncated = await lookup("销售额", ambiguous);
  expect(truncated.metric_targets).toBeUndefined();
  expect(truncated.resolution?.option_count).toBe(9);
  expect(truncated.items).toHaveLength(8);
});
