"use client";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/client/request-scope";
import type { RunView } from "@/contracts/agent-response";
import { requestDurableControl, runStatus, terminalRun } from "@/client/durable-analysis";
import { useDocumentSession } from "./shell/session-boundary";
import { parseModelContract } from "@/contracts/model-contract";
import type { components } from "@/generated/api";

const reasons: Record<string, string> = {
  queued: "任务已接收，等待可用的执行资源。",
  lease_expired: "执行连接中断，正在检查恢复位置。",
  agent_restarted: "服务已恢复，正在检查执行记录。",
  worker_released: "正在释放执行资源，随后继续任务。",
  process_interrupted: "执行进程已重启，可从已保存的位置继续。",
  user_paused: "任务已暂停，可继续或终止。",
  stream_data_lost: "增量记录不可用，请保留当前会话并联系管理员。",
  execution_unknown: "上次调用结果待核对，暂停后续执行。",
  approval_expired: "确认已过期，已保留只读分析。",
  approval_rejected: "已拒绝执行，已保留只读分析。",
  cleanup_unconfirmed: "执行资源正在核对，确认完成前无法继续。",
};
export function DurableRunActions({
  run,
  sessionId,
  scope,
  reload,
}: {
  run: RunView;
  sessionId: string;
  scope: { tenantId: string; workspaceId: string };
  reload: () => void;
}) {
  const api = useDocumentSession(),
    pending = useRef<{ kind: string; body: Record<string, unknown> } | null>(null);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const approval = Object.values(run.objects)
    .filter((object) => object.kind === "approval")
    .sort(
      (a, b) =>
        Number(a.value.status === "pending") - Number(b.value.status === "pending") ||
        (a.value.expiresAt ?? "").localeCompare(b.value.expiresAt ?? ""),
    )
    .at(-1)?.value;
  const [wait, setWait] = useState<components["schemas"]["WaitView"] | null>(null);
  const waitId = approval?.waitId;
  const scopeQuery = new URLSearchParams(scope).toString();
  useEffect(() => {
    if (!waitId) return;
    const controller = new AbortController();
    void api
      .request(`analysis/runs/${run.runId}/waits/${waitId}?${scopeQuery}`, "GET", undefined, {
        signal: controller.signal,
        retainOnNotFound: true,
      })
      .then((value) => {
        if (!controller.signal.aborted) setWait(parseModelContract("WaitView", value));
      })
      .catch(() => {});
    return () => controller.abort();
  }, [api, run.runId, run.run?.version, scopeQuery, waitId]);
  const [clock, setClock] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const value = run.run;
  if (!value) return null;
  const active = !terminalRun(run);
  const expired = !!approval?.expiresAt && Date.parse(approval.expiresAt) <= clock;
  async function command(kind: string, extra: Record<string, unknown> = {}) {
    if (busy) return;
    if (
      !pending.current ||
      pending.current.kind !== kind ||
      (extra.decision && pending.current.body.decision !== extra.decision)
    )
      pending.current = {
        kind,
        body: {
          ...scope,
          requestId: crypto.randomUUID(),
          expectedVersion: value!.version,
          ...extra,
        },
      };
    setBusy(true);
    setError("");
    try {
      await requestDurableControl(api, sessionId, run.runId, kind, pending.current.body);
      pending.current = null;
      reload();
    } catch (failure) {
      if (failure instanceof ApiError && [409, 410].includes(failure.status)) {
        pending.current = null;
        reload();
      }
      setError(failure instanceof Error ? failure.message : "操作未确认，请重试。");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="durable-run-status" aria-label="任务状态与操作">
      <div className="durable-run-status-heading">
        <strong>{value.reasonCode === "queued" ? "等待执行" : runStatus[value.status]}</strong>
        {busy && <span role="status">正在提交…</span>}
      </div>
      {value.reasonCode && (
        <p>{reasons[value.reasonCode] ?? "任务已保存当前进度，请核对后继续。"}</p>
      )}
      {approval && (
        <div className="durable-approval" aria-label="执行确认">
          <strong>执行确认</strong>
          <p>{approval.summary}</p>
          {approval.expiresAt && (
            <p>有效期至 {new Date(approval.expiresAt).toLocaleString("zh-CN")}</p>
          )}
          <p>
            {expired && approval.status === "pending"
              ? "确认已过期"
              : {
                  pending: "等待你的决定",
                  approved: "已批准执行",
                  rejected: "已拒绝执行",
                  expired: "确认已过期",
                  canceled: "已终止",
                }[approval.status]}
          </p>
          {approval.status === "pending" && !expired && wait && wait.waitId === waitId && (
            <div className="actions">
              {wait.allowedActions.includes("approve") && (
                <button
                  disabled={busy}
                  onClick={() =>
                    command("decisions", {
                      waitId: approval.waitId,
                      proposalId: approval.proposalId,
                      proposalRevision: approval.proposalRevision,
                      proposalDigest: approval.proposalDigest,
                      decisionId: crypto.randomUUID(),
                      decision: "approve",
                    })
                  }
                >
                  批准执行
                </button>
              )}
              {wait.allowedActions.includes("reject") && (
                <button
                  className="secondary"
                  disabled={busy}
                  onClick={() =>
                    command("decisions", {
                      waitId: approval.waitId,
                      proposalId: approval.proposalId,
                      proposalRevision: approval.proposalRevision,
                      proposalDigest: approval.proposalDigest,
                      decisionId: crypto.randomUUID(),
                      decision: "reject",
                    })
                  }
                >
                  拒绝执行
                </button>
              )}
              {wait.allowedActions.includes("reconcile") && (
                <button
                  disabled={busy}
                  onClick={() =>
                    command("reconcile", {
                      waitId: approval.waitId,
                      actionId: approval.actionId,
                    })
                  }
                >
                  核对执行结果
                </button>
              )}
            </div>
          )}
        </div>
      )}
      {active && (
        <div className="actions">
          {value.status === "running" && (
            <button className="secondary" disabled={busy} onClick={() => command("pause")}>
              暂停任务
            </button>
          )}
          {value.status === "paused" && value.reasonCode !== "queued" && (
            <button
              disabled={
                busy || value.recoveryStatus === "blocked" || value.cleanupStatus === "unconfirmed"
              }
              onClick={() => command("resume")}
            >
              继续任务
            </button>
          )}
          <button
            className="secondary"
            disabled={busy || value.status === "cancelling"}
            onClick={() => command("cancel")}
          >
            终止任务
          </button>
        </div>
      )}
      {Object.values(run.objects)
        .filter((o) => o.kind === "artifact")
        .map(({ value: artifact }) => {
          const href = `/api/web/v1/analysis/runs/${run.runId}/artifacts/${artifact.id}?${new URLSearchParams(scope)}`;
          if (artifact.mediaType === "image/png")
            return (
              <figure className="analysis-chart" key={artifact.id}>
                <Image src={href} unoptimized width={768} height={512} alt="Python 分析图表" />
                <figcaption>
                  <span>分析图表 · PNG · {Math.ceil(artifact.byteSize / 1024)} KiB</span>
                  <a href={href} download={artifact.name}>
                    下载图表
                  </a>
                </figcaption>
              </figure>
            );
          return (
            <p key={artifact.id}>
              <a href={href} download={artifact.name}>
                下载数据 · {artifact.name}
              </a>
            </p>
          );
        })}
      {error && (
        <p role="alert">
          {error}
          <button
            className="secondary"
            disabled={busy}
            onClick={() => pending.current && command(pending.current.kind)}
          >
            重试操作
          </button>
          <button className="secondary" onClick={reload}>
            刷新状态
          </button>
        </p>
      )}
    </section>
  );
}
