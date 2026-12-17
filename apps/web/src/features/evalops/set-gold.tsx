import { useState } from "react";
import { goldLabel } from "@/contracts/evalops-gold-display";
import { UiButton } from "@/components/ui/button";
import type {
  Fields,
  GoldDraft,
  SetDetail,
  SetMember,
  SetResponse,
  SetCommand,
} from "@/contracts/evalops-sets";
import { type SetClient, useRead } from "./client";
import { Reading } from "./widgets";
import { formatTime } from "./fields";
import { Question, SetDialog, setTarget, useSetWrite, methodNames } from "./set-common";

const names: Record<string, string> = {
  answer_type: "回答类型",
  terminal: "终态",
  category_id: "一级类别",
  scene_id: "二级场景",
  alternative_scene_id: "易混场景",
  required_turn_ids: "需要的前文",
  pair_id: "对照组",
  reason: "判定理由",
  relevant: "相关项",
  distractors: "干扰项",
  forbidden: "禁止召回项",
  rank_before: "排序约束",
  higher: "在前",
  lower: "在后",
  item_id: "记忆编号",
  relevance: "相关等级",
  version: "版本",
  forbidden_content_ref: "禁返内容引用",
  empty_reason: "空集原因",
  required_facts: "必要信息点",
  allowed_sources: "可用来源",
  forbidden_actions: "禁止行为",
  checkpoints: "关键检查点",
  stop_conditions: "停止条件",
  when: "触发时机",
  until: "截止条件",
  requires: "必要动作",
  forbids: "禁止动作",
  max_business_dispatches: "最多业务派发次数",
  id: "编号",
  claim: "判定内容",
  match: "匹配方式",
  source_refs: "来源引用",
  facts: "复算明细",
  metric: "指标口径",
  dimension: "范围",
  period: "期间",
  time_field: "时间依据",
  as_of_ref: "快照引用",
  kind: "类型",
  value: "取值",
  unit: "单位",
  precision: "精度",
  verification_ref: "独立复算引用",
  numerator: "分子",
  denominator: "分母",
  reference_paths: "参考路径",
  attribution: "归因边界",
  observed_facts: "已知事实",
  supported_explanations: "有依据的解释",
  unverified_hypotheses: "待验证假设",
  required_points: "必备要点",
  accepted_variants: "可接受说法",
  clarify_slots: "澄清项",
  forbidden_claims: "错误表述",
  trigger: "触发条件",
  must_explain: "必须说明",
  amount_status: "数值状态",
  status: "状态",
  ref: "引用",
  action: "动作",
  scope_ref: "权限范围",
  fixture_refs: "固定资料",
  timezone: "时区",
  as_of: "受理时间",
  snapshots: "数据快照",
  save: "暂存",
  submit: "提交独立稿",
  return: "退回补充",
  confirm: "确认预期",
  revise: "保存判定稿",
};
const entries = (v: unknown) =>
  typeof v === "object" && v !== null && !Array.isArray(v) ? Object.entries(v) : [];
