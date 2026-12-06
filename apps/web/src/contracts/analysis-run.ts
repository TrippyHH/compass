// 浏览器侧输入/流事件类型。启动请求的租户/工作区只用于 BFF 鉴权，
// BFF 转发前会剥离；流事件与 Agent 的 compass.run v1 契约保持一致。
import { z } from "zod";
import { mainModelSelection, uuid } from "./models";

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

export type AnalysisRunStartInput = z.infer<typeof analysisRunStart>;
export type AnalysisCancelRequest = z.infer<typeof analysisCancelRequest>;

// 流式 DTO 镜像 Agent JSON Schema。Run 端点返回 SSE 而不是 OpenAPI 响应体，
// 因此这里保留手写类型供前后端共享。
export type AnalysisFile =
  | { status: "none" }
  | { status: "unavailable"; reason: "export_failed" | "export_too_large" | "no_product_result" }
  | { status: "ready"; name: string; media_type: "text/csv"; size: number; content_base64: string };

export type RunResult =
  | { status: "completed"; final_answer: string; file: AnalysisFile }
  | { status: "failed"; error_code: string; message: string }
  | { status: "canceled"; reason: "user" | "disconnect" | "shutdown"; message: string }
  | { status: "cleanup_unconfirmed"; error_code: string; message: string };

export type RunEvent =
  | { type: "run.started"; status: "running"; model: string; tools_enabled: boolean }
  | { type: "step.started"; step_id: string; index: number }
  | {
      type: "tool.started";
      step_id: string;
      tool_call_id: string;
      tool_name: string;
      summary: string;
    }
  | {
      type: "tool.finished";
      step_id: string;
      tool_call_id: string;
      status: "ok" | "empty" | "error";
      summary: string;
      error_code?: string | null;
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
      terminal_status: "completed" | "failed" | "canceled" | "cleanup_unconfirmed";
    };
