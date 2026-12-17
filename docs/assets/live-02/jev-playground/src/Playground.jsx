import { useState, useEffect, useMemo, useRef } from "react";
import { usePlayground, pretty, download } from "./hooks/usePlayground";
import { scenarios } from "../playground/scenarios.mjs";
import { deepseekRequest, summarize } from "../playground/core.mjs";
import { aggregateHistory } from "../playground/history-data.mjs";
import { Button } from "./components/ui/button";
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogTitle,
  DialogDescription,
  DialogClose,
} from "./components/ui/dialog";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "./components/ui/tabs";
import { FieldGroup, Field, FieldLabel } from "./components/ui/field";
import { Input } from "./components/ui/input";
import { Progress } from "./components/ui/progress";
import { Icon } from "./components/Icon";
import { CodeBlock } from "./components/CodeBlock";
import { Chart, barOption } from "./components/Chart";
const names = {
  jev: "JEV",
  deepseek: "DeepSeek",
  before: "优化前",
  after: "优化后",
};
function History({ p }) {
  const [filter, setFilter] = useState("");
  const groups = useMemo(
    () => aggregateHistory(p.history, filter),
    [p.history, filter],
  );
  const hashes = [...new Set(p.history.map((r) => r.caseHash))],
    all = filter ? p.history.filter((r) => r.caseHash === filter) : p.history;
  const actual = all.filter((r) => !r.warmup && !r.cancelled);
  const latency = useMemo(
    () =>
      barOption(
        groups.map((g) => `${names[g.provider]} · ${g.model}`),
        [
          {
            name: "P50",
            data: groups.map((g) => (g.p50 == null ? null : Math.round(g.p50))),
          },
          {
            name: "P95",
            data: groups.map((g) => (g.p95 == null ? null : Math.round(g.p95))),
          },
        ],
        " ms",
      ),
    [groups],
  );
  const accuracy = useMemo(
    () => ({
      ...barOption(
        groups.map((g) => `${names[g.provider]} · ${g.model}`),
        [
          {
            name: "准确率",
            data: groups.map((g) =>
              g.accuracy == null ? null : Number(g.accuracy.toFixed(1)),
            ),
          },
        ],
        "%",
      ),
      xAxis: { type: "value", max: 100, axisLabel: { formatter: "{value}%" } },
    }),
    [groups],
  );
  return (
    <section className="history-section">
      <div className="section-title">
        <div>
          <h2>累计对比</h2>
          <p>
            {new Set(all.map((r) => r.runId)).size} 批 · {actual.length} 次调用
          </p>
        </div>
        <div className="toolbar">
          <label className="sr-only" htmlFor="history-filter">
            统计范围
          </label>
          <select
            id="history-filter"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="">全部历史</option>
            {hashes.map((h) => (
              <option key={h} value={h}>
                请求 {h.slice(0, 8)}
              </option>
            ))}
          </select>
          <Button
            variant="outline"
            disabled={!p.history.length}
            onClick={() => download(p.history, "jev-benchmark-history.json")}
          >
            <Icon name="download" />
            导出
          </Button>
        </div>
      </div>
      {p.historyError && (
        <div className="error-message" role="alert">
          {p.historyError}
          <Button variant="outline" onClick={p.retryHistory}>
            重试
          </Button>
        </div>
      )}
      {groups.length ? (
        <>
          <div className="chart-grid">
            <figure>
              <figcaption>
                响应耗时 <small>P50 / P95，有效响应</small>
              </figcaption>
              <Chart
                option={latency}
                height={Math.max(280, groups.length * 85 + 70)}
                label="各模型完整响应延迟，单位毫秒"
              />
            </figure>
            <figure>
              <figcaption>
                准确率 <small>正确 / 可判分调用</small>
              </figcaption>
              <Chart
                option={accuracy}
                height={Math.max(280, groups.length * 85 + 70)}
                label="各模型业务判断准确率，单位百分比"
              />
            </figure>
          </div>
          <details className="history-details">
            <summary>数据明细与统计口径</summary>
            <p>
              来源：本机累计调用。预热与取消不计入；有标准答案的失败调用计入准确率分母。重复单案例反映该输入的稳定性。
            </p>
            <p>最近记录：{all.at(-1)?.createdAt}</p>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    {[
                      "模型",
                      "调用",
                      "失败",
                      "正确 / 可判分",
                      "P50 ms",
                      "P95 ms",
                      "预热",
                      "取消",
                    ].map((t) => (
                      <th key={t}>{t}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {groups.map((g) => (
                    <tr key={g.provider + g.model}>
                      <td>{g.model}</td>
                      <td>{g.attempts}</td>
                      <td>{g.failed}</td>
                      <td>
                        {g.correct} / {g.graded}
                      </td>
                      <td>{g.p50 == null ? "—" : Math.round(g.p50)}</td>
                      <td>{g.p95 == null ? "—" : Math.round(g.p95)}</td>
                      <td>{g.warmup}</td>
                      <td>{g.cancelled}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      ) : (
        <div className="empty-state">暂无对比数据</div>
      )}
    </section>
  );
}
function RawOutput({ text, label }) {
  const ref = useRef(null),
    follow = useRef(true);
  useEffect(() => {
    if (follow.current && ref.current)
      ref.current.scrollTop = ref.current.scrollHeight;
  }, [text]);
  return (
    <pre
      className="raw-output"
      aria-label={label}
      tabIndex={0}
      ref={ref}
      onScroll={(e) => {
        const n = e.currentTarget;
        follow.current = n.scrollHeight - n.scrollTop - n.clientHeight < 50;
      }}
    >
      {text || ""}
    </pre>
  );
}
function Comparison({
  p,
  open,
  setOpen,
  rounds,
  setRounds,
  warmup,
  setWarmup,
}) {
  const [view, setView] = useState("live"),
    [now, setNow] = useState(0);
  useEffect(() => {
    if (!p.running) return;
    setView("live");
    const t = setInterval(() => setNow(performance.now()), 200);
    return () => clearInterval(t);
  }, [p.running]);
  const roundsSeen = [...new Set(p.records.map((r) => r.round))];
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        className="comparison-modal"
        showCloseButton={false}
        onCloseAutoFocus={(e) => {
          e.preventDefault();
          document.getElementById(p.running ? "view-progress" : "run")?.focus();
        }}
      >
        <div className="modal-heading">
          <div>
            <DialogTitle>JEV 与 DeepSeek</DialogTitle>
            <DialogDescription className="sr-only">
              分别串行执行同一批请求，比较进度与原始输出。收起后任务继续运行。
            </DialogDescription>
          </div>
          <DialogClose asChild>
            <Button variant="ghost">
              收起
              <Icon name="close" />
            </Button>
          </DialogClose>
        </div>
        <div className="toolbar batch-toolbar">
          <label>
            轮次
            <select
              aria-label="批量轮次"
              value={rounds}
              onChange={(e) => setRounds(Number(e.target.value))}
              disabled={p.running}
            >
              {[1, 3, 10, 30, 100].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <label>
            预热
            <select
              aria-label="批量预热"
              value={warmup}
              onChange={(e) => setWarmup(Number(e.target.value))}
              disabled={p.running}
            >
              <option value={0}>不预热</option>
              <option value={1}>各 1 轮</option>
            </select>
          </label>
          {p.running ? (
            <Button variant="destructive" onClick={p.stop}>
              停止
            </Button>
          ) : (
            <Button
              id="comparison-start"
              onClick={() => p.run({ rounds, warmup })}
            >
              启动
            </Button>
          )}
          <span className="subtle" role="status">
            {p.running
              ? "运行中"
              : p.report?.mode === "benchmark"
                ? p.report.cancelled
                  ? "已停止"
                  : "已完成"
                : "待机"}
          </span>
        </div>
        {p.error && (
          <p role="alert" className="error-message">
            {p.error}
          </p>
        )}
        <div className="lane-progress-grid">
          {["jev", "deepseek"].map((id) => {
            const l = p.lanes[id],
              total = l?.total || rounds + warmup;
            return (
              <section key={id}>
                <div>
                  <strong>{names[id]}</strong>
                  <span>
                    {l?.completed || 0} / {total}
                  </span>
                </div>
                <Progress
                  aria-label={`${names[id]} 批次进度`}
                  value={((l?.completed || 0) / total) * 100}
                />
                <p>
                  {l?.started
                    ? `${((l.ended ?? now) - l.started > 0 ? ((l.ended ?? now) - l.started) / 1000 : 0).toFixed(1)} s`
                    : "待机"}
                  {l?.failed > 0 ? ` · 失败 ${l.failed}` : ""}
                </p>
              </section>
            );
          })}
        </div>
        <div className="toolbar output-toolbar">
          <span>原始输出</span>
          <label>
            回看
            <select
              value={view}
              onChange={(e) => setView(e.target.value)}
              disabled={p.running || !roundsSeen.length}
            >
              <option value="live">最新</option>
              {roundsSeen.map((n) => (
                <option key={n} value={n}>
                  {n <= 0 ? "预热" : `第 ${n} 轮`}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="live-grid">
          {["jev", "deepseek"].map((id) => {
            const rec =
              view === "live"
                ? null
                : p.records.find(
                    (r) => r.provider === id && r.round === Number(view),
                  );
            const lane = p.lanes[id];
            const raw =
              view === "live"
                ? lane?.raw
                : rec
                  ? id === "deepseek"
                    ? (rec.raw?.content ?? rec.rawText)
                    : rec.rawText
                  : "本轮未执行";
            return (
              <section key={id}>
                <header>
                  <h3>{names[id]}</h3>
                  <small>
                    {lane?.model || (id === "jev" ? "jev-latest" : p.model)}
                  </small>
                </header>
                <p className="lane-status" role="status">
                  {view === "live"
                    ? lane?.status
                    : rec
                      ? `${Math.round(rec.ms)} ms`
                      : ""}
                </p>
                <RawOutput text={raw} label={`${names[id]} 原始输出`} />
              </section>
            );
          })}
        </div>
        <div className="modal-footer">
          <Button
            variant="outline"
            disabled={p.running || !p.report}
            onClick={() => download(p.report, "jev-comparison.json")}
          >
            <Icon name="download" />
            导出本批
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
export function Playground() {
  const p = usePlayground(),
    [open, setOpen] = useState(false),
    [settings, setSettings] = useState(false),
    [rounds, setRounds] = useState(3),
    [warmup, setWarmup] = useState(0),
    [outputTab, setOutputTab] = useState("business");
  const benchmark = p.scenario.id === "benchmark",
    ecommerce = ["baseline", "optimized"].includes(p.scenario.id);
  let expected, preview;
  try {
    const body = p.parsed();
    expected = p.expected(body);
    preview = pretty(deepseekRequest(body, p.model));
  } catch {}
  const latest = Object.values(
    Object.fromEntries(
      p.records.filter((r) => !r.warmup).map((r) => [r.lane, r]),
    ),
  );
  return (
    <div className="playground-page container">
      {import.meta.env.VITE_COMPASS_STATIC === "1" && (
        <p>需要本地代理和跨浏览器实验记录时，请在 Compass 的 <code>docs/assets/live-02/jev-playground</code> 目录执行 <code>npm ci &amp;&amp; npm run build &amp;&amp; npm start</code>，打开 http://127.0.0.1:8787/playground/。</p>
      )}
      <header className="tool-heading">
        <h1>JEV Playground</h1>
        <Dialog open={settings} onOpenChange={setSettings}>
          <DialogTrigger asChild>
            <Button variant="outline">
              <Icon name="settings" />
              连接设置
            </Button>
          </DialogTrigger>
          <DialogContent>
            <DialogTitle>连接设置</DialogTitle>
            <DialogDescription className="sr-only">
              {p.proxy ? "输入后自动保存到本机，下次继续使用。" : "请使用个人实验密钥。"}
            </DialogDescription>
            <FieldGroup>
              {["jev", "deepseek"].map((provider) => (
                <Field
                  key={provider}
                  data-invalid={/失败|错误/.test(p.keyStates[provider] || "")}
                >
                  <FieldLabel htmlFor={provider + "-key"}>
                    {names[provider]} API Key
                  </FieldLabel>
                  <Input
                    id={provider + "-key"}
                    type="password"
                    autoComplete="off"
                    value={p.keys[provider]}
                    placeholder={
                      p.saved[provider]
                        ? "已保存，输入新密钥可更新"
                        : "输入 API Key"
                    }
                    disabled={p.running || !p.ready}
                    onChange={(e) =>
                      void p.saveKey(provider, e.target.value).catch(() => {})
                    }
                    aria-describedby={provider + "-key-status"}
                    aria-invalid={/失败|错误/.test(p.keyStates[provider] || "")}
                  />
                  <span
                    id={provider + "-key-status"}
                    role="status"
                    className="field-status"
                  >
                    {p.keyStates[provider] || "未设置"}
                  </span>
                  {/失败/.test(p.keyStates[provider] || "") && (
                    <Button
                      variant="outline"
                      onClick={() =>
                        void p
                          .saveKey(provider, p.keys[provider])
                          .catch(() => {})
                      }
                    >
                      重试保存
                    </Button>
                  )}
                </Field>
              ))}
              <Field>
                <FieldLabel htmlFor="deepseek-model">DeepSeek 模型</FieldLabel>
                <div className="toolbar">
                  <select
                    id="deepseek-model"
                    value={
                      p.models.some((m) => m.id === p.model)
                        ? p.model
                        : "custom"
                    }
                    onChange={(e) =>
                      p.setModel(
                        e.target.value === "custom" ? "" : e.target.value,
                      )
                    }
                    disabled={p.running}
                  >
                    {p.models.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.id}
                      </option>
                    ))}
                    <option value="custom">自定义模型</option>
                  </select>
                  <Button
                    variant="outline"
                    disabled={p.running || p.modelsStatus === "加载中…"}
                    onClick={() => p.refreshModels()}
                  >
                    刷新
                  </Button>
                </div>
                {!p.models.some((m) => m.id === p.model) && (
                  <Input
                    aria-label="自定义模型 ID"
                    value={p.model}
                    onChange={(e) => p.setModel(e.target.value)}
                    placeholder="完整模型 ID"
                  />
                )}
                {p.modelsStatus && <p role="status">{p.modelsStatus}</p>}
              </Field>
            </FieldGroup>
            <Button variant="ghost" disabled={p.running} onClick={p.clearKeys}>
              清除密钥
            </Button>
          </DialogContent>
        </Dialog>
      </header>
      <div className="playground-workspace">
        <section className="input-pane">
          <header className="pane-heading">
            <h2>请求</h2>
            <span>{p.scenario.title}</span>
          </header>
          <label className="scenario-select">
            案例
            <select
              id="scenario"
              value={p.scenario.id}
              disabled={p.running}
              onChange={(e) => p.choose(e.target.value)}
            >
              {[...new Set(scenarios.map((s) => s.group))].map((g) => (
                <optgroup key={g} label={g}>
                  {scenarios
                    .filter((s) => s.group === g)
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.title}
                      </option>
                    ))}
                </optgroup>
              ))}
            </select>
          </label>
          <div className="editor-toolbar">
            <label htmlFor="request">JEV 请求体</label>
            <div>
              <Button
                variant="ghost"
                size="sm"
                disabled={p.running}
                onClick={() => {
                  try {
                    p.setText(pretty(p.parsed()));
                    p.setError("");
                  } catch (e) {
                    p.setError(e.message);
                  }
                }}
              >
                格式化
              </Button>
              <Button
                variant="ghost"
                size="sm"
                disabled={p.running}
                onClick={() => p.choose(p.scenario.id)}
              >
                恢复
              </Button>
            </div>
          </div>
          <textarea
            id="request"
            value={p.text}
            onChange={(e) => p.setText(e.target.value)}
            disabled={p.running}
            spellCheck={false}
          />
          {benchmark && (
            <details className="request-preview">
              <summary>DeepSeek 请求</summary>
              <CodeBlock
                text={preview || "等待有效请求"}
                label="DeepSeek JSON"
              />
            </details>
          )}
          <div className="run-actions">
            <Button
              id="run"
              disabled={p.running || !p.ready}
              onClick={() => (benchmark ? setOpen(true) : p.run())}
            >
              <Icon name={benchmark ? "compare_arrows" : "play_arrow"} />
              {benchmark ? "打开对比" : "运行 JEV"}
            </Button>
            {ecommerce && (
              <Button
                variant="outline"
                disabled={p.running}
                onClick={() => p.run({ compare: true, rounds, warmup })}
              >
                前后对照
              </Button>
            )}
            {p.running && (
              <Button variant="destructive" onClick={p.stop}>
                停止
              </Button>
            )}
            {benchmark && p.running && (
              <Button
                id="view-progress"
                variant="outline"
                onClick={() => setOpen(true)}
              >
                查看进度
              </Button>
            )}
          </div>
          {ecommerce && (
            <div className="toolbar pair-options">
              <label>
                对照轮次
                <select
                  value={rounds}
                  disabled={p.running}
                  onChange={(e) => setRounds(Number(e.target.value))}
                >
                  {[1, 3, 10].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
              <label>
                预热
                <select
                  value={warmup}
                  disabled={p.running}
                  onChange={(e) => setWarmup(Number(e.target.value))}
                >
                  <option value={0}>不预热</option>
                  <option value={1}>1 轮</option>
                </select>
              </label>
            </div>
          )}
          {p.error && (
            <div className="error-message" role="alert">
              {p.error}
              {p.error.includes("连接设置") && (
                <Button variant="outline" onClick={() => setSettings(true)}>
                  设置密钥
                </Button>
              )}
            </div>
          )}
        </section>
        <section className="output-pane">
          <header className="pane-heading">
            <h2>结果</h2>
            <Button
              variant="ghost"
              size="sm"
              disabled={!p.report || p.running}
              onClick={() => download(p.report, "jev-result.json")}
            >
              <Icon name="download" />
              导出
            </Button>
          </header>
          {expected && (
            <details className="expected">
              <summary>预期答案</summary>
              <CodeBlock text={pretty(expected)} />
            </details>
          )}
          {benchmark ? (
            <div className="empty-state">
              <p>
                {p.running
                  ? "批量任务运行中"
                  : p.report
                    ? "本批已结束"
                    : "暂无结果"}
              </p>
              <Button variant="outline" onClick={() => setOpen(true)}>
                打开对比窗口
              </Button>
            </div>
          ) : !latest.length ? (
            <div className="empty-state" role="status">
              {p.running ? "等待响应…" : "暂无结果"}
            </div>
          ) : (
            <Tabs value={outputTab} onValueChange={setOutputTab}>
              <TabsList variant="line">
                <TabsTrigger value="business">业务结果</TabsTrigger>
                <TabsTrigger value="raw">原始响应</TabsTrigger>
              </TabsList>
              {["business", "raw"].map((tab) => (
                <TabsContent value={tab} key={tab}>
                  {latest.map((r) => (
                    <section className="response-card" key={r.lane}>
                      <div className="response-meta">
                        <strong>{names[r.lane]}</strong>
                        <span>{Math.round(r.ms)} ms</span>
                        <span
                          className={
                            !r.ok || r.pass === false
                              ? "result-error"
                              : "result-ok"
                          }
                        >
                          {!r.ok
                            ? "调用失败"
                            : r.pass === true
                              ? "符合预期"
                              : r.pass === false
                                ? "不符合预期"
                                : "未判分"}
                        </span>
                      </div>
                      {r.error && <p className="error-message">{r.error}</p>}
                      {ecommerce && tab === "business" && r.ok && r.raw?.answers?.route?.probabilities && (
                        <table className="choice-probabilities">
                          <caption>选项概率</caption>
                          <thead><tr><th scope="col">处理环节</th><th scope="col">概率</th></tr></thead>
                          <tbody>{Object.entries(r.raw.answers.route.probabilities).map(([id, probability]) => (
                            <tr key={id} aria-current={id === r.raw.answers.route.choice ? "true" : undefined}>
                              <th scope="row">{(p.scenario.body.questions.route.criteria[id] || id).split("：")[0]}</th>
                              <td>{(probability * 100).toFixed(1)}%</td>
                            </tr>
                          ))}</tbody>
                        </table>
                      )}
                      <CodeBlock
                        text={
                          tab === "business"
                            ? pretty(r.answers)
                            : (r.rawText ?? pretty(r.raw))
                        }
                        raw={tab === "raw"}
                      />
                    </section>
                  ))}
                </TabsContent>
              ))}
            </Tabs>
          )}
          {p.records.length > 1 && !benchmark && (
            <details className="run-detail">
              <summary>本次统计</summary>
              {Object.keys(p.lanes).map((l) => {
                const s = summarize(
                  p.records.filter((r) => r.lane === l && !r.warmup),
                );
                return (
                  <p key={l}>
                    {names[l]} · P50 {Math.round(s.median || 0)} ms · 正确{" "}
                    {s.correct}/{s.graded} · 失败 {s.failed}
                  </p>
                );
              })}
            </details>
          )}
        </section>
      </div>
      <History p={p} />
      <Comparison
        p={p}
        open={open}
        setOpen={setOpen}
        rounds={rounds}
        setRounds={setRounds}
        warmup={warmup}
        setWarmup={setWarmup}
      />
    </div>
  );
}
