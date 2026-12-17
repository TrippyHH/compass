import "server-only";
import { createHash } from "node:crypto";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import goldSchema from "./gold-expected-v1.schema.json";
import packageSchema from "./offline-package-v1.schema.json";
import { reject } from "../../../platform/errors";

export type ImportSet = {
  set_key: string;
  name: string;
  description: string;
  purposes: string[];
  sampling_goal: string;
  tags: string[];
  invocation: { method: string; version: number };
  plan: {
    target: number;
    validation: number;
    test: number;
    strata: Array<{ label: string; target: number; answer_type?: string }>;
  };
};
export type ImportCase = {
  external_id: string;
  source_revision: number;
  source_kind: "synthetic" | "manual" | "import";
  family_id: string;
  origin: string;
  visible_input: {
    question: string;
    history: Array<{ turn_id: string; role: string; text: string }>;
  };
  features: {
    scene: string;
    domain: string;
    difficulty: string;
    memory_dependency: string;
    environment: string[];
    risk: string[];
  };
  provenance: { material_refs: string[] } & (
    | { batch_id: string; model: string; prompt_version: string }
    | { authoring_ref: string }
    | { upstream_ref: string }
  );
};
type Item = { item_id: string; version: number };
type Expected = {
  answer_type?: string;
  pair_id?: string;
  required_turn_ids?: string[];
  allowed_sources?: string[];
  required_facts?: Array<{ id: string; source_refs: string[] }>;
  relevant?: Item[];
  distractors?: Item[];
  forbidden?: Item[];
  rank_before?: Array<{ higher: Item; lower: Item }>;
  facts?: Array<{ as_of_ref: string; verification_ref: string }>;
};
export type ImportMember = {
  set_key: string;
  external_id: string;
  source_revision: number;
  stratum: string;
  partition: "validation" | "test" | "unassigned";
  exposure: "unknown" | "clear" | "exposed";
  answer_type?: string;
  pair_id?: string;
  environment: {
    fixture_refs: string[];
    review_level?: "Gold" | "Silver";
    scope_ref?: string;
    as_of?: string;
    as_of_ref?: string;
    snapshots?: Array<{ ref: string }>;
    tool_budget?: number;
    retrieval?: unknown;
    timezone?: string;
  };
  script: unknown[];
  proposal?: {
    payload: {
      method: string;
      method_version: number;
      expected_schema_version: number;
      expected: Expected;
    };
    evidence_refs: string[];
    checks: Array<{ kind: string; status: string; ref: string }>;
    proposer_ref?: string;
  };
};
export type OfflinePackage = {
  schema_version: 1;
  namespace: string;
  package_id: string;
  package_revision: number;
  sets: ImportSet[];
  cases: ImportCase[];
  members: ImportMember[];
};

const ajv = new Ajv2020({ strict: true, ownProperties: true });
addFormats(ajv);
ajv.addSchema(goldSchema, "gold-expected-v1.schema.json");
const checkPackage = ajv.compile<OfflinePackage>(packageSchema);
const { environment, script } = packageSchema.$defs.member.properties;
const checkMaterials = ajv.compile<Pick<ImportMember, "environment" | "script">>({
  $defs: packageSchema.$defs,
  type: "object",
  properties: { environment, script },
  required: ["environment", "script"],
});
const checkGold = ajv.getSchema("gold-expected-v1.schema.json")!;
export function validateGold(value: unknown): boolean {
  return checkGold(value) === true;
}

// Hash JSON values only. Preserve array order and sort keys recursively.
export function digest(value: unknown): string {
  const json = JSON.stringify(value, (_, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(
          Object.keys(v)
            .sort()
            .map((k) => [k, v[k]]),
        )
      : v,
  );
  return createHash("sha256").update(json).digest("hex");
}

export function materialDigest(
  member: Record<string, unknown>,
  invocation: unknown,
  attachments: string,
) {
  const { membership_id, case_id, case_version, labels, visible_input, environment, script } =
    member;
  return digest({
    membership_id,
    case_id,
    case_version,
    invocation,
    labels,
    visible_input,
    environment,
    script,
    attachments,
  });
}

function invalid(path: string, description: string): never {
  reject("validation_failed", path + " " + description);
}

// JSON.parse handles syntax and escapes. Walk only key tokens in valid JSON to
// catch duplicate keys (including escaped spellings) before using the value.
function parse(text: string): unknown {
  if (Buffer.byteLength(text) > 16 * 1024 * 1024) reject("payload_too_large");
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    invalid("/", "JSON 格式错误。");
  }
  const stack: Set<string>[] = [];
  for (const match of text.matchAll(/("(?:\\.|[^"\\])*")(\s*:)?|[{}[\]]/g)) {
    if (match[2]) {
      const key = JSON.parse(match[1]);
      const keys = stack.at(-1)!;
      if (keys.has(key)) invalid("/", "JSON 存在重复字段，字符位置 " + match.index);
      keys.add(key);
    } else if (match[0] === "{" || match[0] === "[") {
      if (stack.length >= 48) invalid("/", "JSON 嵌套过深。");
      stack.push(new Set());
    } else if (!match[1]) stack.pop();
  }
  return value;
}

