import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import schema from "../../../contracts/case-v2.schema.ts";
import { valueSets } from "../../../contracts/evalops-values.ts";
import { dictionaryVersion } from "../../../contracts/evalops-registry.ts";
import type { EvalCase, EvalSource } from "../../../contracts/evalops.ts";
import { reject } from "../../platform/errors.ts";

const ajv = new Ajv2020({ strict: false, allErrors: false });
addFormats(ajv);
const matchesSchema = ajv.compile<EvalCase>(schema);

// 父对象整体缺失时，只登记父路径。金标有独立生命周期。
export function nullPaths(value: unknown, path = ""): string[] {
  if (value === null) return path === "/gold" ? [] : [path];
  if (typeof value !== "object") return [];
  return Object.entries(value).flatMap(([key, child]) => nullPaths(child, path + "/" + key));
}

function unique(ids: string[]) {
  return new Set(ids).size === ids.length;
}

export function validateCase(value: unknown): EvalCase {
  if (!matchesSchema(value)) reject("validation_failed");
  const { source_ref: source, features, before, actions, queries, observability, missing } = value;
  const runs = new Set(source.run_ids);
  const empty = nullPaths(value);
  if (
    source.task_id !== source.run_ids[0] ||
    empty.length !== Object.keys(missing).length ||
    empty.some((p) => !Object.hasOwn(missing, p)) ||
    !unique((features.skills ?? []).map((s) => s.id)) ||
    !unique((features.departments ?? []).map((d) => d.id)) ||
    (features.involves_metric === false && features.metric_checks?.length !== 0) ||
    (features.metric_checks?.length === 0 && features.involves_metric !== false) ||
    (features.scenarios === null) !== (features.scenario_source === null) ||
    observability.links.some((link) => !runs.has(link.run_id))
  )
    reject("validation_failed");
  if (before?.visible_metrics) {
    const versions = before.visible_metrics.map((m) => JSON.stringify([m.id, m.version]));
    if (
      !unique(versions) ||
      (before.visible_metric_count !== null && before.visible_metric_count !== versions.length)
    )
      reject("validation_failed");
  }
  if (actions) {
    if (actions.some((a, i) => !runs.has(a.run_id) || (i > 0 && actions[i - 1].seq >= a.seq)))
      reject("validation_failed");
    const first = actions.find((a) => ["ask", "query", "stop"].includes(a.type));
    if ((first?.type ?? null) !== value.first_business_action) reject("validation_failed");
  }
  const invoked = new Set(actions?.filter((a) => a.type === "query").map((a) => a.seq));
  for (const q of queries ?? []) {
    if (
      (q.action_seq !== null && !invoked.has(q.action_seq)) ||
      (q.period && q.period.from > q.period.to) ||
      (q.after_stop === true && q.dispatched_at === null)
    )
      reject("validation_failed");
  }
  return value;
}

type CaseMetadata = Pick<EvalCase, "tenant_id" | "workspace_id" | "case_id" | "created_by"> & {
  created_at?: string;
  scenario?: string;
};

export function makeCase(source: EvalSource, meta: CaseMetadata): EvalCase {
  const { tenant_id, workspace_id, case_id, created_by, scenario } = meta;
  const features = { ...source.features },
    missing = { ...source.missing };
  if (scenario !== undefined) {
    const option = valueSets.scenes.find((item) => item.value === scenario);
    if (features.scenarios !== null || !option) reject("validation_failed");
    features.scenarios = [option.value];
    features.scenario_source = "product";
    delete missing["/features/scenarios"];
    delete missing["/features/scenario_source"];
  }
  // 明细视图与客户端输入均不能混入运行快照。
  return validateCase({
    ...source,
    features,
    missing,
    tenant_id,
    workspace_id,
    case_id,
    dataset_id: `pool:${tenant_id}:${workspace_id}`,
    case_version: 1,
    state: "candidate",
    schema_version: 2,
    dictionary_version: dictionaryVersion,
    gold: null,
    created_by,
    created_at: meta.created_at ?? new Date().toISOString(),
  });
}
