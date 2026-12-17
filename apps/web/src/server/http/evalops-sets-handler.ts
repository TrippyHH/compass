import "server-only";
import { z } from "zod";
import type { SetResponse } from "../../contracts/evalops-sets";
import { execute } from "../composition";
import { ApplicationError, reject } from "../platform/errors";
import { evalSources } from "../modules/evalops/sources";
import { auditEvalOps } from "../modules/evalops/store";
import {
  allMembers,
  heads,
  detail,
  candidates,
  toCandidate,
  summary,
  viewMember,
  visible,
  snapshots,
  type Context,
} from "../modules/evalops/sets/state";
import { attachAnswers, review } from "../modules/evalops/sets/gold";
import { commandSchema, executeCommand } from "../modules/evalops/sets/commands";
import { jsonResponse, readJson } from "./responses";

const querySchema = z.strictObject({
  setId: z.uuid().optional(),
  memberId: z.uuid().optional(),
  view: z.literal("gold").optional(),
  version: z.coerce.number().int().positive().max(2147483647).optional(),
  candidates: z.enum(["all", "offline", "run"]).optional(),
});
export async function handleSets(
  request: Request,
  token: string,
  scope: { tenantId: string; workspaceId: string },
  params: Record<string, string>,
) {
  if (!["POST", "GET"].includes(request.method)) reject("not_found");
  const c =
    request.method === "POST"
      ? commandSchema.parse(await readJson(request, 65536, true))
      : undefined;
  const q = querySchema.parse(params);
  if (c && Object.keys(q).length) reject("validation_failed");
  const { value: initial } = await execute(token, "query", async ({ models, queries, db }) => {
    const context = await models.authorize(token, { ...scope, kind: "tenant", purpose: "evalops" });
    const view = await queries.session(token, scope);
    const { rows } = await db.query<{ task_id: string }>(
      `SELECT c.task_id FROM web.evalops_case c WHERE c.tenant_id=$1 AND c.workspace_id=$2 AND c.source_kind='run'
 AND ($3::boolean OR c.case_id=ANY($4::uuid[]) OR ($6::boolean AND EXISTS(SELECT 1 FROM web.evalops_set_member m WHERE m.case_id=c.case_id AND m.tenant_id=c.tenant_id AND m.workspace_id=c.workspace_id AND ($5::uuid IS NULL OR m.set_id=$5))))`,
      [
        scope.tenantId,
        scope.workspaceId,
        q.candidates === "all" || q.candidates === "run",
        c?.caseIds ?? [],
        c?.setId ?? q.setId ?? null,
        c?.action !== "create" && !q.candidates,
      ],
    );
    return {
      context,
      ids: rows.map((x) => x.task_id),
      version: view.authzVersion,
      sessionId: view.sessionId,
    };
  });
  const actor = initial.context.actor_user_id;
  const needsRuns = q.candidates !== "offline" && !(c?.action === "create" && !c.caseIds?.length);
  const available = await evalSources(initial.context, request.signal)
    .availability(needsRuns ? [...new Set(initial.ids)] : [])
    .catch((error: unknown) => {
      // 运行来源暂不可用时，离线成员仍可查看。涉及缺失来源的写操作会被拦截。
      if (
        !(error instanceof ApplicationError) ||
        error.code !== "unavailable" ||
        q.candidates === "run"
      )
        throw error;
      return new Map();
    });
  const result = await execute(token, "command", async ({ db, queries }) => {
    await db.query("SELECT id FROM web.app_user WHERE id=$1 FOR SHARE", [actor]);
    await db.query("SELECT id FROM web.web_session WHERE id=$1 FOR SHARE", [initial.sessionId]);
    await db.query("SELECT id FROM web.tenant WHERE id=$1 FOR SHARE", [scope.tenantId]);
    const session = await queries.session(token, scope);
    if (
      !session.capabilities.includes("evalops.manage") ||
      actor !== session.user.id ||
      session.sessionId !== initial.sessionId ||
      session.authzVersion !== initial.version
    )
      reject("forbidden");
    const ctx: Context = { db, actor, scope, available };
    if (c) return executeCommand(ctx, c);
    const data: SetResponse = { sets: [] };
    if (q.candidates) data.candidates = (await candidates(ctx, q.candidates)).map(toCandidate);
    else {
      for (const h of await heads(ctx, q.setId)) {
        const rows = await allMembers(ctx, h);
        const members = rows.filter((m) => visible(ctx, m)).map((m) => viewMember(h, m));
        data.sets.push(summary(h, members, rows.length - members.length));
        if (q.setId) {
          const target =
            h.status === "frozen" || (q.version && q.version !== h.version)
              ? await snapshots(ctx, h, q.version ?? h.version)
              : { head: h, rows };
          data.detail = await detail(ctx, target.head, target.rows);
          if (!q.memberId) await attachAnswers(ctx, target.head, target.rows, data.detail.members);
          if (q.memberId) {
            const m = target.rows.find((r) => r.membership_id === q.memberId);
            if (!m || m.partition === "test" || !visible(ctx, m)) reject("not_found");
            data.review = await review(ctx, target.head, m);
          }
          if (target.head.status !== "frozen" && q.memberId) {
            // 抽屉只返回当前题的复核资料。没有建议的手工题保留独立作答。
            const unlockedId =
              data.review?.submitted || data.review?.proposal ? q.memberId : undefined;
            data.detail.members = data.detail.members.map((m) =>
              m.memberId === unlockedId
                ? m
                : {
                    ...m,
                    features: {},
                    note: "",
                    stratum: "",
                    answerType: undefined,
                  },
            );
            data.detail.plan = {};
            data.detail.gaps = [];
          }
        }
      }
      if (q.setId && !data.detail) reject("not_found");
    }
    await auditEvalOps(db, scope, actor, "sets.read", q.setId ?? null, { count: data.sets.length });
    return data;
  });
  return jsonResponse(result.value, result.viewRevision);
}
