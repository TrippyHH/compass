import type {
  SetCommand,
  SetResult,
  SetDetail,
  SetCandidate,
  Fields,
} from "@/contracts/evalops-sets";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { UiButton } from "@/components/ui/button";
import { Modal } from "@/components/ui/dialog";
import { ApiError } from "@/client/request-scope";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { valueSets, type ValueSet } from "@/contracts/evalops-values";
import { messageFor, type SetClient } from "./client";

export const purposeNames: Record<string, string> = {
  smoke: "冒烟评测",
  regression: "回归评测",
  benchmark: "基准评测",
  specialized: "专项评测",
  comparison: "对比评测",
  challenge: "挑战评测",
  safety: "安全评测",
  online: "线上评测",
};
export const goalNames: Record<string, string> = {
  business: "真实业务分布",
  capability: "能力均衡覆盖",
  risk: "风险与挑战",
};
export const groupNames: Record<string, string> = {
  validation: "验证集",
  test: "测试集",
  unassigned: "待划分",
};
export const methodNames: Record<string, string> = {
  route_intent: "意图分流",
  search_memory: "记忆检索",
  run_search: "搜索过程",
  run_answer: "端到端回答",
  manual: "通用人工复核",
};
export const sourceNames: Record<string, string> = {
  run: "业务运行",
  synthetic: "模型生成",
  manual: "人工编写",
  import: "外部导入",
};
export function featureName(key: ValueSet, value?: string | null) {
  return valueSets[key].find((v) => v.value === value)?.label ?? value ?? "未知";
}
export function setUrl(id: string, gold = false, version?: number) {
  return (
    "#sets/" +
    encodeURIComponent(id) +
    (gold ? "/gold" : "/samples") +
    (version ? "/" + version : "")
  );
}

export function Select({
  title,
  value,
  options,
  change,
  empty,
}: {
  title: string;
  value: string;
  options: Record<string, string>;
  change: (v: string) => void;
  empty?: string;
}) {
  return (
    <select aria-label={title} value={value} onChange={(e) => change(e.target.value)}>
      {empty && <option value="">{empty}</option>}
      {Object.entries(options).map(([key, label]) => (
        <option key={key} value={key}>
          {label}
        </option>
      ))}
    </select>
  );
}

export function useSetWrite(client: SetClient) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const active = useRef<AbortController | null>(null);
  const last = useRef<{ payload: string; id: string } | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function run(command: Omit<SetCommand, "requestId">, success: (value: SetResult) => void) {
    if (active.current) return;
    const c = new AbortController();
    active.current = c;
    setBusy(true);
    setError("");
    // 网络中断后重试相同内容使用原请求号，编辑内容后另起一次提交。
    const payload = JSON.stringify(command);
    if (last.current?.payload !== payload) last.current = { payload, id: crypto.randomUUID() };
    try {
      const value = await client.writeSet<SetResult>(
        { ...command, requestId: last.current.id },
        c.signal,
      );
      if (!c.signal.aborted) {
        last.current = null;
        setStale(false);
        success(value);
      }
    } catch (error) {
      if (!c.signal.aborted) {
        setError(messageFor(error));
        setStale(error instanceof ApiError && error.status === 409);
      }
    } finally {
      active.current = null;
      if (!c.signal.aborted) setBusy(false);
    }
  }
  return { busy, error, stale, setError, run };
}

