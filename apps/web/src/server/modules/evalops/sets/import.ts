import "server-only";
import { randomUUID } from "node:crypto";
import { z } from "zod";
import { execute, type WebUseCases } from "../../../composition";
import { reject } from "../../../platform/errors";
import type { SqlClient } from "../../../platform/db";
import { auditEvalOps } from "../store";
import { verifyMaterials } from "./materials";
import {
  digest,
  materialDigest,
  parsePackage,
  questionDigest,
  type OfflinePackage,
  type ImportSet,
  type ImportCase,
  type ImportMember,
} from "./import-validation";

type Scope = { tenantId: string; workspaceId: string };
type Options = Scope & {
  token: string;
  read: () => Promise<string>;
  apply?: { content_digest: string; plan_digest: string };
};
type StoredSet = ImportSet & {
  set_id: string;
  import_namespace: string;
  version: number;
  revision: number;
  status: string;
};
type StoredCase = {
  case_id: string;
  external_id: string;
  source_revision: number;
  source_digest: string;
  payload: ImportCase;
  conditions: ImportMember["environment"][];
};
type StoredMember = Pick<
  ImportMember,
  "partition" | "exposure" | "stratum" | "environment" | "script"
> & {
  set_id: string;
  case_id: string;
  membership_id: string;
  family_id: string;
  answer_type: string | null;
  pair_id: string | null;
  visible_input: ImportCase["visible_input"];
  material_digest: string;
  labels: Record<string, unknown>;
  proposal: ImportMember["proposal"] | null;
  proposal_id: string | null;
};
type Counts = { sets: number; cases: number; members: number; proposals: number };
type Mapping = {
  sets: { set_key: string; set_id: string; version: number; revision: number }[];
  cases: { external_id: string; source_revision: number; case_id: string; case_version: number }[];
  members: {
    external_id: string;
    set_key: string;
    membership_id: string;
    proposal_id: string | null;
  }[];
};
type Receipt = {
  content_digest: string;
  plan_digest: string;
  added: Counts;
  reused: Counts;
  pending: number;
  draft_coverage: {
    set_key: string;
    strata: { label: string; target: number; projected: number; missing: number }[];
  }[];
  batch_id?: string;
  mapping?: Mapping;
  replayed?: boolean;
};
type Existing = { receipt: Receipt; content_digest: string; plan_digest: string };

function compareSet(s: ImportSet) {
  return {
    name: s.name.trim(),
    description: s.description,
    purposes: s.purposes,
    sampling_goal: s.sampling_goal,
    tags: s.tags,
    plan: s.plan,
    invocation: s.invocation,
  };
}
function conflict(path: string, reason: string): never {
  reject("conflict", path + " " + reason);
}
function materialRefs(c: ImportCase, m: ImportMember) {
  const env = m.environment;
  return [
    ...new Set([
      ...c.provenance.material_refs,
      ...env.fixture_refs,
      ...(env.scope_ref ? [env.scope_ref] : []),
    ]),
  ].sort();
}
function verifyBundle(scope: Scope, actor: string, pkg: OfflinePackage) {
  const byId = new Map(pkg.cases.map((c) => [c.external_id, c]));
  const refs = pkg.members.flatMap((m) => [
    ...materialRefs(byId.get(m.external_id)!, m),
    ...(m.proposal?.evidence_refs ?? []),
  ]);
  return verifyMaterials(scope, actor, [...new Set(refs)].sort());
}

