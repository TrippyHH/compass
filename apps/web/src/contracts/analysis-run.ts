// 浏览器侧输入/流事件类型。启动请求的租户/工作区只用于 BFF 鉴权，
// BFF 转发前会剥离；流事件与 Agent 的 compass.run v1 契约保持一致。
import { z } from "zod";
import { mainModelSelection, uuid } from "./models";

export const analysisConstraints = z
  .strictObject({
    plan: z.enum(["auto", "required"]).default("auto"),
    // null 表示不限制轮次/时限；仍受工具、Token、费用与停止策略约束。
    max_steps: z.number().int().min(1).nullable().default(6),
    timeout_seconds: z.number().int().min(1).nullable().default(180),
  })
  .default({ plan: "auto", max_steps: 6, timeout_seconds: 180 });

export const analysisRunStart = z
  .strictObject({
    tenantId: uuid,
    workspaceId: uuid,
    request_id: uuid,
    session_id: uuid.nullable().optional(),
    question: z.string().trim().min(1).max(8000),
    history: z
      .array(
        z.strictObject({
          question: z.string().min(1).max(8000),
          answer: z.string().min(1).max(32768),
        }),
      )
      .max(12)
      .default([]),
    selection: mainModelSelection,
    constraints: analysisConstraints,
    showcase: z
      .enum(["dynamic_workflow", "budget_proposal", "weekly_review"])
      .nullable()
      .default(null),
  })
  // 历史与问题总字节数上限与 Agent 的 32 KiB 口径一致，超限在 BFF 前拒绝。
  .superRefine((value, context) => {
    const bytes = new TextEncoder().encode(
      JSON.stringify({
        question: value.question,
        history: value.history,
      }),
    ).byteLength;
    if (bytes > 32_768)
      context.addIssue({
        code: "custom",
        path: ["history"],
        message: "对话历史超出上限，请新建对话后重试。",
      });
  });

export const analysisCancelRequest = z.strictObject({
  tenantId: uuid,
  workspaceId: uuid,
});

export const analysisRetailScope = analysisCancelRequest;

export const analysisAdhocRequest = z.strictObject({
  tenantId: uuid,
  workspaceId: uuid,
  sql: z.string().trim().min(1).max(8000),
});

export type AnalysisRunStartInput = z.infer<typeof analysisRunStart>;
export type AnalysisConstraints = z.infer<typeof analysisConstraints>;
export type AnalysisCancelRequest = z.infer<typeof analysisCancelRequest>;
export type AnalysisAdhocRequest = z.infer<typeof analysisAdhocRequest>;

// 流式 DTO 镜像 Agent JSON Schema。Run 端点返回 SSE 而不是 OpenAPI 响应体，
// 因此这里保留手写类型供前后端共享。
export type AnalysisFile =
  | { status: "none" }
  | { status: "unavailable"; reason: "export_failed" | "export_too_large" | "no_product_result" }
  | { status: "ready"; name: string; media_type: "text/csv"; size: number; content_base64: string };

export type PlanItemStatus = "pending" | "in_progress" | "completed" | "skipped" | "failed";

export type PlanItemView = {
  id: string;
  title: string;
  status: PlanItemStatus;
  depends_on: string[];
  reason?: string | null;
};

export type PlanView = {
  version: number;
  active_id?: string | null;
  items: PlanItemView[];
  total: number;
  completed: number;
};

export type BudgetView = {
  steps_limit: number | null;
  steps_used: number;
  tool_calls_limit: number;
  tool_calls_used: number;
  tokens_limit: number;
  tokens_used: number;
  cost_micros_limit: number;
  cost_micros_used: number;
  unknown_usage_calls: number;
};

export type ProductRow = {
  spu_code: string;
  name: string;
  channel_code: string;
  paid_cent: number;
  compare_paid_cent?: number | null;
  delta_cent?: number | null;
};

export type VerifiedClaimView = {
  kind: string;
  source_query_ids: string[];
  detail: string;
};

export type VerifiedStepView = {
  todo_id: string;
  title: string;
  summary: string;
};

export type VerificationLayer = "rule" | "schema" | "tool_result";

export type WorkflowUseView = {
  mode: "generated" | "reused" | "fixed";
  asset_id?: string | null;
  name?: string | null;
  definition_version?: number | null;
  entry_contract?: string | null;
};

