"use client";
import { useState, type FormEvent } from "react";
import type { Detail, Listing } from "@/contracts/memory-ops";
import { kinds } from "@/features/memory";
import { type Client, useRead, useWrite, Dialog, Pending, Pick, time, notice } from "./shared";
const scopes = { user: "个人", workspace: "工作区共享" };
const src = {
  manual_ui: "手动添加",
  explicit: "对话交代",
  implicit_run: "对话提炼",
  implicit_goal: "目标提炼",
};
const states = {
  active: "生效",
  conflict: "冲突",
  expired: "已到期",
  superseded: "已替代",
  all: "全部",
};
type Asset = Listing["items"][number];
function Editor({ c, item, close }: { c: Client; item?: Asset; close: () => void }) {
  const { save, busy, error } = useWrite(c);
  const [kind, choose] = useState<string>(item?.memory_type ?? "decision_trace");
  const [scope, share] = useState(item?.scope_level ?? "user");
  const mid = ["business_exception", "action_tracking"].includes(kind);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const days = Number(form.get("days"));
    const common = {
      content: form.get("text"),
      memory_type: kind,
      entity_tags: String(form.get("tags"))
        .split(/[,，]/)
        .map((t) => t.trim())
        .filter(Boolean),
    };
    const result = item
      ? await save(
          "items/" + item.id,
          {
            ...common,
            ...(mid
              ? {
                  valid_to: new Date(Date.now() + days * 86400000).toISOString(),
                  reactivate: item.status === "expired",
                }
              : { valid_to: null }),
          },
          "PATCH",
        )
      : await save("items", {
          ...common,
          scope_level: scope,
          ...(mid ? { valid_days: days } : {}),
        });
    if (result) close();
  }
  return (
    <Dialog title={item ? "编辑记忆" : "新增记忆"} close={close}>
      <form onSubmit={submit}>
        <label>
          归属
          <select
            disabled={!!item}
            value={scope}
            onChange={(e) => {
              share(e.target.value as Asset["scope_level"]);
              if (kind === "user_preference") choose("decision_trace");
            }}
          >
            {Object.entries(scopes).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          类型
          <Pick
            label="记忆类型"
            value={kind}
            change={choose}
            options={Object.fromEntries(
              Object.entries(kinds).filter(([k]) => scope === "user" || k !== "user_preference"),
            )}
          />
        </label>
        <label>
          正文
          <textarea name="text" maxLength={500} required rows={4} defaultValue={item?.content} />
        </label>
        <label>
          实体标签
          <input
            name="tags"
            defaultValue={item?.entity_tags.join("，")}
            placeholder="以逗号分隔，最多 8 个"
          />
        </label>
        {mid && (
          <label>
            从现在起有效天数
            <input name="days" required type="number" min={1} max={3650} />
          </label>
        )}
        {error && <p role="alert">{error}</p>}
        <footer>
          <button type="button" onClick={close}>
            取消
          </button>
          <button disabled={busy} className="mo-primary">
            {busy ? "保存中…" : "保存记忆"}
          </button>
        </footer>
      </form>
    </Dialog>
  );
}
function Drawer({
  c,
  id,
  close,
  edit,
  report,
}: {
  c: Client;
  id: string;
  close: () => void;
  edit: (v: Asset) => void;
  report: (t: string) => void;
}) {
  const { value: data, message } = useRead<Detail>(c, "items/" + id);
  const write = useWrite(c);
  const [purge, ask] = useState(false);
  const [key] = useState(() => crypto.randomUUID());
  const item = data?.item,
    batch = data?.consolidation_run;
  return (
    <Dialog title={purge ? "确认删除" : "记忆详情"} close={close}>
      {!item || !data ? (
        <Pending message={message} retry={c.refresh} />
      ) : purge ? (
        <>
          <p>{item.content}</p>
          <p className="mo-warn">{notice}</p>
          <footer>
            <button onClick={() => ask(false)}>取消</button>
            <button
              disabled={write.busy}
              className="mo-danger"
              onClick={async () => {
                const receipt = await write.save<{
                  receipt_code: string;
                  scrubbed_memory_ids: string[];
                }>("items/" + id + "/purge", { idempotency_key: key, reason: "管理员确认遗忘" });
                if (receipt) {
                  report(
                    "已清零 " +
                      receipt.scrubbed_memory_ids.length +
                      " 条，删除回执 " +
                      receipt.receipt_code,
                  );
                  close();
                }
              }}
            >
              确认删除
            </button>
          </footer>
        </>
      ) : (
        <>
          <h3>
            {kinds[item.memory_type]} · 版本 {item.version}
          </h3>
          <p>{item.content}</p>
          <p>
            {scopes[item.scope_level]} · {src[item.source_type]} ·{" "}
            {item.embedded ? "向量就绪" : "待补向量"}
          </p>
          <small>
            更新时间 {time(item.updated_at)}
            <br />
            有效至 {time(item.valid_to)}
            <br />
            标签 {item.entity_tags.join("、") || "无"}
            <br />
            最近命中 {time(item.last_hit_at)}
          </small>
          {item.source_run_id && (
            <p>
              <a href={c.href("trace") + "?run=" + encodeURIComponent(item.source_run_id)}>
                回放来源任务
              </a>
            </p>
          )}
          {data.lineage.map((r) => (
            <p key={r.id}>
              版本 {r.version} · {r.content}
            </p>
          ))}
          {batch && (
            <div>
              <p>整合来源 {batch.source_memory_ids.length} 条</p>
              <button
                disabled={write.busy || batch.status === "rolled_back"}
                onClick={async () => {
                  if (
                    await write.save("consolidations/" + batch.id + "/rollback", {
                      reason: "核对后恢复来源",
                    })
                  ) {
                    report("已恢复来源记忆");
                    close();
                  }
                }}
              >
                回滚整合
              </button>
            </div>
          )}
          <footer>
            <button className="mo-danger" onClick={() => ask(true)}>
              删除
            </button>
            {(item.status !== "superseded" || batch?.status === "applied") && (
              <button className="mo-primary" onClick={() => edit(item)}>
                编辑
              </button>
            )}
          </footer>
        </>
      )}
      {write.error && <p role="alert">{write.error}</p>}
    </Dialog>
  );
}
export function Assets({ c, filter, reset }: { c: Client; filter: string; reset: () => void }) {
  return <AssetList key={filter} c={c} filter={filter} reset={reset} />;
}
function AssetList({ c, filter, reset }: { c: Client; filter: string; reset: () => void }) {
  const [q, update] = useState<Record<string, string>>({
    status: "active",
    ...(filter ? { [filter in kinds ? "memory_type" : "tier"]: filter } : {}),
  });
  const [cursor, turn] = useState(0),
    [drawer, open] = useState(""),
    [editing, edit] = useState<{ item?: Asset }>(),
    [info, report] = useState("");
  const params = new URLSearchParams({ ...q, cursor: String(cursor), limit: "10" });
  const { value: data, message } = useRead<Listing>(c, "items?" + params);
  function change(k: string, v: string) {
    const next = { ...q };
    if (v) next[k] = v;
    else delete next[k];
    update(next);
    turn(0);
  }
  return (
    <section id="mo-assets" className="mo-panel">
      <header>
        <h2>记忆资产明细</h2>
        <button className="mo-primary" onClick={() => edit({})}>
          新增记忆
        </button>
      </header>
      <div className="mo-row">
        {Object.entries(states).map(([k, v]) => (
          <button key={k} aria-pressed={q.status === k} onClick={() => change("status", k)}>
            {v} {data?.status_counts[k]}
          </button>
        ))}
        <button
          aria-pressed={!!q.dormant}
          onClick={() => change("dormant", q.dormant ? "" : "true")}
        >
          30 天未命中 {data?.dormant_count}
        </button>
      </div>
      <div className="mo-row">
        <input
          type="search"
          placeholder="搜索正文"
          aria-label="搜索正文"
          value={q.q ?? ""}
          onChange={(e) => change("q", e.target.value)}
        />
        {(
          [
            ["tier", "全部层级", { long_term: "长期", mid_term: "中期" }],
            ["memory_type", "全部类型", kinds],
            ["scope_level", "全部归属", scopes],
            ["source_type", "全部来源", src],
          ] as const
        ).map(([k, t, options]) => (
          <Pick
            key={k}
            label={t}
            value={q[k] ?? ""}
            options={options}
            change={(v) => change(k, v)}
            all={t}
          />
        ))}
        <Pick
          label="排序"
          value={q.sort ?? "recorded"}
          change={(v) => change("sort", v)}
          options={{ recorded: "最近入库", hits: "命中次数", confidence: "置信度" }}
        />
        <button
          onClick={() => {
            reset();
            update({ status: "active" });
            turn(0);
          }}
        >
          清除筛选
        </button>
      </div>
      {info && <p role="status">{info}</p>}
      {!data ? (
        <Pending message={message} retry={c.refresh} />
      ) : !data.items.length ? (
        <p>没有符合条件的记忆。</p>
      ) : (
        <div className="mo-scroll">
          <table>
            <thead>
              <tr>
                {["记忆内容", "归属", "类型", "命中", "版本", "操作"].map((t) => (
                  <th key={t}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.items.map((r) => (
                <tr key={r.id}>
                  <td>
                    <button className="mo-link" onClick={() => open(r.id)}>
                      {r.content}
                    </button>
                  </td>
                  <td>{scopes[r.scope_level]}</td>
                  <td>{kinds[r.memory_type]}</td>
                  <td>{r.hit_count}</td>
                  <td>{r.version}</td>
                  <td>
                    <button onClick={() => open(r.id)}>详情</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <footer>
        <button disabled={!cursor} onClick={() => turn(cursor - 10)}>
          上一页
        </button>
        <span>第 {cursor / 10 + 1} 页</span>
        <button disabled={data?.next_cursor == null} onClick={() => turn(cursor + 10)}>
          下一页
        </button>
      </footer>
      {editing && <Editor c={c} item={editing.item} close={() => setDone()} />}
      {drawer && (
        <Drawer
          id={drawer}
          c={c}
          edit={(v) => {
            open("");
            edit({ item: v });
          }}
          report={report}
          close={() => open("")}
        />
      )}
    </section>
  );
  function setDone() {
    edit(undefined);
    turn(0);
  }
}
