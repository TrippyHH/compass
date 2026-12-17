import { useEffect, useId, useState } from "react";
import Image from "next/image";
import {
  Route,
  BrainCircuit,
  SearchCheck,
  MessagesSquare,
  ClipboardCheck,
  Layers,
  type LucideIcon,
  SlidersHorizontal,
  ArrowLeft,
  Plus,
  ChartNoAxesCombined,
  Split,
} from "lucide-react";
import { turnLabel } from "@/contracts/evalops-sets";
import { UiPageHeading } from "@/components/ui/page-heading";
import { UiButton } from "@/components/ui/button";
import type {
  SetResponse,
  SetSummary,
  SetDetail,
  SetMember,
  SetResult,
} from "@/contracts/evalops-sets";
import { useRead, type SetClient } from "./client";
import { SearchBox, Reading } from "./widgets";
import { formatTime } from "./fields";
import {
  Select,
  SetDialog,
  Quota,
  purposeNames,
  goalNames,
  groupNames,
  sourceNames,
  methodNames,
  setUrl,
  setTarget,
  describe,
  useSetWrite,
  matches,
} from "./set-common";
import { SetConfig, type ConfigAction } from "./set-config";
import {
  MemberEdit,
  SplitEditor,
  ActiveFilters,
  FeatureFilterDialog,
  SetDistribution,
  TestOverview,
  matchesLabels,
} from "./set-members";
import { GoldEditor } from "./set-gold";

function Badge({ s }: { s: SetSummary }) {
  return (
    <span className="eval-tag" data-tone={s.status === "frozen" ? "P0" : "B"}>
      {s.status === "frozen" ? "已冻结" : "草稿"} · v{s.version}
    </span>
  );
}
function Classification({ s }: { s: SetSummary }) {
  return (
    <div className="sets-meta">
      {s.purposes.map((p) => (
        <span key={p} className="eval-tag" data-tone="P0">
          {purposeNames[p] ?? p}
        </span>
      ))}
      <small>{[goalNames[s.sampling_goal], ...s.tags].join(" · ")}</small>
    </div>
  );
}
function DifficultyBar({ s }: { s: SetSummary }) {
  const parts = Object.entries(s.difficulty)
    .filter(([, n]) => n > 0)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, n]) => ({ key, n, label: key === "unknown" ? "未知" : key }));
  const title =
    "难度分布 · " + (parts.map(({ label, n }) => label + " " + n + " 条").join("，") || "暂无样本");
  return (
    <div className="sets-difficulty" role="img" aria-label={title} title={title}>
      <div>
        {parts.map(({ key, n }) => (
          <i key={key} data-level={key} style={{ flex: n }} />
        ))}
      </div>
      {parts.map(({ key, label, n }) => (
        <span key={key}>
          <i data-level={key} />
          {label} {n}
        </span>
      ))}
    </div>
  );
}

const methodIcons: Record<string, LucideIcon> = {
  route_intent: Route,
  search_memory: BrainCircuit,
  run_search: SearchCheck,
  run_answer: MessagesSquare,
  manual: ClipboardCheck,
};

function SetCard({ s }: { s: SetSummary }) {
  const Icon = methodIcons[s.method] ?? Layers;
  // 用 UUID 的随机位固定渐变，筛选和刷新时卡片配色保持一致。
  const seed = Number.parseInt(s.setId.slice(0, 8), 16);
  const hue = 130 + (seed % 42);
  const angle = 110 + ((seed >>> 8) % 50);
  return (
    <article
      className="sets-card"
      style={{
        backgroundImage: `linear-gradient(${angle}deg, transparent 28%, hsl(${hue} 54% 97%) 65%, hsl(${hue} 48% 91%))`,
      }}
    >
      <a className="sets-card-link" href={setUrl(s.setId)}>
        <div className="sets-row">
          <h3>{s.name}</h3>
          <Badge s={s} />
        </div>
        <p>{s.description}</p>
        <div className="sets-row sets-total">
          <span>
            <strong>{s.count}</strong> 条样本
          </span>
          <span>
            金标准已确认 {s.confirmed} / {s.count}
          </span>
        </div>
        <DifficultyBar s={s} />
      </a>
      <CardActivity s={s} />
      <Icon className="sets-watermark" aria-hidden="true" strokeWidth={1.35} />
    </article>
  );
}

