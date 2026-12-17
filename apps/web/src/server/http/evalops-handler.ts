import "server-only";
import { randomUUID } from "node:crypto";
import { z } from "zod";
import { valueSets } from "../../contracts/evalops-values";
import type { EvalDetail, EvalPreview } from "../../contracts/evalops";
import { uuid } from "../../contracts/web";
import { execute, recordFailure, type WebUseCases } from "../composition";
import { readCoverage } from "../modules/evalops/coverage";
import { makeCase, validateCase } from "../modules/evalops/case";
import { parsePoolQuery, readOptions, readPool } from "../modules/evalops/pool";
import { evalSources, sourceRow } from "../modules/evalops/sources";
import {
  auditEvalOps,
  findCaseBySource,
  getCase,
  insertCase,
  listTaskIds,
} from "../modules/evalops/store";
import { ApplicationError, reject } from "../platform/errors";
import { jsonResponse, readJson } from "./responses";
import { requireCsrf, requireSameOrigin } from "./security";

const scopeSchema = z.strictObject({ tenantId: uuid, workspaceId: uuid });
const kind = z.literal("run");
const reference = z.strictObject({ kind, run_id: uuid });
const search = z.strictObject({
  kind,
  q: z.string().max(256).default(""),
  cursor: z.string().max(500).optional(),
});
const submit = reference.extend({
  revision: z.string().min(1).max(200),
  scenario: z.string().min(1).max(40).optional(),
});
const none = z.strictObject({});

function reviewDetail(value: EvalPreview, trace?: string) {
  const review = value.review;
  const showTrace =
    value.source?.source_ref.kind === "run" && review.timeline_status === "available" && trace;
  return { ...review, source_url: showTrace ? `${trace}?run=${value.run.run_id}` : null };
}

