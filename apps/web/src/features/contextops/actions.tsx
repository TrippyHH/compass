import { useState } from "react";
import { Modal } from "@/components/ui/dialog";
import {
  Empty,
  errorText,
  Funnel,
  label,
  useData,
  type Api,
  type S,
  type Filters,
  type Run,
} from "./client";

type DialogProps = { api: Api; close: () => void };
const categories: Filters = {
  ranking_cutoff: "排序截断",
  compression_loss: "压缩失真",
  source_data: "数据源",
  semantic: "语义口径",
  retrieval: "检索召回",
  security_false_positive: "安全误拦",
  model_reasoning: "模型推理",
};
const options = Object.entries(categories).map(([k, v]) => (
  <option key={k} value={k}>
    {v}
  </option>
));

export function Snapshot({ api, reference, close }: DialogProps & { reference: string }) {
  const { data, error } = useData<S["ContextSnapshotView"]>(api, "snapshots/" + reference);
  return (
    <Modal open wide title="加密快照 · 脱敏内容" onClose={close}>
      {data ? (
        <div className="cx">
          <p>本次查看已记入安全审计</p>
          <p>
            {data.data_classification} · {data.min_trust_level} · {data.source_count} 项来源约束
          </p>
          <small>SHA-256 {data.content_sha256}</small>
          <pre>{JSON.stringify(data.payload, null, 2)}</pre>
        </div>
      ) : (
        <Empty loading error={error} />
      )}
    </Modal>
  );
}

export function SaveCase({
  api,
  run,
  step,
  close,
  saved,
}: DialogProps & { run: Run; step: string; saved: () => void }) {
  const [error, fail] = useState(""),
    [busy, wait] = useState(false);
  return (
    <Modal open title="沉淀 Badcase" onClose={close} busy={busy}>
      <form
        className="cx cx-form"
        onSubmit={async (e) => {
          e.preventDefault();
          wait(true);
          fail("");
          try {
            const values = Object.fromEntries(new FormData(e.currentTarget));
            await api("badcases", {}, { run_id: run.run_id, step_id: step, ...values });
            close();
            saved();
          } catch (e) {
            fail(errorText(e));
            wait(false);
          }
        }}
      >
        <label>
          样本标题
          <input
            required
            name="title"
            maxLength={160}
            defaultValue={run.scene_id + " · " + run.run_id.slice(0, 8)}
          />
        </label>
        <label>
          根因分类<select name="root_cause_category">{options}</select>
        </label>
        <label>
          排查记录
          <textarea
            maxLength={1000}
            name="note"
            placeholder="仅记录问题现象，请勿填写业务原文或凭据"
          />
        </label>
        <small>冻结当前候选和策略版本，保存前重新校验快照权限。</small>
        {error && <p role="alert">{error}</p>}
        <button disabled={busy} className="cx-primary">
          保存样本
        </button>
      </form>
    </Modal>
  );
}

