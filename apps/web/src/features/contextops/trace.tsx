import { useState } from "react";
import { ExternalLink, ShieldCheck, Search } from "lucide-react";
import {
  Empty,
  Funnel,
  SourceBar,
  label,
  percent,
  Segments,
  stages,
  useData,
  type Api,
  type S,
  type Node,
  type Filters,
} from "./client";
import { Snapshot, SaveCase } from "./actions";

const channels: Record<string, string> = {
  tool_search_activated: "Tool Search 激活",
  always_on: "常驻",
  scene_routed: "场景",
  user_selected: "手动",
};
const reasons: Record<string, string> = {
  scene: "场景",
  role: "身份",
  no_deferred_tools: "无按需工具",
  stage: "阶段",
  budget: "预算",
};
const phases: Record<string, string> = {
  identify: "意图识别",
  work: "工作",
  delivery_only: "交付收口",
  answer_stream: "流式生成",
};
function Assembly({ node }: { node: Node }) {
  const trace = node.toolAssembly;
  if (!trace)
    return node.track === "input" ? (
      <>
        <p>历史运行未记录三通道组装明细，仅展示实际暴露工具列表。</p>
        <p>{node.exposed_tools?.join(" · ")}</p>
      </>
    ) : null;
  const num = (n: number) => n.toLocaleString("zh-CN");
  return (
    <details style={{ overflowWrap: "anywhere", color: "var(--ink)" }}>
      <summary>
        工具组装决策 · 授权池 {trace.authorized_count} → 本步装载 {trace.exposed_count} · 未挂载池{" "}
        {trace.deferred_count} · 规则裁剪 {trace.excluded_count} · {num(trace.declaration_tokens)}{" "}
        tok
      </summary>
      <p>
        声明大小 {num(trace.declaration_bytes)} B
        {node.tokens
          ? " · 占输入 " + ((100 * trace.declaration_tokens) / node.tokens).toFixed(1) + "%"
          : ""}
      </p>
      {trace.tool_search_active && (
        <p>
          Tool Search · {trace.tool_search_mode} · 已激活 {trace.activated_deferred_count}/
          {trace.deferred_universe_count} · 声明节省 {trace.saved_declaration_tokens}/
          {trace.full_declaration_tokens} tok（{((trace.token_saving_ratio ?? 0) * 100).toFixed(1)}
          %） · 前缀 <code>{trace.prefix_digest?.slice(0, 16)}</code>
        </p>
      )}
      {!trace.exposed.length && (
        <p>本阶段不暴露工具（阶段策略：{phases[node.phase ?? ""] ?? node.phase}）</p>
      )}
      {trace.exposed.map((t) => (
        <p key={t.name}>
          {channels[t.channel]} {t.label} · {t.pack}
        </p>
      ))}
      {trace.deferred.length > 0 && <p>未挂载 · {trace.deferred.join("、")}</p>}
      {trace.excluded
        .filter((t) => Object.hasOwn(reasons, t.reason))
        .map((t) => (
          <p key={t.name}>
            {t.name} · {reasons[t.reason]}裁剪
          </p>
        ))}
      {trace.permission_filtered_count > 0 && (
        <p>权限与连接过滤：{trace.permission_filtered_count} 项（不展示未授权能力名称）</p>
      )}
    </details>
  );
}

const tracks = { input: "输入", model: "模型", tool: "工具" };
const tabs = ["概述", "决策与安全", "原始内容(脱敏)", "来源与血缘"];
const bad = (n: Node) =>
  n.blocked > 0 ||
  !["completed", "compiled", "ok", "running", "pending", "waiting"].includes(n.status);