function CardActivity({ s }: { s: SetSummary }) {
  const id = useId();
  const [visible, show] = useState(false);
  const [failedImage, fail] = useState<string>();
  useEffect(() => {
    if (!visible) return;
    function dismiss(event: KeyboardEvent) {
      if (event.key === "Escape") show(false);
    }
    document.addEventListener("keydown", dismiss);
    return () => document.removeEventListener("keydown", dismiss);
  }, [visible]);
  const created = formatTime(s.createdAt, "Asia/Shanghai");
  const updated = formatTime(s.updatedAt, "Asia/Shanghai");
  const date = new Date(s.updatedAt).toLocaleDateString("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "numeric",
    day: "numeric",
  });
  return (
    <div
      className="sets-activity"
      onPointerEnter={(e) => {
        if (e.pointerType === "mouse") show(true);
      }}
      onPointerLeave={(e) => {
        if (e.pointerType === "mouse") show(false);
      }}
    >
      <button
        type="button"
        aria-label={s.author + "，最近更新于" + date}
        aria-describedby={visible ? id : undefined}
        onFocus={(e) => {
          if (e.currentTarget.matches(":focus-visible")) show(true);
        }}
        onBlur={() => show(false)}
        onClick={(e) => {
          e.currentTarget.focus({ preventScroll: true });
          show(true);
        }}
      >
        <span className="sets-avatar" aria-hidden="true">
          {s.authorAvatarUrl && failedImage !== s.authorAvatarUrl ? (
            <Image
              unoptimized
              src={s.authorAvatarUrl}
              alt=""
              width={28}
              height={28}
              onError={() => fail(s.authorAvatarUrl)}
            />
          ) : (
            (Array.from(s.author.trim())[0] ?? "?")
          )}
        </span>
        <time dateTime={s.updatedAt}>{date}</time>
      </button>
      {visible && (
        <div className="sets-activity-tip" id={id} role="tooltip">
          <strong>{s.author}</strong>
          <span>
            创建时间 <time dateTime={s.createdAt}>{created}</time>
          </span>
          <span>
            最近更新 <time dateTime={s.updatedAt}>{updated}</time>
          </span>
        </div>
      )}
    </div>
  );
}

function Catalog({
  sets,
  client,
  reload,
}: {
  sets: SetSummary[];
  client: SetClient;
  reload: () => void;
}) {
  const [q, search] = useState(""),
    [purpose, choose] = useState(""),
    [goal, target] = useState(""),
    [status, state] = useState(""),
    [level, difficulty] = useState("");
  const [panel, open] = useState("");
  const filtered = sets.filter(
    (s) =>
      (!goal || s.sampling_goal === goal) &&
      (!status || s.status === status) &&
      (!level || s.difficulty[level]) &&
      [s.name, s.author, s.description, ...s.tags, ...s.purposes.map((p) => purposeNames[p])]
        .join(" ")
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );
  const rows = filtered.filter((s) => !purpose || s.purposes.includes(purpose));
  function clear() {
    search("");
    choose("");
    target("");
    state("");
    difficulty("");
  }
  return (
    <>
      <UiPageHeading title="评测集">
        <span className="eval-count" role="status">
          {rows.length} 个
        </span>
        <UiButton variant="quiet" onClick={() => open("quota")}>
          <ChartNoAxesCombined size={17} />
          配额试算
        </UiButton>
        <UiButton onClick={() => open("create")}>
          <Plus size={17} />
          新建评测集
        </UiButton>
      </UiPageHeading>
      <div className="eval-line">
        <SearchBox label="搜索名称、用途、标签或作者" value={q} change={search} />
        <Select
          title="采样目标"
          options={goalNames}
          value={goal}
          change={target}
          empty="全部采样目标"
        />
        <Select
          title="包含的任务难度"
          options={{
            L1: "L1 原子任务",
            L2: "L2 多步任务",
            L3: "L3 复杂分析",
            L4: "L4 长程任务",
            unknown: "未知",
          }}
          value={level}
          change={difficulty}
          empty="全部难度"
        />
        <Select
          title="评测集状态"
          options={{ draft: "草稿", frozen: "已冻结" }}
          value={status}
          change={state}
          empty="全部状态"
        />
        <UiButton variant="quiet" onClick={clear}>
          清空筛选
        </UiButton>
      </div>
      <div className="eval-line sets-purpose" aria-label="按用途筛选">
        {Object.entries({ "": "全部", ...purposeNames }).map(([key, title]) => (
          <UiButton
            key={key}
            aria-pressed={key === purpose}
            variant="quiet"
            onClick={() => choose(key)}
          >
            {title} <small>{filtered.filter((s) => !key || s.purposes.includes(key)).length}</small>
          </UiButton>
        ))}
      </div>
      {!rows.length ? (
        <div className="eval-empty">
          {sets.length ? (
            <>
              <strong>没有符合筛选条件的评测集</strong>
              <UiButton variant="quiet" onClick={clear}>
                清空筛选
              </UiButton>
            </>
          ) : (
            <>
              <strong>还没有评测集</strong>
              <p>从候选样本库选题，建立第一份评测集。</p>
            </>
          )}
        </div>
      ) : (
        <div className="sets-grid">
          {rows.map((s) => (
            <SetCard key={s.setId} s={s} />
          ))}
        </div>
      )}
      {panel === "create" && (
        <SetConfig action="create" client={client} close={() => open("")} reload={reload} />
      )}
      {panel === "quota" && <Quota close={() => open("")} />}
    </>
  );
}