function Replay({ api, sample, close }: DialogProps & { sample: S["ContextBadcaseView"] }) {
  const [result, show] = useState<S["ContextReplayComparison"]>(),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  return (
    <Modal open wide placement="right" onClose={close} title="Context-only Replay">
      <form
        className="cx cx-form"
        onSubmit={async (e) => {
          e.preventDefault();
          wait(true);
          show(undefined);
          fail("");
          const values = new FormData(e.currentTarget);
          const override: Record<string, boolean | number> = {};
          for (const [k, v] of values)
            if (v !== "") override[k] = k === "protect_dictionary" ? true : Number(v);
          try {
            show(
              await api<S["ContextReplayComparison"]>(
                "badcases/" + sample.id + "/replay",
                {},
                { override },
              ),
            );
          } catch (e) {
            fail(errorText(e));
          } finally {
            wait(false);
          }
        }}
      >
        <h3>{sample.title}</h3>
        <small>
          Policy {sample.policy_digest} · Prompt {sample.prompt_generation} · 语义版本{" "}
          {sample.semantic_version ?? "—"}
        </small>
        <p>使用已冻结的候选材料，不调用模型或外部工具。留空复现原策略。</p>
        <div className="cx-split">
          <label>
            输入预算
            <input
              name="max_input_tokens"
              type="number"
              min="1"
              max="2000000"
              placeholder="Token 上界"
            />
          </label>
          <label>
            压缩阈值
            <input
              name="compaction_threshold"
              type="number"
              min="0.01"
              max="1"
              step="0.01"
              placeholder="0.01 – 1"
            />
          </label>
          <label>
            观察条目上限
            <input
              name="max_observation_items"
              type="number"
              min="0"
              max="512"
              placeholder="0 – 512"
            />
          </label>
          <label>
            <input type="checkbox" name="protect_dictionary" /> 优先保留指标口径
          </label>
        </div>
        <button disabled={busy} className="cx-primary">
          执行局部回放
        </button>
        {error && <p role="alert">{error}</p>}
        {result && (
          <>
            <div className="cx-split">
              {[result.baseline, result.candidate].map((item, i) => (
                <div key={i}>
                  <h4>{i ? "候选策略" : "基准策略"}</h4>
                  <Funnel data={item.funnel} />
                  <p>Token 上界 {item.tokens}</p>
                  <p>
                    关键口径{" "}
                    {item.critical_retained == null
                      ? "未涉及"
                      : item.critical_retained
                        ? "保留"
                        : "丢失"}
                  </p>
                  <p>安全拦截 {item.security_blocked}</p>
                </div>
              ))}
            </div>
            <p>
              Token 差值 {result.tokens_delta}　新增 {result.added.join("、") || "—"}　丢弃{" "}
              {result.dropped.join("、") || "—"}
            </p>
          </>
        )}
      </form>
    </Modal>
  );
}

export function Samples({ api, filters }: { api: Api; filters: Filters }) {
  const [category, pick] = useState(""),
    [sample, open] = useState<S["ContextBadcaseView"]>();
  const { data, error } = useData<S["ContextBadcases"]>(api, "badcases", {
    ...filters,
    root_cause_category: category,
  });
  return (
    <section className="cx-panel">
      <div className="cx-row">
        <h3>脱敏样本库</h3>
        <select aria-label="根因筛选" value={category} onChange={(e) => pick(e.target.value)}>
          <option value="">全部根因</option>
          {options}
        </select>
      </div>
      {data?.badcases.length ? (
        data.badcases.map((v) => (
          <div key={v.id} className="cx-line">
            <strong>{v.title}</strong>
            <span>{categories[v.root_cause_category]}</span>
            <span>{v.scene_id}</span>
            <small>
              Prompt {v.prompt_generation} · {v.policy_digest.slice(0, 8)}
            </small>
            <button onClick={() => open(v)}>局部回放</button>
          </div>
        ))
      ) : (
        <Empty loading={!data} error={error} />
      )}
      {sample && <Replay api={api} sample={sample} close={() => open(undefined)} />}
    </section>
  );
}

