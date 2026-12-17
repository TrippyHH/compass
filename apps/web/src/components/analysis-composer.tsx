"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowUp,
  ChartNoAxesColumn,
  ChevronDown,
  Paperclip,
  RotateCcw,
  Square,
} from "lucide-react";
import {
  type AnalysisFileView,
  type AnalysisRunEntry,
  type AnalysisRunConstraints,
} from "@/client/analysis-run";
import { requestDurableControl, useDurableConversation } from "@/client/durable-analysis";
import { DurableRunActions } from "./durable-run-actions";
import type { components } from "@/generated/api";
import type { PagePayload } from "@/contracts/page";
import type { AvailableModels } from "@/features/models/types";
import { AnalysisAttachments, type ComposerAttachment } from "./analysis-attachments";
import { AnalysisWorkflows } from "./analysis-workflows";
import { AnalysisRunTurn } from "./analysis-run-turn";
import { AnalysisTodoPanel, planResolved } from "./analysis-todo-panel";
import { NavigationIcon } from "./shell/navigation-icons";
import { useDocumentSession } from "./shell/session-boundary";

type PromptSuggestion = {
  label: string;
  question: string;
  showcase?: AnalysisRunEntry["showcase"];
  constraints?: AnalysisRunConstraints;
};

type PromptCard = {
  title: string;
  suggestions: readonly PromptSuggestion[];
  requiresWorkflow?: boolean;
};

const workflowSuggestions = [
  {
    label: "渠道异动诊断",
    question:
      "对比 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30，找出实付额变化最大的渠道，再并行拆解前三项商品贡献并独立复核。",
    showcase: "dynamic_workflow",
  },
  {
    label: "广告预算提案",
    question:
      "请按固定的预算提案流程，查询 Retail 在 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30 的渠道实付，生成待人工审批的预算调整提案。",
    showcase: "budget_proposal",
  },
  {
    label: "每周经营复盘",
    question:
      "请用每周经营复盘 Skill，分别查询 Retail 在 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30 的渠道实付，再运行复盘脚本生成例会周报。",
    showcase: "weekly_review",
  },
] as const;

const diagnosisPrompt =
  "比较 2025-11-17 至 11-23 和 11-24 至 11-30 两周的渠道实付金额，找到变化最大的渠道，再查询这个渠道的商品贡献并核对前三项。";

const promptCards: readonly PromptCard[] = [
  {
    title: "第 15 课 · Agent 执行内核",
    suggestions: [
      {
        label: "两周渠道与商品对比",
        question:
          "比较 2025-11-17 至 11-23 和 11-24 至 11-30 两周，哪个渠道的实付金额变化最大？变化主要来自哪些商品？",
      },
    ],
  },
  {
    title: "第 16 课 · 受控自主执行",
    suggestions: [
      {
        label: "先列计划 · 渠道与商品诊断",
        question: diagnosisPrompt,
        constraints: { plan: "required" },
      },
      {
        label: "最多两轮 · 渠道与商品诊断",
        question: diagnosisPrompt,
        constraints: { plan: "required", maxSteps: 2 },
      },
      {
        label: "5 秒超时 · 渠道与商品诊断",
        question: diagnosisPrompt,
        constraints: { timeoutSeconds: 5 },
      },
    ],
  },
  {
    title: "第 17 课 · 混合工作流",
    suggestions: workflowSuggestions,
    requiresWorkflow: true,
  },
  {
    title: "第 18 课 · 工具执行与 Sandbox",
    suggestions: [
      {
        label: "Python 分析绘图",
        question:
          "查询 Retail 中 POS 渠道在 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30 的商品实付金额。使用 Python 计算每个商品两周的金额差额，生成可下载的柱状图，并结合计算结果解释主要变化；缺少数据时说明缺口。",
      },
      {
        label: "同轮多工具查询",
        question:
          "同一轮发起两项互不依赖的 Retail 查询：分别读取 POS 渠道在 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30 的商品实付金额。拿到两份结果后再汇总差额，列出主要商品的金额变化，并标明所用时段。",
      },
      {
        label: "使用我的 MCP 工具",
        question:
          "请使用本次任务已加载的 MCP 只读工具，查询 2025-11-24 至 2025-11-30 的销售汇总，说明实付金额、订单量和工具来源。缺少合适的工具或必需参数时先告诉我；需要审批的调用先生成待审批提案。",
      },
    ],
  },
  {
    title: "第 19 课 · 持久运行与人工确认",
    suggestions: [
      {
        label: "暂停、刷新与继续",
        question:
          "对比 Retail 门店渠道最近两个有数据周的商品实付金额，再用 Python 绘制变化最大的三项。标明使用的时段，并说明缺失数据。",
      },
      {
        label: "人工确认后查一个数",
        question:
          "用本次任务中需要人工确认的只读 MCP 工具，查询 2025-11-24 的实付总额。保留待确认提案，获批后返回金额与来源。",
      },
    ],
  },
  {
    title: "通用分析",
    suggestions: ["如何拆解销售增长的影响因素？", "怎样评估库存健康度？"].map((question) => ({
      label: question,
      question,
    })),
  },
];

