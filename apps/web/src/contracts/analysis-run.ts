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

export type RunResult =
  | {
      status: "completed";
      final_answer: string;
      file: AnalysisFile;
      plan?: PlanView | null;
      budget?: BudgetView;
      products?: ProductRow[];
      verified?: VerifiedClaimView[];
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
  | { status: "cleanup_unconfirmed"; error_code: string; message: string }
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
      model: string;
      tools_enabled: boolean;
      plan_mode?: "auto" | "required";
      max_steps?: number | null;
      timeout_seconds?: number | null;
    }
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
      terminal_status: "completed" | "failed" | "canceled" | "cleanup_unconfirmed" | "handoff";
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