export type WorkflowSaveOfferView = {
  draft_id: string;
  name: string;
  entry_contract: string;
};

export type ArtifactView = {
  artifact_id: string;
  name: string;
  media_type: string;
  size: number;
  sha256: string;
  step_id?: string | null;
  tool_call_id?: string | null;
  content_base64?: string;
};

export type RunApprovalView = {
  approval_id: string;
  tool_name: string;
  effect: "read_only" | "local_artifact" | "external_write" | "unknown";
  arguments_preview: string;
  reason: string;
  policy: "approval_required";
};

export type RunProposalView = {
  proposal_id: string;
  revision: number;
  title: string;
  activity: string;
  adjustment_cent: number;
  max_adjustment_cent: number;
  baseline: { start: string; end: string };
  current: { start: string; end: string };
  channel_code: string;
  evidence_summary: string;
};

export type RunResult =
  | {
      status: "completed";
      final_answer: string;
      file: AnalysisFile;
      plan?: PlanView | null;
      budget?: BudgetView;
      products?: ProductRow[];
      verified?: VerifiedClaimView[];
      workflow?: WorkflowUseView | null;
      draft?: WorkflowSaveOfferView | null;
      artifacts?: ArtifactView[];
    }
  | {
      status: "failed";
      error_code: string;
      message: string;
      stop_reason?: string | null;
      plan?: PlanView | null;
      budget?: BudgetView;
    }
  | { status: "canceled"; reason: "user" | "disconnect" | "shutdown"; message: string }
  | { status: "cleanup_unconfirmed"; error_code: string; message: string; action_id?: string | null }
  | {
      status: "waiting";
      run_id: string;
      wait_id: string;
      proposal?: RunProposalView | null;
      approval?: RunApprovalView | null;
      message: string;
    }
  | {
      status: "handoff";
      reason: "manual_review";
      message: string;
      plan?: PlanView | null;
      budget?: BudgetView;
      verified_steps?: VerifiedStepView[];
      partial_answer?: string | null;
    };

export type RunEvent =
  | {
      type: "run.started";
      status: "running";
      session_id?: string | null;
      model: string;
      tools_enabled: boolean;
      plan_mode?: "auto" | "required";
      max_steps?: number | null;
      timeout_seconds?: number | null;
    }
  | { type: "finalAnswer.started" }
  | { type: "step.started"; step_id: string; index: number }
  | {
      type: "tool.started";
      step_id: string;
      tool_call_id: string;
      tool_name: string;
      summary: string;
      arguments?: string;
    }
  | {
      type: "tool.finished";
      step_id: string;
      tool_call_id: string;
      status: "ok" | "empty" | "error";
      summary: string;
      error_code?: string | null;
      preview?: string;
    }
  | {
      type: "plan.updated";
      accepted: boolean;
      version: number;
      plan?: PlanView | null;
      message: string;
    }
  | {
      type: "verification.finished";
      target: "step" | "conclusion";
      status: "ok" | "failed";
      layer?: VerificationLayer | null;
      tool_call_id?: string | null;
      reason: string;
      reason_code?: string | null;
    }
  | { type: "budget.updated"; budget: BudgetView }
  | {
      type: "execution.node";
      id: string;
      parent_id?: string | null;
      revision: number;
      kind: "model" | "narration" | "tool" | "workflow" | "skill" | "subagent" | "group";
      status:
        | "preparing"
        | "running"
        | "completed"
        | "empty"
        | "failed"
        | "canceled"
        | "waiting"
        | "incomplete";
      title: string;
      summary: string;
      started_at_ms: number;
      ended_at_ms?: number | null;
      workflow?: {
        mode: "generated" | "reused" | "fixed";
        asset_id?: string | null;
        name?: string | null;
        definition_version?: number | null;
      } | null;
      subagent?: { name: string; child_run_id?: string | null } | null;
      scheduling?: { mode: "sequential" | "parallel"; group_id?: string | null } | null;
      depends_on: string[];
      preview?: string;
    }
  | { type: "run.finished"; result: RunResult };

export type RunPacket = {
  protocol: "compass.run";
  version: 1;
  request_id: string;
  run_id: string;
  seq: number;
  event: RunEvent;
};

export type AnalysisCancelAck =
  | { run_id: string; status: "accepted" }
  | {
      run_id: string;
      status: "already_terminal";
      terminal_status:
        "completed" | "failed" | "canceled" | "cleanup_unconfirmed" | "handoff" | "waiting";
    };

