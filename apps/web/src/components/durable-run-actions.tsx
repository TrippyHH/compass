"use client";
import { useEffect, useRef, useState, type ComponentProps, type ReactNode } from "react";
import { ApiError } from "@/client/request-scope";
import type { RunView } from "@/contracts/agent-response";
import { requestDurableControl } from "@/client/durable-analysis";
import { useDocumentSession } from "./shell/session-boundary";
import { parseModelContract } from "@/contracts/model-contract";
import type { components } from "@/generated/api";
import { AnalysisMarkdown } from "./analysis-markdown";
import { DeliveryAttachment } from "./delivery-attachment";
import { UiButton } from "./ui/button";
import { UiExecutionTimeline } from "./ui/execution-timeline";

const reasons: Record<string, string> = {
  lease_expired: "执行连接中断，正在检查恢复位置。",
  agent_restarted: "服务已恢复，正在检查执行记录。",
  worker_released: "正在释放执行资源，随后继续任务。",
  process_interrupted: "执行进程已重启，可从已保存的位置继续。",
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
  timeline,
  children,
}: {
  run: RunView;
  sessionId: string;
  scope: { tenantId: string; workspaceId: string };
  reload: () => void;
  timeline: ComponentProps<typeof UiExecutionTimeline>;
  children: ReactNode;
}) {
  const api = useDocumentSession(),
    pending = useRef<{ kind: string; body: Record<string, unknown> } | null>(null);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [resolvedWait, setResolvedWait] = useState<string>();
  const approval = Object.values(run.objects)
    .filter((object) => object.kind === "approval")
    .sort(
      (a, b) =>
        Number(a.value.status === "pending") - Number(b.value.status === "pending") ||
        (a.value.expiresAt ?? "").localeCompare(b.value.expiresAt ?? ""),
    )
    .at(-1)?.value;
  const scheduleDetail = approval?.summary.match(
    /^((?:创建|修改)「[^\r\n]+?」[。][\s\S]*?)分析内容[：:]([\s\S]+)$/,
  );
  const [wait, setWait] = useState<components["schemas"]["WaitView"] | null>(null);
  const waitId = approval?.waitId;
  const scopeQuery = new URLSearchParams(scope).toString();
  // 第 22 课语义等待卡状态（口径单选/自填算法、多结果指认、草稿/修订可编辑字段）
  const [selectedChoiceId, setSelectedChoiceId] = useState<string>("");
  const [useCustomDef, setUseCustomDef] = useState<boolean>(false);
  const [customDefText, setCustomDefText] = useState<string>("");
  const [selectedResultOfferId, setSelectedResultOfferId] = useState<string>("");
  const [draftEdits, setDraftEdits] = useState<Record<string, string>>({});
  const [waitRefreshNonce, setWaitRefreshNonce] = useState(0);

  useEffect(() => {
    if (!waitId) return;
    const controller = new AbortController();
    void api
      .request(`analysis/runs/${run.runId}/waits/${waitId}?${scopeQuery}`, "GET", undefined, {
        signal: controller.signal,
        retainOnNotFound: true,
      })
      .then((value) => {
        if (controller.signal.aborted) return;
        const parsed = parseModelContract("WaitView", value) as components["schemas"]["WaitView"];
        setWait(parsed);
        const sp = (parsed.semanticPayload ?? {}) as Record<string, unknown>;
        if (parsed.semanticKind === "choice") {
          const choices = Array.isArray(sp.choices) ? (sp.choices as Array<Record<string, unknown>>) : [];
          if (choices[0] && typeof choices[0].choiceId === "string") {
            setSelectedChoiceId(choices[0].choiceId);
          }
          setUseCustomDef(false);
        } else if (parsed.semanticKind === "semantic_result_choice") {
          const opts = Array.isArray(sp.options) ? (sp.options as Array<Record<string, unknown>>) : [];
          if (opts[0] && typeof opts[0].offerId === "string") {
            setSelectedResultOfferId(opts[0].offerId);
          }
        } else if (parsed.semanticKind === "semantic_draft") {
          const fields = (sp.fields ?? {}) as Record<string, unknown>;
          setDraftEdits({
            name: String(fields.name ?? ""),
            code: String(fields.code ?? ""),
            domain: String(fields.domain ?? "sales"),
            unit: String(fields.unit ?? "cny_cent"),
            summary: String(fields.summary ?? ""),
            formula: String(fields.formula ?? ""),
            grain: String(fields.grain ?? ""),
            eventTimeField: String(fields.eventTimeField ?? ""),
          });
        } else if (parsed.semanticKind === "semantic_revision") {
          const proposed = (sp.proposedFields ?? {}) as Record<string, unknown>;
          const mapped: Record<string, string> = {};
          for (const [k, v] of Object.entries(proposed)) {
            mapped[k] = typeof v === "string" ? v : JSON.stringify(v ?? "");
          }
          setDraftEdits(mapped);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, [api, run.runId, run.run?.version, scopeQuery, waitId, waitRefreshNonce]);
  const [clock, setClock] = useState(0);
  const pendingExpiration = approval?.status === "pending" ? approval.expiresAt : undefined;
  useEffect(() => {
    if (!pendingExpiration) return;
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [pendingExpiration]);
  const value = run.run;
  const expired = !!approval?.expiresAt && Date.parse(approval.expiresAt) <= clock;
  const reason = value?.reasonCode && reasons[value.reasonCode];
  async function command(kind: string, extra: Record<string, unknown> = {}) {
    if (busy || !value) return;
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
          expectedVersion: value.version,
          ...extra,
        },
      };
    setBusy(true);
    setError("");
    try {
      await requestDurableControl(api, sessionId, run.runId, kind, pending.current.body);
      if (kind === "decisions" && waitId) setResolvedWait(waitId);
      pending.current = null;
      reload();
    } catch (failure) {
      if (failure instanceof ApiError && [400, 403, 404, 409, 410, 422].includes(failure.status)) {
        // 确定性客户端错误清除缓存请求体，避免用户修正字段后再次提交仍复用旧载荷
        pending.current = null;
        if ([409, 410].includes(failure.status)) {
          // 遇到 409 候选漂移或版本冲突时，自动重新拉取实时 WaitView 刷新可见选项
          setWaitRefreshNonce((n) => n + 1);
          reload();
        }
      }
      setError(failure instanceof Error ? failure.message : "操作未确认，请重试。");
    } finally {
      setBusy(false);
    }
  }
  const canPause = value?.status === "running";
  const canResume = value?.status === "paused" && value.reasonCode !== "queued";
  const action =
    canPause || canResume ? (
      <UiButton
        variant="quiet"
        className="analysis-process-action"
        busy={busy}
        disabled={
          canResume && (value.recoveryStatus === "blocked" || value.cleanupStatus === "unconfirmed")
        }
        aria-label={canPause ? "暂停任务" : "继续任务"}
        onClick={() => command(canPause ? "pause" : "resume")}
      >
        {canPause ? "暂停" : "继续"}
      </UiButton>
    ) : undefined;

  const activeSemanticPayload = (wait?.semanticPayload ?? {}) as Record<string, unknown>;
  const choiceOptions = (
    Array.isArray(activeSemanticPayload.choices) ? activeSemanticPayload.choices : []
  ) as Array<Record<string, unknown>>;
  const resultChoiceOptions = (
    Array.isArray(activeSemanticPayload.options) ? activeSemanticPayload.options : []
  ) as Array<Record<string, unknown>>;
  const revisionDiffs = (
    Array.isArray(activeSemanticPayload.diffs) ? activeSemanticPayload.diffs : []
  ) as Array<Record<string, unknown>>;

  return (
    <>
      <UiExecutionTimeline {...timeline} action={action} />
      {reason && <p className="analysis-run-control-note">{reason}</p>}
      {value?.status === "paused" && value.reasonCode && value.reasonCode !== "queued" && (
        <details className="analysis-run-control-note">
          <summary>暂停详情</summary>
          <p>
            错误码 <code>{value.reasonCode}</code>
          </p>
          <p>
            运行 ID <code>{run.runId}</code>
          </p>
        </details>
      )}
      {children}
      {value &&
        approval?.status === "pending" &&
        approval.waitId !== resolvedWait &&
        !expired &&
        !["completed", "failed", "canceled"].includes(value.status) && (
          <section className="durable-approval" aria-label="执行确认">
            <strong>等待你的决定</strong>
            {scheduleDetail ? (
              <>
                <p className="durable-approval-summary">{scheduleDetail[1].trim()}</p>
                <details className="durable-approval-detail">
                  <summary>查看分析内容</summary>
                  <AnalysisMarkdown source={scheduleDetail[2].trim()} embedded />
                </details>
              </>
            ) : (
              <AnalysisMarkdown source={approval.summary} embedded />
            )}
            {approval.expiresAt && (
              <p className="durable-approval-expiry">
                有效期至 {new Date(approval.expiresAt).toLocaleString("zh-CN")}
              </p>
            )}
            {busy && !action && <p role="status">正在提交…</p>}

            {/* 第 22 课：口径消歧选择卡（semanticKind === "choice"） */}
            {wait && wait.waitId === waitId && wait.semanticKind === "choice" && (
              <div className="semantic-choice-list" role="radiogroup" aria-label="选择适用口径">
                {choiceOptions.slice(0, 3).map((ch) => {
                  const cid = String(ch.choiceId ?? "");
                  const isSel = !useCustomDef && selectedChoiceId === cid;
                  return (
                    <label
                      key={cid}
                      className="semantic-choice-option"
                      data-selected={isSel ? "true" : "false"}
                    >
                      <input
                        type="radio"
                        name={`sem-choice-${waitId}`}
                        checked={isSel}
                        onChange={() => {
                          setUseCustomDef(false);
                          setSelectedChoiceId(cid);
                        }}
                      />
                      <div style={{ flex: 1 }}>
                        <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", alignItems: "center" }}>
                          <strong>{String(ch.name ?? "")}</strong>
                          <span className="semantic-badge">v{String(ch.versionNo ?? 1)}</span>
                          {Boolean(ch.usageScopeName) && (
                            <span className="semantic-badge">{String(ch.usageScopeName)}</span>
                          )}
                          {Boolean(ch.unit) && <span className="semantic-badge">{String(ch.unit)}</span>}
                          <span
                            className="semantic-badge"
                            data-tone={ch.hasBinding && ch.canQuery ? "primary" : "warning"}
                          >
                            {ch.hasBinding && ch.canQuery ? "正式取数" : "仅定义（可明细试算）"}
                          </span>
                        </div>
                        {Boolean(ch.summary) && (
                          <p style={{ margin: "4px 0 0", fontSize: "0.875rem", color: "var(--muted)" }}>
                            {String(ch.summary)}
                          </p>
                        )}
                      </div>
                    </label>
                  );
                })}
                <label
                  className="semantic-choice-option"
                  data-selected={useCustomDef ? "true" : "false"}
                >
                  <input
                    type="radio"
                    name={`sem-choice-${waitId}`}
                    checked={useCustomDef}
                    onChange={() => setUseCustomDef(true)}
                  />
                  <div style={{ flex: 1 }}>
                    <strong>都不合适，我来补充算法</strong>
                    {useCustomDef && (
                      <textarea
                        style={{ width: "100%", marginTop: "8px", minHeight: "68px" }}
                        value={customDefText}
                        onChange={(e) => setCustomDefText(e.target.value)}
                        placeholder="请描述本轮期望的计算口径与筛选条件（仅本轮生效）"
                        aria-label="补充本轮算法说明"
                      />
                    )}
                  </div>
                </label>
                <div className="actions">
                  <button
                    disabled={busy || (useCustomDef ? !customDefText.trim() : !selectedChoiceId)}
                    onClick={() =>
                      command("decisions", {
                        waitId: approval.waitId,
                        proposalId: approval.proposalId,
                        proposalRevision: approval.proposalRevision,
                        proposalDigest: approval.proposalDigest,
                        decisionId: crypto.randomUUID(),
                        decision: "approve",
                        ...(useCustomDef
                          ? { customDefinition: customDefText.trim() }
                          : { choiceId: selectedChoiceId }),
                      })
                    }
                  >
                    选择并继续
                  </button>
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
                    取消本次查询
                  </button>
                </div>
              </div>
            )}

            {/* 第 22 课：多结果指认卡（semanticKind === "semantic_result_choice"） */}
            {wait && wait.waitId === waitId && wait.semanticKind === "semantic_result_choice" && (
              <div className="semantic-choice-list" role="radiogroup" aria-label="选择要保存的查询结果">
                {resultChoiceOptions.map((opt) => {
                  const oid = String(opt.offerId ?? "");
                  return (
                    <label
                      key={oid}
                      className="semantic-choice-option"
                      data-selected={selectedResultOfferId === oid ? "true" : "false"}
                    >
                      <input
                        type="radio"
                        name={`sem-res-${waitId}`}
                        checked={selectedResultOfferId === oid}
                        onChange={() => setSelectedResultOfferId(oid)}
                      />
                      <div style={{ flex: 1 }}>
                        <strong>{String(opt.title ?? "查询结果")}</strong>
                        <span className="semantic-code">{String(opt.summary ?? "")}</span>
                      </div>
                    </label>
                  );
                })}
                <div className="actions">
                  <button
                    disabled={busy || !selectedResultOfferId}
                    onClick={() =>
                      command("decisions", {
                        waitId: approval.waitId,
                        proposalId: approval.proposalId,
                        proposalRevision: approval.proposalRevision,
                        proposalDigest: approval.proposalDigest,
                        decisionId: crypto.randomUUID(),
                        decision: "approve",
                        selectedOfferId: selectedResultOfferId,
                      })
                    }
                  >
                    选择该结果
                  </button>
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
                    取消
                  </button>
                </div>
              </div>
            )}

            {/* 第 22 课：显式建草稿 / 修订原指标确认卡 */}
            {wait &&
              wait.waitId === waitId &&
              (wait.semanticKind === "semantic_draft" ||
                wait.semanticKind === "semantic_revision") && (
                <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
                  {wait.semanticKind === "semantic_revision" && revisionDiffs.length > 0 && (
                    <table className="semantic-diff-table">
                      <thead>
                        <tr>
                          <th>字段</th>
                          <th>原值</th>
                          <th>拟改值</th>
                        </tr>
                      </thead>
                      <tbody>
                        {revisionDiffs.map((d, idx) => (
                          <tr key={idx}>
                            <td>
                              <code>{String(d.field ?? "")}</code>
                            </td>
                            <td>{String(d.before ?? "—")}</td>
                            <td>
                              <strong>{String(d.after ?? "—")}</strong>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  <div className="semantic-form-grid">
                    {Object.entries(draftEdits).map(([key, val]) => (
                      <div key={key} className="semantic-field">
                        <label htmlFor={`sem-edit-${waitId}-${key}`}>{key}</label>
                        <input
                          id={`sem-edit-${waitId}-${key}`}
                          value={val}
                          onChange={(e) =>
                            setDraftEdits((prev) => ({ ...prev, [key]: e.target.value }))
                          }
                        />
                      </div>
                    ))}
                  </div>
                  <div className="actions">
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
                          draftFields: draftEdits,
                        })
                      }
                    >
                      {wait.semanticKind === "semantic_revision"
                        ? "确认提交修订草稿"
                        : "确认保存指标草稿"}
                    </button>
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
                      取消
                    </button>
                  </div>
                </div>
              )}

            {/* 通用审批卡（非语义等待） */}
            {wait && wait.waitId === waitId && !wait.semanticKind && (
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
          </section>
        )}
      {Object.values(run.objects)
        .filter((o) => o.kind === "artifact")
        .map(({ value: artifact }) => (
          <DeliveryAttachment
            key={artifact.id}
            runId={run.runId}
            scope={scope}
            artifact={artifact}
          />
        ))}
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
    </>
  );
}
