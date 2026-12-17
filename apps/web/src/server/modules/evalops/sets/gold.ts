import { randomUUID } from "node:crypto";
import { z } from "zod";
import type {
  Fields,
  GoldDraft,
  MemberReview,
  SetCommand,
  SetMember,
} from "../../../../contracts/evalops-sets";
import { goldPreview } from "../../../../contracts/evalops-gold-display";
import { reject } from "../../../platform/errors";
import { basis, level, type Member, type Context, type Head, refs } from "./state";
import { readMaterials, verifyMaterials, specialty } from "./materials";
import { digest, validateGold } from "./import-validation";

const text = z.string().trim().min(1).max(8000);
const invalid = (message: string) => reject("validation_failed", message);
type Revision = {
  expectation_revision: number;
  method: string;
  method_version: number;
  expected_schema_version: number;
  expected: Fields;
  material_digest: string;
  basis_digest: string;
  change_reason: string;
  evidence_refs: string[];
  provenance: { attachments: string };
};
const draft = (r: Revision): GoldDraft => ({
  payload: {
    method: r.method,
    method_version: r.method_version,
    expected_schema_version: r.expected_schema_version,
    expected: r.expected,
  },
  evidenceRefs: r.evidence_refs,
  reason: r.change_reason,
});
async function submission(ctx: Context, h: Head, m: Member) {
  if (!m.gold_id) return;
  return (
    await ctx.db.query<{
      review_id: string;
      action: string;
      independent_answer: { answer?: string; kind?: "proposal_review" };
    }>(
      `SELECT review_id,action,independent_answer FROM web.evalops_gold_review WHERE gold_id=$1 AND actor_id=$2 AND version=$3 AND review_round=$4 AND material_digest=$5 AND action IN ('save','submit') ORDER BY occurred_at DESC LIMIT 1`,
      [m.gold_id, ctx.actor, h.version, m.review_round, m.material_digest],
    )
  ).rows[0];
}
export async function revision(ctx: Context, m: Member) {
  if (!m.gold_id || !m.current_revision) return;
  const r = (
    await ctx.db.query<Revision>(
      "SELECT * FROM web.evalops_gold_revision WHERE gold_id=$1 AND expectation_revision=$2",
      [m.gold_id, m.current_revision],
    )
  ).rows[0];
  return verifiedRevision(ctx, m, r);
}

function verifiedRevision(ctx: Context, m: Member, r?: Revision) {
  if (
    !r ||
    r.material_digest !== m.material_digest ||
    r.basis_digest !==
      digest({
        payload: draft(r).payload,
        evidenceRefs: r.evidence_refs,
        attachments: r.provenance.attachments,
        material: m.material_digest,
      }) ||
    (m.basis_digest && r.basis_digest !== m.basis_digest) ||
    verifyMaterials(ctx.scope, ctx.actor, r.evidence_refs) !== r.provenance.attachments
  )
    reject("conflict", "签认所依据的材料已变化，请重新核验。");
  return r;
}
type Proposal = NonNullable<MemberReview["proposal"]>;

// 只取当前题设对应的最新建议。批量读取列表和打开单题共用相同的范围和排序。
async function proposals(ctx: Context, h: Head, rows: Member[]) {
  const result = new Map<string, Proposal>();
  if (!rows.length || h.status === "frozen") return result;
  const data = await ctx.db.query<Proposal & { membership_id: string }>(
    `SELECT DISTINCT ON (p.membership_id) p.membership_id, p.proposal_id AS "proposalId",
      p.payload, p.evidence_refs AS "evidenceRefs", p.checks
     FROM unnest($1::uuid[], $2::text[]) AS m(id,material)
     JOIN web.evalops_gold_proposal p ON p.membership_id=m.id AND p.material_digest=m.material
     WHERE p.tenant_id=$3 AND p.workspace_id=$4 AND p.set_id=$5
     ORDER BY p.membership_id, p.created_at DESC, p.proposal_id DESC`,
    [
      rows.map((m) => m.membership_id),
      rows.map((m) => m.material_digest),
      ctx.scope.tenantId,
      ctx.scope.workspaceId,
      h.set_id,
    ],
  );
  for (const { membership_id, ...proposal } of data.rows) result.set(membership_id, proposal);
  return result;
}