export function AnalysisComposer({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const input = useRef<HTMLTextAreaElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const stopButton = useRef<HTMLButtonElement>(null);
  const focusInput = useCallback(() => {
    if (input.current?.disabled) stopButton.current?.focus();
    else input.current?.focus();
  }, []);
  const fileInput = useRef<HTMLInputElement>(null);
  const history = useRef<HTMLDivElement>(null);
  const followOutput = useRef(true);
  const pendingSubmit = useRef<Record<string, unknown> | null>(null);
  const [accepting, setAccepting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [navigating, setNavigating] = useState(false);
  const [attachments, setAttachments] = useState<ComposerAttachment[]>([]);
  const [attachmentError, setAttachmentError] = useState("");
  const [question, setQuestion] = useState("");
  const [constraints, setConstraints] = useState<AnalysisRunConstraints>();
  const [entry, setEntry] = useState<AnalysisRunEntry>({});
  const [workflowsAvailable, setWorkflowsAvailable] = useState(false);
  const [workflowRefresh, setWorkflowRefresh] = useState<string>();
  const [models, setModels] = useState<AvailableModels | null>(null);
  const [providerId, setProviderId] = useState("auto");

  const [loadError, setLoadError] = useState("");
  const [retry, setRetry] = useState(0);
  const [formError, setFormError] = useState("");
  const allowed = payload.session.capabilities.includes("models.invoke");
  const { tenantId, workspaceId } = payload.session.scope;
  const workflowScope = tenantId && workspaceId ? { tenantId, workspaceId } : undefined;
  const sessionId = new URL(payload.viewKey, "https://compass.local").searchParams.get("session");
  const conversation = useDurableConversation(api, sessionId, workflowScope);
  const { turns } = conversation;
  const busy = accepting || navigating || conversation.loading || Boolean(conversation.active);
  const workflowPluginHref = payload.session.navigation.find(
    (item) => item.id === "plugins-workflows",
  )?.href;
  const automatic = providerId === "auto";
  const selected = models?.items.find((model) => model.id === providerId);
  const canSelectModel = allowed && !busy && Boolean(models?.items.length);
  const canSend = canSelectModel && (automatic || Boolean(selected)) && Boolean(question.trim());
  const started = turns.length > 0;
  const latestTurn = turns.at(-1);
  const activeTurn = busy ? latestTurn : undefined;
  const dockTurn =
    latestTurn?.phase === "running" ||
    (latestTurn?.terminal?.status === "completed" &&
      latestTurn.plan &&
      planResolved(latestTurn.plan))
      ? latestTurn
      : undefined;

  const revealOutput = useCallback(() => {
    const node = history.current;
    if (node && followOutput.current) node.scrollTop = node.scrollHeight;
  }, []);
  const downloadFile = useCallback(
    (file: Extract<AnalysisFileView, { status: "ready" }>) =>
      api.download(file.blob, file.filename),
    [api],
  );

  useLayoutEffect(() => revealOutput(), [turns, revealOutput]);

  useEffect(() => {
    let live = true;
    if (allowed)
      void api
        .request<AvailableModels>(
          `models/available?${new URLSearchParams({ ...payload.session.scope, view: "chat" })}`,
        )
        .then((result) => {
          if (live) {
            setModels(result);
            setLoadError("");
          }
        })
        .catch(() => {
          if (live) setLoadError("可用模型加载失败，请重新加载。");
        });
    return () => {
      live = false;
    };
  }, [api, allowed, payload.session.scope, retry]);

  useEffect(() => {
    const remove = api.onClear(() => {
      setQuestion("");
      setConstraints(undefined);
      setEntry({});
      setModels(null);
      setProviderId("auto");
      setAttachments([]);
      setAttachmentError("");
      setFormError("");
      followOutput.current = true;
      if (fileInput.current) fileInput.current.value = "";
    });
    return () => {
      remove();
    };
  }, [api]);

  async function changeModel(value: string) {
    if (busy) return;
    if (sessionId && turns.length) {
      if (!window.confirm("切换模型将开启新的对话上下文，已有内容保留在会话中。继续？")) return;
      setAccepting(true);
      try {
        let cursor: string | null = null;
        let found: components["schemas"]["SessionListItem"] | undefined;
        do {
          const query = new URLSearchParams({
            ...workflowScope,
            limit: "50",
            ...(cursor ? { cursor } : {}),
          });
          const list: components["schemas"]["SessionList"] = await api.request(
            `analysis/sessions?${query}`,
          );
          found = list.items.find((item) => item.sessionId === sessionId);
          cursor = list.nextCursor;
        } while (!found && cursor);
        if (!found) throw new Error("会话信息已变化，请重新加载。");
        await api.request(`analysis/sessions/${sessionId}/context-reset`, "POST", {
          ...workflowScope,
          requestId: crypto.randomUUID(),
          expectedVersion: found.version,
        });
      } catch (error) {
        setFormError(error instanceof Error ? error.message : "上下文重置失败。");
        return;
      } finally {
        setAccepting(false);
      }
    }
    setProviderId(value);
    setFormError("");
  }

  async function send(event: React.FormEvent) {
    event.preventDefault();
    if (!canSend || !workflowScope) return;
    if (attachments.length) {
      setFormError("附件暂不支持发送给模型，请移除附件后发送文字。");
      return;
    }
    const text = question.trim();
    const input = {
      question: text,
      sessionId,
      selection: automatic
        ? { mode: "auto", provider_id: null }
        : { mode: "fixed", provider_id: selected!.id },
      ...entry,
      ...(constraints && { constraints }),
    };
    if (
      !pendingSubmit.current ||
      JSON.stringify(pendingSubmit.current.input) !== JSON.stringify(input)
    )
      pendingSubmit.current = { input, requestId: crypto.randomUUID() };
    setAccepting(true);
    setFormError("");
    try {
      if (!automatic) {
        const current = await api.request<AvailableModels>(
          `models/available?${new URLSearchParams({ ...payload.session.scope, view: "chat" })}`,
        );
        setModels(current);
        if (!current.items.some((model) => model.id === providerId)) {
          setProviderId("auto");
          setFormError("所选模型已不可用，请重新选择后发送。");
          return;
        }
      }
      const result = await api.request<components["schemas"]["SessionAccepted"]>(
        "analysis/sessions/submit",
        "POST",
        { ...workflowScope, ...input, requestId: pendingSubmit.current.requestId },
      );
      pendingSubmit.current = null;
      setQuestion("");
      setConstraints(undefined);
      setEntry({});
      api.setDirty(false);
      followOutput.current = true;
      window.dispatchEvent(new Event("compass-sessions-changed"));
      if (result.sessionId === sessionId) conversation.reload();
      else if (api.navigate(`${payload.viewKey.split("?")[0]}?session=${result.sessionId}`))
        setNavigating(true);
    } catch (error) {
      setFormError(error instanceof Error ? error.message : "提交未确认，请重试。");
    } finally {
      setAccepting(false);
    }
  }

  function reset() {
    if (!sessionId) {
      setQuestion("");
      setConstraints(undefined);
      setEntry({});
      setAttachments([]);
      api.setDirty(false);
      return;
    }
    api.setDirty(Boolean(question || attachments.length));
    if (api.navigate(payload.viewKey.split("?")[0])) setNavigating(true);
  }

  function addAttachments(files: FileList | null) {
    if (!files?.length || !allowed || busy) return;
    const incoming = Array.from(files);
    const available = 10 - attachments.length;
    setAttachmentError(incoming.length > available ? "每条消息最多添加 10 个附件。" : "");
    setAttachments((items) => [
      ...items,
      ...incoming.slice(0, Math.max(0, 10 - items.length)).map((file) => ({
        id: crypto.randomUUID(),
        file,
      })),
    ]);
    setFormError("");
    api.setDirty(true);
    if (fileInput.current) fileInput.current.value = "";
  }

  function removeAttachment(id: string) {
    const remaining = attachments.filter((item) => item.id !== id);
    setAttachments(remaining);
    setAttachmentError("");
    setFormError("");
    api.setDirty(Boolean(question || remaining.length));
  }

  const stopWaiting =
    accepting ||
    stopping ||
    conversation.active?.run?.status === "cancelling" ||
    conversation.loading ||
    (activeTurn &&
      ["waiting_for_run", "requesting", "accepted", "already_terminal"].includes(
        activeTurn.stopState,
      ));
  const stopLabel =
    activeTurn?.stopState === "unconfirmed"
      ? "重试停止"
      : activeTurn?.stopState === "already_terminal"
        ? "等待结果流"
        : "停止任务";

  return (
    <section
      className={`analysis-welcome ${started ? "model-chat-started" : ""}`}
      data-chat-state={started ? "started" : "empty"}
      aria-label="新建分析对话"
    >
      {!started && (
        <div className="analysis-intro">
          <h2>
            每个好问题，<em>都有迹可循。</em>
          </h2>
          <p>从一个问题开始，发现经营改善的方向。</p>
        </div>
      )}
      {started && (
        <>
          <div className="model-chat-heading">
            <span>当前对话</span>
            <button type="button" className="new-chat-button" onClick={reset}>
              <RotateCcw size={15} aria-hidden="true" />
              新建对话
            </button>
          </div>
          <div
            ref={history}
            className="model-chat-history"
            aria-label="当前会话记录"
            tabIndex={0}
            onScroll={(event) => {
              const node = event.currentTarget;
              followOutput.current = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
            }}
          >
            {conversation.state?.nextCursor && (
              <button className="secondary" onClick={conversation.older}>
                加载更早记录
              </button>
            )}
            {turns.map((turn) => (
              <div key={turn.id}>
                <AnalysisRunTurn
                  key={turn.id}
                  turn={turn}
                  onDownload={downloadFile}
                  onReveal={revealOutput}
                  scope={workflowScope}
                  pluginHref={workflowPluginHref}
                  onWorkflowSaved={setWorkflowRefresh}
                  saved
                  partialText={
                    Object.values(
                      conversation.runs.find((r) => r.runId === turn.id)?.messages ?? {},
                    ).find((m) => m.role === "assistant")?.content.text
                  }
                />
                {workflowScope && (
                  <DurableRunActions
                    sessionId={sessionId!}
                    run={conversation.runs.find((run) => run.runId === turn.id)!}
                    scope={workflowScope}
                    reload={conversation.reload}
                  />
                )}
              </div>
            ))}
          </div>
        </>
      )}
      {conversation.loading && <p role="status">正在读取会话…</p>}
      {conversation.error && (
        <p role="alert">
          {conversation.error}
          <button className="secondary" onClick={conversation.reload}>
            重新加载会话
          </button>
        </p>
      )}
      {dockTurn?.plan && (
        <AnalysisTodoPanel key={dockTurn.id} plan={dockTurn.plan} onFocusReturn={focusInput} />
      )}
      <div className="analysis-composer-dock">
        <form ref={form} className="analysis-composer" data-editor onSubmit={send}>
          <input
            ref={fileInput}
            type="file"
            multiple
            hidden
            aria-label="选择附件"
            onChange={(event) => addAttachments(event.target.files)}
            disabled={!allowed || busy}
          />
          {constraints && (
            <fieldset disabled={busy} className="analysis-constraints">
              <legend>本次运行约束</legend>
              <label>
                <input
                  type="checkbox"
                  checked={constraints.plan === "required"}
                  onChange={(event) =>
                    setConstraints({
                      ...constraints,
                      plan: event.target.checked ? "required" : "auto",
                    })
                  }
                />
                先列计划
              </label>
              <label>
                最多轮次
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={constraints.maxSteps ?? ""}
                  onChange={(event) =>
                    setConstraints({
                      ...constraints,
                      maxSteps: event.target.valueAsNumber || undefined,
                    })
                  }
                />
              </label>
              <label>
                时限（秒）
                <input
                  type="number"
                  min={1}
                  max={180}
                  value={constraints.timeoutSeconds ?? ""}
                  onChange={(event) =>
                    setConstraints({
                      ...constraints,
                      timeoutSeconds: event.target.valueAsNumber || undefined,
                    })
                  }
                />
              </label>
              <button type="button" onClick={() => setConstraints(undefined)}>
                清除约束
              </button>
            </fieldset>
          )}
          <AnalysisAttachments items={attachments} disabled={busy} onRemove={removeAttachment} />
          <textarea
            ref={input}
            aria-label="分析问题"
            aria-describedby={attachments.length ? "analysis-attachment-notice" : undefined}
            placeholder={busy ? "Compass 正在分析…" : "给 Compass 发送消息"}
            value={question}
            onChange={(event) => {
              setQuestion(event.target.value);
              setFormError("");
            }}
            onKeyDown={(event) => {
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing &&
                event.nativeEvent.keyCode !== 229
              ) {
                event.preventDefault();
                form.current?.requestSubmit();
              }
            }}
            maxLength={8000}
            disabled={busy}
          />
          <div className="composer-toolbar">
            <label className="composer-model-picker">
              <select
                aria-label="选择 Chat 主模型"
                value={providerId}
                disabled={!canSelectModel}
                onChange={(event) => changeModel(event.target.value)}
              >
                <option value="">选择模型</option>
                <option value="auto">Auto</option>
                {models?.items.map((model) => (
                  <option value={model.id} key={model.id}>
                    {model.alias}
                  </option>
                ))}
              </select>
              <ChevronDown size={16} aria-hidden="true" />
            </label>
            <div className="composer-actions">
              <button
                type="button"
                className="composer-attach"
                aria-label="添加附件"
                title="添加附件，最多 10 个"
                disabled={!allowed || busy}
                onClick={() => fileInput.current?.click()}
              >
                <Paperclip size={21} aria-hidden="true" />
              </button>
              {busy ? (
                <button
                  ref={stopButton}
                  type="button"
                  className="composer-stop-task"
                  disabled={Boolean(stopWaiting)}
                  aria-label={
                    activeTurn?.stopState === "already_terminal"
                      ? "任务已结束，正在等待原结果流"
                      : stopWaiting
                        ? "正在终止任务"
                        : stopLabel
                  }
                  onClick={async () => {
                    const run = conversation.active;
                    if (!run?.run) return;
                    setStopping(true);
                    setFormError("");
                    try {
                      await requestDurableControl(api, sessionId!, run.runId, "cancel", {
                        ...workflowScope,
                        requestId: crypto.randomUUID(),
                        expectedVersion: run.run.version,
                      });
                      conversation.reload();
                    } catch (error) {
                      setFormError(error instanceof Error ? error.message : "终止未确认。");
                    } finally {
                      setStopping(false);
                    }
                  }}
                >
                  <Square size={15} aria-hidden="true" />
                  {activeTurn?.stopState === "already_terminal"
                    ? "等待结果流"
                    : stopWaiting
                      ? "正在终止"
                      : stopLabel}
                </button>
              ) : (
                <button
                  className="composer-send"
                  type="submit"
                  disabled={!canSend}
                  aria-label="发送消息"
                  title="发送消息"
                >
                  <ArrowUp size={23} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>
        </form>
        {attachments.length > 0 && (
          <p className="composer-attachment-notice" id="analysis-attachment-notice">
            附件仅供预览，暂不支持发送给模型。
          </p>
        )}
        {(formError || attachmentError) && (
          <p className="form-error" role="alert">
            {formError || attachmentError}
          </p>
        )}
        {!allowed ? (
          <p className="model-notice">当前账户尚未获得模型调用权限，请联系工作区管理员。</p>
        ) : loadError ? (
          <p role="alert">
            {loadError}
            <button className="secondary compact" onClick={() => setRetry((value) => value + 1)}>
              重新加载模型
            </button>
          </p>
        ) : models && models.items.length === 0 ? (
          <p className="model-notice">暂无可用主模型，请联系平台管理员开放模型。</p>
        ) : null}
        <AnalysisWorkflows
          scope={workflowScope}
          allowed={allowed}
          busy={busy}
          refreshKey={workflowRefresh}
          onAvailable={setWorkflowsAvailable}
          onUse={(name, workflowAssetRef) => {
            setEntry({ workflowAssetRef });
            setConstraints(undefined);
            setQuestion(`使用已保存的工作流「${name}」分析所选时段。`);
            api.setDirty(true);
            input.current?.focus();
          }}
        />
        {(entry.showcase || entry.workflowAssetRef) && (
          <button type="button" className="secondary compact" onClick={() => setEntry({})}>
            {workflowSuggestions.find((item) => item.showcase === entry.showcase)?.label ??
              "已选工作流"}{" "}
            · 清除选择
          </button>
        )}
        {!started && (
          <div className="analysis-suggestions" role="group" aria-label="候选提示词">
            {promptCards
              .filter((card) => !card.requiresWorkflow || workflowsAvailable)
              .map((card) => (
                <section className="analysis-prompt-card" key={card.title} aria-label={card.title}>
                  <h3>{card.title}</h3>
                  <ul>
                    {card.suggestions.map(({ label, question, showcase, constraints }) => (
                      <li key={label}>
                        <button
                          type="button"
                          className="secondary"
                          disabled={busy}
                          onClick={() => {
                            setQuestion(question);
                            setConstraints(constraints);
                            setEntry(showcase ? { showcase } : {});
                            api.setDirty(true);
                            input.current?.focus();
                          }}
                        >
                          {showcase ? (
                            <NavigationIcon name="workflow" size={16} />
                          ) : (
                            <ChartNoAxesColumn size={16} aria-hidden="true" />
                          )}
                          <span>{label}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
          </div>
        )}
        <p className="analysis-availability">
          <span className="composer-shortcut">Enter 发送，Shift + Enter 换行 · </span>
          <span>对话和执行进度自动保存，可随时返回继续</span>
        </p>
      </div>
    </section>
  );
}
