import type { EvalCode } from "./evalops-values";

// v2 冻结样本与只读运行视图。业务断言和空值约束由入库校验统一处理。
export type CaseScopeRef = { id: CaseText; name: CaseText };
export type CaseFeatures = {
  tenant_name: CaseOptionalText;
  workspace_name: CaseOptionalText;
  departments: Array<CaseScopeRef> | null;
  scenarios: EvalCode<"scenes">[] | null;
  scenario_source: EvalCode<"origin"> | null;
  requested_outputs: EvalCode<"outputs">[] | null;
  follow_up: boolean | null;
  entry: EvalCode<"entry"> | null;
  device_type: EvalCode<"device"> | null;
  input_mode: EvalCode<"mode"> | null;
  model_selection: EvalCode<"model"> | null;
  skill_selection: EvalCode<"selection"> | null;
  skills: Array<{
    id: CaseText;
    name: CaseOptionalText;
    source: EvalCode<"skillOrigin"> | null;
  }> | null;
  involves_metric: boolean | null;
  mentions_metric: boolean | null;
  metric_terms: Array<CaseText> | null;
  specifies_definition: boolean | null;
  period_given: boolean | null;
  scope_given: boolean | null;
  metric_checks: Array<CaseMetricCheck> | null;
  domain: EvalCode<"domain"> | null;
  difficulty: EvalCode<"difficulty"> | null;
  tool_dependency: EvalCode<"tool_dependency"> | null;
  context_dependency: EvalCode<"context_dependency"> | null;
  memory_dependency: EvalCode<"memory_dependency"> | null;
  skill_dependency: EvalCode<"skill_dependency"> | null;
  subsystems: EvalCode<"subsystems">[] | null;
  environment: EvalCode<"environment">[] | null;
  risk: EvalCode<"risk">[] | null;
  dimensions: Array<CaseText> | null;
  family_id: CaseOptionalText;
};
export type CaseMetricCheck = {
  subject: CaseText;
  origin: EvalCode<"metricOrigin"> | null;
  metric_exists: boolean | null;
  definition_exists: boolean | null;
  definition_count: CaseCount;
  executable: boolean | null;
  ambiguous: boolean | null;
  conflict: boolean | null;
  conflict_sources: Array<CaseText> | null;
};
export type CaseObserved = {
  goal_status: EvalCode<"goal"> | null;
  activated_skills: Array<{
    id: CaseText;
    name: CaseOptionalText;
    source: EvalCode<"activated"> | null;
  }> | null;
  board_created: boolean | null;
  board_published: boolean | null;
};
export type CaseText = string;
export type CaseOptionalText = CaseText | null;
export type CaseCount = number | null;
export type CaseAt = string;
export type CaseMetric = { id: CaseText; version: CaseText; name: CaseText };
export type CaseOptionalMetric = CaseMetric | null;
export type CasePeriod = { from: string; to: string; timezone: CaseText };
export type CaseBefore = {
  captured_at: CaseAt | null;
  visible_metrics: Array<CaseMetric> | null;
  visible_metric_count: CaseCount;
  default_metric: CaseOptionalMetric;
  has_prior_confirmation: boolean | null;
  prior_metric: CaseOptionalMetric;
  memory_injected: boolean | null;
};
export type CaseAction = {
  seq: number;
  run_id: CaseText;
  step_id: CaseOptionalText;
  at: CaseAt;
  type: EvalCode<"action">;
  metric?: CaseOptionalMetric;
};
export type CaseQuery = {
  action_seq: number | null;
  attempt_id: CaseOptionalText;
  metric: CaseOptionalMetric;
  authorization: EvalCode<"authorization"> | null;
  dispatched_at: CaseAt | null;
  period: CasePeriod | null;
  scope: CaseOptionalText;
  receipt_ref: CaseOptionalText;
  after_stop: boolean | null;
};
export type CaseOutcome = {
  status: EvalCode<"status">;
  reason: CaseOptionalText;
  ended_at: CaseAt;
  delivery: EvalCode<"delivery"> | null;
  answer_ref: CaseOptionalText;
  result_refs: Array<CaseText> | null;
};
export type CaseLink = {
  run_id: CaseText;
  step_id: CaseText;
  model?: CaseText;
  prompt_generation?: CaseText;
  trace_id?: CaseText;
  snapshot_ref?: CaseText;
  semantic_version?: CaseText;
};
export type EvalCase = {
  tenant_id: CaseText;
  workspace_id: CaseText;
  dataset_id: CaseText;
  case_id: CaseText;
  case_version: number;
  state: "candidate";
  schema_version: 2;
  dictionary_version: 2;
  source_ref: {
    kind: EvalCode<"kind">;
    task_id: CaseText;
    revision: CaseText;
    run_ids: Array<CaseText>;
  };
  scene_id: CaseOptionalText;
  question: CaseText;
  features: CaseFeatures;
  observed: CaseObserved;
  before: CaseBefore | null;
  actions: Array<CaseAction> | null;
  first_business_action: EvalCode<"first"> | null;
  selected_metric: CaseOptionalMetric;
  queries: Array<CaseQuery> | null;
  outcome: CaseOutcome;
  observability: { model_calls: CaseCount; elapsed_ms: CaseCount; links: Array<CaseLink> };
  missing: Record<string, EvalCode<"missing">>;
  gold: null;
  created_by: CaseText;
  created_at: CaseAt;
};

export type EvalCoverageField = {
  known: number;
  manual: number;
  notApplicable: number;
  reasons: Record<Exclude<EvalCode<"missing">, "not_applicable">, number>;
};
export type EvalCoverage = { total: number; fields: Record<string, EvalCoverageField> };

export type EvalScenario = NonNullable<CaseFeatures["scenarios"]>[number];
export type EvalSource = Pick<
  EvalCase,
  | "source_ref"
  | "scene_id"
  | "question"
  | "features"
  | "observed"
  | "before"
  | "actions"
  | "first_business_action"
  | "selected_metric"
  | "queries"
  | "outcome"
  | "observability"
  | "missing"
>;
export type EvalStep = { run_id: string; at: string; title: string; detail: string; kind: string };
export type EvalReview = {
  answer: string | null;
  answer_status: string;
  timeline: EvalStep[];
  timeline_status: string;
  source_url: string | null;
};
export type EvalRun = {
  run_id: string;
  question: string | null;
  scene_id: string | null;
  status: string;
  ended_at: string | null;
  reason: string | null;
};
export type EvalRuns = { items: EvalRun[]; next_cursor: string | null };
export type EvalPreview = {
  run: EvalRun;
  source: EvalSource | null;
  review: EvalReview;
  existing_id?: string | null;
};
export type EvalRow = {
  case_id: string;
  case_version: number;
  record: EvalCase | null;
  reason: string | null;
};
export type EvalDetail = EvalRow & { review: EvalReview | null };

export type EvalPool = {
  items: EvalRow[];
  timeZone: string;
  page: number;
  pageSize: number;
  total: number;
  available: number;
  options: { dept: string[]; skill: string[]; scene: string[] };
  distributions: Array<{
    key: string;
    title: string;
    buckets: Array<{ label: string; count: number; percent: number }>;
  }>;
};
