"use client";
import { useState } from "react";
import type { PagePayload } from "@/contracts/page";
import {
  DEFAULT_RUNTIME_POLICY,
  readRuntimePolicy,
  writeRuntimePolicy,
  type RuntimePolicy,
} from "./runtime-policy";

export function AgentRuntimePages({ payload }: { payload: PagePayload }) {
  const scope = payload.session.scope;
  const [policy, setPolicy] = useState<RuntimePolicy>(() =>
    readRuntimePolicy(scope.tenantId, scope.workspaceId),
  );
  const [notice, setNotice] = useState("");

  function update(key: keyof RuntimePolicy, value: number | null) {
    setPolicy((current) => ({ ...current, [key]: value }));
    setNotice("");
  }

  function save() {
    writeRuntimePolicy(scope.tenantId, scope.workspaceId, policy);
    setNotice("已保存。下一次分析请求会使用新的默认策略。");
  }

  function reset() {
    setPolicy(DEFAULT_RUNTIME_POLICY);
    writeRuntimePolicy(scope.tenantId, scope.workspaceId, DEFAULT_RUNTIME_POLICY);
    setNotice("已恢复默认：6 轮、180 秒。");
  }

  return (
    <section className="panel runtime-policy">
      <div className="section-heading">
        <div>
          <h2>主 Agent 运行策略</h2>
          <p className="muted">
            分析对话不再暴露轮次/时限控件。这里配置默认预算，复杂任务由 Agent 自行决定是否先列计划。
          </p>
        </div>
        <span className="status status-muted">当前工作空间</span>
      </div>

      <div className="form-grid">
        <label>
          轮次上限
          <input
            type="number"
            min={1}
            value={policy.max_steps ?? ""}
            disabled={policy.max_steps === null}
            onChange={(event) => update("max_steps", Math.max(1, Number(event.target.value) || 1))}
          />
          <span className="inline-switch">
            <input
              type="checkbox"
              checked={policy.max_steps === null}
              onChange={(event) => update("max_steps", event.target.checked ? null : 6)}
            />
            不限
          </span>
        </label>
        <label>
          执行时限（秒）
          <input
            type="number"
            min={1}
            value={policy.timeout_seconds ?? ""}
            disabled={policy.timeout_seconds === null}
            onChange={(event) =>
              update("timeout_seconds", Math.max(1, Number(event.target.value) || 1))
            }
          />
          <span className="inline-switch">
            <input
              type="checkbox"
              checked={policy.timeout_seconds === null}
              onChange={(event) => update("timeout_seconds", event.target.checked ? null : 180)}
            />
            不限
          </span>
        </label>
      </div>

      <div className="actions">
        <button type="button" onClick={save}>
          保存默认策略
        </button>
        <button type="button" className="secondary" onClick={reset}>
          恢复默认
        </button>
      </div>
      {notice && <p className="notice">{notice}</p>}
      <p className="muted">
        当前配置按租户/工作空间保存在本浏览器；未配置时使用 6 轮、180
        秒默认。租户级持久化将在治理配置接入数据库后提供。
      </p>
    </section>
  );
}
