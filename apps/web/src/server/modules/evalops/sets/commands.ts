import { randomUUID } from "node:crypto";
import Ajv2020 from "ajv/dist/2020.js";
import { z } from "zod";
import caseSchema from "../../../../contracts/case-v2.schema";
import type { CaseFeatures } from "../../../../contracts/evalops";
import { valueSets } from "../../../../contracts/evalops-values";
import type { SetCommand, SetResult, Fields, SetMeta } from "../../../../contracts/evalops-sets";
import { reject } from "../../../platform/errors";
import { auditEvalOps } from "../store";
import { digest, materialDigest, plannedInput } from "./import-validation";
import {
  allMembers,
  basis,
  candidates,
  heads,
  refs,
  snapshots,
  toCandidate,
  visible,
  type Context,
  type Head,
  type Member,
} from "./state";
import { verifyMaterials } from "./materials";
import { publish } from "./publish";
import { resetGold, writeGold } from "./gold";

const label = z.string().trim().min(1);
const unique = (xs: string[]) => new Set(xs).size === xs.length;
const metadata = z.strictObject({
  name: label.max(48),
  description: label.max(120),
  purposes: z
    .array(
      z.enum([
        "smoke",
        "regression",
        "benchmark",
        "specialized",
        "comparison",
        "challenge",
        "safety",
        "online",
      ]),
    )
    .min(1)
    .refine(unique),
  sampling_goal: z.enum(["business", "capability", "risk"]),
  tags: z.array(label.max(40)).max(3).refine(unique),
});
const fieldMap = z.record(z.string(), z.unknown());
const ids = z.array(z.uuid()).min(1).max(500).refine(unique);
const positive = z.number().int().positive().max(2147483647);
export const commandSchema = z.strictObject({
  requestId: z.uuid(),
  setId: z.uuid().optional(),
  expectedRevision: positive.optional(),
  memberId: z.uuid().optional(),
  version: positive.optional(),
  action: z.enum([
    "create",
    "config",
    "add",
    "remove",
    "annotate",
    "partition",
    "save",
    "submit",
    "return",
    "revise",
    "confirm",
    "preflight",
    "publish",
    "copy",
    "next",
  ]),
  meta: metadata.optional(),
  caseIds: ids.optional(),
  memberIds: ids.optional(),
  labels: fieldMap.optional(),
  stratum: label.optional(),
  environment: fieldMap.optional(),
  script: z.array(fieldMap).optional(),
  note: z.string().max(4000).optional(),
  partition: z.enum(["validation", "test", "unassigned"]).optional(),
  independent: label.max(8000).optional(),
  draft: z
    .strictObject({
      payload: fieldMap,
      evidenceRefs: z.array(label.max(300)).max(80).refine(unique),
      reason: label.max(4000),
    })
    .optional(),
  digest: z
    .string()
    .regex(/^[a-f0-9]{64}$/)
    .optional(),
  proposalId: z.uuid().optional(),
  goldRevision: z.number().int().nonnegative().optional(),
});
// Reuse v2 field definitions, including the per-metric count, executable and
// conflict constraints. A member may annotate just the relevant fields.
const metricKeys = [
  "involves_metric",
  "mentions_metric",
  "metric_terms",
  "specifies_definition",
  "metric_checks",
] as const;
const editableDetails = [...metricKeys, "period_given", "scope_given", "dimensions"] as const;
const { metricCheck, text, count, features } = caseSchema.$defs;
const matchesDetails = new Ajv2020({ strict: false, ownProperties: true }).compile<
  Partial<CaseFeatures>
>({
  type: "object",
  $defs: { metricCheck, text, count },
  properties: Object.fromEntries(editableDetails.map((k) => [k, features.properties[k]])),
});

