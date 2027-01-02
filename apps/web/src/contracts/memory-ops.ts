import { z } from "zod";

export const id = z.string().uuid();
const count = z.number().int().nonnegative();
const text = z.string();
const rate = z.number().nullable();
const numbers = z.record(text, count);
const kind = z.enum([
  "user_preference",
  "business_exception",
  "action_tracking",
  "decision_trace",
  "analytical_heuristic",
  "entity_alias",
]);
const fields = {
  content: text.trim().min(1).max(500),
  memory_type: kind,
  entity_tags: z.array(text.trim().min(1).max(80)).max(8).optional(),
};
const edit = z
  .strictObject({
    ...fields,
    valid_to: text.datetime({ offset: true }).nullable().optional(),
    reactivate: z.boolean().optional(),
  })
  .partial();
const reason = z.string().trim().min(1).max(200);
const purge = z.strictObject({ reason, idempotency_key: text.min(1).max(128) });
const base = z.object({
  id,
  content: text,
  memory_type: kind,
  scope_level: z.enum(["user", "workspace"]),
  status: text,
  entity_tags: z.array(text),
  version: count,
  source_type: z.enum(["explicit", "manual_ui", "implicit_run", "implicit_goal"]),
  source_run_id: text.nullable(),
  valid_to: text.nullable(),
  confidence: z.number(),
  updated_at: text,
});
const asset = base.extend({
  user_id: text,
  hit_count: count,
  last_hit_at: text.nullable(),
  conflict_state: text,
  embedded: z.boolean(),
  consolidation_run_id: id.nullable(),
});
const receipt = z.object({
  receipt_code: text,
  zero_residue_verified: z.literal(true),
  scrubbed_memory_ids: z.array(id),
  created_at: text,
});
const incident = z.object({
  id,
  code: text,
  title: text,
  severity: text,
  root_cause: text,
  phase: text,
  detector_name: text,
  evidence_count: count,
  action_kind: text,
  todo_action: text,
  source_run_id: text.nullable(),
  target_memory_id: id.nullable(),
  baseline_reproduced: z.boolean(),
  candidate_passed: z.boolean(),
  proposal_json: z.object({ content: text.optional() }),
  history_json: z.array(z.object({ action: text, actor: text, at: text, mode: text.optional() })),
  replay_evidence_json: z.object({
    old_ids: z.array(text).optional(),
    candidate_ids: z.array(text).optional(),
    receipt: text.optional(),
  }),
});
const score = z.object({
  suite_kind: text,
  version_label: text,
  mdrr_failed: count,
  mdrr_total: count,
  mbvg_score: z.number(),
  blind_distribution_json: numbers,
  blind_samples_json: z.array(z.record(text, text)),
  scorecard_json: z.record(text, z.record(text, rate)),
  redteam_results_json: z.record(text, z.record(text, z.boolean())),
  created_at: text,
});
const recent = z.object({ users: count, samples: count, mean_items: rate, hit_rate: rate });
const overview = z.object({
  kpis: score.nullable(),
  history: z.array(z.object({ date: text, mbvg: rate, mdrr: rate })),
  health: z.object({ coverage: rate, dormant: rate, conflicts: count, blocks: numbers }),
  waterline: z.object({
    long_term: count,
    mid_term: count,
    expiring: count,
    types: numbers,
    samples: z.record(text, text),
  }),
  stage_diagnostics: z.record(text, rate),
  offline_metrics: z.array(text),
  trends_30d: z.array(
    z.object({
      day: text,
      long_term: count,
      mid_term: count,
      added: count,
      replaced: count,
      expired: count,
      deleted: count,
    }),
  ),
});
const listing = z.object({
  items: z.array(asset),
  dormant_count: count,
  status_counts: numbers,
  next_cursor: count.nullable(),
});
const detail = z.object({
  item: asset,
  lineage: z.array(z.object({ id, status: text, version: count, content: text })),
  consolidation_run: z.object({ id, status: text, source_memory_ids: z.array(id) }).nullable(),
});
const issues = z.object({
  incidents: z.array(incident),
  confirmed_root_causes: numbers,
  phase_counts: numbers,
});
const stats = z.object({
  stage: text,
  total: count,
  p95: rate,
  per_minute: rate,
  skipped_rate: rate,
  rejected_rate: rate,
  degraded_rate: rate,
  tokens: rate,
  compression: rate,
  zero_residue: rate,
  contradictions: count,
  exact: rate,
  lexical: rate,
  tag: rate,
  vector: rate,
});
const trace = z.object({
  nodes: z.record(text, stats.nullable()),
  events: z.array(
    z.object({
      id,
      stage: text,
      run_id: text.nullable(),
      memory_id: id.nullable(),
      event_type: text,
      outcome: text,
      reason_code: text.nullable(),
      latency_ms: rate,
      created_at: text,
      event_key: text.nullable(),
      payload_json: z.record(text, z.unknown()),
    }),
  ),
});
export type Overview = z.infer<typeof overview> & { recent: z.infer<typeof recent> | null };
export type Detail = z.infer<typeof detail>;
export type Listing = z.infer<typeof listing>;
export type Issues = z.infer<typeof issues>;
export type Trace = z.infer<typeof trace>;
export type Incident = z.infer<typeof incident>;
export type Score = z.infer<typeof score>;
export { recent };