// Imports are serialized per workspace. Existing draft heads are locked in ID
// order before reading member state. The read-only preview takes no write locks.
async function buildPlan(
  db: SqlClient,
  scope: Scope,
  actor: string,
  pkg: OfflinePackage,
  commit: boolean,
) {
  const args = [scope.tenantId, scope.workspaceId];
  const heads = await db.query<StoredSet>(
    `SELECT * FROM web.evalops_set WHERE tenant_id=$1 AND workspace_id=$2 AND
      ((import_namespace=$3 AND set_key=ANY($4::text[])) OR name=ANY($5::text[]) OR set_id IN
        (SELECT set_id FROM web.evalops_set_member WHERE tenant_id=$1 AND workspace_id=$2
          AND family_id=ANY($6::text[]) AND removed_at IS NULL))
     ORDER BY set_id ${commit ? "FOR UPDATE" : ""}`,
    [
      ...args,
      pkg.namespace,
      pkg.sets.map((s) => s.set_key),
      pkg.sets.map((s) => s.name.trim()),
      pkg.cases.map((c) => c.family_id),
    ],
  );
  const sets = pkg.sets.map((item, i) => {
    const old = heads.rows.find(
      (s) => s.import_namespace === pkg.namespace && s.set_key === item.set_key,
    );
    if (heads.rows.some((s) => s.name === item.name.trim() && s.set_id !== old?.set_id))
      conflict("/sets/" + i, "已有同名集合，需匹配导入标识。");
    if (old && (old.status !== "draft" || digest(compareSet(old)) !== digest(compareSet(item))))
      conflict("/sets/" + i, "集合已冻结或配置发生变化。");
    return { item, old, id: old?.set_id ?? randomUUID(), version: old?.version ?? 1 };
  });
  const previous = await db.query<StoredCase>(
    `SELECT case_id,external_id,source_revision,source_digest,payload,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('scope_ref',environment->>'scope_ref','as_of',environment->>'as_of'))
        FROM web.evalops_set_member m WHERE m.case_id=c.case_id AND m.tenant_id=c.tenant_id
        AND m.workspace_id=c.workspace_id AND m.removed_at IS NULL),'[]') AS conditions
       FROM web.evalops_case c
     WHERE tenant_id=$1 AND workspace_id=$2 AND namespace=$3 AND source_kind IN ('synthetic','manual','import')`,
    [...args, pkg.namespace],
  );
  const priorQuestions = new Map(
    previous.rows.map((c) => [questionDigest(c.payload, c.conditions), c.external_id]),
  );
  const cases = pkg.cases.map((item, i) => {
    const old = previous.rows.find(
      (c) => c.external_id === item.external_id && c.source_revision === item.source_revision,
    );
    const hash = digest(item);
    if (old && old.source_digest !== hash)
      conflict("/cases/" + i, "同一题源修订的内容有变，请创建新修订。");
    const conditions = pkg.members
      .filter((m) => m.external_id === item.external_id)
      .map((m) => m.environment);
    const same = priorQuestions.get(questionDigest(item, conditions));
    if (same && same !== item.external_id)
      conflict("/cases/" + i, "题面、身份和时点与已有题目重复。");
    return { item, old, hash, id: old?.case_id ?? randomUUID() };
  });
  const active = await db.query<StoredMember>(
    `SELECT m.*,p.proposal,p.proposal_id FROM web.evalops_set_member m LEFT JOIN LATERAL (
       SELECT proposal_id,jsonb_strip_nulls(jsonb_build_object('payload',payload,'checks',checks,
         'evidence_refs',evidence_refs,'proposer_ref',proposer_ref)) AS proposal
       FROM web.evalops_gold_proposal WHERE membership_id=m.membership_id AND material_digest=m.material_digest
       ORDER BY created_at DESC,proposal_id DESC LIMIT 1
     ) p ON true WHERE m.tenant_id=$1 AND m.workspace_id=$2 AND m.removed_at IS NULL
       AND (m.family_id=ANY($3::text[]) OR m.case_id=ANY($4::uuid[]))`,
    [...args, cases.map((c) => c.item.family_id), cases.map((c) => c.id)],
  );
  const members = pkg.members.map((item, i) => {
    const path = "/members/" + i;
    const set = sets.find((x) => x.item.set_key === item.set_key)!;
    const c = cases.find((x) => x.item.external_id === item.external_id)!;
    const old = active.rows.find((r) => r.set_id === set.id && r.case_id === c.id);
    if (
      active.rows.some(
        (r) =>
          (r.case_id === c.id && r.family_id !== c.item.family_id) ||
          (r.family_id === c.item.family_id &&
            ((r.partition !== "unassigned" &&
              item.partition !== "unassigned" &&
              r.partition !== item.partition) ||
              (item.partition === "test" && r.exposure !== "clear") ||
              (r.partition === "test" && item.exposure !== "clear"))),
      )
    )
      conflict(path, "同一题源的母题归属或分组与已有成员冲突。");
    const id = old?.membership_id ?? randomUUID();
    const fields = {
      membership_id: id,
      case_id: c.id,
      case_version: 1,
      labels: old?.labels ?? {},
      visible_input: c.item.visible_input,
      environment: item.environment,
      script: item.script,
    };
    const attachments = verifyMaterials(scope, actor, materialRefs(c.item, item));
    const material = materialDigest(fields, set.item.invocation, attachments);
    if (
      old &&
      (old.material_digest !== material ||
        old.partition !== item.partition ||
        old.exposure !== item.exposure ||
        old.stratum !== item.stratum ||
        old.answer_type !== (item.answer_type ?? null) ||
        old.pair_id !== (item.pair_id ?? null))
    )
      conflict(path, "现有成员已修改，导入不会覆盖人工编辑。");
    const append =
      item.proposal && (!old?.proposal || digest(old.proposal) !== digest(item.proposal));
    return { item, old, set, c, id, material, proposalId: append ? randomUUID() : null };
  });
  const added = {
    sets: sets.filter((s) => !s.old).length,
    cases: cases.filter((c) => !c.old).length,
    members: members.filter((m) => !m.old).length,
    proposals: members.filter((m) => m.proposalId).length,
  };
  const reused = {
    sets: sets.length - added.sets,
    cases: cases.length - added.cases,
    members: members.length - added.members,
    proposals: members.filter((m) => m.item.proposal).length - added.proposals,
  };
  // Count draft enrollment separately from the confirmed coverage used at release.
  const current = await db.query<{ set_id: string; stratum: string; count: number }>(
    `SELECT set_id,stratum,count(*)::int AS count FROM web.evalops_set_member
      WHERE tenant_id=$1 AND workspace_id=$2 AND set_id=ANY($3::uuid[]) AND removed_at IS NULL
      GROUP BY set_id,stratum`,
    [...args, sets.map((s) => s.id)],
  );
  const draft_coverage = sets.map(({ item, id }) => ({
    set_key: item.set_key,
    strata: item.plan.strata.map(({ label, target }) => {
      const old =
        current.rows.find((row) => row.set_id === id && row.stratum === label)?.count ?? 0;
      const projected =
        old + members.filter((m) => !m.old && m.set.id === id && m.item.stratum === label).length;
      return { label, target, projected, missing: Math.max(0, target - projected) };
    }),
  }));
  const targets = {
    sets: sets.map((s) => (s.old ? [s.id, s.version, s.old.revision] : null)),
    cases: cases.map((c) => c.old?.case_id ?? null),
    members: members.map((m) => (m.old ? [m.id, m.material, !!m.proposalId] : null)),
  };
  return { added, reused, sets, cases, members, targets, draft_coverage };
}

