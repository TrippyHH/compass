import { useRef, useState } from "react";
import { UiButton } from "@/components/ui/button";
import { Modal } from "@/components/ui/dialog";
import type {
  SetDetail,
  SetMeta,
  SetResponse,
  SetMember,
  SetCandidate,
  Fields,
} from "@/contracts/evalops-sets";
import { useRead, type Client, type SetClient } from "./client";
import { Reading, SearchBox } from "./widgets";
import {
  Select,
  SetDialog,
  purposeNames,
  goalNames,
  groupNames,
  methodNames,
  sourceNames,
  matches,
  describe,
  setTarget,
  setUrl,
  useSetWrite,
} from "./set-common";

const toggle = (values: string[], key: string) =>
  values.includes(key) ? values.filter((v) => v !== key) : [...values, key];
function CandidateList({
  client,
  offline = false,
  excluded = [],
  selected = [],
  change,
}: {
  client: Client;
  offline?: boolean;
  excluded?: string[];
  selected?: string[];
  change?: (v: string[]) => void;
}) {
  const [source, pick] = useState(offline ? "offline" : "all");
  const [q, search] = useState("");
  const { value, error, retry } = useRead<SetResponse>(client, "sets?candidates=" + source);
  const rows = value?.candidates?.filter((c) => !excluded.includes(c.caseId) && matches(c, q));
  function preview(c: SetCandidate) {
    return (
      <span>
        <strong>{c.question}</strong>
        <small>
          {c.externalId || c.caseId} · v{c.caseVersion} · {sourceNames[c.sourceKind]} ·{" "}
          {describe(c, "scenes")} · {describe(c, "difficulty")} · {describe(c, "risk")}
        </small>
        {c.history.map((turn, i) => (
          <small key={i}>前文　{turn.text}</small>
        ))}
      </span>
    );
  }
  return (
    <>
      <div className="eval-line">
        <SearchBox label="搜索问题、编号、场景、指标或风险" value={q} change={search} />
        {!offline && (
          <Select
            title="候选来源"
            value={source}
            change={pick}
            options={{ all: "全部来源", offline: "离线样本", run: "业务运行" }}
          />
        )}
      </div>
      {!rows ? (
        <Reading error={error} retry={retry} />
      ) : (
        <>
          <small role="status">
            匹配 {rows.length} 条 {change && " · 已选择 " + selected.length + " 条"}
          </small>
          {!rows.length && (
            <p className="eval-muted">没有匹配的候选样本。可调整搜索范围或先导入样本。</p>
          )}
          <div className="eval-options">
            {rows.map((c) =>
              change ? (
                <label key={c.caseId} data-picked={selected.includes(c.caseId)}>
                  <input
                    type="checkbox"
                    checked={selected.includes(c.caseId)}
                    onChange={() => change(toggle(selected, c.caseId))}
                  />
                  {preview(c)}
                </label>
              ) : (
                <article className="sets-question" key={c.caseId}>
                  {preview(c)}
                </article>
              ),
            )}
          </div>
        </>
      )}
    </>
  );
}

export function OfflinePool({ client }: { client: Client }) {
  const [open, set] = useState(false);
  return (
    <>
      <UiButton variant="secondary" onClick={() => set(true)}>
        离线样本
      </UiButton>
      {open && (
        <Modal
          open
          placement="right"
          title="离线样本"
          onClose={() => set(false)}
          footer={<UiButton onClick={() => set(false)}>关闭</UiButton>}
        >
          <div className="eval-drawer">
            <CandidateList client={client} offline />
          </div>
        </Modal>
      )}
    </>
  );
}