// 每个方法只接受登记过的路径、筛选条件和请求结构，浏览器无权投递审计或写入评测。
type Endpoint = { out: z.ZodType; input?: z.ZodType; query?: z.ZodType };
const endpoints: Record<string, Endpoint> = {
  "GET overview": {
    out: overview,
    query: z.strictObject({
      series: z.enum(["baseline_100", "rolling_30d"]).optional(),
      days: z.coerce.number().int().min(7).max(90).optional(),
    }),
  },
  "GET items": {
    out: listing,
    query: z
      .strictObject({
        status: z.enum(["active", "expired", "superseded", "conflict", "all"]),
        memory_type: kind,
        tier: z.enum(["long_term", "mid_term"]),
        scope_level: z.enum(["user", "workspace"]),
        source_type: z.enum(["explicit", "manual_ui", "implicit_run", "implicit_goal"]),
        sort: z.enum(["recorded", "hits", "confidence"]),
        q: text.max(200),
        limit: z.coerce.number().int().min(1).max(100),
        cursor: z.coerce.number().int().nonnegative(),
        dormant: z.enum(["true", "false"]),
      })
      .partial(),
  },
  "POST items": {
    out: base,
    input: z.strictObject({
      ...fields,
      scope_level: z.enum(["user", "workspace"]),
      valid_days: z.number().int().min(1).max(3650).optional(),
    }),
  },
  "GET items/:id": { out: detail },
  "PATCH items/:id": { out: base, input: edit },
  "POST items/:id/purge": { out: receipt, input: purge },
  "POST quarantine": { out: receipt, input: purge.extend({ source_run_id: text.min(1).max(128) }) },
  "POST consolidations/:id/rollback": {
    out: z.object({ restored_ids: z.array(id), rolled_back_id: id }),
    input: z.strictObject({ reason }),
  },
  "GET trace/summary": {
    out: trace,
    query: z.strictObject({ window_minutes: z.coerce.number().int().min(1).max(1440).optional() }),
  },
  "GET trace/runs/:run": { out: trace },
  "GET incidents": {
    out: issues,
    query: z.strictObject({ phase: text, severity: text, root_cause: text }).partial(),
  },
  "POST incidents/:id/review": {
    out: incident,
    input: z.strictObject({
      decision: z.enum(["confirm", "dismiss"]),
      root_cause: z.enum(["extract", "recall", "apply", "evolve", "security"]).optional(),
      action_kind: z.enum(["patch_memory", "backfill_embedding", "purge_or_quarantine"]).optional(),
      proposal_json: edit.optional(),
      todo_action: reason.optional(),
    }),
  },
  "POST incidents/:id/authorize": { out: incident, input: z.strictObject({ comment: reason }) },
  "POST incidents/:id/replay": {
    out: incident,
    input: z.strictObject({ mode: z.enum(["baseline", "candidate"]) }),
  },
  "POST incidents/:id/close": { out: incident, input: z.strictObject({ note: reason }) },
  "GET evals": { out: z.object({ runs: z.array(score) }) },
  "GET receipts/:code": { out: receipt },
  "POST maintenance/run": {
    out: z.object({
      skipped: text.optional(),
      expired: count.optional(),
      hits: count.optional(),
      signals: count.optional(),
      consolidations: z.array(id).optional(),
    }),
    input: z.strictObject({
      tasks: z
        .array(z.enum(["expire", "sync_hits", "consolidate", "diagnose"]))
        .min(1)
        .max(4),
    }),
  },
};
export function endpoint(method: string, path: string[]): Endpoint | undefined {
  if (path.some((part) => !/^[\w-]{1,128}$/.test(part))) return;
  const normalized = [...path];
  if (path.length === 3 && path[0] === "trace" && path[1] === "runs") normalized[2] = ":run";
  else if (path[0] === "receipts" && /^REC-\d{8}-[a-f0-9]{12}$/.test(path[1] ?? ""))
    normalized[1] = ":code";
  else if (id.safeParse(path[1]).success) normalized[1] = ":id";
  return endpoints[method + " " + normalized.join("/")];
}