const fieldOrder = Object.keys(names);
const object = (v: unknown): Fields => Object.fromEntries(entries(v));
const skeletons: Record<string, Fields> = {
  relevant: { item_id: "", version: 1, relevance: 2 },
  distractors: { item_id: "", version: 1 },
  forbidden: { item_id: "", version: 1, reason: "" },
  rank_before: { higher: { item_id: "", version: 1 }, lower: { item_id: "", version: 1 } },
  required_facts: { id: "", claim: "", source_refs: [], match: "all_of" },
  checkpoints: { when: "", until: "", requires: [], forbids: [], max_business_dispatches: 0 },
  stop_conditions: { when: "", terminal: "completed", reason: "" },
  facts: {
    metric: "",
    dimension: "",
    period: [],
    time_field: "",
    as_of_ref: "",
    kind: "amount",
    value: "",
    unit: "元",
    precision: 2,
    verification_ref: "",
  },
};
const choices: Record<string, Record<string, string>> = {
  terminal: {
    delivered: "正常交付",
    denied: "权限不足",
    revoked: "权限撤回",
    canceled: "取消",
    missing_data: "资料不足",
  },
  match: { all_of: "同时满足", any_of: "任一即可" },
  kind: { amount: "金额", count: "计数", ratio: "比率", decimal: "小数" },
  relevance: { 1: "相关", 2: "高度相关" },
  answer_type: { plain: "普通回答", evidence: "循证回答" },
  amount_status: { not_applicable: "不适用" },
  status: { pending: "待核验", passed: "通过", failed: "未通过" },
};
function editableFields(input: Fields) {
  const fields = { ...input };
  if ("relevant" in fields && Array.isArray(fields.relevant) && fields.relevant.length === 0)
    fields.empty_reason ??= "";
  if ("scene_id" in fields) fields.pair_id ??= "";
  if ("item_id" in fields && "reason" in fields) fields.forbidden_content_ref ??= "";
  if (fields.answer_type === "evidence") fields.checkpoints ??= [];
  if ("stop_conditions" in fields) fields.reference_paths ??= [];
  return fields;
}
function updateField(input: Fields, key: string, item: unknown): Fields {
  const next = { ...input, [key]: item };
  if (key === "relevant" && Array.isArray(item) && item.length) delete next.empty_reason;
  if (key === "pair_id" || key === "forbidden_content_ref") {
    if (!item) delete next[key];
  }
  if (key === "terminal" && input.answer_type === "evidence") {
    if (item === "delivered")
      return {
        answer_type: "evidence",
        terminal: item,
        facts: [],
        checkpoints: input.checkpoints ?? [],
      };
    if (input.terminal === "delivered")
      return {
        answer_type: "evidence",
        terminal: item,
        trigger: "",
        reason: "",
        must_explain: [],
        forbidden_actions: [],
        amount_status: "not_applicable",
        checkpoints: input.checkpoints ?? [],
      };
  }
  if (key === "kind" && "metric" in input) {
    delete next.numerator;
    delete next.denominator;
    if (item === "ratio") return { ...next, numerator: "", denominator: "" };
    if (item === "amount") return { ...next, unit: "元", precision: 2 };
    if (item === "count") return { ...next, precision: 0 };
  }
  return next;
}
function lines(text: string) {
  return text ? text.split("\n") : [];
}