export function Security({ api, filters }: { api: Api; filters: Filters }) {
  const [type, pick] = useState(""),
    [action, filter] = useState(""),
    [result, set] = useState<S["ContextChecks"]>(),
    [message, fail] = useState(""),
    [offset, page] = useState(0);
  const { data, error } = useData<S["ContextEvents"]>(api, "security/events", {
    ...filters,
    event_type: type,
    action,
    cursor: String(offset),
  });
  return (
    <section className="cx-panel">
      <div className="cx-row">
        <h3>上下文安全自检</h3>
        <button
          className="cx-primary"
          onClick={async () => {
            try {
              set(await api<S["ContextChecks"]>("security/check", {}, {}));
              fail("");
            } catch (e) {
              fail(errorText(e));
            }
          }}
        >
          运行安全自检
        </button>
      </div>
      <div className="cx-legend">
        {["租户隔离", "间接注入", "敏感字段", "来源继承"].map((k) => (
          <span key={k}>
            {k} · {result ? (result.results[k] ? "通过" : "未通过") : "待检"}
          </span>
        ))}
      </div>
      {message && <p role="alert">{message}</p>}
      <div className="cx-row">
        <h3>审计事件</h3>
        <select
          aria-label="事件类型"
          value={type}
          onChange={(e) => {
            pick(e.target.value);
            page(0);
          }}
        >
          <option value="">全部类型</option>
          {[
            "tenant_mismatch_rejected",
            "injection_blocked",
            "injection_stripped",
            "pii_redacted",
            "trust_downgraded",
            "snapshot_viewed",
            "snapshot_denied",
            "mcp_queried",
          ].map((k) => (
            <option value={k} key={k}>
              {label(k)}
            </option>
          ))}
        </select>
        <select
          aria-label="安全动作"
          value={action}
          onChange={(e) => {
            filter(e.target.value);
            page(0);
          }}
        >
          <option value="">全部动作</option>
          {["block", "deny", "strip", "redact", "isolate", "allow_audit"].map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </div>
      {data?.events.length ? (
        data.events.map((v, i) => (
          <div className="cx-line" key={i}>
            <small>{new Date(v.created_at).toLocaleString("zh-CN")}</small>
            <strong>{label(v.event_type)}</strong>
            <span>
              {v.rule_code} × {v.hit_count}
            </span>
            <span>{v.action}</span>
            <small>{v.actor_id?.slice(0, 8)}</small>
          </div>
        ))
      ) : (
        <Empty loading={!data} error={error} />
      )}
      {offset > 0 && <button onClick={() => page(offset - 50)}>上一页</button>}
      {data?.next_cursor && <button onClick={() => page(offset + 50)}>下一页</button>}
    </section>
  );
}

export function Mcp({ api, close }: DialogProps) {
  const [name, pick] = useState("contextops_list_runs"),
    [result, set] = useState(""),
    [token, save] = useState("");
  return (
    <Modal open placement="right" title="只读 MCP 试跑" onClose={close}>
      <form
        className="cx cx-form"
        onSubmit={async (e) => {
          e.preventDefault();
          const args = new FormData(e.currentTarget);
          try {
            const v = await api<S["ContextRpcReply"]>(
              "mcp",
              {},
              {
                jsonrpc: "2.0",
                id: 1,
                method: "tools/call",
                params: { name, arguments: Object.fromEntries(args) },
              },
            );
            set(JSON.stringify(v.result?.structuredContent ?? v.error, null, 2));
          } catch (e) {
            set(errorText(e));
          }
        }}
      >
        <p>仅开放当前工作区的 4 个查询工具，每次调用都会记录审计。</p>
        <select
          aria-label="只读工具"
          value={name}
          onChange={(e) => {
            pick(e.target.value);
            set("");
          }}
        >
          {["list_runs", "get_run_flow", "get_stats", "list_badcases"].map((k) => (
            <option key={k}>{"contextops_" + k}</option>
          ))}
        </select>
        {name.endsWith("flow") && <input required name="run_id" placeholder="Run ID" />}
        <button className="cx-primary">试跑工具</button>
        {result && <pre>{result}</pre>}
        <small>外部客户端使用 Agent 的 /v1/contextops/mcp。令牌有效期 1 小时，仅在此处显示。</small>
        <button
          type="button"
          onClick={async () => {
            try {
              save((await api<S["ContextMcpToken"]>("mcp/token", {}, {})).token);
            } catch (e) {
              set(errorText(e));
            }
          }}
        >
          签发只读令牌
        </button>
        {token && <textarea readOnly aria-label="只读令牌" value={token} />}
      </form>
    </Modal>
  );
}
