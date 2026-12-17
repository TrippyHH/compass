import type {
  Fields,
  SetCandidate,
  SetMember,
  SetSummary,
  SetDetail,
  TestDistribution,
} from "../../../../contracts/evalops-sets";
import { historyTurns, testDimensions, turnDistribution } from "../../../../contracts/evalops-sets";
import { valueSets } from "../../../../contracts/evalops-values";
import type { EvalCase } from "../../../../contracts/evalops";
import type { SqlClient } from "../../../platform/db";
import { ApplicationError, reject } from "../../../platform/errors";
import { verifyMaterials } from "./materials";
import { digest, materialDigest } from "./import-validation";
import { sourceRow, type evalSources } from "../sources";

export type Context = {
  db: SqlClient;
  actor: string;
  scope: { tenantId: string; workspaceId: string };
  available: Awaited<ReturnType<ReturnType<typeof evalSources>["availability"]>>;
};
export type Head = {
  set_id: string;
  version: number;
  revision: number;
  name: string;
  description: string;
  status: SetSummary["status"];
  purpose?: string;
  sampling_goal: string;
  tags: string[];
  purposes: string[];
  author: string;
  created_at: Date | string;
  updated_at: Date | string;
  created_by: string;
  invocation: { method: string; version: number };
  plan: { target: number; strata: { label: string; target: number }[] } | null;
};
type Source = {
  case_id: string;
  case_version: number;
  source_kind: string;
  external_id: string | null;
  payload:
    | {
        features: Fields;
        family_id?: string;
        visible_input?: { question: string; history: SetCandidate["history"] };
        provenance?: { material_refs: string[] };
      }
    | EvalCase;
};
export type Member = Source & {
  membership_id: string;
  set_id: string;
  family_id: string;
  partition: SetMember["partition"];
  exposure: string;
  stratum: string;
  visible_input: { question: string; history: SetCandidate["history"] };
  environment: Fields;
  script: Fields[];
  labels: Fields;
  note: string;
  material_digest: string;
  annotation_status: string;
  answer_type?: string;
  pair_id?: string;
  gold_id: string | null;
  current_revision: number | null;
  review_round: number;
  review_status: SetMember["status"];
  confidence: string | null;
  confirmed_review_id: string | null;
  basis_digest: string | null;
  added_at: string;
  added_by: string;
};
export function refs(row: Source, env: Fields = {}): string[] {
  const source = "provenance" in row.payload ? (row.payload.provenance?.material_refs ?? []) : [];
  return [
    ...new Set([
      ...source,
      ...(Array.isArray(env.fixture_refs) ? env.fixture_refs : []),
      ...(typeof env.scope_ref === "string" ? [env.scope_ref] : []),
    ]),
  ].sort();
}
export function visible(ctx: Context, source: Source) {
  if (source.source_kind === "run") {
    const item = source.payload as EvalCase;
    return !sourceRow(item, ctx.available.get(item.source_ref.task_id)).reason;
  }
  if (!["synthetic", "manual", "import"].includes(source.source_kind)) return false;
  try {
    verifyMaterials(
      ctx.scope,
      ctx.actor,
      refs(source, "environment" in source ? (source as Member).environment : {}),
    );
    return true;
  } catch (error) {
    if (
      error instanceof ApplicationError &&
      ["unavailable", "conflict", "forbidden"].includes(error.code)
    )
      return false;
    throw error;
  }
}
export function basis(ctx: Context, m: Member, h: Head) {
  return materialDigest(
    m,
    h.invocation,
    verifyMaterials(ctx.scope, ctx.actor, refs(m, m.environment)),
  );
}
export function toCandidate(row: Source): SetCandidate {
  const p = row.payload;
  const input =
    "visible_input" in p
      ? p.visible_input
      : "question" in p
        ? { question: p.question, history: [] }
        : undefined;
  if (!input) reject("conflict", "题面无法加载。");
  return {
    caseId: row.case_id,
    caseVersion: row.case_version,
    sourceKind: row.source_kind,
    externalId: row.external_id ?? row.case_id,
    ...input,
    features: p.features,
    familyId:
      ("family_id" in p ? p.family_id : undefined) ??
      String((p.features as Fields).family_id ?? row.case_id),
  };
}
export async function candidates(ctx: Context, kind: string, ids?: string[]) {
  const { rows } = await ctx.db.query<Source>(
    `SELECT case_id,case_version,external_id,source_kind,payload FROM web.evalops_case c WHERE
 tenant_id=$1 AND workspace_id=$2 AND source_kind<>'classroom' AND ($3='all' OR (source_kind='run')=($3='run'))
 AND NOT EXISTS (SELECT 1 FROM web.evalops_set_member t
   WHERE t.tenant_id=c.tenant_id AND t.workspace_id=c.workspace_id AND t.case_id=c.case_id
   AND t.partition='test' AND t.removed_at IS NULL)
 AND ($4::uuid[] IS NULL OR case_id=ANY($4::uuid[])) ORDER BY created_at DESC,case_id`,
    [ctx.scope.tenantId, ctx.scope.workspaceId, kind, ids ?? null],
  );
  return rows.filter((row) => visible(ctx, row));
}
export async function heads(ctx: Context, id?: string, lock = false) {
  return (
    await ctx.db.query<Head>(
      `SELECT s.*,u.display_name AS author FROM web.evalops_set s JOIN web.app_user u ON u.id=s.created_by
 WHERE s.tenant_id=$1 AND s.workspace_id=$2 AND ($3::uuid IS NULL OR s.set_id=$3) ORDER BY s.created_at,s.set_id ` +
        (lock ? "FOR UPDATE OF s" : ""),
      [ctx.scope.tenantId, ctx.scope.workspaceId, id ?? null],
    )
  ).rows;
}
export async function allMembers(ctx: Context, h: Head) {
  return (
    await ctx.db.query<Member>(
      `SELECT m.*,c.source_kind,c.payload,c.external_id,g.gold_id,g.current_revision,
 coalesce(g.review_round,1) review_round,coalesce(g.review_status,'pending') review_status,
 g.confirmed_review_id,r.confidence,r.basis_digest FROM web.evalops_set_member m
 JOIN web.evalops_case c USING(tenant_id,workspace_id,case_id,case_version)
 LEFT JOIN web.evalops_gold_standard g USING(tenant_id,workspace_id,set_id,membership_id)
 LEFT JOIN web.evalops_gold_review r ON r.review_id=g.confirmed_review_id
 WHERE m.tenant_id=$1 AND m.workspace_id=$2 AND m.set_id=$3 AND m.removed_at IS NULL ORDER BY c.external_id,m.membership_id`,
      [ctx.scope.tenantId, ctx.scope.workspaceId, h.set_id],
    )
  ).rows;
}
export function level(h: Head, m: Member): SetMember["requiredLevel"] {
  if (h.invocation.method === "manual") return "manual";
  const risk = (value: unknown) => (Array.isArray(value) ? value : []);
  const r = [...risk(m.payload.features.risk), ...risk(m.labels.risk)];
  return m.partition === "test" ||
    m.answer_type === "evidence" ||
    m.environment.review_level === "Gold" ||
    (h.invocation.method === "run_search" && m.environment.review_level !== "Silver") ||
    /禁|隔离|权限|越权|受限|无权|跨用户|跨工作区/.test(m.stratum ?? "") ||
    r.some((x) =>
      [
        "tenant_isolation",
        "access",
        "sensitive_data",
        "cross_tenant",
        "insufficient_access",
      ].includes(x),
    )
    ? "Gold"
    : "Silver";
}
export function viewMember(h: Head, m: Member): SetMember {
  const item = { ...toCandidate(m), ...m.visible_input };
  return {
    ...item,
    features: { ...m.payload.features, ...m.labels, history_turns: historyTurns(item) },
    familyId: m.family_id ?? m.case_id,
    memberId: m.membership_id,
    stratum: m.stratum ?? "",
    partition: m.partition,
    exposure: m.exposure,
    answerType: m.answer_type ?? undefined,
    annotated: m.annotation_status === "annotated",
    status: m.review_status,
    confidence: m.confidence,
    requiredLevel: level(h, m),
    round: m.review_round,
    goldRevision: m.current_revision ?? 0,
    note: m.note ?? "",
  };
}
export function summary(h: Head, members: SetMember[], unavailable: number): SetSummary {
  const difficulty: Record<string, number> = {};
  for (const m of members) {
    const key = String(m.features.difficulty ?? "unknown");
    difficulty[key] = (difficulty[key] ?? 0) + 1;
  }
  const count = (key: SetMember["partition"]) => members.filter((m) => m.partition === key).length;
  return {
    setId: h.set_id,
    name: h.name,
    description: h.description,
    version: h.version,
    revision: h.revision,
    status: h.status,
    createdAt: new Date(h.created_at).toISOString(),
    updatedAt: new Date(h.updated_at).toISOString(),
    author: h.author,
    tags: h.tags,
    purposes: h.purposes,
    sampling_goal: h.sampling_goal,
    count: members.length,
    confirmed: members.filter((m) => m.status === "confirmed").length,
    annotated: members.filter((m) => m.annotated).length,
    validation: count("validation"),
    test: count("test"),
    difficulty,
    target: h.plan?.target,
    method: h.invocation.method,
    unavailable,
  };
}
export function gaps(h: Head, members: SetMember[]) {
  const approved = members.filter((m) => m.status === "confirmed");
  return (h.plan?.strata ?? []).flatMap((s) => {
    const missing = s.target - approved.filter((m) => m.stratum === s.label).length;
    return missing > 0 ? [s.label + " 缺 " + missing + " 条"] : [];
  });
}
export async function snapshots(ctx: Context, h: Head, version: number) {
  const {
    rows: [snap],
  } = await ctx.db.query<{
    manifest: Fields;
    companion: { head: Head; rows: Member[] };
    content_digest: string;
  }>(
    `SELECT manifest,companion,content_digest FROM web.evalops_set_release WHERE tenant_id=$1 AND workspace_id=$2 AND set_id=$3 AND version=$4`,
    [ctx.scope.tenantId, ctx.scope.workspaceId, h.set_id, version],
  );
  if (!snap) reject("not_found");
  const { manifest, companion } = snap;
  if (digest({ manifest, companion }) !== snap.content_digest)
    reject("conflict", "冻结版本摘要校验失败。");
  const links = await ctx.db.query(
    `SELECT * FROM web.evalops_set_release_member WHERE set_id=$1 AND version=$2`,
    [h.set_id, version],
  );
  if (
    links.rows.length !== companion.rows.length ||
    companion.rows.some(
      (m) =>
        !links.rows.some(
          (l) =>
            l.membership_id === m.membership_id &&
            l.case_id === m.case_id &&
            l.review_id === m.confirmed_review_id &&
            l.expectation_revision === m.current_revision &&
            l.gold_id === m.gold_id &&
            l.basis_digest === m.basis_digest,
        ),
    )
  )
    reject("conflict", "版本签认引用不完整。");
  for (const m of companion.rows) {
    if (visible(ctx, m) && basis(ctx, m, companion.head) !== m.material_digest)
      reject("conflict", "冻结版依赖已变更，请恢复对应的核验材料。");
  }
  return companion;
}
// 测试集只输出字典内的聚合标签。逐题特征、自由文本和标识均留在服务端。
function testDistribution(rows: SetMember[]): TestDistribution | undefined {
  if (!rows.length) return;
  const buckets = {} as TestDistribution["buckets"];
  for (const key of testDimensions) {
    if (key === "history_turns") {
      buckets[key] = turnDistribution(rows);
      continue;
    }
    const counts = new Map<string, number>();
    for (const { features: f } of rows) {
      const raw = key === "scenes" ? [f.scene, f.scenarios].flat() : [f[key]].flat();
      const labels = new Set(
        valueSets[key].filter((option) => raw.includes(option.value)).map((option) => option.label),
      );
      if (!labels.size)
        labels.add(key === "risk" && Array.isArray(f.risk) && !f.risk.length ? "无" : "未知");
      for (const label of labels) counts.set(label, (counts.get(label) ?? 0) + 1);
    }
    buckets[key] = [...counts].sort((a, b) => b[1] - a[1]);
  }
  return {
    confirmed: rows.filter((m) => m.status === "confirmed").length,
    pending: rows.filter((m) => m.status === "pending" || m.status === "submitted").length,
    buckets,
  };
}
export async function detail(ctx: Context, h: Head, rows: Member[]): Promise<SetDetail> {
  const members = rows.filter((m) => visible(ctx, m)).map((m) => viewMember(h, m));
  const versions = (
    await ctx.db.query<{ version: number }>(
      "SELECT version FROM web.evalops_set_release WHERE set_id=$1 ORDER BY version DESC",
      [h.set_id],
    )
  ).rows.map((v) => v.version);
  return {
    ...summary(h, members, rows.length - members.length),
    members: members.filter((m) => m.partition !== "test"),
    testDistribution: testDistribution(members.filter((m) => m.partition === "test")),
    versions,
    plan: h.plan ?? {},
    invocation: h.invocation,
    gaps: gaps(h, members),
  };
}
