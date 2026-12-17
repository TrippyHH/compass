import { Modal } from "@/components/ui/dialog";
import { useState } from "react";
import { UiButton } from "@/components/ui/button";
import { valueSets, type ValueSet } from "@/contracts/evalops-values";
import {
  testDimensions,
  turnDistribution,
  turnLabel,
  type SetMember,
  type SetDetail,
  type Fields,
  type TestDistribution,
} from "@/contracts/evalops-sets";
import type { SetClient } from "./client";
import { SearchBox } from "./widgets";
import { TurnChart } from "./turn-chart";
import {
  MetricFields,
  metricLabels,
  contextLabels,
  extraLabels,
  extraValues,
  prepareLabels,
  sameMetric,
} from "./set-metrics";
import {
  Select,
  SetDialog,
  useSetWrite,
  groupNames,
  setTarget,
  Question,
  matches,
  codes,
  describe,
} from "./set-common";

type Props = { s: SetDetail; client: SetClient; reload: () => void; close: () => void };
type Picks = Record<string, string>;
const singles = {
  scenes: "业务场景",
  difficulty: "任务难度",
  domain: "业务域",
  memory_dependency: "记忆依赖",
  context_dependency: "上下文依赖",
  tool_dependency: "工具依赖",
  skill_dependency: "技能依赖",
} as const;
const multis = {
  environment: "环境条件",
  risk: "风险标签",
  subsystems: "子系统",
  outputs: "期望产物",
} as const;
const names = { ...singles, ...multis, ...extraLabels, history_turns: "历史对话轮数" };
const entries = <T extends Record<string, string>>(o: T) =>
  Object.entries(o) as [keyof T & ValueSet, string][];
const options = (key: ValueSet) =>
  Object.fromEntries(valueSets[key].map((v) => [v.value, v.label]));
function valuesFor(m: SetMember, key: string) {
  if (key === "history_turns") return [turnLabel(m.features.history_turns)];
  if (key === "primary") return describe(m, "scenes").split("、").slice(0, 1);
  return key in extraLabels ? extraValues(m, key) : describe(m, key as ValueSet).split("、");
}
export function matchesLabels(m: SetMember, picks: Picks) {
  return (
    Object.entries(picks).every(([key, v]) => !v || valuesFor(m, key).includes(v)) &&
    sameMetric(m, picks)
  );
}
function distribution(rows: SetMember[], key: string) {
  if (key === "history_turns") return turnDistribution(rows);
  const counts = new Map<string, number>();
  for (const m of rows)
    for (const v of new Set(valuesFor(m, key))) counts.set(v, (counts.get(v) ?? 0) + 1);
  return [...counts].sort(([, a], [, b]) => b - a);
}
function DifficultyChart({
  buckets,
  total,
  choice,
  choose,
}: {
  buckets: [string, number][];
  total: number;
  choice?: string;
  choose?: (v: string) => void;
}) {
  const Legend = choose ? "button" : "div";
  const labels = buckets.toSorted(([a], [b]) => a.localeCompare(b));
  return (
    <div className="sets-ring">
      <svg viewBox="0 0 100 100" aria-hidden="true">
        {labels.map(([name, count], index) => {
          const offset = (labels.slice(0, index).reduce((n, [, v]) => n + v, 0) * 100) / total;
          const size = (count * 100) / total;
          return (
            <circle
              key={name}
              cx="50"
              cy="50"
              r="40"
              pathLength="100"
              fill="none"
              strokeWidth="14"
              data-level={name.split(" ")[0]}
              transform="rotate(-90 50 50)"
              strokeDasharray={
                String(size - (labels.length > 1 ? Math.min(size / 4, 0.7) : 0)) + " 100"
              }
              strokeDashoffset={-offset}
              onClick={choose ? () => choose(name) : undefined}
            />
          );
        })}
        <text x="50" y="54" textAnchor="middle">
          {total} 条
        </text>
      </svg>
      <div>
        {labels.map(([name, count]) => (
          <Legend
            className="sets-legend"
            key={name}
            type={choose ? "button" : undefined}
            aria-pressed={choose ? choice === name : undefined}
            onClick={choose ? () => choose(name) : undefined}
          >
            <i data-level={name.split(" ")[0]} />
            {name}
            <strong>{count}</strong>
            {!choose && <small>{Math.round((count * 100) / total)}%</small>}
          </Legend>
        ))}
      </div>
    </div>
  );
}
type FeatureFilters = { features: Picks; change: (v: Picks) => void };
const dimensions = { ...names, matrix: "主场景 × 核心子系统" };