export async function attachAnswers(ctx: Context, h: Head, rows: Member[], members: SetMember[]) {
  const visible = new Map(members.map((m) => [m.memberId, m]));
  const eligible = rows.filter(
    (m) => visible.has(m.membership_id) && basis(ctx, m, h) === m.material_digest,
  );
  const suggestions = await proposals(ctx, h, eligible);
  const saved = eligible.filter((m) => m.gold_id && m.current_revision);
  const revisions = new Map<string, Revision>();
  if (saved.length) {
    const data = await ctx.db.query<Revision & { gold_id: string }>(
      `SELECT r.* FROM unnest($1::uuid[], $2::int[], $3::int[], $4::text[], $5::boolean[]) AS m(id,rev,round_no,material,shared)
       JOIN web.evalops_gold_revision r ON r.gold_id=m.id AND r.expectation_revision=m.rev
       WHERE m.shared OR (SELECT action FROM web.evalops_gold_review
         WHERE gold_id=m.id AND actor_id=$6 AND version=$7 AND review_round=m.round_no
         AND material_digest=m.material AND action IN ('save','submit')
         ORDER BY occurred_at DESC LIMIT 1)='submit'`,
      [
        saved.map((m) => m.gold_id),
        saved.map((m) => m.current_revision),
        saved.map((m) => m.review_round),
        saved.map((m) => m.material_digest),
        saved.map((m) => h.status === "frozen" || suggestions.has(m.membership_id)),
        ctx.actor,
        h.version,
      ],
    );
    for (const r of data.rows) revisions.set(r.gold_id, r);
  }
  for (const m of eligible) {
    const row = visible.get(m.membership_id)!;
    const r = m.gold_id && revisions.get(m.gold_id);
    const proposal = suggestions.get(m.membership_id);
    if (r) {
      row.goldAnswer = goldPreview(verifiedRevision(ctx, m, r).expected);
      row.goldSource = "revision";
    } else if (proposal && !m.current_revision) {
      verifyMaterials(ctx.scope, ctx.actor, proposal.evidenceRefs);
      row.goldAnswer = goldPreview(proposal.payload.expected as Fields);
      row.goldSource = "proposal";
    }
  }
}