function validateLabels(labels: Fields, previous: Fields) {
  const single = [
    "scene",
    "domain",
    "difficulty",
    "memory_dependency",
    "context_dependency",
    "tool_dependency",
    "skill_dependency",
  ];
  const multi = ["scenarios", "requested_outputs", "risk", "environment", "subsystems"];
  for (const [k, v] of Object.entries(labels)) {
    if (editableDetails.some((name) => name === k)) continue;
    if (![...single, ...multi].includes(k)) reject("validation_failed", "此特征仅供读取。");
    const field =
      k === "scene"
        ? "scenes"
        : k === "scenarios"
          ? "scenes"
          : k === "requested_outputs"
            ? "outputs"
            : k;
    const values = valueSets[field as keyof typeof valueSets];
    if (v === null) continue;
    const codes = multi.includes(k) ? z.array(z.string()).refine(unique).parse(v) : [v];
    if (
      codes.some((code) => !values.some((o) => o.value === code)) ||
      (k === "environment" && codes.includes("normal") && codes.length > 1)
    )
      reject("validation_failed", "特征超出字典范围。");
  }
  const merged = { ...previous, ...labels };
  if (
    Object.hasOwn(merged, "scene") &&
    Array.isArray(merged.scenarios) &&
    (merged.scenarios[0] ?? null) !== merged.scene
  )
    reject("validation_failed", "请将主场景放在场景列表首位。");
  if (!matchesDetails(merged))
    reject("validation_failed", "请检查指标名称、口径数量与存在性、可执行性、冲突来源和维度。");
  if (!metricKeys.some((k) => Object.hasOwn(labels, k))) return;
  const { involves_metric, mentions_metric, metric_terms, specifies_definition, metric_checks } =
    merged;
  if (involves_metric !== true) {
    if (mentions_metric || metric_terms?.length || specifies_definition || metric_checks?.length)
      reject("validation_failed", "请先确认题目涉及业务指标。");
    return;
  }
  if (!metric_checks?.length || metric_checks.some((c) => !c.origin))
    reject("validation_failed", "请逐项填写指标名称与来源。");
  if (mentions_metric === true && !metric_terms?.length)
    reject("validation_failed", "提到指标时请填写本轮原词。");
  if (mentions_metric === false && metric_terms?.length)
    reject("validation_failed", "本轮未提到指标时请清空原词。");
}
async function create(ctx: Context, meta: SetMeta, from?: Head) {
  const { db, scope, actor } = ctx;
  const result = await db.query<{ set_id: string }>(
    `INSERT INTO web.evalops_set(tenant_id,workspace_id,name,description,purposes,sampling_goal,tags,created_by,updated_by,plan,invocation,review_policy)
 VALUES($1,$2,$3,$4,$5,$6,$7,$8,$8,$9,$10,$11) RETURNING set_id`,
    [
      scope.tenantId,
      scope.workspaceId,
      meta.name,
      meta.description,
      meta.purposes,
      meta.sampling_goal,
      meta.tags,
      actor,
      from?.plan ?? null,
      from?.invocation ?? { method: "manual", version: 1 },
      { graded: !!from && from.invocation.method !== "manual" },
    ],
  );
  return (await heads(ctx, result.rows[0].set_id))[0];
}
async function checkFamily(ctx: Context, h: Head, families: string[], partition: string) {
  const { rows } = await ctx.db.query(
    `SELECT 1 FROM web.evalops_set_member WHERE tenant_id=$1 AND workspace_id=$2 AND set_id<>$3
    AND removed_at IS NULL AND family_id=ANY($4::text[])
    AND ((partition<>'unassigned' AND partition<>$5) OR ($5='test' AND exposure<>'clear')) LIMIT 1`,
    [ctx.scope.tenantId, ctx.scope.workspaceId, h.set_id, families, partition],
  );
  if (rows.length) reject("conflict", "同一母题在其他集合已有不同分组或尚未核实测试资格。");
}
async function add(ctx: Context, h: Head, c: SetCommand, copy?: Member[]) {
  const planned = !copy && h.plan ? plannedInput(h, c) : undefined;
  if (planned?.reason) reject("validation_failed", planned.reason);
  if (!copy && !h.plan && (c.stratum || c.environment || c.script))
    reject("validation_failed", "通用集合无需专项分层和材料。");
  const sources = copy ?? (await candidates(ctx, "all", ids.parse(c.caseIds)));
  if (!sources.length || (!copy && sources.length !== c.caseIds?.length))
    reject("conflict", "候选不可用，请刷新。");
  if (!copy && c.partition === "validation")
    await checkFamily(
      ctx,
      h,
      sources.map((source) => toCandidate(source).familyId),
      "validation",
    );
  for (const source of sources) {
    const orig = copy?.find((m) => m.case_id === source.case_id);
    const item = toCandidate(source);
    const partition = orig?.partition ?? c.partition ?? "unassigned";
    if (!orig && partition === "test") reject("validation_failed", "请先核实独立测试资格。");
    const id = randomUUID();
    const row = {
      membership_id: id,
      case_id: item.caseId,
      case_version: item.caseVersion,
      visible_input: orig?.visible_input ?? { question: item.question, history: item.history },
      environment: orig?.environment ?? c.environment ?? {},
      script: orig?.script ?? c.script ?? [],
      labels: orig?.labels ?? {},
    };
    const hash = materialDigest(
      row,
      h.invocation,
      verifyMaterials(ctx.scope, ctx.actor, refs(source, row.environment)),
    );
    await ctx.db.query(
      `INSERT INTO web.evalops_set_member(tenant_id,workspace_id,set_id,membership_id,case_id,case_version,added_by,updated_by,added_in_version,
 family_id,family_status,partition,exposure,visible_input,environment,script,labels,material_digest,stratum,answer_type,pair_id,topic_ref,origin)
 VALUES($1,$2,$3,$4,$5,$6,$7,$7,$8,$9,'verified',$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)`,
      [
        ctx.scope.tenantId,
        ctx.scope.workspaceId,
        h.set_id,
        id,
        item.caseId,
        item.caseVersion,
        ctx.actor,
        h.version,
        orig?.family_id ?? item.familyId,
        partition,
        orig?.exposure ?? "unknown",
        row.visible_input,
        row.environment,
        JSON.stringify(row.script),
        row.labels,
        hash,
        orig ? orig.stratum : (c.stratum ?? null),
        orig ? orig.answer_type : (planned?.answerType ?? null),
        orig?.pair_id ?? null,
        item.externalId,
        source.source_kind,
      ],
    );
  }
  const groups = await ctx.db.query(
    "SELECT family_id FROM web.evalops_set_member WHERE set_id=$1 AND removed_at IS NULL GROUP BY family_id HAVING count(distinct partition)>1",
    [h.set_id],
  );
  if (groups.rows.length) reject("conflict", "同族题需要放到同一分组。");
}
async function edit(ctx: Context, h: Head, members: Member[], c: SetCommand) {
  const { db, actor } = ctx;
  if (c.action === "config") {
    const meta = metadata.parse(c.meta);
    await db.query(
      "UPDATE web.evalops_set SET name=$1,description=$2,tags=$3,purposes=$4,sampling_goal=$5 WHERE set_id=$6",
      [meta.name, meta.description, meta.tags, meta.purposes, meta.sampling_goal, h.set_id],
    );
    return;
  }
  if (c.action === "add") return add(ctx, h, c);
  const selected = ids.parse(c.memberIds ?? [c.memberId]);
  const rows = members.filter((m) => selected.includes(m.membership_id));
  if (!rows.length || rows.length !== selected.length || rows.some((m) => m.partition === "test"))
    reject("not_found");
  if (c.action === "remove") {
    if (rows.length === members.length) reject("conflict", "请至少保留一条样本。");
    await db.query(
      `UPDATE web.evalops_set_member SET removed_at=now(),removed_in_version=$1,removed_by=$2,updated_by=$2,updated_at=now() WHERE set_id=$3 AND membership_id=ANY($4::uuid[])`,
      [h.version, actor, h.set_id, selected],
    );
    return;
  }
  if (c.action === "partition" && c.partition) {
    const families = new Set(rows.map((m) => m.family_id ?? m.case_id));
    const targets = members.filter((m) => families.has(m.family_id ?? m.case_id));
    if (targets.some((m) => m.partition === "test")) reject("conflict", "测试集仅展示分布。");
    if (c.partition !== "unassigned") await checkFamily(ctx, h, [...families], c.partition);
    if (c.partition === "test" && targets.some((m) => m.exposure !== "clear"))
      reject("conflict", "同族存在已曝光或资格未核实的样本。");
    await db.query(
      "UPDATE web.evalops_set_member SET partition=$1,updated_by=$2,updated_at=now() WHERE set_id=$3 AND membership_id=ANY($4::uuid[])",
      [c.partition, actor, h.set_id, targets.map((m) => m.membership_id)],
    );
    for (const m of targets) if (m.partition !== c.partition) await resetGold(ctx, m);
    return;
  }
  if (rows.length !== 1) reject("validation_failed");
  const m = rows[0];
  if (c.action === "annotate") {
    const changes = fieldMap.parse(c.labels);
    validateLabels(changes, m.labels);
    const labels = { ...m.labels, ...changes };
    const hash = basis(ctx, { ...m, labels }, h);
    await db.query(
      `UPDATE web.evalops_set_member SET labels=$1,note=$2,annotation_status='annotated',annotation_revision=annotation_revision+1,annotated_by=$3,annotated_at=now(),material_digest=$4,updated_by=$3,updated_at=now() WHERE membership_id=$5`,
      [labels, c.note ?? "", actor, hash, m.membership_id],
    );
    if (hash !== m.material_digest) await resetGold(ctx, m);
    return;
  }
  return writeGold(ctx, h, m, c);
}
export async function executeCommand(ctx: Context, c: SetCommand): Promise<SetResult> {
  const { db, scope, actor } = ctx;
  const args = [scope.tenantId, scope.workspaceId, actor, c.requestId];
  const requestHash = digest(c);
  // 与脚本导入共用工作区锁，避免分组、曝光检查与新成员写入交错。
  await db.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [
    "evalops:import:" + scope.tenantId + ":" + scope.workspaceId,
  ]);
  const prior = (
    await db.query<{ receipt: SetResult; request_digest: string }>(
      "SELECT receipt,request_digest FROM web.evalops_set_change WHERE tenant_id=$1 AND workspace_id=$2 AND actor_id=$3 AND request_id=$4",
      args,
    )
  ).rows[0];
  if (prior) {
    if (prior.request_digest !== requestHash) reject("conflict");
    return prior.receipt;
  }
  let h: Head;
  let result: SetResult | undefined;
  if (c.action === "create") {
    h = await create(ctx, metadata.parse(c.meta));
    await add(ctx, h, c);
  } else {
    if (!c.setId) reject("validation_failed");
    h = (await heads(ctx, c.setId, true))[0];
    if (!h) reject("not_found");
    if (
      c.expectedRevision !== h.revision ||
      (c.version && c.version !== h.version && c.action !== "copy")
    )
      reject("conflict");
    const rows = await allMembers(ctx, h);
    if (rows.some((m) => !visible(ctx, m))) reject("conflict", "存在不可用的题源。");
    if (c.action === "publish" && h.status === "frozen") {
      const frozen = await snapshots(ctx, h, h.version);
      const saved = await db.query<{ content_digest: string; revision: number }>(
        "SELECT content_digest,revision FROM web.evalops_set_release WHERE tenant_id=$1 AND workspace_id=$2 AND set_id=$3 AND version=$4",
        [scope.tenantId, scope.workspaceId, h.set_id, h.version],
      );
      if (
        c.digest !== saved.rows[0]?.content_digest ||
        h.revision !== saved.rows[0]?.revision ||
        frozen.rows.some((m) => !visible(ctx, m))
      )
        reject("conflict", "当前版本已经冻结，请核对预检摘要。");
      return {
        setId: h.set_id,
        version: h.version,
        revision: h.revision,
        digest: c.digest,
        blockers: [],
      };
    }
    if (c.action === "copy") {
      const old =
        c.version && c.version !== h.version
          ? await snapshots(ctx, h, c.version)
          : { head: h, rows };
      if (old.rows.some((m) => !visible(ctx, m))) reject("forbidden");
      h = await create(ctx, metadata.parse(c.meta), old.head);
      await add(ctx, h, c, old.rows);
    } else if (c.action === "next") {
      if (h.status !== "frozen") reject("conflict", "已有草稿。");
      await db.query(
        "UPDATE web.evalops_set SET status='draft',version=version+1,revision=revision+1,updated_at=now(),updated_by=$1 WHERE set_id=$2",
        [actor, h.set_id],
      );
      h.version++;
      h.revision++;
    } else {
      if (h.status !== "draft") reject("conflict", "冻结版只读，请新建下一版。");
      if (c.action === "preflight" || c.action === "publish") {
        result = await publish(ctx, h, rows, c);
        if (c.action === "preflight") return result;
      } else {
        await edit(ctx, h, rows, c);
        await db.query(
          "UPDATE web.evalops_set SET revision=revision+1,updated_by=$1,updated_at=now() WHERE set_id=$2",
          [actor, h.set_id],
        );
        h.revision++;
      }
    }
  }
  result ??= { setId: h.set_id, version: h.version, revision: h.revision };
  await db.query(
    `INSERT INTO web.evalops_set_change(tenant_id,workspace_id,actor_id,request_id,request_digest,set_id,version,revision,action,affected_ids,receipt)
 VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)`,
    [
      ...args,
      requestHash,
      h.set_id,
      h.version,
      h.revision,
      c.action,
      c.caseIds ?? c.memberIds ?? (c.memberId ? [c.memberId] : []),
      result,
    ],
  );
  await auditEvalOps(db, scope, actor, "sets." + c.action, h.set_id, {
    version: h.version,
    revision: h.revision,
  });
  return result;
}