export type ConfigAction = "create" | "config" | "copy" | "add";
function template(method?: string) {
  const base = { fixture_refs: [] };
  if (method === "search_memory")
    return {
      ...base,
      scope_ref: "",
      as_of: "",
      timezone: "Asia/Shanghai",
      retrieval: { query: "", memory_types: [], k: 3 },
    };
  if (method === "run_search") return { ...base, tool_budget: 6 };
  return base;
}
function record(value: unknown): value is Fields {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function parse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
export function SetConfig({
  client,
  s,
  action,
  initialGroup,
  close,
  reload,
}: {
  client: SetClient;
  s?: SetDetail;
  action: ConfigAction;
  initialGroup?: string;
  close: () => void;
  reload: () => void;
}) {
  const draft = action === "create" || action === "add";
  const [name, naming] = useState((s?.name ?? "") + (action === "copy" ? " · 副本" : ""));
  const [description, explain] = useState(s?.description ?? "");
  const [purposes, choose] = useState(s?.purposes ?? []);
  const [sampling_goal, sample] = useState(s?.sampling_goal ?? "business");
  const [tags, tag] = useState(s?.tags.join("，") ?? "");
  const [partition, assign] = useState<SetMember["partition"]>(
    initialGroup === "validation" || initialGroup === "test" ? initialGroup : "unassigned",
  );
  const [caseIds, select] = useState<string[]>([]);
  const plan =
    action === "add" && Array.isArray(s?.plan?.strata) ? s.plan.strata.filter(record) : [];
  const [stratum, pickStratum] = useState("");
  const [env, editEnv] = useState(() => JSON.stringify(template(s?.method), null, 2));
  const [events, editEvents] = useState("[]");
  const envRef = useRef<HTMLTextAreaElement>(null);
  const scriptRef = useRef<HTMLTextAreaElement>(null);
  const [dirty, mark] = useState(false);
  const title = { create: "新建评测集", config: "编辑分类", copy: "复制为草稿", add: "添加样本" }[
    action
  ];
  const write = useSetWrite(client);
  function commit() {
    const meta: SetMeta = {
      name: name.trim(),
      description: description.trim(),
      purposes,
      sampling_goal,
      tags: [
        ...new Set(
          tags
            .split(/[,，、]/)
            .map((v) => v.trim())
            .filter(Boolean),
        ),
      ],
    };
    if (action !== "add") {
      if (!meta.name || !meta.description || !purposes.length)
        return write.setError("请填写名称、描述，至少选择一项用途。");
      if (meta.tags.length > 3) return write.setError("特征标签最多 3 个。");
    }
    if (draft && !caseIds.length) return write.setError("请至少选择一条样本。");
    let conditions: { stratum: string; environment: Fields; script: Fields[] } | undefined;
    if (plan.length) {
      if (!stratum) return write.setError("请从建设计划中选择主分层。");
      const environment = parse(env);
      const script = parse(events);
      if (
        !record(environment) ||
        !Array.isArray(environment.fixture_refs) ||
        !environment.fixture_refs.length ||
        new Set(environment.fixture_refs).size !== environment.fixture_refs.length ||
        environment.fixture_refs.some((ref) => typeof ref !== "string" || !ref || /\s/.test(ref))
      ) {
        envRef.current?.focus();
        return write.setError(
          "固定环境须为 JSON 对象。fixture_refs 请填写已登记的资料代号，去重且不含空格。",
        );
      }
      if (!Array.isArray(script) || !script.every(record)) {
        scriptRef.current?.focus();
        return write.setError("条件脚本须为 JSON 对象数组，没有条件事件时填 []。");
      }
      conditions = { stratum, environment, script };
    }
    void write.run(
      {
        action,
        ...(s ? setTarget(s) : {}),
        ...(action !== "add" ? { meta } : {}),
        ...(draft ? { partition, caseIds } : {}),
        ...conditions,
      },
      (result) => {
        if (s && action !== "copy") reload();
        else location.hash = setUrl(result.setId);
      },
    );
  }
  return (
    <SetDialog
      title={title}
      close={close}
      write={write}
      reload={reload}
      dirty={dirty}
      controls={
        <UiButton onClick={commit} busy={write.busy}>
          {write.busy
            ? "保存中…"
            : action === "add"
              ? "添加所选"
              : action === "config"
                ? "保存分类"
                : "创建草稿"}
        </UiButton>
      }
    >
      <div
        onChange={() => {
          mark(true);
          if (plan.length && !write.stale) write.setError("");
        }}
      >
        {action !== "add" && (
          <>
            <label>
              评测集名称
              <input
                value={name}
                maxLength={48}
                onChange={(e) => naming(e.target.value)}
                placeholder="如门店对账与差异分析"
              />
            </label>
            <label>
              描述
              <textarea
                value={description}
                maxLength={120}
                rows={2}
                onChange={(e) => explain(e.target.value)}
                placeholder="要评估什么能力？"
              />
            </label>
            <fieldset className="sets-checks">
              <legend>评测用途 · 可多选</legend>
              {Object.entries(purposeNames).map(([id, label]) => (
                <label key={id}>
                  <input
                    type="checkbox"
                    checked={purposes.includes(id)}
                    onChange={() => choose(toggle(purposes, id))}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
            <label>
              采样目标
              <Select title="采样目标" value={sampling_goal} options={goalNames} change={sample} />
            </label>
            <label>
              特征标签（选填）
              <input
                maxLength={72}
                value={tags}
                onChange={(e) => tag(e.target.value)}
                placeholder="用逗号分隔，最多 3 个"
              />
            </label>
          </>
        )}
        {action === "copy" && (
          <p className="eval-muted">保留原版的成员、分组和特征，副本需要重新确认预期。</p>
        )}
        {draft && (
          <>
            <label>
              加入分组
              <Select
                title="加入分组"
                value={partition}
                change={(v) => assign(v as SetMember["partition"])}
                options={groupNames}
              />
            </label>
            {plan.length > 0 && s && (
              <>
                <label>
                  主分层
                  <Select
                    title="主分层"
                    value={stratum}
                    change={pickStratum}
                    empty="选择计划内分层"
                    options={Object.fromEntries(
                      plan.map((item) => [
                        String(item.label),
                        String(item.label) +
                          (item.answer_type === "plain"
                            ? " · 普通回答"
                            : item.answer_type === "evidence"
                              ? " · 循证回答"
                              : ""),
                      ]),
                    )}
                  />
                </label>
                <p className="eval-muted">
                  本批共用一个分层和一套题设。{methodNames[s.method]}
                  所需的资料请填已登记的代号。题设不同时请分批添加。
                </p>
                <label>
                  固定环境（JSON）
                  <textarea
                    ref={envRef}
                    rows={s.method === "search_memory" ? 10 : 5}
                    spellCheck={false}
                    value={env}
                    onChange={(e) => editEnv(e.target.value)}
                  />
                </label>
                {s.method === "search_memory" && (
                  <p className="eval-muted">填写权限范围、受理时点、检索词、记忆类型和返回条数。</p>
                )}
                {s.method === "run_answer" && (
                  <p className="eval-muted">
                    循证题可补充 scope_ref、as_of、as_of_ref 和 timezone，确定权限、时间与快照。
                  </p>
                )}
                <label>
                  条件脚本（JSON）
                  <textarea
                    ref={scriptRef}
                    rows={3}
                    spellCheck={false}
                    value={events}
                    onChange={(e) => editEvents(e.target.value)}
                  />
                </label>
                <small>
                  无事件时留作 []。事件示例　
                  <code>{'[{"when":"询问口径","action":"reply","value":"确认收入"}]'}</code>
                </small>
              </>
            )}
            <h3>候选样本库</h3>
            {action === "add" && (
              <p className="eval-muted">已入选的样本已隐藏。同族样本沿用已有分组。</p>
            )}
            <CandidateList
              client={client}
              excluded={s?.members.map((m) => m.caseId)}
              selected={caseIds}
              change={select}
            />
          </>
        )}
      </div>
    </SetDialog>
  );
}
