import { reject } from "../../../platform/errors";
import type { SetCommand, SetResult } from "../../../../contracts/evalops-sets";
import { basis, level, visible, type Context, type Head, type Member } from "./state";
import { digest, plannedInput } from "./import-validation";
import { revision } from "./gold";

export async function publish(
  ctx: Context,
  h: Head,
  rows: Member[],
  command: SetCommand,
): Promise<SetResult> {
  const { db, scope, actor } = ctx;
  const blockers: string[] = [];
  const groups = new Map<string, string>();
  let blockedTests = 0;
  if (rows.length === 0) blockers.push("至少需要一名成员。");
  for (const m of rows) {
    if (!visible(ctx, m)) reject("forbidden");
    const before = blockers.length;
    const id = m.external_id ?? m.case_id;
    const family = m.family_id ?? m.case_id;
    if (h.plan) {
      const checked = plannedInput(h, m);
      if (checked.reason) blockers.push(id + " " + checked.reason);
      else if (checked.answerType !== (m.answer_type ?? undefined))
        blockers.push(id + " 回答类型与主分层不符，请重新增补。");
    }
    if (m.partition === "unassigned") blockers.push(id + " 尚未划分");
    if (m.partition === "test" && m.exposure !== "clear") blockers.push(id + " 测试资格待核验");
    if (groups.has(family) && groups.get(family) !== m.partition) blockers.push(id + " 同源题跨组");
    groups.set(family, m.partition);
    if (
      !m.confirmed_review_id ||
      !m.current_revision ||
      !m.basis_digest ||
      m.review_status !== "confirmed"
    )
      blockers.push(id + " 尚未确认预期");
    else if (basis(ctx, m, h) !== m.material_digest || !(await revision(ctx, m)))
      blockers.push(id + " 依赖或稿次变化，请复核");
    else if (level(h, m) === "Gold" && m.confidence !== "Gold")
      blockers.push(id + " 须由专项专家确认");
    if (m.partition === "test" && blockers.length > before) {
      blockers.length = before;
      blockedTests++;
    }
  }
  if (blockedTests)
    blockers.push("测试集有 " + blockedTests + " 条未通过发布预检，需在封存环境中核验。");
  const { tenantId: t, workspaceId: w } = scope;
  const manifest = {
    schema_version: 1,
    tenant_id: t,
    workspace_id: w,
    set_id: h.set_id,
    version: h.version,
    revision: h.revision,
    status: "frozen",
    name: h.name,
    description: h.description,
    purposes: h.purposes,
    sampling_goal: h.sampling_goal,
    tags: h.tags,
    created_by: h.created_by,
    created_at: h.created_at,
    members: rows.map(({ case_id, case_version, partition, added_by, added_at }) => ({
      case_id,
      case_version,
      partition,
      added_by,
      added_at,
    })),
  };
  // Materialize only the claims needed for the historical view. Run answers and traces stay outside the release.
  const companion = {
    head: { ...h, status: "frozen" },
    rows: rows.map((m) => ({
      ...m,
      payload: {
        features: m.payload.features,
        visible_input: m.visible_input,
        ...("provenance" in m.payload ? { provenance: m.payload.provenance } : {}),
        ...("source_ref" in m.payload ? { source_ref: m.payload.source_ref } : {}),
      },
    })),
  };
  const content = digest({ manifest, companion });
  const result = {
    setId: h.set_id,
    version: h.version,
    revision: h.revision,
    digest: content,
    blockers,
  };
  if (command.action === "preflight") return result;
  if (blockers.length || command.digest !== content)
    reject("conflict", blockers[0] ?? "预检已过期，请重新预检。");
  await db.query(
    `INSERT INTO web.evalops_set_release(tenant_id,workspace_id,set_id,version,revision,manifest,companion,content_digest,published_by) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)`,
    [t, w, h.set_id, h.version, h.revision, manifest, companion, content, actor],
  );
  for (const m of rows)
    await db.query(
      `INSERT INTO web.evalops_set_release_member(tenant_id,workspace_id,set_id,version,case_id,case_version,membership_id,partition,gold_id,expectation_revision,review_id,basis_digest)
 VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)`,
      [
        t,
        w,
        h.set_id,
        h.version,
        m.case_id,
        m.case_version,
        m.membership_id,
        m.partition,
        m.gold_id,
        m.current_revision,
        m.confirmed_review_id,
        m.basis_digest,
      ],
    );
  await db.query(
    "UPDATE web.evalops_set SET status='frozen',updated_by=$1,updated_at=now() WHERE set_id=$2",
    [actor, h.set_id],
  );
  return result;
}