function DistributionBars({
  total,
  buckets,
  selected,
  choose,
}: {
  total: number;
  buckets: [string, number][];
  selected?: string;
  choose?: (label: string) => void;
}) {
  const Bar = choose ? "button" : "div";
  return (
    <div className="sets-bars">
      {!total && <small>暂无样本可统计</small>}
      {buckets.map(([label, count]) => (
        <Bar
          type={choose ? "button" : undefined}
          key={label}
          aria-pressed={choose ? selected === label : undefined}
          className="eval-bucket"
          onClick={choose ? () => choose(label) : undefined}
        >
          <span>{label}</span>
          <strong>{count}</strong>
          <small>{Math.round((count * 100) / total)}%</small>
          <span className="eval-bar">
            <i style={{ width: (count * 100) / total + "%" }} />
          </span>
        </Bar>
      ))}
    </div>
  );
}

function OverviewBars({
  total,
  dimension,
  buckets,
  selected,
  choose,
}: {
  total: number;
  dimension: "scenes" | "risk";
  buckets: [string, number][];
  selected?: string;
  choose: (label: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <section aria-label={names[dimension]}>
      <div className="sets-row">
        <h4>{names[dimension]}</h4>
        {buckets.length > 4 && (
          <UiButton variant="quiet" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? "收起" : "全部 " + buckets.length + " 项"}
          </UiButton>
        )}
      </div>
      <DistributionBars
        total={total}
        buckets={expanded ? buckets : buckets.slice(0, 4)}
        selected={selected}
        choose={choose}
      />
    </section>
  );
}

export function TestOverview({ stats, total }: { stats: TestDistribution; total: number }) {
  const { buckets, pending, confirmed } = stats;
  const returned = total - pending - confirmed;
  return (
    <section className="sets-overview sets-test-overview" aria-label="测试集分布">
      <div className="sets-row">
        <strong>测试集分布 · {total} 条</strong>
        <span className="sets-meta">
          <span className="eval-tag" data-tone="B">
            待复核 {pending}
          </span>
          {confirmed > 0 && <span>已确认 {confirmed}</span>}
          {returned > 0 && <span>已退回 {returned}</span>}
        </span>
      </div>
      <div className="sets-charts sets-test-charts">
        {testDimensions.map((key) => (
          <section
            key={key}
            className={key === "history_turns" ? "sets-turns" : undefined}
            aria-label={names[key]}
          >
            <h4>{names[key]}</h4>
            {key === "difficulty" ? (
              <DifficultyChart buckets={buckets[key]} total={total} />
            ) : key === "history_turns" ? (
              <TurnChart buckets={buckets[key]} total={total} />
            ) : (
              <DistributionBars buckets={buckets[key]} total={total} />
            )}
          </section>
        ))}
      </div>
      <p className="eval-muted">测试集仅展示分布，题目和金标准已隐藏。</p>
    </section>
  );
}

