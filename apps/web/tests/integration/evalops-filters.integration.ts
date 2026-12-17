import { randomUUID } from "node:crypto";
import pg from "pg";
import { expect, it } from "vitest";
import { filtered, groups } from "../fixtures/evalops-search";
import type { Picks } from "../../src/features/evalops/fields";
import { makeCase } from "../../src/server/modules/evalops/case";
import { poolPredicate } from "../../src/server/modules/evalops/filters";
import { classroomIds, classroomPreview } from "../fixtures/evalops";

it("rejects fields and choices outside the candidate search contract, and binds dynamic values", () => {
  for (const [key, value] of [
    ["constructor", "是"],
    ["__proto__", "未知"],
    ["source_kind", "run"],
    ["mode", "chat"],
    ["quality", "未知"],
    ["conflict", "多个"],
    ["activation", "否"],
    ["scene", "\0"],
    ["skill", "x".repeat(257)],
    ["dept", ""],
  ]) {
    expect(() => poolPredicate("", { [key]: value }, [])).toThrow(
      expect.objectContaining({ code: "validation_failed" }),
    );
  }
  const department = "O'Brien %_";
  const args: unknown[] = ["tenant", "workspace"];
  const { where: sql } = poolPredicate("季度", { dept: department, mode: "手动 Goal" }, args);
  expect(sql).not.toContain(department);
  expect(sql).not.toContain("季度");
  expect(sql).toContain("c.payload @> $4::jsonb");
  expect(sql).toContain("c.input_mode = $5");
  expect(args[4]).toBe("manual_goal");
});

const tenant = randomUUID(),
  workspace = randomUUID();

function fixture(id: string) {
  const source = structuredClone(classroomPreview(id)!.source!);
  if (id === "SIM-1006") source.features.departments!.push({ id: "extra", name: "O'Brien %_" });
  if (id === "RUN-8360" || id === "RUN-8361") {
    source.observed.activated_skills = [
      { id: "known", name: "known", source: "selected" },
      { id: "unclassified", name: "unclassified", source: null },
    ];
    source.missing["/observed/activated_skills/1/source"] =
      id === "RUN-8360" ? "not_collected" : "not_applicable";
  }
  if (id === "RUN-8360") {
    source.features.departments = [];
    source.features.requested_outputs = [];
    delete source.missing["/features/requested_outputs"];
    source.question += " %_";
  }
  if (id === "RUN-8361") {
    // 同一题第二个指标缺少口径且冲突，不能与第一个指标的口径拼接。
    source.features.metric_checks!.push({
      ...source.features.metric_checks![0],
      subject: "其他指标",
      metric_exists: null,
      definition_exists: false,
      definition_count: 0,
      executable: null,
      ambiguous: null,
      conflict: true,
      conflict_sources: ["本轮要求"],
    });
    source.missing["/features/metric_checks/1/metric_exists"] = "unknown";
    source.missing["/features/metric_checks/1/ambiguous"] = "unknown";
    source.missing["/features/metric_checks/1/executable"] = "not_applicable";
  }
  const record = makeCase(source, {
    tenant_id: tenant,
    workspace_id: workspace,
    case_id: randomUUID(),
    created_by: "fixture",
  });
  return { case_id: record.case_id, case_version: record.case_version, reason: null, record };
}

it("matches the reference result for every choice, combined metric constraints and exact revisions", async () => {
  const dsn = process.env.WEB_TEST_MIGRATION_DATABASE_URL;
  if (!dsn || !/^\/compass_web_test_[a-z0-9_]+$/.test(new URL(dsn).pathname))
    throw Error("Dedicated Web test database required");
  const db = new pg.Client({ connectionString: dsn });
  const rows = [...classroomIds, "RUN-8380"].map(fixture);
  const filters = groups(rows).flat();
  async function compare(picks: Picks = {}, q = "") {
    const expected = filtered(rows, filters, picks, q)
      .map((r) => r.case_id)
      .sort();
    const args: unknown[] = [tenant, workspace];
    const { where: condition } = poolPredicate(q, picks, args);
    const actual = await db.query<{ case_id: string }>(
      `SELECT c.case_id FROM web.evalops_case c
       WHERE c.tenant_id=$1 AND c.workspace_id=$2 AND (${condition})`,
      args,
    );
    expect(actual.rows.map((r) => r.case_id).sort(), JSON.stringify({ picks, q })).toEqual(
      expected,
    );
  }

  await db.connect();
  try {
    await db.query("BEGIN; SET LOCAL ROLE compass_web_owner");
    await db.query(
      "INSERT INTO web.tenant(id,slug,name,timezone) VALUES ($1,$2,'候选检索','UTC')",
      [tenant, "filters-" + tenant.slice(0, 8)],
    );
    await db.query(
      "INSERT INTO web.workspace(id,tenant_id,slug,name) VALUES ($1,$2,'filters','候选检索')",
      [workspace, tenant],
    );
    await db.query(
      `INSERT INTO web.evalops_case
         (tenant_id, workspace_id, source_kind, task_id, case_id, case_version, created_at, payload)
       SELECT $1,$2,'classroom',item #>> '{source_ref,task_id}',(item->>'case_id')::uuid,
              1,(item->>'created_at')::timestamptz,item
       FROM jsonb_array_elements($3::jsonb) AS item`,
      [tenant, workspace, JSON.stringify(rows.map((row) => row.record))],
    );
    expect(filters).toHaveLength(28);
    for (const filter of filters) {
      for (const option of filter.options) await compare({ [filter.key]: option });
    }
    await compare({ dept: "O'Brien %_", uses: "报告生成", skillSource: "混合选择", created: "是" });
    await compare({ definition_exists: "是", conflict: "是" }, "上周销售额");
    await compare({ definition_exists: "是", definition_count: "多个" });
    await compare({ conflict: "是", executable: "不适用", metric_exists: "未知" });
    await compare({ definition_count: "0 个", conflict: "是" });
    await compare({ definition_count: "不适用", metric_exists: "不适用" });
    await compare({ definition_count: "未知", metric_exists: "未知" });
    const id = rows[0].case_id.toUpperCase();
    for (const q of [
      "",
      " 上周 ",
      "gMv",
      "%_",
      id.slice(0, 8),
      id + "@V1",
      id + "@v2",
      id + "@v01",
      "x@v1",
    ]) {
      await compare({}, q);
    }
  } finally {
    await db.query("ROLLBACK");
    await db.end();
  }
});
