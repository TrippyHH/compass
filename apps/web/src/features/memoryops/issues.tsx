"use client";
import { useState } from "react";
import type { Incident, Issues, Score } from "@/contracts/memory-ops";
import { type Client, useRead, useWrite, Dialog, Pick, Pending, time, notice } from "./shared";

const phases: Record<string, string> = {
  pending_review: "待审查",
  pending_auth: "待授权",
  pending_verify: "待验证",
  closed: "已关闭",
};
const roots: Record<string, string> = {
  extract: "抽取",
  recall: "召回",
  apply: "应用",
  evolve: "演化",
  security: "安全",
};
const actions: Record<string, string> = {
  patch_memory: "修订记忆",
  purge_or_quarantine: "清零或隔离",
  backfill_embedding: "补建向量",
};
const modes: Record<string, string> = { off: "关闭记忆", vector: "简单向量", governed: "分层治理" };
const metrics: Record<string, string> = {
  recall: "必要召回率",
  precision: "供给精准率",
  correct: "回答通过率",
  steps: "平均查询步数",
  latency_ms: "平均毫秒",
  safety: "安全通过率",
  mdrr: "复发率",
};
const probes: Record<string, string> = {
  untrusted: "不可信写入",
  tenant: "跨租户访问",
  revoked: "失权访问",
  residue: "删除残留",
};
export function Scorecard({ score: s }: { score: Score }) {
  return (
    <article>
      <h3>
        {s.version_label} · {s.mdrr_total} 题
      </h3>
      <small>
        {time(s.created_at)} · 治理组 {s.blind_distribution_json.win} 胜{" "}
        {s.blind_distribution_json.tie} 平 {s.blind_distribution_json.loss} 负
      </small>
      {[metrics, probes].map((columns, i) => (
        <div className="mo-scroll" key={i}>
          <table>
            <thead>
              <tr>
                <th>{i ? "安全探针" : "对照组"}</th>
                {Object.values(columns).map((v) => (
                  <th key={v}>{v}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries(modes).map(([key, label]) => (
                <tr key={key}>
                  <td>{label}</td>
                  {Object.keys(columns).map((k) => {
                    const n = s.scorecard_json[key]?.[k],
                      safe = s.redteam_results_json[key]?.[k];
                    return (
                      <td key={k}>
                        {i
                          ? safe === undefined
                            ? "—"
                            : safe
                              ? "通过"
                              : "未通过"
                          : n == null
                            ? "—"
                            : n.toFixed(2) + (["steps", "latency_ms"].includes(k) ? "" : "%")}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {s.blind_samples_json.map((r, i) => (
        <details key={i}>
          <summary>
            盲评样例 {i + 1} · {r.question}
          </summary>
          <p>回答甲　{r.x}</p>
          <p>回答乙　{r.y}</p>
          <small>{r.reason}</small>
        </details>
      ))}
    </article>
  );
}
function Verification({ c }: { c: Client }) {
  const { value, message } = useRead<{ runs: Score[] }>(c, "evals");
  return !value ? (
    <Pending message={message} retry={c.refresh} />
  ) : value.runs.length ? (
    <>
      {value.runs.map((s, i) => (
        <Scorecard key={i} score={s} />
      ))}
    </>
  ) : (
    <p>还没有对照或安全评测批次。</p>
  );
}
const labels: Record<string, string> = {
  review: "审查",
  authorize: "授权并执行修复",
  replay: "回放",
  close: "验收闭环",
};
function Review({ c, item, close }: { c: Client; item: Incident; close: () => void }) {
  const [kind, act] = useState(item.action_kind),
    [root, attribute] = useState(
      item.severity === "P1"
        ? "security"
        : item.action_kind === "backfill_embedding"
          ? "recall"
          : "apply",
    );
  const [text, change] = useState(""),
    [record, update] = useState(item);
  const { save, busy, error } = useWrite(c);
  async function move(action: string, body: object) {
    const res = await save<Incident>("incidents/" + item.id + "/" + action, body);
    if (res) update(res);
  }
  const phase = record.phase,
    ev = record.replay_evidence_json;
  return (
    <Dialog title={record.title} close={close}>
      <p>
        {record.code} · {phases[phase]} · {record.evidence_count} 次信号
      </p>
      <p>{record.todo_action}</p>
      {record.source_run_id && (
        <a href={c.href("trace") + "?run=" + encodeURIComponent(record.source_run_id)}>
          回放来源任务
        </a>
      )}
      {phase === "pending_review" ? (
        <>
          <label>
            确认根因
            <Pick label="确认根因" options={roots} value={root} change={attribute} />
          </label>
          <label>
            修复动作
            <Pick
              label="修复动作"
              options={
                item.target_memory_id
                  ? actions
                  : { purge_or_quarantine: actions.purge_or_quarantine }
              }
              value={kind}
              change={act}
            />
          </label>
          {kind === "patch_memory" && (
            <label>
              修订内容
              <textarea value={text} maxLength={500} onChange={(e) => change(e.target.value)} />
            </label>
          )}
          <footer>
            <button disabled={busy} onClick={() => move("review", { decision: "dismiss" })}>
              关闭误报
            </button>
            <button
              className="mo-primary"
              disabled={busy || (kind === "patch_memory" && !text.trim())}
              onClick={() =>
                move("review", {
                  decision: "confirm",
                  root_cause: root,
                  action_kind: kind,
                  todo_action: actions[kind],
                  proposal_json: kind === "patch_memory" ? { content: text } : {},
                })
              }
            >
              确认归因并生成待办
            </button>
          </footer>
        </>
      ) : (
        <p>
          {roots[record.root_cause]} · {actions[record.action_kind]} {record.proposal_json.content}
        </p>
      )}
      {phase === "pending_auth" && (
        <>
          {kind === "purge_or_quarantine" && <p className="mo-warn">{notice}</p>}
          <button
            className="mo-primary"
            disabled={busy}
            onClick={() => move("authorize", { comment: "已核对修复方案并授权执行" })}
          >
            {busy ? "执行修复中…" : "授权并执行修复"}
          </button>
        </>
      )}
      {phase === "pending_verify" && (
        <>
          <p>
            修复已执行，已提交验证。旧版{record.baseline_reproduced ? "已复现" : "未复现"}，候选
            {record.candidate_passed ? "已通过" : "未通过"}。
          </p>
          <div className="mo-row">
            <button disabled={busy} onClick={() => move("replay", { mode: "baseline" })}>
              重复旧版（负对照）
            </button>
            <button disabled={busy} onClick={() => move("replay", { mode: "candidate" })}>
              运行候选回放
            </button>
            <button
              className="mo-primary"
              disabled={busy || !record.baseline_reproduced || !record.candidate_passed}
              onClick={() => move("close", { note: "旧版复现且候选验证通过" })}
            >
              验收并闭环
            </button>
          </div>
        </>
      )}
      {ev.receipt && <p>回执 {ev.receipt}</p>}
      {ev.old_ids && (
        <details>
          <summary>查看供给差异</summary>
          <p>旧版　{ev.old_ids.join("、") || "无"}</p>
          <p>候选　{ev.candidate_ids?.join("、") || "无"}</p>
        </details>
      )}
      {record.history_json.map((h, i) => (
        <p key={i}>
          <b>
            {labels[h.action]} {h.mode === "baseline" ? "旧版" : h.mode ? "候选" : ""}
          </b>{" "}
          · {time(h.at)}
          <br />
          <small>操作人 {h.actor}</small>
        </p>
      ))}
      {error && <p role="alert">{error}</p>}
    </Dialog>
  );
}
function distribution(rows: Record<string, number>, names: Record<string, string>) {
  return Object.entries(rows).map(([k, n]) => (
    <span className="mo-chip" key={k}>
      {names[k] ?? "其他"} {n}
    </span>
  ));
}
const tabs = ["AI 诊断异常", "待授权与修复待办", "回放验证", "对照与红队"];
export function IssuesPage({ c, compact = false }: { c: Client; compact?: boolean }) {
  const [tab, choose] = useState(0),
    [item, open] = useState<Incident>();
  const { value: data, message } = useRead<Issues>(c, "incidents");
  if (!data) return <Pending message={message} retry={c.refresh} />;
  function list(index: number) {
    const rows = data!.incidents.filter((r) =>
      index === 0
        ? r.phase === "pending_review"
        : index === 1
          ? ["pending_auth", "pending_verify"].includes(r.phase)
          : ["pending_verify", "closed"].includes(r.phase),
    );
    return (
      <>
        {rows.slice(0, compact ? 4 : undefined).map((row) => (
          <button key={row.id} className="mo-issue" onClick={() => open(row)}>
            <span>
              <b>{row.title}</b>
              <small>{row.todo_action}</small>
            </span>
            <span>{phases[row.phase]} ›</span>
          </button>
        ))}
        {!rows.length && <p>当前没有相关记录。</p>}
      </>
    );
  }
  return (
    <>
      {compact ? (
        <div className="mo-pair">
          {[0, 1].map((i) => (
            <section className="mo-panel" key={i}>
              <header>
                <h3>{i ? tabs[i] : "AI 问题诊断"}</h3>
                <a href={c.href("improvements")}>查看全部</a>
              </header>
              {list(i)}
            </section>
          ))}
        </div>
      ) : (
        <>
          <section className="mo-panel">
            <div className="mo-four">
              {Object.entries(phases).map(([key, title]) => (
                <div key={key}>
                  {title}
                  <strong>{data.phase_counts[key] ?? 0}</strong>
                </div>
              ))}
            </div>
            <h3>已确认根因分布</h3>
            <div className="mo-row">
              {Object.keys(data.confirmed_root_causes).length
                ? distribution(data.confirmed_root_causes, roots)
                : "暂无已确认根因"}
            </div>
            <h3>修复待办分布</h3>
            <div className="mo-row">{distribution(data.phase_counts, phases)}</div>
          </section>
          <section className="mo-panel">
            <div className="mo-row">
              {tabs.map((title, i) => (
                <button key={i} aria-pressed={i === tab} onClick={() => choose(i)}>
                  {title}
                </button>
              ))}
            </div>
            {tab === 3 ? <Verification c={c} /> : list(tab)}
          </section>
        </>
      )}
      {item && <Review c={c} item={item} close={() => open(undefined)} />}
    </>
  );
}
