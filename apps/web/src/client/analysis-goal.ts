import { useEffect, useState, useRef } from "react";
import type { components } from "@/generated/api";
import type { AnalysisRunScope } from "./analysis-run";
import { ApiError, type DocumentSession } from "./request-scope";
import { reduceAgentResponse } from "@/contracts/agent-response";
import { terminalRun } from "./durable-analysis";

type Snapshot = components["schemas"]["GoalResponse"];
type Action = components["schemas"]["GoalAction"]["action"];

export function useAnalysisGoal(
  api: DocumentSession,
  sessionId: string | null,
  scope: AnalysisRunScope | undefined,
  latest: string | undefined,
  status: string | undefined,
  reload: () => void,
) {
  const [snapshot, set] = useState<{ key: string; value: Snapshot }>();
  const [pending, setPending] = useState<Action>();
  const [error, setError] = useState("");
  const [refresh, update] = useState(0);
  const serial = useRef(0);
  const query = scope ? new URLSearchParams(scope).toString() : "";
  const key = sessionId && query ? "analysis/sessions/" + sessionId + "/goal" : "";
  const value = snapshot?.key === key ? snapshot.value : undefined;
  const goal = value?.goal;
  useEffect(() => {
    if (!key || pending) return;
    const ctrl = new AbortController();
    const revision = ++serial.current;
    let timer: number;
    async function read() {
      try {
        const data = await api.request<Snapshot>(key + "?" + query, "GET", undefined, {
          signal: ctrl.signal,
          retainOnNotFound: true,
        });
        if (ctrl.signal.aborted || revision !== serial.current) return;
        set({ key, value: data });
        // 续轮通过原会话快照接回主事件流，避免创建第二条独立的 SSE。
        if (data.runId && data.runId !== latest && latest) reload();
        if (!data.goal || ["completed", "canceled"].includes(data.goal.status)) return;
      } catch (e) {
        if (ctrl.signal.aborted) return;
        if (e instanceof ApiError && [403, 404].includes(e.status)) {
          set(undefined);
          return;
        }
        setError("目标进度暂时无法加载");
      }
      timer = window.setTimeout(read, 2500);
    }
    void read();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [api, key, latest, status, query, pending, refresh, reload]);

  async function act(action: Action) {
    if (!goal || !scope || !sessionId || pending) throw new Error("请先刷新目标");
    const revision = ++serial.current;
    setPending(action);
    setError("");
    try {
      const data = await api.request<Snapshot>(
        key + "/actions",
        "POST",
        {
          ...scope,
          action,
          requestId: crypto.randomUUID(),
          goalId: goal.goalId,
          expectedRevision: goal.revision,
        },
        { durable: true, retainOnNotFound: true },
      );
      if (revision === serial.current) set({ key, value: data });
      if (action === "interrupt" && data.runId) {
        // 取消是异步命令，先等父 Run 的公开终态再发送，超时保留草稿。
        const runId = data.runId;
        for (let i = 0; i < 40; i++) {
          const history = await api.request(
            "analysis/sessions/" + sessionId + "/messages?" + query + "&runId=" + runId,
          );
          const run = reduceAgentResponse(null, history).runs[runId];
          if (run && terminalRun(run)) return;
          await new Promise((resolve) => setTimeout(resolve, 350));
        }
        throw new Error("任务仍在停止，请稍后重试");
      }
      reload();
    } catch (e) {
      const message =
        e instanceof ApiError && e.status === 409
          ? "目标已在别处更新，请刷新后重试"
          : e instanceof Error
            ? e.message
            : "操作未确认，请重试";
      setError(message);
      throw new Error(message);
    } finally {
      setPending(undefined);
    }
  }
  return {
    goal,
    pending,
    error,
    act,
    automatic: Boolean(
      value?.automatic &&
      value.runId === latest &&
      (goal?.status === "active" || goal?.status === "paused"),
    ),
    retry: () => {
      setError("");
      update((x) => x + 1);
    },
  };
}
