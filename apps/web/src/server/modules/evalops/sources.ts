import "server-only";
import { randomUUID } from "node:crypto";
import type { EvalCase, EvalPreview, EvalRow, EvalRuns } from "../../../contracts/evalops";
import { isModelContract } from "../../../contracts/model-contract";
import { uuid } from "../../../contracts/web";
import type { components } from "../../../generated/api";
import { boundedJson, fetchAgent } from "../../agent-transport";
import { ApplicationError, reject } from "../../platform/errors";
import type { TrustedModelContext } from "../models/public";
import { makeCase } from "./case";

type Available = components["schemas"]["EvalAvailable"];
const unavailable = () => new ApplicationError("unavailable", "运行来源暂时不可用，请稍后重试。");

// Never forward a browser credential, URL or pre-built source. The BFF chooses the request path.
export function evalSources(context: TrustedModelContext, signal: AbortSignal) {
  if (context.scope.kind !== "tenant" || context.purpose !== "evalops") reject("forbidden");
  const { tenant_id, workspace_id } = context.scope;
  const budget = AbortSignal.any([signal, AbortSignal.timeout(12000)]);
  async function read<T>(
    path: string,
    schema: "EvalRuns" | "EvalPreview" | "EvalAvailability",
    input?: { run_ids: string[] },
  ): Promise<T> {
    const credential = process.env.COMPASS_AGENT_SERVICE_TOKEN;
    if (!credential) throw unavailable();
    try {
      const response = await fetchAgent(
        { context, path: `/v1/evalops/${path}`, method: input ? "POST" : "GET", input },
        credential,
        budget,
      );
      if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
        await response.body?.cancel();
        if (response.status === 404) reject("not_found");
        if (response.status === 403) reject("forbidden");
        if (response.status === 409) reject("conflict", "来源已变化，请重新预览。");
        if (response.status === 422) reject("validation_failed");
        throw unavailable();
      }
      const data = await boundedJson(response, unavailable);
      if (!isModelContract(schema, data)) throw unavailable();
      return data as T;
    } catch (error) {
      if (error instanceof ApplicationError) throw error;
      throw unavailable();
    }
  }
  return {
    async runs(q: string, cursor?: string): Promise<EvalRuns> {
      const params = new URLSearchParams({ q, limit: "20" });
      if (cursor) params.set("cursor", cursor);
      return read<EvalRuns>(`runs?${params}`, "EvalRuns");
    },
    async preview(id: string, review = true): Promise<EvalPreview> {
      const result = await read<EvalPreview>(
        `runs/${uuid.parse(id)}?review=${review}`,
        "EvalPreview",
      );
      const { run, source, review: details } = result;
      if (run.run_id !== id) throw unavailable();
      if (source) {
        const ref = source.source_ref;
        if (
          ref.kind !== "run" ||
          ref.task_id !== id ||
          source.question !== run.question ||
          ref.run_ids.some((r) => !uuid.safeParse(r).success) ||
          details.timeline.some((s) => !ref.run_ids.includes(s.run_id))
        )
          throw unavailable();
        // Agent response subobjects for the v2 sample use the same full schema as storage.
        try {
          makeCase(source, {
            tenant_id,
            workspace_id,
            case_id: randomUUID(),
            created_by: context.actor_user_id,
          });
        } catch {
          throw unavailable();
        }
      }
      return {
        ...result,
        review: {
          ...details,
          answer: source && details.answer_status === "available" ? details.answer : null,
          timeline: source && details.timeline_status === "available" ? details.timeline : [],
          source_url: null,
        },
      };
    },
    async availability(ids: string[]) {
      const refs = new Map<string, Available>();
      for (let i = 0; i < ids.length; i += 100) {
        const run_ids = ids.slice(i, i + 100);
        const { items } = await read<{ items: Available[] }>("availability", "EvalAvailability", {
          run_ids,
        });
        for (const item of items) {
          if (!run_ids.includes(item.run_id) || refs.has(item.run_id)) throw unavailable();
          refs.set(item.run_id, item);
        }
      }
      return refs;
    },
  };
}

export function sourceRow(
  item: EvalCase,
  current?: { run_ids: string[]; revision: string },
): EvalRow {
  const { case_id, case_version, source_ref } = item;
  const ids = { case_id, case_version };
  if (!current || !source_ref.run_ids.every((id) => current.run_ids.includes(id)))
    return { ...ids, record: null, reason: "来源不可用或已失效。" };
  const unchanged =
    source_ref.revision === current.revision &&
    source_ref.run_ids.length === current.run_ids.length &&
    source_ref.run_ids.every((id, i) => id === current.run_ids[i]);
  return {
    ...ids,
    record: item,
    reason: unchanged ? null : "来源已变化，当前仅展示入库时的样本。",
  };
}