function template(method: string, answer?: string) {
  const seeds: Record<string, Fields> = {
    manual: { required_points: [""] },
    route_intent: {
      category_id: "",
      scene_id: "",
      alternative_scene_id: "",
      reason: "",
      required_turn_ids: [],
    },
    search_memory: { relevant: [], distractors: [], forbidden: [], rank_before: [] },
    run_search: {
      required_facts: [],
      allowed_sources: [],
      forbidden_actions: [],
      checkpoints: [],
      stop_conditions: [],
    },
    run_answer:
      answer === "plain"
        ? {
            answer_type: "plain",
            required_points: [],
            accepted_variants: [],
            clarify_slots: [],
            forbidden_claims: [],
          }
        : { answer_type: "evidence", terminal: "delivered", facts: [] },
  };
  return { method, method_version: 1, expected_schema_version: 1, expected: seeds[method] };
}
export async function review(ctx: Context, h: Head, m: Member): Promise<MemberReview> {
  if (basis(ctx, m, h) !== m.material_digest)
    reject("conflict", "当前题设材料与入库时不同，请先核验。");
  const mine = await submission(ctx, h, m);
  const readOnly = h.status === "frozen",
    submitted = mine?.action === "submit";
  const proposal = (await proposals(ctx, h, [m])).get(m.membership_id);
  const unlocked = submitted || readOnly || !!proposal;
  const may = level(h, m) !== "Gold" || !!specialty(ctx.scope, ctx.actor, h.invocation.method);
  const result: MemberReview = {
    memberId: m.membership_id,
    submitted,
    independent: mine?.independent_answer.answer ?? "",
    canConfirm: may && unlocked && !readOnly,
    proposal,
    readOnly,
    environment: unlocked
      ? m.environment
      : Object.fromEntries(
          ["as_of", "timezone", "tool_budget", "retrieval"]
            .filter((k) => m.environment[k] !== undefined)
            .map((k) => [k, m.environment[k]]),
        ),
    script: [],
    materials: [],
    history: [],
    template: unlocked ? template(h.invocation.method, m.answer_type) : {},
  };
  if (!unlocked) return result;
  const current = await revision(ctx, m);
  if (current) result.current = draft(current);
  result.script = m.script;
  result.materials = readMaterials(ctx.scope, ctx.actor, [
    ...refs(m, m.environment),
    ...(result.proposal?.evidenceRefs ?? []),
    ...(current?.evidence_refs ?? []),
  ]);
  if (m.gold_id) {
    result.history = (
      await ctx.db.query<MemberReview["history"][number]>(
        `SELECT a.action, u.display_name actor,a.time,a.revision,a.note,a.payload FROM (
 SELECT action,actor_id,occurred_at AS time,coalesce(expectation_revision,0) revision,coalesce(justification,'') note,NULL::jsonb AS payload
 FROM web.evalops_gold_review WHERE gold_id=$1 AND action IN ('confirm','return') AND version<=$2 AND ($3::uuid IS NULL OR review_id=$3)
 UNION ALL SELECT 'revise',created_by,created_at,expectation_revision,change_reason,
 jsonb_build_object('method',method,'method_version',method_version,'expected_schema_version',expected_schema_version,'expected',expected)
 FROM web.evalops_gold_revision WHERE gold_id=$1 AND created_in_version<=$2 AND ($3::uuid IS NULL OR expectation_revision=$4) AND material_digest=$5
 ) a JOIN web.app_user u ON u.id=a.actor_id ORDER BY a.time DESC`,
        [
          m.gold_id,
          h.version,
          readOnly ? m.confirmed_review_id : null,
          m.current_revision,
          m.material_digest,
        ],
      )
    ).rows;
  }
  return result;
}