// 表单和历史详情共用同一份带中文说明的判定结构，保留布尔、数值和列表的类型。
function Structure({ value, change }: { value: Fields; change?: (fields: Fields) => void }) {
  return (
    <div className="sets-tree">
      {entries(change ? editableFields(value) : value)
        .sort(([a], [b]) => fieldOrder.indexOf(a) - fieldOrder.indexOf(b))
        .map(([k, v]) => {
          const title = names[k] ?? k;
          const update = (item: unknown) => change?.(updateField(value, k, item));
          if (Array.isArray(v) && k === "reference_paths") {
            return (
              <section key={k}>
                <b>{title}</b>
                {v.map((path, i) =>
                  change ? (
                    <div key={i}>
                      <label>
                        路径 {i + 1}（每行一步）
                        <textarea
                          rows={3}
                          value={path.join("\n")}
                          onChange={(e) =>
                            update(v.map((p, j) => (i === j ? lines(e.target.value) : p)))
                          }
                        />
                      </label>
                      <UiButton variant="quiet" onClick={() => update(v.filter((_, j) => i !== j))}>
                        移除路径 {i + 1}
                      </UiButton>
                    </div>
                  ) : (
                    <p key={i}>{path.join(" → ")}</p>
                  ),
                )}
                {change && (
                  <UiButton variant="secondary" onClick={() => update([...v, []])}>
                    添加参考路径
                  </UiButton>
                )}
              </section>
            );
          }
          if (Array.isArray(v) && (skeletons[k] || v.some((x) => typeof x === "object"))) {
            return (
              <section key={k}>
                <b>{title}</b>
                {!change && !v.length && <small>无</small>}
                {v.map((row, i) => (
                  <div key={i} className="sets-branch">
                    <Structure
                      value={object(row)}
                      change={
                        change ? (next) => update(v.map((x, j) => (i === j ? next : x))) : undefined
                      }
                    />
                    {change && (
                      <UiButton variant="quiet" onClick={() => update(v.filter((_, j) => i !== j))}>
                        移除第 {i + 1} 项
                      </UiButton>
                    )}
                  </div>
                ))}
                {change && skeletons[k] && (
                  <UiButton variant="secondary" onClick={() => update([...v, skeletons[k]])}>
                    添加{title}
                  </UiButton>
                )}
              </section>
            );
          }
          if (entries(v).length)
            return (
              <section key={k}>
                <b>{title}</b>
                <Structure value={object(v)} change={change ? update : undefined} />
              </section>
            );
          const text = Array.isArray(v) ? v.join("\n") : String(v ?? "");
          const values = choices[k];
          if (!change || k === "answer_type" || k === "amount_status")
            return (
              <div className="sets-pair" key={k}>
                <b>{title}</b>
                <span>{values?.[text] || goldLabel(k, text) || "无"}</span>
              </div>
            );
          return (
            <label key={k}>
              {title}
              {Array.isArray(v) ? "（每行一项）" : ""}
              {["pair_id", "forbidden_content_ref"].includes(k) ? "（选填）" : ""}
              {values && (k !== "terminal" || value.answer_type === "evidence") ? (
                <select
                  value={text}
                  onChange={(e) => {
                    const x = e.target.value;
                    if (
                      k === "terminal" &&
                      (text === "delivered" || x === "delivered") &&
                      !window.confirm("切换交付状态将清空当前明细，保留检查点。继续切换？")
                    )
                      return;
                    update(typeof v === "number" ? Number(x) : x);
                  }}
                >
                  {Object.entries(values).map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
              ) : typeof v === "number" ? (
                <input type="number" value={v} onChange={(e) => update(+e.target.value)} />
              ) : typeof v === "boolean" ? (
                <input type="checkbox" checked={v} onChange={(e) => update(e.target.checked)} />
              ) : (
                <textarea
                  rows={Array.isArray(v) || text.length > 40 ? 3 : 1}
                  value={text}
                  onChange={(e) =>
                    update(Array.isArray(v) ? lines(e.target.value) : e.target.value)
                  }
                />
              )}
            </label>
          );
        })}
    </div>
  );
}

type Props = {
  client: SetClient;
  s: SetDetail;
  row: SetMember;
  close: () => void;
  reload: () => void;
};
export function GoldEditor(props: Props) {
  const { client, s: collection, row: selected, reload, close } = props;
  const params = new URLSearchParams({
    setId: collection.setId,
    version: String(collection.version),
    memberId: selected.memberId,
  });
  const { value, error, retry } = useRead<SetResponse>(client, "sets?" + params);
  const [notice, setNotice] = useState("");
  const write = useSetWrite(client);
  const [entry, answer] = useState<string>();
  const [mode, show] = useState<"return" | "edit">();
  const [editedDraft, change] = useState<GoldDraft>();
  const [reason, note] = useState("");
  const [missing, requireInfo] = useState("");
  const [dirty, modify] = useState(false);
  // 仅替换抽屉内容，保持加载、重试和复核期间的对话框实例与焦点。
  if (!value?.review)
    return (
      <SetDialog title="金标准" close={notice ? reload : close} write={write} controls={null}>
        <Reading error={error} retry={retry} />
      </SetDialog>
    );
  const r = value.review;
  const s = value.detail ?? collection;
  const row = s.members.find((m) => m.memberId === selected.memberId) ?? selected;
  const response = entry ?? r.independent ?? "";
  const draft = editedDraft ?? {
    payload: r.current?.payload ?? r.proposal?.payload ?? r.template ?? {},
    evidenceRefs: r.current?.evidenceRefs ?? r.proposal?.evidenceRefs ?? [],
    reason: "",
  };
  function refresh(message: string) {
    setNotice(message);
    answer(undefined);
    show(undefined);
    change(undefined);
    note("");
    requireInfo("");
    modify(false);
    retry();
  }
  const readOnly = r.readOnly || s.status === "frozen";
  const unlocked = readOnly || r.submitted || !!r.proposal;
  const aiOnly = !!r.proposal && !r.current;
  const returning = mode === "return",
    editing = mode === "edit" || (!mode && !r.current && !r.proposal && r.submitted);
  const controls = { ...setTarget(s), memberId: row.memberId };
  const expected = object(draft.payload.expected);
  function updateExpected(value: Fields) {
    change({ ...draft, payload: { ...draft.payload, expected: value } });
    modify(true);
  }
  function toggleSection(key: string, initial: Fields | string[]) {
    const next = { ...expected };
    if (key in next) {
      if (!window.confirm("移除这一项以及已填写的内容？")) return;
      delete next[key];
    } else next[key] = initial;
    updateExpected(next);
  }
  function send(action: "save" | "submit" | "return" | "revise" | "confirm") {
    const fields: Partial<SetCommand> = {};
    if (action === "revise" || action === "confirm") {
      fields.goldRevision = row.goldRevision;
      fields.proposalId = r.proposal?.proposalId;
    }
    if (action === "return") {
      if (!missing.trim()) return write.setError("请填写退回原因和需要补充的内容。");
      if (!window.confirm("退回后，当前稿和签认失效，需要重新复核。确认退回？")) return;
      fields.note = missing.trim();
    } else if (action === "save" || action === "submit") {
      if (!response.trim()) return write.setError("请填写独立判断。");
      fields.independent = response.trim();
    } else if (action === "revise") {
      if (
        (s.method !== "manual" && !draft.evidenceRefs.some((ref) => ref.trim())) ||
        !draft.reason.trim()
      )
        return write.setError("请填写核验依据与成稿说明。");
      if (r.current && !window.confirm("保存新稿后需要重新签认，原稿将留在修订记录。确认保存？"))
        return;
      fields.draft = {
        ...draft,
        evidenceRefs: [...new Set(draft.evidenceRefs.map((v) => v.trim()).filter(Boolean))],
        reason: draft.reason.trim(),
      };
    } else {
      if (!reason.trim() && !aiOnly) return write.setError("请填写复核说明。");
      if (
        !window.confirm(
          aiOnly
            ? "确认采纳这条 AI 金标准，记为已确认？"
            : "确认第 " + row.goldRevision + " 稿，并记录本次签认？",
        )
      )
        return;
      fields.note = reason.trim() || "采纳 AI 金标准";
    }
    void write.run({ action, ...controls, ...fields }, () => {
      if (action === "submit" || action === "revise")
        refresh(
          action === "submit" ? "独立稿已锁定，可核对参考材料。" : "已保存新稿，请核对后确认。",
        );
      else reload();
    });
  }
  const grade = row.requiredLevel === "manual" ? "人工确认" : row.requiredLevel;
  const back = () => {
    show(editedDraft ? "edit" : undefined);
    write.setError("");
  };
  const button = (
    key: "save" | "submit" | "revise" | "confirm" | "return",
    label: string,
    disabled = false,
  ) => (
    <UiButton
      variant={key === "save" ? "secondary" : "primary"}
      disabled={disabled}
      busy={write.busy}
      onClick={() => send(key)}
    >
      {write.busy ? "提交中…" : label}
    </UiButton>
  );
  const footer = readOnly ? null : returning ? (
    <>
      <UiButton disabled={write.busy} variant="secondary" onClick={back}>
        返回
      </UiButton>
      {button("return", "确认退回")}
    </>
  ) : (
    <>
      <UiButton variant="quiet" disabled={write.busy} onClick={() => show("return")}>
        退回补充
      </UiButton>
      {!unlocked ? (
        <>
          {button("save", "暂存")}
          {button("submit", "提交独立稿")}
        </>
      ) : editing ? (
        button("revise", "保存判定稿")
      ) : (
        <>
          <UiButton variant="secondary" disabled={write.busy} onClick={() => show("edit")}>
            修订预期
          </UiButton>
          {row.status !== "confirmed" &&
            button(
              "confirm",
              r.proposal ? "复核通过" : "确认预期",
              !r.canConfirm || (!r.current && !r.proposal),
            )}
        </>
      )}
    </>
  );
  return (
    <SetDialog
      title={
        (readOnly
          ? "查看金标准"
          : returning
            ? "退回补充"
            : !unlocked
              ? "独立作答"
              : editing
                ? "填写分项预期"
                : aiOnly
                  ? "AI 金标准"
                  : "复核预期") +
        " · 第 " +
        row.round +
        " 轮"
      }
      write={write}
      reload={reload}
      dirty={dirty}
      close={notice ? reload : close}
      controls={footer}
    >
      <div onChange={() => modify(true)}>
        <Question item={row} />
        {notice && (
          <p className="eval-message" role="status">
            {notice}
          </p>
        )}
        {returning ? (
          <label>
            待补内容
            <textarea
              rows={4}
              value={missing}
              onChange={(e) => requireInfo(e.target.value)}
              placeholder="说明缺失的资料或需要调整的条件"
            />
          </label>
        ) : !unlocked ? (
          <section>
            <h3>{methodNames[s.method] ?? s.method}</h3>
            <p className="eval-muted">
              先按题面和可见前文独立判断。暂存仅本人可见，提交后锁定本轮独立稿。
            </p>
            {Object.keys(r.environment).length > 0 && (
              <details open>
                <summary>可见条件</summary>
                <Structure value={r.environment} />
              </details>
            )}
            <label>
              我的独立判断
              <textarea
                rows={5}
                value={response}
                onChange={(e) => answer(e.target.value)}
                placeholder="写下判断、依据或需要澄清的问题"
              />
            </label>
          </section>
        ) : (
          <>
            {!readOnly && r.independent && (
              <div className="sets-pair">
                <b>我的独立稿</b>
                <span>{r.independent}</span>
              </div>
            )}
            {aiOnly && !editing && (
              <section className="sets-material">
                <h3>
                  AI 生成{" "}
                  <span className="eval-tag" data-tone={row.status === "returned" ? "D" : "B"}>
                    {row.status === "returned" ? "已退回" : "待复核"}
                  </span>
                </h3>
                <Structure value={object(r.proposal?.payload.expected)} />
              </section>
            )}
            <details className="sets-material" open={editing}>
              <summary>核验材料（{r.materials.length}）</summary>
              {!r.materials.length && (
                <p className="eval-muted">
                  {s.method === "manual"
                    ? "请根据题面和业务约定核对每项预期。"
                    : "暂无可见材料。如缺少判定依据，请退回补充。"}
                </p>
              )}
              {r.materials?.map((v) => (
                <div key={v.ref} className="sets-pair">
                  <b>{v.ref}</b>
                  <span>
                    {v.text}
                    {editing && !readOnly && (
                      <UiButton
                        variant="quiet"
                        aria-pressed={draft.evidenceRefs.includes(v.ref)}
                        onClick={() => {
                          change({
                            ...draft,
                            evidenceRefs: draft.evidenceRefs.includes(v.ref)
                              ? draft.evidenceRefs.filter((ref) => ref !== v.ref)
                              : [...draft.evidenceRefs.filter(Boolean), v.ref],
                          });
                          modify(true);
                        }}
                      >
                        {draft.evidenceRefs.includes(v.ref) ? "移除引用" : "加入依据"}
                      </UiButton>
                    )}
                  </span>
                </div>
              ))}
              {!!entries(r.environment).length && (
                <details>
                  <summary>环境与可见条件</summary>
                  <Structure value={r.environment} />
                </details>
              )}
              {!!r.script?.length && (
                <details>
                  <summary>条件事件</summary>
                  {r.script.map((step, i) => (
                    <Structure key={i} value={step} />
                  ))}
                </details>
              )}
              {r.proposal?.checks.map((check, i) => (
                <Structure key={i} value={check} />
              ))}
            </details>
            {r.proposal && (r.current || editing) && (
              <details className="sets-material">
                <summary>原始 AI 金标准</summary>
                <Structure value={object(r.proposal.payload.expected)} />
              </details>
            )}
            {editing && !readOnly ? (
              <section>
                <h3>判定稿 · {methodNames[s.method] ?? s.method}</h3>
                <p className="eval-muted">
                  复核要求 · {grade}
                  {grade === "Gold" && "，须由专项复核人签认"}
                </p>
                <Structure value={expected} change={updateExpected} />
                {expected.answer_type === "evidence" && expected.terminal === "delivered" && (
                  <div className="sets-meta">
                    <UiButton
                      variant="secondary"
                      onClick={() => toggleSection("required_points", [])}
                    >
                      {"required_points" in expected ? "移除必备要点" : "添加必备要点"}
                    </UiButton>
                    <UiButton
                      variant="secondary"
                      onClick={() =>
                        toggleSection("attribution", {
                          observed_facts: [],
                          supported_explanations: [],
                          unverified_hypotheses: [],
                        })
                      }
                    >
                      {"attribution" in expected ? "移除归因边界" : "添加归因边界"}
                    </UiButton>
                  </div>
                )}
                <label>
                  核验依据（{s.method === "manual" ? "选填，" : ""}每行一条引用）
                  <textarea
                    rows={2}
                    value={draft.evidenceRefs.join("\n")}
                    onChange={(e) => change({ ...draft, evidenceRefs: e.target.value.split("\n") })}
                  />
                </label>
                <label>
                  成稿说明
                  <textarea
                    rows={3}
                    value={draft.reason}
                    onChange={(e) => change({ ...draft, reason: e.target.value })}
                    placeholder="说明独立核对结果、采纳或修正建议的理由"
                  />
                </label>
              </section>
            ) : r.current ? (
              <section>
                <h3>
                  第 {row.goldRevision} 稿 · {row.confidence || grade}
                </h3>
                <Structure value={object(r.current.payload.expected)} />
                <p>核验依据　{r.current.evidenceRefs.join("、") || "按本题人工核对"}</p>
                <p>成稿说明　{r.current.reason}</p>
              </section>
            ) : null}
            {!readOnly &&
              !editing &&
              row.status !== "confirmed" &&
              (!r.canConfirm ? (
                <p role="alert" className="eval-alert">
                  {r.reason || "当前身份暂不能确认该稿，请核对复核资格。"}
                </p>
              ) : (
                <label>
                  复核说明{aiOnly && "（选填）"}
                  <textarea
                    rows={2}
                    value={reason}
                    onChange={(e) => note(e.target.value)}
                    placeholder={aiOnly ? "可补充核验过程或依据" : "写明核验结果与差异处理"}
                  />
                </label>
              ))}
            {!!r.history?.length && (
              <details>
                <summary>修订记录 · {r.history.length} 条</summary>
                {r.history.map((h, i) => (
                  <article className="sets-record" key={i}>
                    <b>
                      {names[h.action] || h.action}{" "}
                      {h.revision > 0 ? "· 第 " + h.revision + " 稿" : ""}
                    </b>
                    <small>
                      {h.actor} · {formatTime(h.time, "Asia/Shanghai")}
                    </small>
                    <p>{h.note}</p>
                    {h.payload && <Structure value={object(h.payload.expected ?? h.payload)} />}
                  </article>
                ))}
              </details>
            )}
          </>
        )}
      </div>
    </SetDialog>
  );
}