export function SetDistribution({
  rows,
  features,
  change,
}: FeatureFilters & { rows: SetMember[] }) {
  const [key, select] = useState<keyof typeof dimensions>("domain");
  function toggle(k: string, v: string) {
    const next = { ...features };
    if (next[k] === v) delete next[k];
    else next[k] = v;
    change(next);
  }
  return (
    <>
      {rows.length ? (
        <>
          <div className="sets-charts sets-overview-charts">
            <OverviewBars
              total={rows.length}
              dimension="scenes"
              buckets={distribution(rows, "scenes")}
              selected={features.scenes}
              choose={(v) => toggle("scenes", v)}
            />
            <section aria-label="任务难度">
              <div className="sets-row">
                <h4>任务难度</h4>
              </div>
              <DifficultyChart
                buckets={distribution(rows, "difficulty")}
                total={rows.length}
                choice={features.difficulty}
                choose={(v) => toggle("difficulty", v)}
              />
            </section>
            <OverviewBars
              total={rows.length}
              dimension="risk"
              buckets={distribution(rows, "risk")}
              selected={features.risk}
              choose={(v) => toggle("risk", v)}
            />
          </div>
          <section className="sets-charts sets-turns" aria-label={names.history_turns}>
            <h4>{names.history_turns}</h4>
            <TurnChart
              total={rows.length}
              buckets={turnDistribution(rows)}
              selected={features.history_turns}
              choose={(v) => toggle("history_turns", v)}
            />
          </section>
        </>
      ) : (
        <p className="eval-muted">当前筛选下暂无样本可统计</p>
      )}
      <details className="sets-analysis">
        <summary>更多特征与交叉分析</summary>
        <div className="sets-row">
          <strong>当前样本 · {rows.length} 条</strong>
          <Select
            title="分布维度"
            value={key}
            change={(v) => select(v as keyof typeof dimensions)}
            options={dimensions}
          />
        </div>
        {key === "matrix" ? (
          <div className="eval-table" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th>主场景</th>
                  {valueSets.subsystems.map((v) => (
                    <th key={v.value}>{v.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {[...new Set(rows.map((m) => describe(m, "scenes").split("、")[0]))].map(
                  (scene) => (
                    <tr key={scene}>
                      <th>{scene}</th>
                      {valueSets.subsystems.map((v) => {
                        const n = rows.filter(
                          (m) =>
                            describe(m, "scenes").split("、")[0] === scene &&
                            codes(m.features, "subsystems").includes(v.value),
                        ).length;
                        return (
                          <td key={v.value}>
                            <UiButton
                              variant="quiet"
                              disabled={!n}
                              onClick={() =>
                                change({ ...features, primary: scene, subsystems: v.label })
                              }
                            >
                              {n}
                            </UiButton>
                          </td>
                        );
                      })}
                    </tr>
                  ),
                )}
              </tbody>
            </table>
          </div>
        ) : key === "history_turns" ? (
          <TurnChart
            total={rows.length}
            buckets={turnDistribution(rows)}
            selected={features[key]}
            choose={(v) => toggle(key, v)}
          />
        ) : key === "difficulty" && rows.length ? (
          <DifficultyChart
            buckets={distribution(rows, "difficulty")}
            total={rows.length}
            choice={features[key]}
            choose={(v) => toggle(key, v)}
          />
        ) : (
          <DistributionBars
            total={rows.length}
            buckets={distribution(rows, key)}
            selected={features[key]}
            choose={(v) => toggle(key, v)}
          />
        )}
      </details>
    </>
  );
}

const { scenes, difficulty, domain, ...dependencies } = singles;
const filterGroups = [
  [
    "样本特征",
    {
      primary: "主场景",
      scenes,
      difficulty,
      domain,
      history_turns: names.history_turns,
      ...multis,
    },
  ],
  ["指标与口径", metricLabels],
  ["执行依赖", dependencies],
  ["提问与环境", contextLabels],
] as const;

export function FeatureFilterDialog({
  all,
  features,
  change,
  close,
}: FeatureFilters & { all: SetMember[]; close: () => void }) {
  const [draft, setDraft] = useState(features);
  return (
    <Modal
      open
      placement="right"
      title="更多筛选"
      onClose={close}
      footer={
        <>
          <UiButton variant="quiet" onClick={() => setDraft({})}>
            重置
          </UiButton>
          <UiButton variant="secondary" onClick={close}>
            取消
          </UiButton>
          <UiButton onClick={() => change(draft)}>应用筛选</UiButton>
        </>
      }
    >
      <div className="eval-drawer sets-editor">
        {filterGroups.map(([heading, fields], index) => {
          const count = Object.keys(fields).filter((key) => draft[key]).length;
          return (
            <details key={heading} open={index === 0}>
              <summary>
                {heading}
                {count > 0 && " · " + count}
              </summary>
              {fields === metricLabels && (
                <p className="eval-muted">指标名称、口径和冲突条件须命中同一指标。</p>
              )}
              <div className="sets-singles sets-filters">
                {Object.entries(fields).map(([key, title]) => (
                  <label key={key}>
                    {title}
                    <Select
                      title={title}
                      empty="全部"
                      value={draft[key] ?? ""}
                      options={Object.fromEntries(
                        distribution(all, key).map(([label]) => [label, label]),
                      )}
                      change={(v) => {
                        const next = { ...draft };
                        if (v) next[key] = v;
                        else delete next[key];
                        setDraft(next);
                      }}
                    />
                  </label>
                ))}
              </div>
            </details>
          );
        })}
      </div>
    </Modal>
  );
}
export function ActiveFilters({ features, change }: FeatureFilters) {
  if (!Object.keys(features).length) return null;
  return (
    <div className="eval-line">
      {Object.entries(features).map(([k, v]) => (
        <UiButton
          key={k}
          variant="quiet"
          className="eval-chip"
          onClick={() => {
            const next = { ...features };
            delete next[k];
            change(next);
          }}
        >
          {k === "primary" ? "主场景" : names[k as keyof typeof names]} · {v} ×
        </UiButton>
      ))}
    </div>
  );
}

export function MemberEdit({
  client,
  s,
  row,
  close,
  reload,
  next,
}: Props & { row: SetMember; next?: () => void }) {
  const [values, set] = useState<Fields>({});
  const [note, explain] = useState(row.note ?? "");
  const write = useSetWrite(client);
  const frozen = s.status === "frozen";
  const command = { ...setTarget(s), memberId: row.memberId };
  const labels = { ...row.features, ...values };
  const [primary, ...secondary] = codes(labels, "scenes");
  function setScenes(main: string, extra: string[]) {
    set({
      ...values,
      scene: main || null,
      scenarios: main ? [...new Set([main, ...extra])] : null,
    });
  }
  function save(after: () => void) {
    const checked = prepareLabels(values, labels);
    if (checked.error) {
      write.setError(checked.error);
      const field = document.querySelector<HTMLElement>(
        '.sets-editor [aria-label="' + checked.field + '"]',
      );
      const details = field?.closest("details");
      if (details) details.open = true;
      field?.focus();
      return;
    }
    if (
      row.status === "confirmed" &&
      Object.keys(values).length &&
      !window.confirm("影响判定的特征变化后，金标准需重新复核。保存修改？")
    )
      return;
    void write.run(
      { ...command, action: "annotate", labels: checked.result, note: note.trim() },
      after,
    );
  }
  function remove() {
    if (window.confirm("从本集移除该成员？再次加入时需要重新制标。"))
      void write.run({ ...command, action: "remove" }, reload);
  }
  return (
    <SetDialog
      title={frozen ? "成员详情" : "标注特征"}
      write={write}
      close={close}
      reload={reload}
      dirty={Object.keys(values).length > 0 || note !== (row.note ?? "")}
      controls={
        !frozen && (
          <>
            <UiButton variant="secondary" disabled={s.count === 1 || write.busy} onClick={remove}>
              移除成员
            </UiButton>
            {next && (
              <UiButton variant="secondary" disabled={write.busy} onClick={() => save(next)}>
                保存并下一条
              </UiButton>
            )}
            <UiButton busy={write.busy} onClick={() => save(reload)}>
              {write.busy ? "保存中…" : "保存标注"}
            </UiButton>
          </>
        )
      }
    >
      <Question item={row} />
      <p className="eval-muted">
        {groupNames[row.partition]} · {row.stratum || "未分层"} · {row.familyId || row.caseId}
      </p>
      <details>
        <summary>{frozen ? "已冻结特征" : "当前特征与来源"}</summary>
        {Object.entries(names).map(([k, title]) => (
          <div key={k} className="sets-pair">
            <b>{title}</b>
            <span>{[...new Set(valuesFor(row, k))].join("、")}</span>
          </div>
        ))}
      </details>
      {frozen ? (
        <p>{note}</p>
      ) : (
        <>
          <h3>场景与难度</h3>
          <div className="sets-singles">
            {entries(singles).map(([k, label]) => {
              const name = k === "scenes" ? "主场景" : label;
              const field = k === "scenes" ? "scene" : k;
              const selected =
                field in values ? String(values[field] ?? "") : (codes(labels, k)[0] ?? "");
              return (
                <label key={k}>
                  {name}
                  <Select
                    title={name}
                    empty="未知"
                    options={options(k)}
                    value={selected}
                    change={(v) =>
                      k === "scenes"
                        ? setScenes(v, secondary)
                        : set({ ...values, [field]: v || null })
                    }
                  />
                </label>
              );
            })}
          </div>
          {primary && (
            <fieldset className="sets-checks">
              <legend>次场景（可多选）</legend>
              {valueSets.scenes
                .filter((v) => v.value !== primary)
                .map((v) => (
                  <label key={v.value}>
                    <input
                      type="checkbox"
                      checked={secondary.includes(v.value)}
                      onChange={(e) =>
                        setScenes(
                          primary,
                          e.target.checked
                            ? [...secondary, v.value]
                            : secondary.filter((x) => x !== v.value),
                        )
                      }
                    />
                    {v.label}
                  </label>
                ))}
            </fieldset>
          )}
          <MetricFields f={labels} patch={(patch) => set({ ...values, ...patch })} />
          <h3>能力与风险</h3>
          {entries(multis).map(([k, name]) => {
            const field = k === "outputs" ? "requested_outputs" : k;
            const active = codes(labels, field);
            return (
              <fieldset className="sets-checks" key={k}>
                <legend>{name}</legend>
                {k === "risk" && (
                  <>
                    <label>
                      <input
                        type="checkbox"
                        checked={Array.isArray(labels.risk) && !active.length}
                        onChange={(e) => set({ ...values, risk: e.target.checked ? [] : null })}
                      />
                      无风险
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={labels.risk == null}
                        onChange={(e) => set({ ...values, risk: e.target.checked ? null : [] })}
                      />
                      未知
                    </label>
                  </>
                )}
                {valueSets[k].map((v) => (
                  <label key={v.value}>
                    <input
                      type="checkbox"
                      checked={active.includes(v.value)}
                      onChange={(e) => {
                        const next = e.target.checked
                          ? k === "environment" && v.value === "normal"
                            ? ["normal"]
                            : [
                                ...active.filter((x) => k !== "environment" || x !== "normal"),
                                v.value,
                              ]
                          : active.filter((x) => x !== v.value);
                        set({ ...values, [field]: next });
                      }}
                    />
                    {v.label}
                  </label>
                ))}
              </fieldset>
            );
          })}
          <label>
            标注备注（选填）
            <textarea
              value={note}
              onChange={(e) => explain(e.target.value)}
              rows={2}
              maxLength={500}
            />
          </label>
        </>
      )}
    </SetDialog>
  );
}

export function SplitEditor({ client, s, reload, close }: Props) {
  const [q, search] = useState("");
  const [ids, choose] = useState<string[]>([]);
  const [partition, assign] = useState<SetMember["partition"]>("validation");
  const write = useSetWrite(client);
  const groups = new Map<string, SetMember[]>();
  for (const m of s.members) {
    const key = m.familyId || m.caseId;
    const list = groups.get(key) ?? [];
    list.push(m);
    groups.set(key, list);
  }
  const selected = ids.flatMap((id) => groups.get(id) ?? []);
  const next = s.members.map((m) => (selected.includes(m) ? partition : m.partition));
  const visible = [...groups].filter(([, members]) => members.some((m) => matches(m, q)));
  return (
    <SetDialog
      title="划分样本"
      close={close}
      reload={reload}
      dirty={!!selected.length}
      write={write}
      controls={
        <UiButton
          busy={write.busy}
          disabled={!selected.length}
          onClick={() =>
            void write.run(
              {
                ...setTarget(s),
                action: "partition",
                memberIds: selected.map((m) => m.memberId),
                partition,
              },
              reload,
            )
          }
        >
          {write.busy ? "保存中…" : "保存划分"}
        </UiButton>
      }
    >
      <p>同族样本一起划分，搜索命中任意成员时显示整族。</p>
      <SearchBox
        label="搜索问题、编号或任务族"
        value={q}
        change={(v) => {
          choose([]);
          search(v);
        }}
      />
      <div className="eval-line">
        <UiButton variant="quiet" onClick={() => choose(visible.map(([id]) => id))}>
          全选当前结果
        </UiButton>
        <UiButton variant="quiet" onClick={() => choose([])}>
          取消选择
        </UiButton>
        <Select
          title="目标分组"
          options={groupNames}
          value={partition}
          change={(v) => assign(v as SetMember["partition"])}
        />
      </div>
      <p role="status">
        拟移动 {selected.filter((m) => m.partition !== partition).length} 条 ·{" "}
        {Object.entries(groupNames)
          .map(
            ([key, title]) =>
              title + " " + (next.filter((v) => v === key).length + (key === "test" ? s.test : 0)),
          )
          .join(" · ")}
      </p>
      <div className="eval-options">
        {visible.map(([id, members]) => (
          <label key={id} data-picked={ids.includes(id)}>
            <input
              type="checkbox"
              checked={ids.includes(id)}
              onChange={(e) =>
                choose(e.target.checked ? [...ids, id] : ids.filter((x) => x !== id))
              }
            />
            <span>
              <b>
                {id} · {members.length} 条 · {groupNames[members[0].partition]}
              </b>
              {members.map((m) => (
                <small key={m.memberId}>{m.question}</small>
              ))}
            </span>
          </label>
        ))}
      </div>
    </SetDialog>
  );
}
