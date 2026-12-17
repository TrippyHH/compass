// 由离线快照提供 87 项定义。原型只负责把 Case 字段映射到示例中的展示键。
const fieldByKey = new Map(EvalRegistry.registry.map((field) => [field.key, field]));
const optionNames = (key) => fieldByKey.get(key).options.map(({ label }) => label);
const valueLevels = EvalRegistry.levels;
const domainOptions = optionNames("domain");
const samplingFields = Object.fromEntries(
  [
    "domain",
    "difficulty",
    "tool_dependency",
    "context_dependency",
    "memory_dependency",
    "skill_dependency",
    "subsystems",
    "environment",
    "risk",
  ].map((key) => {
    const field = fieldByKey.get(key);
    const labels = optionNames(key);
    // 空数组是明确无风险，和未判定的空值分开。
    if (key === "risk") labels.push("无");
    return [key, [field.name, labels, field.path.endsWith("[]")]];
  }),
);
const samplingOptions = (k) => [...samplingFields[k][1], "未知"];
const coreAliases = {
  departments: "dept",
  scenarios: "uses",
  requested_outputs: "outputs",
  input_mode: "mode",
  skill_selection: "skillSource",
  involves_metric: "related",
  mentions_metric: "mention",
  metric_exists: "exists",
  definition_exists: "defined",
  specifies_definition: "specified",
  ambiguous: "amb",
  executable: "canQuery",
};
const coreDefinitions = [];
for (const { level, group, key, name, path } of EvalRegistry.registry) {
  if (level !== "P0") continue;
  let section = coreDefinitions.find(([title]) => title === group);
  if (!section) {
    section = [group];
    coreDefinitions.push(section);
  }
  section.push([coreAliases[key] ?? key, name, path]);
}
const coreGroups = coreDefinitions.map(([group, ...fields]) => [group, fields.map(([key]) => key)]);
const specialtyKeys = [
  "device",
  "entry",
  "model",
  "skill",
  "hasPeriod",
  "hasScope",
  "num",
  "subsystems",
  "environment",
];
const primaryScene = (i) => i.uses?.[0] || "未知";
const skillChoice = (i) => {
  if (i.skill === "无") return "未指定";
  const sources = i.skillSource?.split("、") ?? [];
  const manual = sources.includes("手动指定"),
    prefill = sources.includes("入口预填");
  if (manual && prefill) return "混合选择";
  if (
    !i.skill ||
    i.skill === "未知" ||
    sources.length !== i.skill.split("、").length ||
    sources.some((v) => !["手动指定", "入口预填"].includes(v))
  )
    return "未知";
  return manual ? "手动指定" : "入口预填";
};
const definitionBand = (c) => {
  const value = c?.num;
  if (value === "不适用") return value;
  if (value == null || !/^\d+$/.test(String(value))) return "未知";
  return Number(value) === 0 ? "0 个" : Number(value) === 1 ? "1 个" : "多个";
};