function Waterfall({
  nodes,
  active,
  select,
  stage,
  setStage,
}: {
  nodes: Node[];
  active?: Node;
  select: (n: Node) => void;
  stage: string;
  setStage: (s: string) => void;
}) {
  const [mode, view] = useState("通用三轨瀑布"),
    [scale, axis] = useState("时长");
  const business = mode === "业务阶段分段";
  // 通用视角按真实起点定位，业务视角按阶段分段并保留段内的相对时序。
  const bands = business ? Object.keys(stages) : ["all"];
  return (
    <>
      <div className="cx-row">
        <Segments
          items={["通用三轨瀑布", "业务阶段分段"]}
          value={mode}
          onChange={(s) => {
            view(s);
            setStage("");
          }}
        />
        <Segments items={["时长", "轮次", "Token"]} value={scale} onChange={axis} />
      </div>
      <div className="cx-overflow">
        <div className="cx-chart">
          <div className="cx-scale">
            <small>{scale}</small>
            {Object.values(tracks).map((t) => (
              <span key={t}>{t}</span>
            ))}
          </div>
          {bands.map((b) => {
            const part = nodes.filter((n) => !business || n.stage === b);
            const start = Math.min(...part.map((n) => n.start_ms), Infinity);
            const end = Math.max(...part.map((n) => n.start_ms + n.duration_ms), 0);
            const span = Math.max(1, end - start);
            const tokens = part.reduce((sum, n) => sum + (n.tokens ?? 0), 0);
            const turns = Array.from(new Set(part.map((n) => n.turn)));
            const width = (n: Node) =>
              scale === "时长"
                ? n.duration_ms / span
                : scale === "轮次"
                  ? 1 / turns.length
                  : (n.tokens ?? 0) / Math.max(1, tokens);
            const position = (n: Node) =>
              scale === "时长"
                ? (n.start_ms - start) / span
                : scale === "轮次"
                  ? turns.indexOf(n.turn) / turns.length
                  : part.slice(0, part.indexOf(n)).reduce((a, x) => a + width(x), 0);
            return (
              <div className="cx-band" data-focused={stage === b} key={b}>
                {business ? (
                  <button aria-pressed={stage === b} onClick={() => setStage(stage === b ? "" : b)}>
                    {label(b)} · {part.length}
                  </button>
                ) : (
                  <div className="cx-row">
                    <span>0</span>
                    <span>
                      {scale === "时长"
                        ? span + " ms"
                        : scale === "轮次"
                          ? turns.length + " 轮"
                          : tokens + " Token"}
                    </span>
                  </div>
                )}
                {Object.keys(tracks).map((t) => (
                  <div key={t} className="cx-lane">
                    {part
                      .filter((n) => n.track === t)
                      .map((n) => (
                        <button
                          key={n.step_id}
                          title={label(n.label) + " · " + n.duration_ms + " ms"}
                          aria-label={label(n.label) + " 第 " + n.turn + " 轮"}
                          data-track={n.track}
                          data-bad={bad(n)}
                          data-active={active === n}
                          onClick={() => select(n)}
                          style={{
                            left: Math.min(98, position(n) * 100) + "%",
                            width: Math.max(0, width(n) * 100) + "%",
                          }}
                        />
                      ))}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </div>
    </>
  );
}

function Journey({
  initialStep,
  flow,
  admin,
  api,
  saved,
}: {
  initialStep?: string;
  flow: S["ContextFlow"];
  admin: boolean;
  api: Api;
  saved: () => void;
}) {
  const { run, nodes, langfuse_url: url } = flow;
  const [stage, setStage] = useState(""),
    [term, search] = useState(""),
    [selected, choose] = useState<Node | undefined>(
      nodes.find((n) => n.step_id === initialStep && n.track === "input"),
    ),
    [tab, detail] = useState(tabs[0]),
    [dialog, open] = useState("");
  const visible = nodes.filter(
    (n) =>
      (!stage || stage === n.stage) &&
      (label(n.label) + n.label + label(n.stage) + n.status)
        .toLowerCase()
        .includes(term.trim().toLowerCase()),
  );
  const focus =
    selected && visible.includes(selected)
      ? selected
      : (visible.find((n) => n.track === "input") ?? visible[0]);
  const context = nodes.find((n) => n.track === "input" && n.step_id === focus?.step_id);
  const input =
    context ??
    nodes.findLast((n) => n.track === "input" && (!focus || n.start_ms <= focus.start_ms));
  const select = (n: Node) => {
    choose(n);
    if (stage && stage !== n.stage) setStage("");
    search("");
  };
  return (
    <>
      <div className="cx-row">
        <strong>
          Run {run.run_id.slice(0, 8)} · {label(run.status)}
        </strong>
        <span>
          {run.step_count} 节点 · {run.duration_ms} ms · {run.policy_digest ? run.tokens : "—"}{" "}
          Token 上界
        </span>
        {url ? (
          <a href={url} target="_blank" rel="noreferrer">
            在 Langfuse 中查看 <ExternalLink size={13} />
          </a>
        ) : (
          <button disabled title="未启用本地 Langfuse 导出">
            在 Langfuse 中查看 ↗
          </button>
        )}
      </div>
      {!url && <small>未启用本地 Langfuse 导出</small>}
      {!run.policy_digest && <p>此运行暂无上下文摘要，仅展示基础步骤。</p>}
      <Waterfall nodes={nodes} active={focus} select={select} stage={stage} setStage={setStage} />
      {stage && <button onClick={() => setStage("")}>取消阶段筛选 · {label(stage)} ×</button>}
      {input && (
        <>
          <h4>上下文漏斗 · 第 {input.turn} 轮</h4>
          <Funnel data={input.funnel} />
          <SourceBar values={input.sources} />
        </>
      )}
      <div className="cx-detail">
        <section>
          <label className="cx-search">
            <Search size={15} />
            <input
              placeholder="搜索节点、阶段或状态"
              value={term}
              onChange={(e) => search(e.target.value)}
            />
          </label>
          <div className="cx-node-list">
            {visible.map((n) => (
              <button
                key={n.track + n.step_id}
                className="cx-node"
                data-active={focus === n}
                data-bad={bad(n)}
                onClick={() => choose(n)}
              >
                <i data-track={n.track} />
                <span>
                  {label(n.label)}
                  {n.toolAssembly && (
                    <small>
                      工具 {n.toolAssembly.exposed_count}/{n.toolAssembly.authorized_count}
                    </small>
                  )}
                  <small>
                    {tracks[n.track]} · 第 {n.turn} 轮 · {label(n.status)}
                  </small>
                </span>
                <span>
                  {n.duration_ms} ms
                  <small>
                    {n.tokens != null && run.tokens ? percent(n.tokens / run.tokens) : "—"}
                  </small>
                </span>
              </button>
            ))}
            {!visible.length && <Empty />}
          </div>
        </section>
        {focus && (
          <section>
            <Segments items={tabs} value={tab} onChange={detail} />
            {tab === tabs[0] && (
              <>
                <h3>{label(focus.label)}</h3>
                <p>
                  {label(focus.stage)} · {focus.duration_ms} ms · {label(focus.status)}
                </p>
                <p>
                  Token 上界 {focus.tokens ?? "—"}　安全拦截 {focus.blocked}　脱敏 {focus.redacted}
                </p>
                {!focus.skillTrace && focus.track === "input" && (
                  <small>未启用渐进式技能记录</small>
                )}
                {focus.skillTrace && (
                  <details className="cx-skills">
                    <summary>技能装配与渐进加载</summary>
                    <p>
                      代次 g{focus.skillTrace.generation} · {focus.skillTrace.triggerMode} ·{" "}
                      {focus.skillTrace.source}
                    </p>
                    <p>
                      候选 {focus.skillTrace.eligible.join("、") || "无"} · 激活{" "}
                      {focus.skillTrace.active.join("、") || "无"}
                    </p>
                    {Object.entries(focus.skillTrace.excluded).map(([id, reason]) => (
                      <p key={id}>
                        已过滤 {id} · {reason}
                      </p>
                    ))}
                    <p>参考手册 {focus.skillTrace.readRefs.join("、") || "无"}</p>
                    <p>联动工具 {focus.skillTrace.unlockedTools.join("、") || "无"}</p>
                    {focus.skillTrace.layerTokens.map((n, i) => (
                      <small key={i}>
                        L{i + 1} · {n} Token / {focus.skillTrace?.layerBytes[i]} 字节　
                      </small>
                    ))}
                    <p>
                      {focus.skillTrace.completionRetried ? "已补证" : "未补证"} ·{" "}
                      {focus.skillTrace.completion || "核验待执行"} · 产物{" "}
                      {focus.skillTrace.artifacts} 份
                    </p>
                  </details>
                )}
                <Assembly key={focus.step_id} node={focus} />
                <small>Step {focus.step_id}</small>
              </>
            )}
            {tab === tabs[1] && (
              <>
                {input?.decisions.map((d) => (
                  <div key={d.item_id} className="cx-decision" data-bad={d.blocked}>
                    <strong>
                      #{d.item_id} {label(d.kind)}
                    </strong>
                    <span>{d.trust}</span>
                    <span>
                      {d.kept ? "进窗" : "排除"} · {d.reason} · {d.byte_bound} B
                    </span>
                  </div>
                )) ?? "此步无装配决策"}
              </>
            )}
            {tab === tabs[2] && <p>仅在实时复核来源权限并记录审计后展示脱敏材料。</p>}
            {tab === tabs[3] && (
              <>
                <p>Policy {run.policy_digest || "—"}</p>
                <p>Prompt {input?.prompt_generation ?? "—"}</p>
                <p>语义版本 {input?.semantic_version ?? "—"}</p>
                <small>Trace {run.trace_id ?? "—"}</small>
                {input && <SourceBar values={input.sources} />}
              </>
            )}
            {input?.snapshot_ref && (
              <>
                <small>关联装配 · 第 {input.turn} 轮</small>
                <div className="cx-row">
                  <button onClick={() => open("snapshot")}>
                    <ShieldCheck size={14} /> 鉴权查看快照
                  </button>
                  {admin && (
                    <button className="cx-primary" onClick={() => open("save")}>
                      沉淀 Badcase
                    </button>
                  )}
                </div>
                {dialog === "snapshot" && (
                  <Snapshot api={api} reference={input.snapshot_ref} close={() => open("")} />
                )}
                {dialog === "save" && (
                  <SaveCase
                    api={api}
                    run={run}
                    step={input.step_id}
                    close={() => open("")}
                    saved={saved}
                  />
                )}
              </>
            )}
          </section>
        )}
      </div>
    </>
  );
}

export function Trace({
  api,
  filters,
  admin,
  initial,
  initialStep,
  saved,
}: {
  api: Api;
  filters: Filters;
  admin: boolean;
  initial: string;
  initialStep?: string;
  saved: () => void;
}) {
  const [session, setSession] = useState(""),
    [picked, setRun] = useState(initial),
    [offset, page] = useState(0);
  const list = useData<S["ContextRuns"]>(api, "runs", { ...filters, cursor: String(offset) });
  const runs = (list.data?.runs ?? []).filter((r) => !session || session === r.session_id);
  const id = picked || runs[0]?.run_id;
  const { data, error } = useData<S["ContextFlow"]>(api, id ? "runs/" + id + "/flow" : "");
  return (
    <div className="cx-panel">
      <div className="cx-row">
        <label>
          会话{" "}
          <select
            value={session}
            onChange={(e) => {
              setSession(e.target.value);
              setRun("");
            }}
          >
            <option value="">全部会话</option>
            {Array.from(new Map(list.data?.runs.map((r) => [r.session_id, r.session_title]))).map(
              ([key, v]) => (
                <option key={key} value={key}>
                  {v}
                </option>
              ),
            )}
          </select>
        </label>
        <label>
          Run{" "}
          <select value={id ?? ""} onChange={(e) => setRun(e.target.value)}>
            {picked && !runs.some((r) => r.run_id === picked) && <option>{picked}</option>}
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.run_id.slice(0, 8)} · {r.scene_id} · {label(r.status)}
              </option>
            ))}
          </select>
        </label>
        {offset > 0 && (
          <button
            onClick={() => {
              page(offset - 50);
              setRun("");
              setSession("");
            }}
          >
            上一页
          </button>
        )}
        {list.data?.next_cursor && (
          <button
            onClick={() => {
              page(offset + 50);
              setRun("");
              setSession("");
            }}
          >
            下一页
          </button>
        )}
      </div>
      {data ? (
        <Journey
          initialStep={initialStep}
          key={data.run.run_id}
          flow={data}
          admin={admin}
          api={api}
          saved={saved}
        />
      ) : (
        <Empty error={error || list.error} loading={!!id || !list.data} />
      )}
    </div>
  );
}