export async function handleEvalOps(
  request: Request,
  token: string,
  route: string,
  query: Record<string, string>,
) {
  if (!token) reject("unauthenticated");
  const { tenantId, workspaceId, ...params } = query;
  const scope = scopeSchema.parse({ tenantId, workspaceId });
  const method = request.method;
  if (method !== "GET") {
    requireSameOrigin(request);
    requireCsrf(request, token);
  }
  if (route === "evalops/sets") {
    const { handleSets } = await import("./evalops-sets-handler");
    return handleSets(request, token, scope, params);
  }
  const detail = route.match(/^evalops\/cases\/([^/]+)\/([1-9]\d*)$/);
  if (
    !detail &&
    ![
      "evalops/runs",
      "evalops/preview",
      "evalops/cases",
      "evalops/options",
      "evalops/coverage",
    ].includes(route)
  )
    reject("not_found");
  const page = route === "evalops/cases" && method === "GET" ? parsePoolQuery(params) : null;
  const stats = method === "GET" && (route === "evalops/options" || route === "evalops/coverage");
  if (stats) z.strictObject({ kind }).parse(params);
  // Obtain the trusted identity and frozen records, then release the connection before the HTTP callback.
  const { value: initial } = await execute(token, "query", async ({ models, db, queries }) => {
    const context = await models.authorize(token, { ...scope, kind: "tenant", purpose: "evalops" });
    const view = await queries.session(token, scope);
    const taskIds = page || stats ? await listTaskIds(db, scope) : [];
    let record = null;
    if (detail && method === "GET") {
      none.parse(params);
      const id = uuid.parse(detail[1]);
      const revision = z.coerce.number().int().positive().max(2147483647).parse(detail[2]);
      const item = await getCase(db, scope, id, revision);
      if (!item) reject("not_found", "未找到该版本。");
      record = validateCase(item);
    }
    return { context, taskIds, record, sessionId: view.sessionId, authzVersion: view.authzVersion };
  });
  const actor = initial.context.actor_user_id;
  const sources = evalSources(initial.context, request.signal);

  // Lock in the same order as identity and grant updates. No network I/O occurs here.
  async function finish<T>(work: (services: WebUseCases, trace?: string) => Promise<T>) {
    const result = await execute(token, "command", async (services) => {
      const { db, queries } = services;
      await db.query("SELECT id FROM web.app_user WHERE id=$1 FOR SHARE", [actor]);
      await db.query("SELECT id FROM web.web_session WHERE id=$1 FOR SHARE", [initial.sessionId]);
      const tenant = await db.query<{ timezone: string }>(
        "SELECT timezone FROM web.tenant WHERE id=$1 FOR SHARE",
        [tenantId],
      );
      const view = await queries.session(token, scope);
      if (
        !view.capabilities.includes("evalops.manage") ||
        view.authzVersion !== initial.authzVersion ||
        view.sessionId !== initial.sessionId ||
        view.user.id !== actor
      )
        reject("forbidden");
      const trace = view.navigation.find((n) => n.id === "contextops")?.href;
      const value = await work(services, trace);
      return page ? { ...value, timeZone: tenant.rows[0].timezone } : value;
    });
    return jsonResponse(result.value, result.viewRevision);
  }

  try {
    if (route === "evalops/runs" && method === "GET") {
      const filter = search.parse(params);
      const data = await sources.runs(filter.q, filter.cursor);
      return await finish(async ({ db }) => {
        await auditEvalOps(db, scope, actor, "runs", null, {
          kind: filter.kind,
          count: data.items.length,
        });
        return data;
      });
    }
    if (route === "evalops/preview" && method === "GET") {
      const ref = reference.parse(params);
      const data = await sources.preview(ref.run_id);
      return await finish(async ({ db }, trace) => {
        const existing = data.source
          ? await findCaseBySource(db, scope, data.source.source_ref)
          : null;
        await auditEvalOps(db, scope, actor, "preview", existing?.case_id ?? null, {
          kind: ref.kind,
          runId: ref.run_id,
        });
        return {
          ...data,
          review: reviewDetail(data, trace),
          existing_id: existing?.case_id ?? null,
        };
      });
    }
    if (route === "evalops/cases" && method === "POST") {
      none.parse(params);
      const input = submit.parse(await readJson(request));
      const { run, source } = await sources.preview(input.run_id, false);
      if (
        !source ||
        run.reason ||
        !run.ended_at ||
        !source.question.trim() ||
        !valueSets.status.some(({ value }) => value === run.status)
      )
        reject("conflict", run.reason || "运行暂不可入库，请重新选择。");
      if (source.source_ref.revision !== input.revision)
        reject("conflict", "来源已变化，请重新预览。");
      const candidate = makeCase(source, {
        tenant_id: tenantId,
        workspace_id: workspaceId,
        case_id: randomUUID(),
        created_by: actor,
        scenario: input.scenario,
      });
      return await finish(async ({ db }): Promise<EvalDetail> => {
        const { item } = await insertCase(db, candidate);
        return { ...sourceRow(item, source.source_ref), review: null };
      });
    }
    if (page || stats) {
      const current = await sources.availability(initial.taskIds);
      if (!page) {
        const coverage = route === "evalops/coverage";
        const { value: counts } = await execute(token, "query", async ({ db }) => {
          await db.query("SET LOCAL statement_timeout='3s'");
          return coverage ? readCoverage(db, scope, current) : readOptions(db, scope, current);
        });
        return await finish(async ({ db }) => {
          await auditEvalOps(db, scope, actor, coverage ? "coverage" : "options", null, {
            kind: "run",
          });
          return counts;
        });
      }
      // Keep the aggregation out of the session and tenant row locks used by finish().
      const { value: result } = await execute(token, "query", async ({ db }) => {
        await db.query("SET LOCAL statement_timeout='3s'");
        return readPool(db, scope, page, current);
      });
      return await finish(async ({ db }) => {
        await auditEvalOps(db, scope, actor, "list", null, {
          kind: "run",
          page: result.page,
          count: result.items.length,
          total: result.total,
        });
        return result;
      });
    }
    if (initial.record) {
      const item = initial.record;
      const ref = item.source_ref;
      let current = null;
      try {
        current = await sources.preview(ref.task_id);
      } catch (error) {
        if (!(error instanceof ApplicationError && error.code === "not_found")) throw error;
      }
      const visible =
        current && !current.source
          ? (await sources.availability([ref.task_id])).get(ref.task_id)
          : current?.source?.source_ref;
      const row = sourceRow(item, visible);
      return await finish(async ({ db }, trace): Promise<EvalDetail> => {
        await auditEvalOps(db, scope, actor, "detail", item.case_id, {
          version: item.case_version,
          visible: !!row.record,
        });
        return { ...row, review: current && !row.reason ? reviewDetail(current, trace) : null };
      });
    }
    reject("not_found");
  } catch (error) {
    await recordFailure(method === "POST" ? "evalops.save" : "evalops.read", error, actor);
    throw error;
  }
}
