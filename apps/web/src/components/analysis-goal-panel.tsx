import type { components } from "@/generated/api";
import type { useAnalysisGoal } from "@/client/analysis-goal";

const statuses = {
  active: "进行中",
  blocked: "受阻",
  paused: "已暂停",
  budget_limited: "预算已用尽",
  completed: "已完成",
  canceled: "已取消",
};
const reasons: Record<string, string> = {
  no_progress: "连续三轮没有进展",
  repeated_failure: "连续三轮执行失败",
  access_changed: "访问权限已变化",
};

export function GoalContractDetails({
  goal,
  satisfied = [],
}: {
  goal:
    | components["schemas"]["GoalProposal"]
    | Pick<components["schemas"]["GoalView"], "contract" | "budget">;
  satisfied?: string[];
}) {
  const { contract, budget } = goal;
  return (
    <>
      <p>{contract.objective}</p>
      <strong>验收项</strong>
      <ul>
        {contract.acceptance.map((item) => (
          <li key={item.id}>
            {satisfied.includes(item.id) ? "已达成 · " : ""}
            {item.text}
          </li>
        ))}
      </ul>
      {!!contract.constraints?.length && (
        <>
          <strong>约束</strong>
          <ul>
            {contract.constraints.map((text, i) => (
              <li key={i}>{text}</li>
            ))}
          </ul>
        </>
      )}
      {budget && (
        <p>
          预算上限 {budget.maxRounds} 轮 · {budget.tokens.toLocaleString("zh-CN")} Token ·{" "}
          {budget.costMicrousd / 1_000_000} 美元
        </p>
      )}
    </>
  );
}

export function AnalysisGoalPanel({
  state,
  edit,
}: {
  state: ReturnType<typeof useAnalysisGoal>;
  edit: () => void;
}) {
  const { goal, pending, error, act, retry } = state;
  if (!goal && !error) return null;
  const finished = goal && ["completed", "canceled"].includes(goal.status);
  const action = (kind: "pause" | "resume" | "cancel") => {
    if (kind !== "cancel" || window.confirm("结束这个目标？已完成的结论和产物会保留。"))
      void act(kind).catch(() => {});
  };
  return (
    <section className="durable-approval analysis-goal-panel" aria-label="长任务目标">
      {goal && (
        <details>
          <summary>
            目标 · {statuses[goal.status]}　第 {goal.usage.rounds}/{goal.budget.maxRounds} 轮 · 已用{" "}
            {Math.max(goal.usage.tokensPct, goal.usage.costPct)}%
          </summary>
          {goal.status === "blocked" && (
            <p role="status">
              受阻：{goal.reason ?? reasons[goal.reasonCode ?? ""] ?? "需要你的决定"}
            </p>
          )}
          <GoalContractDetails goal={goal} satisfied={goal.satisfied} />
          <p>
            实际用量 {goal.usage.tokens.toLocaleString("zh-CN")} Token ·{" "}
            {goal.usage.costMicrousd / 1_000_000} 美元{goal.usage.overrun ? " · 已超出预算" : ""}
          </p>
          <p>
            待办 {goal.counts.openTodos} · 待核 {goal.counts.conflicts} · 待补查 {goal.counts.stale}{" "}
            · 已复用 {goal.counts.reusedCalls} 次
          </p>
          <ul>
            {goal.todos.map((t, i) => (
              <li key={i}>{t}</li>
            ))}
          </ul>
          {!finished && (
            <div className="actions">
              {goal.status === "active" && (
                <button type="button" disabled={!!pending} onClick={() => action("pause")}>
                  暂停目标
                </button>
              )}
              {["paused", "blocked"].includes(goal.status) && (
                <button type="button" disabled={!!pending} onClick={() => action("resume")}>
                  恢复目标
                </button>
              )}
              <button type="button" className="secondary" disabled={!!pending} onClick={edit}>
                修改目标
              </button>
              <button
                type="button"
                className="secondary"
                disabled={!!pending}
                onClick={() => action("cancel")}
              >
                取消目标
              </button>
            </div>
          )}
        </details>
      )}
      {pending && <p role="status">{pending === "resume" ? "正在核对权限与数据…" : "正在提交…"}</p>}
      {error && (
        <p role="alert">
          {error}{" "}
          <button type="button" className="secondary" onClick={retry}>
            重试
          </button>
        </p>
      )}
    </section>
  );
}
