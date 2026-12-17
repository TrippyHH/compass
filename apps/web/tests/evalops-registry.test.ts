import { expect, it } from "vitest";
import { historyTurns, turnDistribution } from "@/contracts/evalops-sets";
import { registry } from "@/contracts/evalops-registry";
import { valueSets } from "@/contracts/evalops-values";
import { byKey, dimensions, groups } from "@/contracts/evalops-query";
import { columns, poolPredicate } from "@/server/modules/evalops/filters";
import { makeCase, validateCase } from "@/server/modules/evalops/case";
import { classroomPreview } from "./fixtures/evalops";

it("registers distinct keys and complete, unambiguous fixed choices", () => {
  expect(new Set(registry.map((f) => f.key)).size).toBe(88);
  expect(new Set(registry.map((f) => f.values).filter(Boolean))).toEqual(
    new Set(Object.keys(valueSets)),
  );
  for (const field of registry) {
    expect(field.collection).toBeTruthy();
    if (field.kind === "enum" || field.kind === "multi_enum" || field.kind === "boolean")
      expect(field.options.length, field.key).toBeGreaterThan(0);
    if (field.dynamic) expect(field.options).toHaveLength(0);
    for (const option of field.options) {
      expect(option.description.trim()).not.toBe("");
      expect(option.value).not.toBe("classroom");
    }
    if (field.level === "P3")
      expect(field).toMatchObject({ annotatable: false, filterable: false, aggregatable: false });
  }
  for (const options of Object.values(valueSets)) {
    for (const attr of ["label", "value"] as const) {
      const entries = options.map((item) => item[attr]);
      expect(new Set(entries).size).toBe(entries.length);
      expect(entries).not.toContain("");
    }
  }
});

it("ties dictionary capabilities to the available filters, branches and SQL columns", () => {
  const filters = groups({ dept: ["财务"], skill: ["日报"], scene: ["SC-01"] }).flat();
  expect(filters).toHaveLength(28);
  expect(byKey.size).toBe(27);
  expect(registry.filter((f) => f.filterable)).toHaveLength(27);
  expect(registry.filter((f) => f.annotatable).map((f) => f.key)).toEqual(["scenarios"]);
  expect(
    registry
      .filter((f) => f.dynamic)
      .map((f) => f.dynamic)
      .sort(),
  ).toEqual(["dept", "scene", "skill"]);
  expect(dimensions.map((d) => d.dimension)).toEqual(Array.from({ length: 17 }, (_, i) => i + 1));
  for (const field of dimensions) {
    expect(field.key).toMatch(/^[a-zA-Z_]+$/);
    if (!field.multiple) expect(columns[field.key], field.key).toBeTruthy();
    if (field.perMetric) expect(field.boolean).toBe(true);
    expect(field.path).toMatch(/^[a-z_]+(\/[a-z_]+)*$/);
  }
  for (const filter of filters) {
    if (filter.key === "quality") continue;
    const field = byKey.get(filter.key)!;
    expect(field).toBeDefined();
    for (const { label } of field.options) {
      expect(filter.options).toContain(label);
      expect(() => poolPredicate("", { [field.key]: label }, [])).not.toThrow();
    }
  }
  expect(() => poolPredicate("", { difficulty: "L2" }, [])).toThrow();
  expect(() => poolPredicate("", { status: "运行中" }, [])).toThrow();
});

it("stores all nine scenario codes as typed values and rejects display text at the schema boundary", () => {
  const source = classroomPreview("RUN-8380")!.source!;
  const meta = { tenant_id: "t", workspace_id: "w", case_id: "c", created_by: "u" };
  const scenarios = registry.find((f) => f.key === "scenarios")!.options;
  expect(scenarios).toHaveLength(9);
  for (const { value, label } of scenarios) {
    const record = makeCase(source, { ...meta, scenario: value });
    expect(record.features.scenarios).toEqual([value]);
    expect(() =>
      validateCase({ ...record, features: { ...record.features, scenarios: [label] } }),
    ).toThrow();
    const args: unknown[] = [];
    poolPredicate("", { uses: label }, args);
    expect(JSON.parse(String(args[0]))).toEqual({ features: { scenarios: [value] } });
  }
  expect(source.features.scenarios).toBeNull();
});

it("按历史用户发言精确计轮，区分空前文与未采集，按数值顺序统计", () => {
  const user = { role: "user", text: "输入" };
  const answer = { role: "assistant", text: "回复" };
  const count = (history: (typeof user)[]) => historyTurns({ sourceKind: "synthetic", history });
  expect(count([])).toBe(0);
  expect(count([user])).toBe(1);
  expect(count([user, answer, answer, user, answer])).toBe(2);
  expect(historyTurns({ sourceKind: "run", history: [] })).toBeNull();
  expect(
    turnDistribution(
      [10, 0, null, 2, 20, 2].map((history_turns) => ({ features: { history_turns } })),
    ),
  ).toEqual([
    ["0 轮", 1],
    ["2 轮", 2],
    ["10 轮", 1],
    ["20 轮", 1],
    ["未采集", 1],
  ]);
});
