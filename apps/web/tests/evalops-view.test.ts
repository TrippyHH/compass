import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { it, expect } from "vitest";
import type { EvalRow } from "@/contracts/evalops";
import { registry } from "@/contracts/evalops-registry";
import type { Client } from "@/features/evalops/client";
import { filtered, groups } from "./fixtures/evalops-search";
import { incomplete, summary, outcome, emptyReason, type Picks } from "@/features/evalops/fields";
import { Review } from "@/features/evalops/review";
import { Dictionary } from "@/features/evalops/dictionary";
import { makeCase } from "@/server/modules/evalops/case";
import { classroomPreview } from "./fixtures/evalops";

function sample(id: string) {
  const source = classroomPreview(id)?.source;
  if (!source) throw Error(id);
  const record = makeCase(source, {
    tenant_id: "tenant",
    workspace_id: "workspace",
    case_id: id,
    created_by: "demo",
  });
  return { case_id: id, case_version: 1, record, reason: null };
}
function matches(rows: EvalRow[], picks: Picks = {}, q = "") {
  return filtered(rows, groups(rows).flat(), picks, q).map((r) => r.case_id);
}

it("v2 dictionary separates value from feasibility and shows core first", () => {
  expect(
    ["P0", "P1", "P2", "P3"].map((level) => registry.filter((item) => item.level === level).length),
  ).toEqual([20, 16, 44, 8]);
  expect(
    ["A", "B", "C"].map((status) => registry.filter((item) => item.status === status).length),
  ).toEqual([21, 43, 24]);
  expect(
    registry.filter((item) => item.level === "P0").every((item) => item.question.length > 0),
  ).toBe(true);
  const client: Client = {
    get: () => Promise.reject(new Error("unexpected request")),
    confirm: () => Promise.reject(new Error("unexpected write")),
  };
  const html = renderToStaticMarkup(createElement(Dictionary, { client }));
  expect(html).toContain("所属部门");
  expect(html).not.toContain("<strong>浏览器</strong>");
  expect(html.split("<tr>").length - 2).toBe(20);
  expect(renderToStaticMarkup(createElement(Dictionary, { client, active: "all" }))).not.toMatch(
    /classroom|课堂模拟/,
  );
});

it("applies combined conditions to one metric and distinguishes zero, null and inapplicable", () => {
  const row = sample("RUN-8361"),
    f = row.record.features;
  const target = f.metric_checks![0];
  f.metric_checks = [
    { ...target, definition_exists: true, definition_count: 2, conflict: false },
    { ...target, subject: "缺口径", definition_count: 0, definition_exists: false, conflict: true },
  ];
  expect(matches([row], { definition_exists: "是", conflict: "是" })).toEqual([]);
  expect(matches([row], { definition_count: "0 个", conflict: "是" })).toEqual([row.case_id]);
  expect(matches([row], { definition_count: "多个", definition_exists: "是" })).toHaveLength(1);
  f.metric_checks = [{ ...target, definition_exists: true, definition_count: null }];
  expect(matches([row], { definition_count: "未知", definition_exists: "是" })).toHaveLength(1);
  expect(matches([row], { definition_count: "0 个" })).toEqual([]);
  f.involves_metric = false;
  f.metric_checks = [];
  expect(matches([row], { definition_count: "不适用", definition_exists: "不适用" })).toHaveLength(
    1,
  );
  expect(matches([row], { definition_count: "未知" })).toEqual([]);
});

it("searches a fixed revision with no fallback and keeps invalidated rows free of content", () => {
  const row = sample("RUN-8361"),
    prior = sample("RUN-8360");
  expect(matches([row, prior], {}, "上周销售额")).toEqual([row.case_id, prior.case_id]);
  expect(matches([row, prior], {}, row.case_id + "@v1")).toEqual([row.case_id]);
  expect(matches([row, prior], {}, row.case_id + "@v2")).toEqual([]);
  expect(matches([row, prior], { action: "先问" })).toEqual([row.case_id]);
  expect(matches([row, prior], { action: "先查" })).toEqual([prior.case_id]);
  expect(summary(row.record)).toBe("口径有歧义");
  expect(matches([{ ...row, record: null }], {}, "销售额")).toHaveLength(0);
  expect(matches([{ ...row, record: null }], { related: "是" })).toHaveLength(0);
});

it("counts a multi-department, secondary scene, mixed-source task once and retains historical gaps", () => {
  const board = sample("SIM-1006"),
    legacy = sample("RUN-8380");
  board.record.features.departments?.push({ id: "a", name: "产品部" });
  expect(
    matches([board, legacy], {
      uses: "报告生成",
      dept: "产品部",
      skillSource: "混合选择",
      created: "是",
    }),
  ).toEqual([board.case_id]);
  expect(incomplete(legacy.record)).toBe(true);
  expect(matches([board, legacy], { skillSource: "未知", quality: "有缺项" })).toEqual([
    legacy.case_id,
  ]);
  expect(emptyReason(legacy.record, "/features/departments")).toBe("未采集");
  expect(outcome(legacy.record)).toBe("已建草稿");
  expect(incomplete(board.record)).toBe(false);
});

it("hides retired sources even if a stale response contains their details", () => {
  const { source, review } = classroomPreview("RUN-8375")!;
  const result = renderToStaticMarkup(
    createElement(Review, { source: source!, review, timeZone: "Asia/Shanghai", retry: () => {} }),
  );
  expect(result).toContain("来源已失效");
  expect(result).not.toContain(source!.question);
  expect(result).not.toMatch(/128\.46|业务运行|查看查询回执/);
});

it("only renders independently authorized answer and timeline content", () => {
  const { source, review } = classroomPreview("RUN-8375")!;
  const render = (answer_status: string, timeline_status: string) =>
    renderToStaticMarkup(
      createElement(Review, {
        source: { ...source!, source_ref: { ...source!.source_ref, kind: "run" } },
        review: { ...review, answer_status, timeline_status },
        timeZone: "Asia/Shanghai",
        retry: () => {},
      }),
    );
  expect(render("available", "available")).toContain("128.46");
  expect(render("available", "available")).toContain("查看查询回执");
  expect(render("forbidden", "available")).not.toContain("128.46");
  expect(render("expired", "forbidden")).not.toContain("查看查询回执");
  expect(render("expired", "forbidden")).toContain("来源已过期");
  expect(render("unavailable", "available")).toContain("重试");
});