export type RetailColumn = { name: string; data_type: string };
export type RetailTable = { name: string; columns: RetailColumn[] };
export type RetailCatalog = {
  schema_name: string;
  release: string;
  tables: RetailTable[];
  truncated: boolean;
};

export const retailCatalogSchema = z.strictObject({
  schema_name: z.string().min(1).max(63),
  release: z.string().min(1).max(80),
  tables: z
    .array(
      z.strictObject({
        name: z.string().min(1).max(63),
        columns: z
          .array(
            z.strictObject({
              name: z.string().min(1).max(63),
              data_type: z.string().min(1).max(80),
            }),
          )
          .max(80),
      }),
    )
    .max(40),
  truncated: z.boolean(),
});

export const adhocQueryResponseSchema = z.strictObject({
  columns: z
    .array(
      z.strictObject({
        name: z.string().min(1).max(63),
        data_type: z.string().min(1).max(80),
      }),
    )
    .max(32),
  rows: z.array(z.array(z.string().max(200)).max(32)).max(50),
  row_count: z.number().int().min(0).max(50),
  truncated: z.boolean(),
  duration_ms: z.number().int().min(0),
});

export type AdhocQueryColumn = { name: string; data_type: string };
export type AdhocQueryResponse = {
  columns: AdhocQueryColumn[];
  rows: string[][];
  row_count: number;
  truncated: boolean;
  duration_ms: number;
};

export type WorkflowAssetView = {
  asset_id: string;
  name: string;
  status: "active" | "disabled";
  definition_version: number;
  runner_api_version: number;
  entry_contract: string;
  script_source: string;
  metadata_revision: number;
  created_at: string;
  updated_at: string;
};

export type WorkflowAssetPage = {
  items: WorkflowAssetView[];
  next_cursor?: string | null;
};

export type WorkflowDraftView = {
  draft_id: string;
  name: string;
  entry_contract: string;
  script_source: string;
  args: Record<string, unknown>;
  summary: string;
  created_at: string;
  expires_at: string;
};

export const workflowAssetViewSchema = z.strictObject({
  asset_id: uuid,
  name: z.string().min(1).max(80),
  status: z.enum(["active", "disabled"]),
  definition_version: z.number().int().min(1),
  runner_api_version: z.number().int().min(1),
  entry_contract: z.string().min(1).max(64),
  script_source: z.string().min(1).max(16384),
  metadata_revision: z.number().int().min(1),
  created_at: z.string(),
  updated_at: z.string(),
});

export const workflowAssetPageSchema = z.strictObject({
  items: z.array(workflowAssetViewSchema).max(20),
  next_cursor: z.string().nullable().optional(),
});

export const workflowDraftViewSchema = z.strictObject({
  draft_id: uuid,
  name: z.string().min(1).max(80),
  entry_contract: z.string().min(1).max(64),
  script_source: z.string().min(1).max(16384),
  args: z.record(z.string(), z.unknown()),
  summary: z.string(),
  created_at: z.string(),
  expires_at: z.string(),
});

export const workflowAssetPatch = z.strictObject({
  tenantId: uuid,
  workspaceId: uuid,
  name: z.string().trim().min(1).max(80).optional(),
  status: z.enum(["active", "disabled"]).optional(),
  metadata_revision: z.number().int().min(1),
});

export const workflowDraftConfirm = z.strictObject({
  tenantId: uuid,
  workspaceId: uuid,
  name: z.string().trim().min(1).max(80),
});

export type AnalysisSessionView = {
  session_id: string;
  title: string;
  status: "active" | "archived";
  last_run_status?: string | null;
  created_at: string;
  updated_at: string;
};

export type AnalysisMessageView = {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  sequence: number;
  created_at: string;
};

export type AnalysisRunView = {
  run_id: string;
  request_id: string;
  question: string;
  status: string;
  result?: RunResult | null;
  events: RunPacket["event"][];
  created_at: string;
  updated_at: string;
};

export type AnalysisSessionDetail = {
  session: AnalysisSessionView;
  messages: AnalysisMessageView[];
  runs: AnalysisRunView[];
};

export type RunDecisionView = {
  run_id: string;
  wait_id: string;
  status: "approved" | "rejected" | "expired";
  message: string;
  resume_after?: number | null;
};