function unique<T>(list: T[], key: (x: T) => string, path: string) {
  const result = new Map<string, T>();
  for (const [i, item] of list.entries()) {
    const k = key(item);
    if (result.has(k)) invalid(path + "/" + i, "与同批记录重复。");
    result.set(k, item);
  }
  return result;
}

// The Web form, importer and release preflight use the same plan and task constraints.
export function plannedInput(
  set: { invocation: ImportSet["invocation"]; plan: Pick<ImportSet["plan"], "strata"> | null },
  input: { stratum?: string; environment?: unknown; script?: unknown },
): { reason?: string; answerType?: string } {
  const method = set.invocation.method;
  const stratum = set.plan?.strata.find((s) => s.label === input.stratum);
  if (!stratum || (method === "run_answer") !== Boolean(stratum.answer_type))
    return { reason: "/stratum 请选择计划中的主分层并核对回答类型。" };
  if (!checkMaterials(input))
    return {
      reason:
        (checkMaterials.errors?.[0]?.instancePath || "/environment") +
        " 请核对环境引用和事件脚本。",
    };
  const env = input.environment;
  if (env.as_of_ref && !env.as_of) return { reason: "/environment/as_of 缺少受理时点。" };
  if (env.timezone) {
    try {
      new Intl.DateTimeFormat("zh-CN", { timeZone: env.timezone });
    } catch {
      return { reason: "/environment/timezone 时区不可用。" };
    }
  }
  if (method === "search_memory" && (!env.retrieval || !env.scope_ref || !env.as_of))
    return { reason: "/environment 缺少记忆检索条件。" };
  if (method === "run_search" && !env.tool_budget)
    return { reason: "/environment/tool_budget 缺少工具预算。" };
  if (env.snapshots && new Set(env.snapshots.map((s) => s.ref)).size !== env.snapshots.length)
    return { reason: "/environment/snapshots 快照引用重复。" };
  return { answerType: stratum.answer_type };
}

function checkMember(m: ImportMember, set: ImportSet, c: ImportCase, path: string) {
  const { environment: env, proposal } = m;
  const { method, version } = set.invocation;
  const checked = plannedInput(set, m);
  if (checked.reason) invalid(path, checked.reason);
  if (checked.answerType !== m.answer_type)
    invalid(path + "/stratum", "分层或回答类型与计划不一致。");
  if (m.pair_id && method !== "route_intent") invalid(path + "/pair_id", "方法不支持意图对照。");
  if (!proposal) return;
  const { payload, evidence_refs: refs, checks } = proposal;
  const x = payload.expected;
  if (
    payload.method !== method ||
    payload.method_version !== version ||
    x.answer_type !== m.answer_type ||
    x.pair_id !== m.pair_id
  )
    invalid(path + "/proposal/payload", "建议与成员的调用配置不一致。");
  if (checks.some((check) => !refs.includes(check.ref)))
    invalid(path + "/proposal/checks", "找不到核验依据。");
  const body = path + "/proposal/payload/expected";
  if (x.required_turn_ids?.some((id) => !c.visible_input.history.some((t) => t.turn_id === id)))
    invalid(body + "/required_turn_ids", "前文不存在。");
  if (method === "run_search") {
    if (x.allowed_sources?.some((id) => !env.fixture_refs.includes(id)))
      invalid(body + "/allowed_sources", "引用超出题设范围。");
    unique(x.required_facts ?? [], (f) => f.id, body + "/required_facts");
    if (x.required_facts?.some((f) => f.source_refs.some((id) => !x.allowed_sources?.includes(id))))
      invalid(body + "/required_facts", "引用未获准的来源。");
  }
  if (method === "search_memory") {
    const key = (item: Item) => JSON.stringify([item.item_id, item.version]);
    const ranked = x.relevant ?? [];
    unique([...ranked, ...(x.distractors ?? []), ...(x.forbidden ?? [])], key, body);
    const edges = new Map(ranked.map((item) => [key(item), new Set<string>()]));
    const indegree = new Map(ranked.map((item) => [key(item), 0]));
    for (const { higher, lower } of x.rank_before ?? []) {
      const a = key(higher),
        b = key(lower);
      const neighbors = edges.get(a);
      if (!neighbors || !edges.has(b) || a === b)
        invalid(body + "/rank_before", "排序仅接受不同的相关记忆。");
      if (!neighbors.has(b)) indegree.set(b, indegree.get(b)! + 1);
      neighbors.add(b);
    }
    const queue = [...edges.keys()].filter((id) => indegree.get(id) === 0);
    for (const id of queue) {
      for (const next of edges.get(id)!) {
        const degree = indegree.get(next)! - 1;
        indegree.set(next, degree);
        if (degree === 0) queue.push(next);
      }
    }
    if (queue.length !== edges.size) invalid(body + "/rank_before", "记忆排序成环。");
  }
  const snapshots = unique(env.snapshots ?? [], (s) => s.ref, path + "/environment/snapshots");
  if (
    x.facts?.some(
      (f) =>
        !refs.includes(f.verification_ref) ||
        (f.as_of_ref !== env.as_of_ref && !snapshots.has(f.as_of_ref)),
    )
  )
    invalid(body + "/facts", "事实缺少对应核验依据或截止时点。");
}

