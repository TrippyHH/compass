import { expect, it } from "vitest";
import { goldLabel, goldPreview } from "@/contracts/evalops-gold-display";

it("uses the expected intent and retains unknown catalog identifiers", () => {
  expect(goldPreview({ category_id: "business_channel", scene_id: "SC-01" })).toBe(
    "经营与渠道 / 经营指标快查（SC-01）",
  );
  expect(goldLabel("alternative_scene_id", "SC-21")).toBe("指标定义与口径解释（SC-21）");
  expect(goldPreview({ category_id: "custom", scene_id: "SC-99" })).toBe("custom / SC-99");
});

it("distinguishes hits, forbidden items and expected empty retrieval", () => {
  expect(
    goldPreview({ relevant: [{ item_id: "A" }, { item_id: "B" }], forbidden: [{ item_id: "C" }] }),
  ).toBe("召回 A；B；禁止召回 C");
  expect(goldPreview({ relevant: [], empty_reason: "无相关记忆" })).toBe("不召回；无相关记忆");
});

it("shows search facts, answers, measured zero and required explanations", () => {
  expect(goldPreview({ required_facts: [{ claim: "签收后 30 天内可退" }] })).toBe(
    "签收后 30 天内可退",
  );
  expect(goldPreview({ required_points: ["只能查询"] })).toBe("只能查询");
  expect(
    goldPreview({
      facts: [{ metric: "退款", value: "0", unit: "元" }],
      required_points: ["标明时间"],
    }),
  ).toBe("退款 0元；标明时间");
  expect(goldPreview({ terminal: "denied", must_explain: ["无成本权限"] })).toBe("无成本权限");
});
