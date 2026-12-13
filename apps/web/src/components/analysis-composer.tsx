"use client";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
} from "react";
import { ArrowUp, Paperclip, Plus, RotateCcw, Square, Trash2 } from "lucide-react";
import { useDocumentSession } from "./shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import type { AvailableModel, AvailableModels } from "@/contracts/models";
import type {
  AnalysisCancelAck,
  AnalysisFile,
  AnalysisSessionDetail,
  AnalysisSessionView,
  PlanView,
  RunDecisionView,
  RunPacket,
} from "@/contracts/analysis-run";
import type { StreamObservation } from "@/client/request-scope";
import {
  applyCancelAck,
  applyRunEvent,
  beginRun,
  failRun,
  markCancelFailed,
  markStopping,
  resumeRun,
  type RunTurnState,
} from "@/client/analysis-run";
import { AnalysisRunTurn } from "./analysis-run-turn";
import { AnalysisPlanBar } from "./analysis-plan-bar";
import { readRuntimePolicy } from "@/features/runtime/runtime-policy";
import { AnalysisAdhocPanel } from "./analysis-adhoc";

const AUTO_MODEL = "auto";

type Turn =
  | { id: string; role: "user"; text: string }
  | { id: string; role: "assistant"; run: RunTurnState; alias: string; traceId: string | null };

type Showcase = "dynamic_workflow" | "budget_proposal" | "weekly_review";

const suggestions: {
  label: string;
  text: string;
  showcase?: Showcase;
}[] = [
  {
    label: "渠道异动诊断",
    text: "找出 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30 两周实付额变化最大的渠道，拆解前三项商品贡献，并由另一个分析任务核对日期、统计范围和变化方向。",
    showcase: "dynamic_workflow",
  },
  {
    label: "广告预算提案",
    text: "为课堂演示活动生成广告预算调整提案，比较 2025-11-17 至 2025-11-23 和 2025-11-24 至 2025-11-30 两周的渠道实付变化。",
    showcase: "budget_proposal",
  },
  {
    label: "每周经营复盘",
    text: "按标准复盘方法生成两周对比的例会周报，基准周 2025-11-17 至 2025-11-23，本周 2025-11-24 至 2025-11-30。",
    showcase: "weekly_review",
  },
  { label: "上周经营表现", text: "上周经营表现" },
];

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** 只把已完成的问题与最终回答带入追问历史，工具过程不进入模型上下文。 */
function historyFrom(turns: Turn[], start: number): { question: string; answer: string }[] {
  const pairs: { question: string; answer: string }[] = [];
  let question: string | null = null;
  for (const turn of turns.slice(start)) {
    if (turn.role === "user") {
      question = turn.text;
      continue;
    }
    if (turn.run.phase === "completed" && turn.run.finalAnswer && question) {
      pairs.push({ question, answer: turn.run.finalAnswer });
      question = null;
    }
  }
  return pairs.slice(-12);
}