type DetailProps = { s: SetDetail; client: SetClient; reload: () => void; close: () => void };
function Release({
  s,
  client,
  close,
  reload,
  locate,
}: {
  s: SetDetail;
  client: SetClient;
  close: () => void;
  reload: () => void;
  locate: () => void;
}) {
  const [report, set] = useState<SetResult>();
  const write = useSetWrite(client);
  const blocked = Boolean(report?.blockers?.length);
  const next = s.status === "frozen";
  function commit() {
    if (!next && !report) return void write.run({ action: "preflight", ...setTarget(s) }, set);
    void write.run(
      {
        action: next ? "next" : "publish",
        ...setTarget(s),
        ...(!next ? { digest: report?.digest } : {}),
      },
      (result) => {
        const hash = setUrl(result.setId);
        if (location.hash === hash) reload();
        else location.hash = hash;
      },
    );
  }
  return (
    <SetDialog
      title={next ? "新建下一版" : "发布预检"}
      close={close}
      write={write}
      reload={reload}
      controls={
        <UiButton
          busy={write.busy}
          disabled={blocked || (!next && !!report && !report.digest)}
          onClick={commit}
        >
          {write.busy ? "处理中…" : next ? "创建草稿" : report ? "确认发布" : "开始预检"}
        </UiButton>
      }
    >
      <h3>
        {s.name} · v{s.version}
      </h3>
      <p>
        共 {s.count} 条 · 已确认 {s.confirmed} 条 · 验证集 {s.validation} · 测试集 {s.test}
      </p>
      {next ? (
        <p>沿用仍适用的已确认预期，保留当前冻结版。</p>
      ) : (
        <>
          <p className="eval-muted">
            发布后，本版的成员、分组、特征和金标准将锁定。后续修改进入下一版。
          </p>
          {!s.test && <p className="eval-alert">缺独立测试题。本版仅供验证。</p>}
          {s.gaps.map((g, i) => (
            <p key={i}>{g}</p>
          ))}
          {report &&
            (blocked ? (
              <div role="alert">
                <h3>发布前还需处理</h3>
                {s.count > s.confirmed && (
                  <UiButton variant="secondary" onClick={locate}>
                    查看待复核成员
                  </UiButton>
                )}
                <ul>
                  {report.blockers?.map((b, i) => (
                    <li key={i}>{b}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="eval-message" role="status">
                当前版本已通过预检，可确认发布。
              </p>
            ))}
        </>
      )}
    </SetDialog>
  );
}

const states = { review: "待复核", pending: "待作答", returned: "已退回", confirmed: "已确认" };
function reviewState(m: SetMember) {
  if (m.status === "confirmed" || m.status === "returned") return m.status;
  return m.goldAnswer || m.status === "submitted" ? "review" : "pending";
}
const types: Record<string, string> = { plain: "普通回答", evidence: "循证回答" };
const nameOf = (m: SetMember, s: SetDetail) =>
  types[m.answerType ?? ""] ?? methodNames[s.method] ?? s.method;
type Panel =
  "filters" | ConfigAction | "partition" | "release" | { kind: "gold" | "edit"; row: SetMember };
const emptyFilters = {
  q: "",
  partition: "",
  status: "",
  kind: "",
  features: {} as Record<string, string>,
};
function Detail({
  client,
  s,
  reload,
  filters,
  update,
  resumeId,
  resume,
}: {
  client: SetClient;
  s: SetDetail;
  reload: () => void;
  filters: typeof emptyFilters;
  update: (v: typeof emptyFilters) => void;
  resumeId?: string;
  resume: (id: string) => void;
}) {
  const frozen = s.status === "frozen";
  const [panel, open] = useState<Panel | undefined>(() => {
    const row = resumeId && s.members.find((m) => m.memberId === resumeId);
    if (row && !frozen) return { kind: "edit", row };
  });
  const { q, status, kind, features } = filters;
  const counts = {
    validation: s.validation,
    test: s.test,
    unassigned: s.count - s.validation - s.test,
  };
  const groups = Object.entries(counts).filter(([, n]) => n > 0);
  const partition = s.test
    ? (groups.find(([key]) => key === filters.partition)?.[0] ?? groups[0][0])
    : filters.partition;
  const testOnly = !!s.test && partition === "test";
  const groupSize = partition ? counts[partition as keyof typeof counts] : s.members.length;
  const search = (q: string) => update({ ...filters, q });
  const group = (partition: string) => update({ ...filters, partition });
  const state = (status: string) => update({ ...filters, status });
  const type = (kind: string) => update({ ...filters, kind });
  const filter = (features: Record<string, string>) => update({ ...filters, features });
  const rows = s.members.filter(
    (m) =>
      matches(m, q) &&
      (!partition || m.partition === partition) &&
      (!status ||
        (status === "done"
          ? m.annotated
          : status === "open"
            ? !m.annotated
            : status === "unconfirmed"
              ? m.status !== "confirmed"
              : reviewState(m) === status)) &&
      (!kind || kind === nameOf(m, s)) &&
      matchesLabels(m, features),
  );
  const latest = Math.max(...s.versions, s.version);
  const complete = rows.filter((m) => m.status === "confirmed").length;
  const index =
    typeof panel === "object" ? rows.findIndex((m) => m.memberId === panel.row.memberId) : -1;
  const next = index >= 0 ? rows[index + 1] : undefined;
  const close = () => open(undefined);
  const props: DetailProps = { client, s, reload, close };
  const presentTypes = [...new Set(s.members.map((m) => nameOf(m, s)))];
  const filtered = !!(
    q ||
    (!s.test && partition) ||
    status ||
    kind ||
    Object.keys(features).length
  );
  function show(m: SetMember) {
    open({ kind: "edit", row: m });
  }
  return (
    <>
      <a className="sets-back" href="#sets">
        <ArrowLeft size={16} />
        评测集
      </a>
      <UiPageHeading title={s.name}>
        <Badge s={s} />
        <span className="eval-count">{s.count} 条样本</span>
        {s.versions.length > 1 && (
          <Select
            title="查看版本"
            value={String(s.version)}
            options={Object.fromEntries(
              s.versions.map((v) => [v, "v" + v + (v === latest ? " · 当前版" : " · 已冻结")]),
            )}
            change={(v) => {
              location.hash = setUrl(s.setId, false, +v === latest ? undefined : +v);
            }}
          />
        )}
        {testOnly ? null : frozen ? (
          <>
            <UiButton variant="secondary" onClick={() => open("copy")}>
              复制为草稿
            </UiButton>
            {s.version === latest && (
              <UiButton onClick={() => open("release")}>新建下一版</UiButton>
            )}
          </>
        ) : (
          <>
            <UiButton variant="quiet" onClick={() => open("config")}>
              编辑分类
            </UiButton>
            <UiButton variant="secondary" onClick={() => open("partition")}>
              <Split size={16} />
              划分样本
            </UiButton>
            <UiButton onClick={() => open("add")}>
              <Plus size={16} />
              添加样本
            </UiButton>
            <UiButton variant="secondary" onClick={() => open("release")}>
              发布预检
            </UiButton>
          </>
        )}
      </UiPageHeading>

      {!!s.unavailable && (
        <p role="alert" className="eval-error">
          {s.unavailable} 条样本来源不可用。请核对权限或重试。
          <UiButton variant="secondary" onClick={reload}>
            重新加载
          </UiButton>
        </p>
      )}
      {!!s.test && (
        <div role="group" aria-label="样本分组" className="sets-partitions">
          {groups.map(([key, n]) => (
            <UiButton
              key={key}
              variant="quiet"
              aria-pressed={partition === key}
              onClick={() => {
                if (partition !== key) update({ ...emptyFilters, partition: key });
              }}
            >
              {groupNames[key]} {n}
            </UiButton>
          ))}
        </div>
      )}
      {testOnly ? (
        s.testDistribution && <TestOverview stats={s.testDistribution} total={s.test} />
      ) : (
        <>
          <details className="sets-overview" open>
            <summary>
              <strong>样本分布</strong>
              <span>
                {filtered
                  ? "匹配 " + rows.length + " / " + groupSize + " 条"
                  : s.test
                    ? groupNames[partition] + " " + groupSize + " 条"
                    : "验证集 " +
                      s.validation +
                      " · 测试集 " +
                      s.test +
                      " · 待划分 " +
                      (s.count - s.validation - s.test)}
              </span>
            </summary>
            <SetDistribution rows={rows} features={features} change={filter} />
            <details className="sets-info">
              <summary>评测集信息与建设缺口</summary>
              <div>
                <strong>
                  全量样本 {s.count} 条{s.target ? " · 计划 " + s.target + " 条" : ""}
                </strong>
                <p>
                  验证集 {s.validation} · 测试集 {s.test} · 待划分 {s.count - s.validation - s.test}
                </p>
                <p>{s.description}</p>
                <small>
                  {methodNames[s.method] ?? s.method} · {s.author} ·{" "}
                  {formatTime(s.createdAt, "Asia/Shanghai").slice(0, 16)} 创建
                </small>
                <Classification s={s} />
                {!!s.gaps.length && (
                  <>
                    <h3>建设缺口 · {s.gaps.length} 项</h3>
                    <ul>
                      {s.gaps.map((gap, i) => (
                        <li key={i}>{gap}</li>
                      ))}
                    </ul>
                  </>
                )}
              </div>
            </details>
          </details>
          <div className="sets-row sets-list-heading">
            <strong>样本列表</strong>
            <div className="sets-progress" role="status">
              {filtered && (
                <span>
                  匹配 {rows.length} / {groupSize} 条
                </span>
              )}
              <span>
                金标准已确认 {complete} / {rows.length}
              </span>
              <progress max={rows.length || 1} value={complete} aria-label="确认进度" />
            </div>
          </div>
          <div className="eval-line sets-toolbar">
            <SearchBox label="搜索问题、编号或指标" value={q} change={search} />
            {presentTypes.length > 1 && (
              <Select
                title="判定类型"
                options={Object.fromEntries(presentTypes.map((v) => [v, v]))}
                value={kind}
                change={type}
                empty="全部类型"
              />
            )}
            <Select
              title="标注或复核状态"
              options={{ done: "已标注", open: "待标注", ...states, unconfirmed: "全部未确认" }}
              value={status}
              change={state}
              empty="全部状态"
            />
            {!s.test && (
              <Select
                title="样本分组"
                options={Object.fromEntries(
                  Object.entries(groupNames).map(([k, v]) => [
                    k,
                    v + " " + s.members.filter((m) => m.partition === k).length,
                  ]),
                )}
                value={partition}
                change={group}
                empty="全部分组"
              />
            )}
            <UiButton variant="secondary" onClick={() => open("filters")}>
              <SlidersHorizontal size={16} />
              更多筛选
            </UiButton>
            {filtered && (
              <UiButton
                variant="quiet"
                onClick={() => update(s.test ? { ...emptyFilters, partition } : emptyFilters)}
              >
                清空筛选
              </UiButton>
            )}
          </div>
          <ActiveFilters features={features} change={filter} />
          {!rows.length ? (
            <div className="eval-empty">
              <strong>没有符合条件的样本</strong>
              <UiButton
                variant="secondary"
                onClick={() => update(s.test ? { ...emptyFilters, partition } : emptyFilters)}
              >
                查看全部样本
              </UiButton>
            </div>
          ) : (
            <div className="eval-table sets-table" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    {["用户问题", "业务场景", "难度", "金标准", "操作"].map((t) => (
                      <th key={t}>{t}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((m) => (
                    <tr key={m.memberId}>
                      <td>
                        <div className="sets-prompt">{m.question}</div>
                        <small>
                          {m.externalId || m.caseId} · {groupNames[m.partition]} ·{" "}
                          {sourceNames[m.sourceKind]} · 历史 {turnLabel(m.features.history_turns)} ·{" "}
                          {m.annotated ? "已标注" : "待标注"}
                        </small>
                      </td>
                      <td>
                        <div className="sets-scenes">
                          {describe(m, "scenes")
                            .split("、")
                            .map((scene) => (
                              <span
                                key={scene}
                                className="eval-tag"
                                data-tone={scene === "未知" ? undefined : "scene"}
                              >
                                {scene}
                              </span>
                            ))}
                        </div>
                      </td>
                      <td>
                        <span
                          className="eval-tag sets-level"
                          data-level={String(m.features.difficulty ?? "unknown")}
                        >
                          {describe(m, "difficulty")}
                        </span>
                      </td>
                      <td>
                        {m.goldAnswer && (
                          <div className="sets-answer" title={m.goldAnswer}>
                            {m.goldAnswer}
                          </div>
                        )}
                        <small>
                          <span
                            className="eval-tag"
                            data-tone={
                              m.status === "confirmed"
                                ? "A"
                                : m.status === "returned"
                                  ? "D"
                                  : reviewState(m) === "review"
                                    ? "B"
                                    : undefined
                            }
                          >
                            {states[reviewState(m)]}
                          </span>
                          {m.goldSource === "proposal" && " · AI 生成"}
                          {m.goldRevision > 0 &&
                            (!frozen && !m.goldAnswer
                              ? " · 作答后可见"
                              : " · 第 " + m.goldRevision + " 稿")}
                          {m.confidence && " · " + m.confidence}
                        </small>
                      </td>
                      <td>
                        <div className="sets-actions">
                          <UiButton variant="quiet" onClick={() => show(m)}>
                            {frozen ? "查看标注" : m.annotated ? "编辑标注" : "标注"}
                          </UiButton>
                          <UiButton variant="quiet" onClick={() => open({ kind: "gold", row: m })}>
                            {frozen || m.status === "confirmed"
                              ? "查看金标"
                              : reviewState(m) === "pending"
                                ? "独立作答"
                                : "复核"}
                          </UiButton>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {testOnly ? null : panel === "filters" ? (
        <FeatureFilterDialog
          all={s.test ? s.members.filter((m) => m.partition === partition) : s.members}
          features={features}
          close={close}
          change={(v) => {
            filter(v);
            close();
          }}
        />
      ) : panel === "release" ? (
        <Release
          {...props}
          locate={() => {
            close();
            update({ ...emptyFilters, status: "unconfirmed" });
          }}
        />
      ) : panel === "partition" ? (
        <SplitEditor {...props} />
      ) : typeof panel === "object" ? (
        panel.kind === "gold" ? (
          <GoldEditor {...props} row={panel.row} />
        ) : (
          <MemberEdit
            {...props}
            row={panel.row}
            next={next ? () => resume(next.memberId) : undefined}
          />
        )
      ) : panel ? (
        <SetConfig action={panel} initialGroup={partition} {...props} />
      ) : null}
    </>
  );
}

export function Sets({
  client,
  id,
  view,
  version,
}: {
  client: SetClient;
  id?: string;
  view?: string;
  version?: string;
}) {
  const params = new URLSearchParams();
  if (id) params.set("setId", id);
  if (id && view === "gold") params.set("view", "gold");
  if (version) params.set("version", version);
  const [filters, update] = useState(emptyFilters);
  const [resumeId, remember] = useState<string>();
  const { value, error, retry } = useRead<SetResponse>(
    client,
    "sets" + (params.size ? "?" + params : ""),
  );
  if (!value)
    return (
      <>
        <a href="#sets" className="sets-back">
          评测集
        </a>
        <Reading error={error} retry={retry} />
      </>
    );
  if (!id) return <Catalog client={client} sets={value.sets} reload={retry} />;
  const current = value.sets.find((s) => s.setId === id);
  // versions 只列冻结版。历史页仍需能回到当前草稿，复制时校验集合头修订。
  return value.detail && current ? (
    <Detail
      s={{
        ...value.detail,
        versions: [...new Set([current.version, ...value.detail.versions])],
        revision: current.revision,
      }}
      client={client}
      filters={filters}
      update={update}
      resumeId={resumeId}
      resume={(id) => {
        remember(id);
        retry();
      }}
      reload={() => {
        remember(undefined);
        retry();
      }}
    />
  ) : (
    <div className="eval-empty">
      该评测集版本不可用。<a href="#sets">返回评测集</a>
    </div>
  );
}