function checkExpected(m: Member, h: Head, d: GoldDraft) {
  const p = d.payload;
  if (
    p.method !== h.invocation.method ||
    p.method_version !== h.invocation.version ||
    !validateGold(p)
  )
    invalid("预期格式与本集调用方法不匹配，请按模板核对字段。");
  const x = p.expected as Fields;
  if (
    (x.answer_type ?? null) !== (m.answer_type ?? null) ||
    (x.pair_id ?? null) !== (m.pair_id ?? null)
  )
    invalid("请核对题型与对照组。");
  if (p.method !== "manual" && !d.evidenceRefs.length) invalid("请补充核验依据。");
  if (x.scene_id && x.scene_id === x.alternative_scene_id) invalid("易混场景与目标相同。");
  for (const t of (x.required_turn_ids ?? []) as string[])
    if (!m.visible_input.history.some((v) => v.turn_id === t)) invalid("前文引用不存在。");
  const storage = (m.environment.fixture_refs ?? []) as string[];
  for (const ref of (x.allowed_sources ?? []) as string[])
    if (!storage.includes(ref)) invalid("来源超出允许范围。");
  for (const fact of (x.required_facts ?? []) as { source_refs: string[] }[])
    if (fact.source_refs.some((id) => !(x.allowed_sources as string[]).includes(id)))
      invalid("必要信息点缺少允许的来源。");
  for (const item of (x.facts ?? []) as { verification_ref: string; as_of_ref: string }[]) {
    if (
      !d.evidenceRefs.includes(item.verification_ref) ||
      !(
        m.environment.as_of_ref === item.as_of_ref ||
        ((m.environment.snapshots ?? []) as { ref: string }[]).some((s) => s.ref === item.as_of_ref)
      )
    )
      invalid("事实缺少对应的独立核算或截止时点。");
  }
  if (p.method === "search_memory") {
    const key = (i: Fields) => JSON.stringify([i.item_id, i.version]);
    const all = [
      ...(x.relevant as Fields[]),
      ...(x.distractors as Fields[]),
      ...(x.forbidden as Fields[]),
    ].map(key);
    if (all.length !== new Set(all).size) invalid("记忆相关、干扰和禁返集合必须互斥。");
    const graph = new Map((x.relevant as Fields[]).map((i) => [key(i), new Set<string>()]));
    for (const pair of x.rank_before as { higher: Fields; lower: Fields }[]) {
      const a = key(pair.higher),
        b = key(pair.lower);
      if (!graph.has(a) || !graph.has(b)) invalid("排序仅接受已标相关项。");
      graph.get(a)?.add(b);
    }
    while (graph.size) {
      const leaf = [...graph].find(([, v]) => v.size === 0);
      if (!leaf) reject("validation_failed", "记忆排序成环。");
      graph.delete(leaf[0]);
      for (const next of graph.values()) next.delete(leaf[0]);
    }
  }
}
export async function resetGold(ctx: Context, m: Member, status = "pending") {
  if (m.gold_id)
    await ctx.db.query(
      `UPDATE web.evalops_gold_standard SET review_round=review_round+1,review_status=$1,current_revision=NULL,confirmed_review_id=NULL,updated_by=$2,updated_at=now() WHERE gold_id=$3`,
      [status, ctx.actor, m.gold_id],
    );
}
export async function writeGold(ctx: Context, h: Head, m: Member, c: SetCommand) {
  const { db, actor, scope } = ctx;
  if (basis(ctx, m, h) !== m.material_digest) reject("conflict", "题设版本已变化。");
  const { tenantId: t, workspaceId: w } = scope;
  if (!m.gold_id) {
    const id = randomUUID();
    await db.query(
      `INSERT INTO web.evalops_gold_standard(tenant_id,workspace_id,set_id,membership_id,gold_id,created_in_version,created_by,updated_by) VALUES($1,$2,$3,$4,$5,$6,$7,$7)`,
      [t, w, h.set_id, m.membership_id, id, h.version, actor],
    );
    m.gold_id = id;
  }
  const gold = m.gold_id;
  const mine = await submission(ctx, h, m);
  const params = [t, w, h.set_id, h.version, gold, m.review_round, actor, m.material_digest];
  const start = `INSERT INTO web.evalops_gold_review(tenant_id,workspace_id,set_id,version,gold_id,review_round,actor_id,material_digest,action,`;
  if (c.action === "submit" || c.action === "save") {
    if (mine?.action === "submit") reject("conflict", "本轮独立稿已经提交。");
    await db.query(start + "independent_answer) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)", [
      ...params,
      c.action,
      { answer: text.parse(c.independent) },
    ]);
    if (c.action === "submit")
      await db.query(
        "UPDATE web.evalops_gold_standard SET review_status='submitted',updated_by=$1,updated_at=now() WHERE gold_id=$2 AND confirmed_review_id IS NULL",
        [actor, gold],
      );
    return;
  }
  if (c.action === "return") {
    const note = text.parse(c.note);
    await db.query(
      start + `justification,missing_fields) VALUES($1,$2,$3,$4,$5,$6,$7,$8,'return',$9,$10)`,
      [...params, note, [note]],
    );
    return resetGold(ctx, m, "returned");
  }
  if (c.goldRevision !== (m.current_revision ?? 0)) reject("conflict", "判定稿已更新，请重载。");
  if (c.action !== "confirm" && c.action !== "revise") reject("validation_failed");
  const proposal = c.proposalId ? (await proposals(ctx, h, [m])).get(m.membership_id) : undefined;
  if (c.proposalId && proposal?.proposalId !== c.proposalId)
    reject("conflict", "AI 金标准已更新，请重新加载后复核。");
  const accept = c.action === "confirm" && !m.current_revision && proposal;
  if (proposal) verifyMaterials(scope, actor, proposal.evidenceRefs);
  // 只有用户明确确认或提交修订，才记录本轮的人工决定。保留原有手工题的独立稿。
  let submissionId = mine?.action === "submit" ? mine.review_id : undefined;
  if (!submissionId) {
    if (!proposal) reject("forbidden", "请先提交本轮独立稿。");
    submissionId = randomUUID();
    await db.query(
      start +
        `review_id,independent_answer) VALUES($1,$2,$3,$4,$5,$6,$7,$8,'submit',$9,$10::jsonb)`,
      [
        ...params,
        submissionId,
        {
          kind: "proposal_review",
          proposal_id: proposal.proposalId,
          decision: c.action,
          revision: c.goldRevision,
          note: text.parse(c.action === "confirm" ? c.note : c.draft?.reason),
        },
      ],
    );
  }
  if (c.action === "revise" || accept) {
    const d = accept
      ? { payload: accept.payload, evidenceRefs: accept.evidenceRefs, reason: text.parse(c.note) }
      : c.draft;
    if (!d) reject("validation_failed");
    checkExpected(m, h, d);
    const attachments = verifyMaterials(scope, actor, d.evidenceRefs);
    const r = await db.query<{ n: number }>(
      "SELECT coalesce(max(expectation_revision),0)+1 n FROM web.evalops_gold_revision WHERE gold_id=$1",
      [gold],
    );
    const n = r.rows[0].n;
    const snapshot = {
      case_id: m.case_id,
      case_version: m.case_version,
      environment: m.environment,
      script: m.script,
      visible_input: m.visible_input,
      labels: m.labels,
    };
    const hash = digest({
      payload: d.payload,
      evidenceRefs: d.evidenceRefs,
      attachments,
      material: m.material_digest,
    });
    await db.query(
      `INSERT INTO web.evalops_gold_revision(tenant_id,workspace_id,set_id,created_in_version,gold_id,review_round,created_by,material_digest,
 expectation_revision,method,method_version,expected_schema_version,expected,material_snapshot,evidence_refs,provenance,basis_digest,change_reason)
 VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18)`,
      [
        ...params,
        n,
        d.payload.method,
        d.payload.method_version,
        d.payload.expected_schema_version,
        d.payload.expected,
        snapshot,
        JSON.stringify(d.evidenceRefs),
        { submission_id: submissionId, proposal_id: proposal?.proposalId, attachments },
        hash,
        text.parse(d.reason),
      ],
    );
    await db.query(
      "UPDATE web.evalops_gold_standard SET current_revision=$1,confirmed_review_id=NULL,review_status='submitted',updated_at=now(),updated_by=$2 WHERE gold_id=$3",
      [n, actor, gold],
    );
    if (!accept) return;
    m.current_revision = n;
  }
  if (!m.current_revision || m.confirmed_review_id) reject("conflict", "请先保存待确认的判定稿。");
  const current = await revision(ctx, m);
  if (!current) reject("conflict");
  checkExpected(m, h, draft(current));
  const required = level(h, m);
  const roster = required === "Gold" ? specialty(scope, actor, h.invocation.method) : null;
  if (required === "Gold" && !roster) reject("forbidden", "本题需要具备对应资格的专项复核人。");
  const id = randomUUID();
  await db.query(
    start +
      `review_id,submission_id,expectation_revision,basis_digest,confidence,specialty,roster_revision,justification)
 VALUES($1,$2,$3,$4,$5,$6,$7,$8,'confirm',$9,$10,$11,$12,$13,$14,$15,$16)`,
    [
      ...params,
      id,
      submissionId,
      m.current_revision,
      current.basis_digest,
      required === "manual" ? null : required,
      roster ? h.invocation.method : null,
      roster,
      text.parse(c.note),
    ],
  );
  await db.query(
    "UPDATE web.evalops_gold_standard SET confirmed_review_id=$1,review_status='confirmed',updated_at=now(),updated_by=$2 WHERE gold_id=$3",
    [id, actor, gold],
  );
}