/** 把服务端 Base64 CSV 解码成当前页短寿命 Blob。 */
function decodeFile(file: Extract<AnalysisFile, { status: "ready" }>): Blob {
  const binary = atob(file.content_base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return new Blob([bytes], { type: "text/csv;charset=utf-8" });
}

export function AnalysisComposer({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const input = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [models, setModels] = useState<AvailableModels | null>(null);
  const [modelsLoading, setModelsLoading] = useState(true);
  const [modelsError, setModelsError] = useState("");
  const [modelId, setModelId] = useState(AUTO_MODEL);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [contextStart, setContextStart] = useState(0);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [announcement, setAnnouncement] = useState("");
  const [completedPlan, setCompletedPlan] = useState<PlanView | null>(null);
  const [adhocOpen, setAdhocOpen] = useState(false);
  const [showcase, setShowcase] = useState<Showcase | null>(null);
  const [sessions, setSessions] = useState<AnalysisSessionView[]>([]);
  const [activeSession, setActiveSession] = useState<string | null>(null);
  const activeRef = useRef<{
    assistantId: string;
    requestId: string;
    runId: string | null;
    lastSeq: number;
    stopIntent: boolean;
    cancelSent: boolean;
    abort: () => void;
  } | null>(null);
  const composing = useRef(false);
  const scope = payload.session.scope;

  const refreshSessions = useCallback(async () => {
    if (!scope.tenantId || !scope.workspaceId) return;
    try {
      const items = await api.request<AnalysisSessionView[]>(
        `analysis/sessions?tenantId=${scope.tenantId}&workspaceId=${scope.workspaceId}`,
      );
      setSessions(items);
    } catch {
      // 历史列表失败不阻断新分析。
    }
  }, [api, scope.tenantId, scope.workspaceId]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshSessions(), 0);
    return () => window.clearTimeout(timer);
  }, [refreshSessions]);

  async function loadSession(sessionId: string) {
    if (sending) return;
    try {
      const detail = await api.request<AnalysisSessionDetail>(
        `analysis/sessions/${sessionId}?tenantId=${scope.tenantId}&workspaceId=${scope.workspaceId}`,
      );
      const restored: Turn[] = [];
      for (const run of detail.runs) {
        let state = beginRun(run.request_id);
        run.events.forEach((event, index) => {
          state = applyRunEvent(state, {
            protocol: "compass.run",
            version: 1,
            request_id: run.request_id,
            run_id: run.run_id,
            seq: index + 1,
            event,
          });
        });
        if (run.result) {
          state = applyRunEvent(state, {
            protocol: "compass.run",
            version: 1,
            request_id: run.request_id,
            run_id: run.run_id,
            seq: run.events.length + 1,
            event: { type: "run.finished", result: run.result },
          });
        }
        restored.push({ id: crypto.randomUUID(), role: "user", text: run.question });
        restored.push({
          id: crypto.randomUUID(),
          role: "assistant",
          run: state,
          alias: "历史分析",
          traceId: null,
        });
      }
      setTurns(restored);
      setContextStart(0);
      setActiveSession(sessionId);
      setCompletedPlan(null);
      setAnnouncement("已加载历史分析会话。");
    } catch {
      setError("历史会话加载失败，请重试。");
    }
  }
  const planHide = useRef<number | null>(null);
  const canInvoke = payload.session.capabilities.includes("models.invoke");
  const auto = modelId === AUTO_MODEL;

  const loadModels = useCallback(async () => {
    setModelsLoading(true);
    setModelsError("");
    try {
      const params = new URLSearchParams();
      if (scope.tenantId) params.set("tenantId", scope.tenantId);
      if (scope.workspaceId) params.set("workspaceId", scope.workspaceId);
      const value = await api.request<AvailableModels>(`models/available?${params}`);
      setModels(value);
    } catch (cause) {
      setModelsError(cause instanceof Error ? cause.message : "模型清单加载失败，请重试。");
    } finally {
      setModelsLoading(false);
    }
  }, [api, scope.tenantId, scope.workspaceId]);
  useEffect(() => {
    const timer = window.setTimeout(() => void loadModels(), 0);
    return () => window.clearTimeout(timer);
  }, [loadModels]);
  useEffect(
    () => () => {
      activeRef.current?.abort();
      activeRef.current = null;
    },
    [],
  );

  // 活动计划只在当前进行中的 Run 上显示；完成后短暂保留再隐藏。
  const lastAssistant = [...turns].reverse().find((turn) => turn.role === "assistant");
  const activePlan =
    lastAssistant?.role === "assistant" &&
    ["starting", "running", "stopping"].includes(lastAssistant.run.phase)
      ? lastAssistant.run.plan
      : null;
  const visiblePlan = activePlan ?? completedPlan;

  // 切换工作区时收起计划与临时查数：在渲染期按 key 重置，避免 effect 级联渲染。
  const scopeKey = `${scope.tenantId ?? ""}:${scope.workspaceId ?? ""}`;
  const [activeScope, setActiveScope] = useState(scopeKey);
  if (activeScope !== scopeKey) {
    setActiveScope(scopeKey);
    setCompletedPlan(null);
    setAdhocOpen(false);
  }

  const selected: AvailableModel | null = useMemo(
    () => (auto ? null : (models?.items.find((item) => item.id === modelId) ?? null)),
    [auto, modelId, models],
  );
  const running = sending;

  function selectModel(value: string) {
    if (value === modelId) return;
    if (
      turns.length > contextStart &&
      !window.confirm("切换模型或路由方式将开启新的对话上下文，已有内容仍保留在当前页面。继续？")
    )
      return;
    setError("");
    setModelId(value);
    if (turns.length > contextStart) {
      setContextStart(turns.length);
      setNotice("已切换主模型或路由方式，新的消息将重新开始上下文。");
    } else {
      setNotice("");
    }
  }

  function clearPlanHide() {
    if (planHide.current !== null) window.clearTimeout(planHide.current);
    planHide.current = null;
  }

  function newConversation() {
    if (running) return;
    if (turns.length && !window.confirm("开始新对话？当前对话仍会保留在本页，刷新后不会保存。"))
      return;
    setTurns([]);
    setContextStart(0);
    setQuestion("");
    setError("");
    setNotice("");
    setFiles([]);
    clearPlanHide();
    setCompletedPlan(null);
    setAdhocOpen(false);
    setShowcase(null);
    setAnnouncement("已开始新对话。");
    input.current?.focus();
  }

  function addFiles(event: ChangeEvent<HTMLInputElement>) {
    const chosen = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!chosen.length) return;
    setError("");
    setFiles((current) => {
      const next = [...current, ...chosen];
      if (next.length > 10) {
        setError("最多添加 10 个附件。");
        return current;
      }
      return next;
    });
  }

  /** 用函数式更新定位到当前助手轮次，避免并发事件覆盖旧状态。 */
  function updateRun(assistantId: string, update: (state: RunTurnState) => RunTurnState) {
    setTurns((current) =>
      current.map((turn) =>
        turn.id === assistantId && turn.role === "assistant"
          ? { ...turn, run: update(turn.run) }
          : turn,
      ),
    );
  }

  /** 提交一次终止请求；同一 Run 只发送一次，失败后允许重试。 */
  async function submitCancel(runId: string, assistantId: string) {
    const active = activeRef.current;
    if (!active || active.cancelSent) return;
    active.cancelSent = true;
    try {
      const ack = await api.request<AnalysisCancelAck>(
        `analysis/runs/${runId}/cancel`,
        "POST",
        { tenantId: scope.tenantId, workspaceId: scope.workspaceId },
        10_000,
      );
      updateRun(assistantId, (state) => applyCancelAck(state, ack));
      setAnnouncement(ack.status === "accepted" ? "已受理终止，正在清理。" : "本次分析已结束。");
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") return;
      updateRun(assistantId, markCancelFailed);
      setNotice("终止请求未确认，原进度仍会决定最终结果。你可以再次点击停止。");
      active.cancelSent = false;
    }
  }

  /**
   * 点击“停止任务”：不中断原进度流，只记录终止意图并提交独立 POST；
   * 若 Run ID 尚未到达，则等首包到达后补发一次。
   */
  function stop() {
    const active = activeRef.current;
    if (!active) return;
    active.stopIntent = true;
    updateRun(active.assistantId, markStopping);
    setAnnouncement("正在终止本次分析…");
    if (active.runId) void submitCancel(active.runId, active.assistantId);
  }

  /** 发送一条消息：锁住当前轮，创建 Run 并持续消费 SSE。 */
  async function send() {
    if (running || (!selected && !auto)) return;
    const content = question.trim();
    if (!content) return;
    if (files.length) {
      setError("附件暂不支持发送给模型，请移除附件后发送文字。");
      return;
    }
    if (!scope.tenantId || !scope.workspaceId) {
      setError("当前页面缺少租户或工作区范围，请重新加载。");
      return;
    }
    setError("");
    setNotice("");
    clearPlanHide();
    setCompletedPlan(null);
    // 每个请求生成独立 request_id；一次发送只创建一个 Run。
    const history = historyFrom(turns, contextStart);
    const assistantId = crypto.randomUUID();
    const requestId = crypto.randomUUID();
    const alias = auto ? "系统优化" : (selected?.alias ?? "模型");
    setTurns((current) => [
      ...current,
      { id: crypto.randomUUID(), role: "user", text: content },
      {
        id: assistantId,
        role: "assistant",
        run: beginRun(requestId),
        alias,
        traceId: null,
      },
    ]);
    setQuestion("");
    setShowcase(null);
    setSending(true);
    setAnnouncement("正在创建分析任务…");
    const active: {
      assistantId: string;
      requestId: string;
      runId: string | null;
      lastSeq: number;
      stopIntent: boolean;
      cancelSent: boolean;
      abort: () => void;
    } = {
      assistantId,
      requestId,
      runId: null,
      lastSeq: 0,
      stopIntent: false,
      cancelSent: false,
      abort: () => {},
    };
    activeRef.current = active;
    // BFF 用范围做权限校验，但不会把 tenantId/workspaceId 透传给 Agent。
    // 轮次/时限来自“主 Agent 运行策略”的默认值；对话不再暴露这些控件。
    const runtimePolicy = readRuntimePolicy(scope.tenantId, scope.workspaceId);
    const body = {
      tenantId: scope.tenantId,
      workspaceId: scope.workspaceId,
      request_id: requestId,
      session_id: activeSession,
      question: content,
      history,
      selection: auto
        ? { mode: "auto" as const }
        : { mode: "fixed" as const, provider_id: selected?.id },
      constraints: {
        plan: "auto" as const,
        max_steps: runtimePolicy.max_steps,
        timeout_seconds: runtimePolicy.timeout_seconds,
      },
      showcase,
    };
    const handle = api.runRequest<RunPacket>(
      "analysis/runs",
      body,
      requestId,
      (packet) => {
        active.lastSeq = packet.seq;
        updateRun(assistantId, (state) => applyRunEvent(state, packet));
        const event = packet.event;
        if (event.type === "run.started") {
          if (event.session_id) setActiveSession(event.session_id);
          setAnnouncement("正在分析…");
        }
        if (event.type === "tool.started") setAnnouncement(`正在${event.summary || "查询数据"}…`);
        if (event.type === "run.finished") {
          if (event.result.status === "completed" && event.result.plan?.total) {
            // 完成态短暂保留后再隐藏；下一次运行或切换范围会立即清除。
            setCompletedPlan(event.result.plan);
            clearPlanHide();
            planHide.current = window.setTimeout(() => setCompletedPlan(null), 2000);
          }
          if (event.result.status === "completed")
            setAnnouncement("本轮分析已完成，可展开分析过程查看工具调用。");
          else if (event.result.status === "canceled") setAnnouncement("本次分析已终止。");
          else setAnnouncement("本轮分析已结束。");
        }
      },
      // 首包到达后记录 Run ID；如果用户提前点了停止，这里补发唯一一次终止。
      (runId) => {
        active.runId = runId;
        if (active.stopIntent) void submitCancel(runId, assistantId);
      },
      (observation: StreamObservation) =>
        setTurns((current) =>
          current.map((turn) =>
            turn.id === assistantId && turn.role === "assistant"
              ? { ...turn, traceId: observation.traceId }
              : turn,
          ),
        ),
    );
    active.abort = handle.abort;
    try {
      await handle.done;
    } catch (cause) {
      // 断流不覆盖已收到的工具过程；只结束加载并提示结果待确认。
      if (cause instanceof DOMException && cause.name === "AbortError") {
        updateRun(assistantId, (state) => failRun(state, "连接已关闭，本次结果待确认。"));
      } else {
        const message = cause instanceof Error ? cause.message : "分析连接中断，本次结果待确认。";
        updateRun(assistantId, (state) => failRun(state, message));
        setError(message);
        if (active.runId) {
          window.setTimeout(() => {
            void reconnectRun(
              assistantId,
              { requestId, runId: active.runId, lastSeq: active.lastSeq },
              true,
            );
          }, 350);
        }
      }
    } finally {
      setSending(false);
      activeRef.current = null;
      void refreshSessions();
    }
  }

  async function reconnectRun(
    assistantId: string,
    state: Pick<RunTurnState, "requestId" | "runId" | "lastSeq">,
    automatic = false,
  ) {
    if ((sending && !automatic) || !state.runId || !scope.tenantId || !scope.workspaceId) return;
    setSending(true);
    setError("");
    updateRun(assistantId, resumeRun);
    const query = new URLSearchParams({
      tenantId: scope.tenantId,
      workspaceId: scope.workspaceId,
      after: String(state.lastSeq),
    });
    const active = {
      assistantId,
      requestId: state.requestId,
      runId: state.runId,
      lastSeq: state.lastSeq,
      stopIntent: false,
      cancelSent: false,
      abort: () => {},
    };
    activeRef.current = active;
    const handle = api.resumeRunRequest<RunPacket>(
      `analysis/runs/${state.runId}/events?${query.toString()}`,
      state.runId,
      state.lastSeq,
      (packet) => {
        active.lastSeq = packet.seq;
        updateRun(assistantId, (current) => applyRunEvent(current, packet));
        if (packet.event.type === "run.finished")
          setAnnouncement("已恢复并同步到本次分析的最新状态。");
      },
    );
    active.abort = handle.abort;
    try {
      await handle.done;
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "分析进度续接失败，请重试。";
      updateRun(assistantId, (current) => failRun(current, message));
    } finally {
      if (activeRef.current === active) activeRef.current = null;
      setSending(false);
      void refreshSessions();
    }
  }

  /** Enter 发送、Shift+Enter 换行；输入法组合期间不触发发送。 */
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (composing.current || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (!sending) void send();
  }

  async function decideRun(runId: string, waitId: string, decision: "approve" | "reject") {
    const outcome = await api.request<RunDecisionView>(
      `analysis/runs/${runId}/decision?tenantId=${scope.tenantId}&workspaceId=${scope.workspaceId}`,
      "POST",
      { decision, wait_id: waitId },
    );
    setNotice(outcome.message);
    if (outcome.resume_after != null) {
      const turn = turns.find((item) => item.role === "assistant" && item.run.runId === runId);
      if (turn?.role === "assistant") {
        await reconnectRun(turn.id, { ...turn.run, lastSeq: outcome.resume_after });
        return;
      }
    }
    await refreshSessions();
    const items = await api.request<AnalysisSessionView[]>(
      `analysis/sessions?tenantId=${scope.tenantId}&workspaceId=${scope.workspaceId}`,
    );
    const target = activeSession ?? items[0]?.session_id;
    if (target) await loadSession(target);
  }

  function downloadFile(file: Extract<AnalysisFile, { status: "ready" }>) {
    try {
      api.download(decodeFile(file), file.name);
    } catch {
      setError("文件下载失败，请重新发起分析。");
    }
  }

  const sendDisabled =
    sending || !canInvoke || (!selected && !auto) || !question.trim() || files.length > 0;
  const disabledReason = !canInvoke
    ? "你暂无使用模型的权限，请联系租户管理员。"
    : !auto && modelsLoading
      ? "正在加载可选模型…"
      : !auto && !models?.items.length
        ? "暂无可用模型，请联系管理员。"
        : !auto && !selected
          ? "请选择主模型"
          : files.length
            ? "附件暂不支持发送给模型，请移除后发送文字。"
            : "";

  const composer = (
    <div className="analysis-composer" data-editor>
      {files.length > 0 && (
        <div className="attachment-row" aria-label="待发送附件">
          {files.map((file, index) => (
            <span className="attachment-chip" key={`${file.name}-${index}`}>
              <Paperclip size={13} />
              <span title={file.name}>{file.name}</span>
              <small>
                {file.type || "未知类型"} · {formatSize(file.size)}
              </small>
              <button
                type="button"
                className="icon-button"
                aria-label={`移除附件 ${file.name}`}
                onClick={() => setFiles((current) => current.filter((_, i) => i !== index))}
              >
                <Trash2 size={13} />
              </button>
            </span>
          ))}
        </div>
      )}
      <textarea
        ref={input}
        aria-label="分析问题"
        placeholder="本月销售增长了，为什么渠道贡献没有跟上？"
        value={question}
        onChange={(event) => {
          setQuestion(event.target.value);
          api.setDirty(true);
        }}
        onKeyDown={onKeyDown}
        onCompositionStart={() => {
          composing.current = true;
        }}
        onCompositionEnd={() => {
          composing.current = false;
        }}
        maxLength={8000}
        disabled={!canInvoke}
      />
      <div className="composer-toolbar">
        <label className="chat-model">
          <span className="visually-hidden">主模型</span>
          <select
            aria-label="主模型"
            value={modelId}
            onChange={(event) => selectModel(event.target.value)}
            disabled={running || modelsLoading}
          >
            <option value={AUTO_MODEL}>系统优化</option>
            {models?.items.map((model) => (
              <option key={model.id} value={model.id}>
                {model.alias} · {model.api_model} · {KIND_LABEL(model.kind)}
              </option>
            ))}
          </select>
        </label>
        <input
          ref={fileInput}
          type="file"
          multiple
          hidden
          onChange={addFiles}
          aria-label="添加附件"
        />
        <button
          type="button"
          className="icon-button"
          aria-label="添加文件"
          onClick={() => fileInput.current?.click()}
          disabled={running}
        >
          <Plus size={20} />
        </button>
        <span className="composer-scope">
          {auto ? "系统优化" : selected ? KIND_LABEL(selected.kind) : "生成模型"}
        </span>
        <button
          type="button"
          className={running ? "composer-send stop" : "composer-send"}
          disabled={running ? false : sendDisabled}
          aria-label={running ? "停止任务" : "发送分析"}
          title={disabledReason || (running ? "停止任务" : "发送分析")}
          onClick={running ? stop : () => void send()}
        >
          {running ? <Square size={18} /> : <ArrowUp size={21} />}
        </button>
      </div>
      {!running && disabledReason && <p className="composer-hint">{disabledReason}</p>}
      {running && (
        <p className="composer-hint">
          正在调用 {auto ? "系统优化" : selected?.alias}… 可随时停止。
        </p>
      )}
    </div>
  );

  return (
    <section className={turns.length ? "chat-main" : "analysis-welcome"} aria-label="分析对话">
      <div className="chat-head">
        <div>
          <h2 className="visually-hidden">分析对话</h2>
          {turns.length > 0 && (
            <span className="muted">本页对话不写入服务端，刷新后不会保留。</span>
          )}
        </div>
        <div className="chat-head-actions">
          <button
            type="button"
            className="secondary compact"
            onClick={() => setAdhocOpen(true)}
            disabled={!canInvoke}
          >
            临时查数
          </button>
          <button className="secondary compact" onClick={newConversation} disabled={running}>
            <RotateCcw size={14} /> 新建对话
          </button>
        </div>
      </div>
      {turns.length === 0 && (
        <div className="analysis-intro">
          <h2>
            每个好问题，<em>都有迹可循。</em>
          </h2>
          <p>选择系统优化或指定主模型后发送问题，系统会按轮推进查询并给出最终回答。</p>
        </div>
      )}
      {turns.length > 0 && (
        <div className="chat-log" role="log" aria-live="polite">
          {turns.map((turn) =>
            turn.role === "user" ? (
              <article className="chat-message user" key={turn.id}>
                <div className="chat-bubble">{turn.text}</div>
              </article>
            ) : (
              <AnalysisRunTurn
                key={turn.id}
                state={turn.run}
                alias={turn.alias}
                traceId={turn.traceId}
                tenantId={scope.tenantId ?? ""}
                workspaceId={scope.workspaceId ?? ""}
                onDownload={downloadFile}
                onDecision={decideRun}
                onReconnect={() => void reconnectRun(turn.id, turn.run)}
              />
            ),
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {notice && <p className="notice">{notice}</p>}
      {modelsError && (
        <p role="alert" className="error">
          模型清单加载失败，请重试。{" "}
          <button className="secondary compact" onClick={() => void loadModels()}>
            重新加载
          </button>
        </p>
      )}
      {adhocOpen && scope.tenantId && scope.workspaceId && (
        <AnalysisAdhocPanel
          tenantId={scope.tenantId}
          workspaceId={scope.workspaceId}
          onClose={() => setAdhocOpen(false)}
        />
      )}
      {sessions.length > 0 && (
        <section className="analysis-history" aria-label="分析会话">
          <header>
            <strong>分析会话</strong>
            <button
              type="button"
              className="secondary compact"
              onClick={() => {
                setTurns([]);
                setActiveSession(null);
                setContextStart(0);
              }}
              disabled={sending}
            >
              新建对话
            </button>
          </header>
          <div className="analysis-history-list">
            {sessions.map((item) => (
              <button
                type="button"
                key={item.session_id}
                className="analysis-history-item"
                data-active={item.session_id === activeSession}
                onClick={() => void loadSession(item.session_id)}
                disabled={sending}
              >
                <span>{item.title}</span>
                <small>
                  {item.last_run_status === "waiting"
                    ? "等待确认"
                    : item.last_run_status === "completed"
                      ? "已完成"
                      : item.last_run_status === "failed"
                        ? "失败"
                        : "进行中"}
                </small>
              </button>
            ))}
          </div>
        </section>
      )}
      <div className="composer-dock">
        {visiblePlan && <AnalysisPlanBar plan={visiblePlan} />}
        {showcase && (
          <div className="showcase-chip">
            已选流程：{suggestions.find((item) => item.showcase === showcase)?.label}
            <button type="button" onClick={() => setShowcase(null)}>
              清除选择
            </button>
          </div>
        )}
        {composer}
      </div>
      {turns.length === 0 && (
        <div className="analysis-suggestions">
          {suggestions.map((suggestion) => (
            <button
              className="secondary"
              key={suggestion.label}
              onClick={() => {
                setQuestion(suggestion.text);
                setShowcase(suggestion.showcase ?? null);
                api.setDirty(true);
                input.current?.focus();
              }}
            >
              {suggestion.label}
            </button>
          ))}
        </div>
      )}
      <p className="visually-hidden" aria-live="polite">
        {announcement}
      </p>
    </section>
  );
}

function KIND_LABEL(kind: string): string {
  return kind === "decision" ? "决策模型" : "生成模型";
}