export function SetDialog({
  title,
  close,
  children,
  controls,
  write,
  reload,
  dirty = false,
  description,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  controls: ReactNode;
  write: ReturnType<typeof useSetWrite>;
  reload?: () => void;
  dirty?: boolean;
  description?: string;
}) {
  const session = useDocumentSession();
  const firstField = useRef<HTMLElement>(null);
  useEffect(() => {
    session.setDirty(dirty);
    return () => session.setDirty(false);
  }, [session, dirty]);
  function exit(next: () => void) {
    if (!write.busy && (!dirty || window.confirm("放弃未保存的修改？"))) next();
  }
  return (
    <Modal
      open
      title={title}
      description={description}
      onClose={() => exit(close)}
      placement="right"
      initialFocus={firstField}
      busy={write.busy}
      footer={
        <>
          {write.error && (
            <div role="alert" className="eval-alert eval-failure">
              {write.error}{" "}
              {write.stale && reload && (
                <UiButton variant="quiet" onClick={() => exit(reload)}>
                  重新加载
                </UiButton>
              )}
            </div>
          )}
          <UiButton disabled={write.busy} variant="quiet" onClick={() => exit(close)}>
            取消
          </UiButton>
          {controls}
        </>
      }
    >
      <fieldset
        ref={(el) => {
          const field = el?.querySelector<HTMLElement>(
            "input:not([disabled]),textarea:not([disabled]),select:not([disabled])",
          );
          const body = el?.closest(".dialog-body");
          // 复核材料可能很长。打开时保留题面，避免自动滚到后面的判定表单。
          firstField.current =
            field &&
            body &&
            field.getBoundingClientRect().bottom <= body.getBoundingClientRect().bottom
              ? field
              : null;
        }}
        disabled={write.busy}
        className="eval-drawer sets-editor"
      >
        {children}
      </fieldset>
    </Modal>
  );
}

export function Quota({ close }: { close: () => void }) {
  const [total, size] = useState(1000),
    [business, mix] = useState(50),
    [risk, cover] = useState(20);
  return (
    <Modal title="配额试算" open onClose={close} footer={<UiButton onClick={close}>完成</UiButton>}>
      <div className="eval-drawer sets-editor">
        <p className="eval-muted">用于估算不同目标的样本量，关闭后清空试算。</p>
        <label>
          样本规模
          <Select
            title="样本规模"
            value={String(total)}
            options={{ 300: "300 条", 1000: "1,000 条", 3000: "3,000 条" }}
            change={(v) => size(Number(v))}
          />
        </label>
        <label>
          真实业务分布 {business}%
          <input
            type="range"
            value={business}
            onChange={(e) => {
              mix(+e.target.value);
              cover(Math.min(risk, 100 - Number(e.target.value)));
            }}
          />
        </label>
        <label>
          风险与挑战 {risk}%
          <input
            type="range"
            value={risk}
            onChange={(e) => {
              cover(+e.target.value);
              mix(Math.min(business, 100 - Number(e.target.value)));
            }}
          />
        </label>
        <div role="status">
          {[business, 100 - business - risk, risk].map((n, i) => (
            <p key={i}>
              {Object.values(goalNames)[i]} · {n}% · {(total * n) / 100} 条
            </p>
          ))}
        </div>
      </div>
    </Modal>
  );
}

export function setTarget(s: SetDetail) {
  return { setId: s.setId, expectedRevision: s.revision, version: s.version };
}
export function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((v): v is string => typeof v === "string")
    : typeof value === "string"
      ? [value]
      : [];
}
export function codes(f: Fields, key: string) {
  if (key === "scenes") {
    if (f.scene === null) return [];
    return [...new Set([...strings(f.scene), ...strings(f.scenarios)])];
  }
  return strings(key === "outputs" ? f.requested_outputs : f[key]);
}
export function describe(c: SetCandidate, key: ValueSet) {
  const names = codes(c.features, key).map((v) => featureName(key, v));
  return names.join("、") || (key === "risk" && Array.isArray(c.features.risk) ? "无" : "未知");
}
export function matches(c: SetCandidate, q: string) {
  return [
    c.question,
    c.caseId,
    c.externalId,
    c.familyId,
    sourceNames[c.sourceKind],
    ...strings(c.features.metric_terms),
    describe(c, "scenes"),
    describe(c, "risk"),
    describe(c, "difficulty"),
  ]
    .join(" ")
    .toLowerCase()
    .includes(q.trim().toLowerCase());
}

export function Question({ item }: { item: SetCandidate }) {
  return (
    <div className="sets-question">
      <small>
        {item.externalId || item.caseId} · v{item.caseVersion} ·{" "}
        {sourceNames[item.sourceKind] ?? item.sourceKind}
      </small>
      <p className="eval-question">{item.question}</p>
      {item.history.map(({ role, text, turn_id }, i) => (
        <p key={i}>
          {role === "user" ? "用户" : role === "assistant" ? "助手" : "前文"}
          {turn_id && <small> · {turn_id}</small>}　{text}
        </p>
      ))}
    </div>
  );
}