type Plan = Awaited<ReturnType<typeof buildPlan>>;
async function persist(
  db: SqlClient,
  scope: Scope,
  actor: string,
  pkg: OfflinePackage,
  plan: Plan,
  receipt: Receipt,
) {
  const args = [scope.tenantId, scope.workspaceId];
  const mapping: Mapping = { sets: [], cases: [], members: [] };
  const batchId = randomUUID();
  const changed = new Set(plan.members.filter((m) => !m.old || m.proposalId).map((m) => m.set.id));
  for (const { item: s, old, id, version } of plan.sets) {
    const revision = old ? old.revision + Number(changed.has(id)) : 1;
    mapping.sets.push({ set_key: s.set_key, set_id: id, version, revision });
    if (!old) {
      await db.query(
        `INSERT INTO web.evalops_set
        (tenant_id,workspace_id,set_id,import_namespace,set_key,name,description,purposes,sampling_goal,tags,plan,invocation,review_policy,created_by,updated_by)
        VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'{"graded":true}',$13,$13)`,
        [
          ...args,
          id,
          pkg.namespace,
          s.set_key,
          s.name.trim(),
          s.description,
          s.purposes,
          s.sampling_goal,
          s.tags,
          s.plan,
          s.invocation,
          actor,
        ],
      );
    } else if (changed.has(id)) {
      await db.query(
        `UPDATE web.evalops_set SET revision=$4,updated_by=$5,updated_at=now()
         WHERE tenant_id=$1 AND workspace_id=$2 AND set_id=$3`,
        [...args, id, revision, actor],
      );
    }
  }
  for (const { item: c, old, id, hash } of plan.cases) {
    mapping.cases.push({
      external_id: c.external_id,
      source_revision: c.source_revision,
      case_id: id,
      case_version: 1,
    });
    if (old) continue;
    const payload = {
      tenant_id: scope.tenantId,
      workspace_id: scope.workspaceId,
      dataset_id: "pool:" + scope.tenantId + ":" + scope.workspaceId,
      case_id: id,
      case_version: 1,
      schema_version: 3,
      dictionary_version: 2,
      state: "candidate",
      source_ref: {
        kind: c.source_kind,
        namespace: pkg.namespace,
        external_id: c.external_id,
        source_revision: c.source_revision,
        digest: hash,
      },
      question: c.visible_input.question,
      visible_input: c.visible_input,
      features: c.features,
      family_id: c.family_id,
      origin: c.origin,
      provenance: c.provenance,
      missing: Object.fromEntries(
        [
          "observed",
          "before",
          "actions",
          "first_business_action",
          "selected_metric",
          "queries",
          "outcome",
          "observability",
        ].map((k) => ["/" + k, "not_applicable"]),
      ),
      gold: null,
      created_by: actor,
      created_at: new Date().toISOString(),
    };
    await db.query(
      `INSERT INTO web.evalops_case
      (tenant_id,workspace_id,case_id,case_version,source_kind,namespace,external_id,source_revision,source_digest,created_at,payload)
      VALUES($1,$2,$3,1,$4,$5,$6,$7,$8,$9,$10)`,
      [
        ...args,
        id,
        c.source_kind,
        pkg.namespace,
        c.external_id,
        c.source_revision,
        hash,
        payload.created_at,
        payload,
      ],
    );
  }
  for (const { item: m, id, c, set, old, material, proposalId } of plan.members) {
    mapping.members.push({
      set_key: m.set_key,
      external_id: m.external_id,
      membership_id: id,
      proposal_id: proposalId ?? (m.proposal ? (old?.proposal_id ?? null) : null),
    });
    if (old) continue;
    const inserted = await db.query(
      `INSERT INTO web.evalops_set_member
      (tenant_id,workspace_id,set_id,membership_id,case_id,case_version,added_by,added_in_version,updated_by,
       topic_ref,origin,family_id,family_status,partition,exposure,stratum,answer_type,pair_id,visible_input,script,environment,material_digest)
      SELECT tenant_id,workspace_id,$3,$4,case_id,case_version,$6,$7,$6,
        external_id,$8,$9,'verified',$10,$11,$12,$13,$14,$15,$16,$17,$18
      FROM web.evalops_case WHERE tenant_id=$1 AND workspace_id=$2 AND case_id=$5 AND case_version=1
        AND source_kind IN ('synthetic','manual','import') AND source_digest=$19`,
      [
        ...args,
        set.id,
        id,
        c.id,
        actor,
        set.version,
        c.item.origin,
        c.item.family_id,
        m.partition,
        m.exposure,
        m.stratum,
        m.answer_type ?? null,
        m.pair_id ?? null,
        c.item.visible_input,
        JSON.stringify(m.script),
        m.environment,
        material,
        c.hash,
      ],
    );
    if (inserted.rowCount !== 1) conflict("/members", "无法解析题源。");
  }
  const result = { ...receipt, batch_id: batchId, mapping };
  await db.query(
    `INSERT INTO web.evalops_import_batch
    (tenant_id,workspace_id,batch_id,namespace,package_id,package_revision,content_digest,plan_digest,actor_id,receipt)
    VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)`,
    [
      ...args,
      batchId,
      pkg.namespace,
      pkg.package_id,
      pkg.package_revision,
      receipt.content_digest,
      receipt.plan_digest,
      actor,
      result,
    ],
  );
  for (const { item: m, id, set, material, proposalId } of plan.members) {
    const p = m.proposal;
    if (!p || !proposalId) continue;
    await db.query(
      `INSERT INTO web.evalops_gold_proposal
      (tenant_id,workspace_id,set_id,proposal_id,membership_id,batch_id,material_digest,proposer_ref,payload,evidence_refs,checks)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)`,
      [
        ...args,
        set.id,
        proposalId,
        id,
        batchId,
        material,
        p.proposer_ref ?? null,
        p.payload,
        JSON.stringify(p.evidence_refs),
        JSON.stringify(p.checks),
      ],
    );
  }
  for (const set of mapping.sets) {
    if (!changed.has(set.set_id)) continue;
    const ids = plan.members
      .filter((m) => m.set.id === set.set_id && (!m.old || m.proposalId))
      .map((m) => m.id);
    await db.query(
      `INSERT INTO web.evalops_set_change
      (tenant_id,workspace_id,set_id,version,revision,action,actor_id,request_id,request_digest,affected_ids,diff,receipt)
      VALUES($1,$2,$3,$4,$5,'import',$6,$7,$8,$9,$10,$11)`,
      [
        ...args,
        set.set_id,
        set.version,
        set.revision,
        actor,
        randomUUID(),
        receipt.content_digest,
        ids,
        { changed: ids.length },
        { batch_id: batchId, ...set },
      ],
    );
  }
  await auditEvalOps(db, scope, actor, "import", batchId, {
    ...receipt.added,
    digest: receipt.content_digest,
  });
  return result;
}