type Condition = Pick<ImportMember["environment"], "scope_ref" | "as_of">;
export function questionDigest(c: Pick<ImportCase, "visible_input">, conditions: Condition[]) {
  const normalize = (text: string) => text.normalize("NFKC").trim().replace(/\s+/gu, " ");
  return digest([
    c.visible_input.history.map((t) => [t.role, normalize(t.text)]),
    normalize(c.visible_input.question),
    [...new Set(conditions.map((e) => JSON.stringify([e.scope_ref, e.as_of])))].sort(),
  ]);
}

export function parsePackage(text: string): OfflinePackage {
  const pkg = parse(text);
  if (!checkPackage(pkg)) {
    const error = checkPackage.errors?.[0];
    invalid(error?.instancePath || "/", "离线包结构错误。" + (error?.keyword ?? ""));
  }
  const sets = unique(pkg.sets, (s) => s.set_key, "/sets");
  unique(pkg.sets, (s) => s.name.trim(), "/sets");
  for (const [i, { plan }] of pkg.sets.entries()) {
    unique(plan.strata, (s) => s.label.trim(), "/sets/" + i + "/plan/strata");
    if (
      plan.target !== plan.validation + plan.test ||
      plan.target !== plan.strata.reduce((n, s) => n + s.target, 0)
    )
      invalid("/sets/" + i + "/plan", "分层或分组目标之和不等于总目标。");
  }
  const cases = unique(pkg.cases, (c) => c.external_id, "/cases");
  unique(
    pkg.cases,
    (c) =>
      questionDigest(
        c,
        pkg.members.filter((m) => m.external_id === c.external_id).map((m) => m.environment),
      ),
    "/cases",
  );
  for (const [i, c] of pkg.cases.entries()) {
    const path = "/cases/" + i;
    unique(c.visible_input.history, (t) => t.turn_id, path + "/visible_input/history");
    const flags = c.features.environment;
    if (flags.includes("normal") && flags.length > 1)
      invalid(path + "/features/environment", "正常环境与异常环境互斥。");
  }
  const families = new Map<string, string>();
  const blocked = new Set(
    pkg.members
      .filter((m) => m.exposure !== "clear")
      .map((m) => cases.get(m.external_id)?.family_id),
  );
  unique(pkg.members, (m) => JSON.stringify([m.set_key, m.external_id]), "/members");
  for (const [index, m] of pkg.members.entries()) {
    const path = "/members/" + index + " (" + m.set_key + "/" + m.external_id + ")";
    const set = sets.get(m.set_key),
      c = cases.get(m.external_id);
    if (!set || !c || m.source_revision !== c.source_revision)
      invalid(path, "集合或题源修订不存在。");
    if (m.partition !== "unassigned") {
      if (m.partition === "test" && blocked.has(c.family_id))
        invalid(path + "/exposure", "同族存在已曝光或未核实成员。");
      const partition = families.get(c.family_id);
      if (partition && partition !== m.partition)
        invalid(path + "/partition", "同一母题须在同组。");
      families.set(c.family_id, m.partition);
    }
    checkMember(m, set, c, path);
  }
  if (
    new Set(pkg.members.map((m) => m.set_key)).size !== sets.size ||
    new Set(pkg.members.map((m) => m.external_id)).size !== cases.size
  )
    invalid("/members", "存在没有成员引用的集合或题源。");
  return pkg;
}