export async function importPackage(options: Options): Promise<Receipt> {
  const { token, apply } = options;
  if (!token) reject("unauthenticated");
  const scope = z.object({ tenantId: z.uuid(), workspaceId: z.uuid() }).parse(options);
  const { value: initial } = await execute(token, "query", async ({ db, models, queries }) => {
    const {
      rows: [role],
    } = await db.query<{ active: boolean }>("SELECT current_user='compass_web_runtime' AS active");
    if (!role.active) reject("forbidden", "导入仅允许 Web 运行账号。");
    const auth = await models.authorize(token, { ...scope, kind: "tenant", purpose: "evalops" });
    const view = await queries.session(token, scope);
    return { actor: auth.actor_user_id, session: view.sessionId, version: view.authzVersion };
  });
  const { actor } = initial;
  const pkg = parsePackage(await options.read());
  const content_digest = digest(pkg);
  if (apply && apply.content_digest !== content_digest) conflict("/", "题包摘要不匹配。");
  const deps = verifyBundle(scope, actor, pkg);
  async function run({ db, queries }: WebUseCases): Promise<Receipt> {
    const args = [scope.tenantId, scope.workspaceId];
    if (apply) {
      await db.query("SELECT id FROM web.app_user WHERE id=$1 FOR SHARE", [actor]);
      await db.query("SELECT id FROM web.web_session WHERE id=$1 FOR SHARE", [initial.session]);
      await db.query("SELECT id FROM web.tenant WHERE id=$1 FOR SHARE", [scope.tenantId]);
      await db.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [
        "evalops:import:" + args.join(":"),
      ]);
    }
    const view = await queries.session(token, scope);
    if (
      !view.capabilities.includes("evalops.manage") ||
      view.user.id !== actor ||
      view.sessionId !== initial.session ||
      view.authzVersion !== initial.version
    )
      reject("forbidden");
    const prior = await db.query<Existing>(
      `SELECT receipt,content_digest,plan_digest FROM web.evalops_import_batch
      WHERE tenant_id=$1 AND workspace_id=$2 AND namespace=$3 AND package_id=$4 AND package_revision=$5`,
      [...args, pkg.namespace, pkg.package_id, pkg.package_revision],
    );
    if (prior.rows.length) {
      const batch = prior.rows[0];
      if (content_digest !== batch.content_digest)
        conflict("/package_revision", "同一导入修订的内容有变。");
      if (apply && batch.plan_digest !== apply.plan_digest) conflict("/", "重试计划摘要不匹配。");
      return { ...batch.receipt, replayed: true };
    }
    const plan = await buildPlan(db, scope, actor, pkg, Boolean(apply));
    if (deps !== verifyBundle(scope, actor, pkg)) conflict("/", "核验材料发生变化。");
    const plan_digest = digest({
      scope,
      actor,
      authz: initial.version,
      content_digest,
      deps,
      targets: plan.targets,
    });
    const receipt = {
      content_digest,
      plan_digest,
      added: plan.added,
      reused: plan.reused,
      pending: plan.added.members,
      draft_coverage: plan.draft_coverage,
    };
    if (!apply) return receipt;
    if (apply.plan_digest !== plan_digest) conflict("/", "变更计划已过期，请重新预检。");
    return persist(db, scope, actor, pkg, plan, receipt);
  }
  return (await execute(token, apply ? "command" : "query", run)).value;
}
