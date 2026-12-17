import { useState, useRef, useEffect } from "react";
import {
  scenarios,
  baselineRequest,
  optimizedRequest,
  expectedOptimized,
} from "../../playground/scenarios.mjs";
import {
  validateRequest,
  deepseekRequest,
  callProvider,
  grade,
  pairedRun,
  independentRun,
} from "../../playground/core.mjs";
import { documentedModels, loadDeepseekModels } from "../../playground/models.mjs";
import { historyRecord } from "../../playground/history-data.mjs";
export const pretty = (v) => JSON.stringify(v, null, 2);
const storageKey = "jev-playground-benchmark-history-v1";
export function download(value, name) {
  const url = URL.createObjectURL(new Blob([pretty(value)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export const scrub = (v, keys) =>
  typeof v === "string"
    ? keys.filter(Boolean).reduce((s, k) => s.split(k).join("[REDACTED]"), v)
    : Array.isArray(v)
      ? v.map((x) => scrub(x, keys))
      : v && typeof v === "object"
        ? Object.fromEntries(Object.entries(v).map(([k, x]) => [scrub(k, keys), scrub(x, keys)]))
        : v;
export function usePlayground() {
  const [scenario, setScenario] = useState(scenarios[0]),
    [text, setText] = useState(pretty(scenarios[0].body));
  const [keys, setKeys] = useState({ jev: "", deepseek: "" }),
    [saved, setSaved] = useState({ jev: false, deepseek: false }),
    [keyStates, setKeyStates] = useState({});
  const [proxy, setProxy] = useState(false),
    [ready, setReady] = useState(false),
    [model, setModel] = useState("deepseek-flash"),
    [models, setModels] = useState(documentedModels),
    [modelsStatus, setModelsStatus] = useState("");
  const [running, setRunning] = useState(false),
    [error, setError] = useState(""),
    [report, setReport] = useState(null),
    [records, setRecords] = useState([]),
    [lanes, setLanes] = useState({}),
    [history, setHistory] = useState([]),
    [historyError, setHistoryError] = useState("");
  const keyVersions = useRef({}),
    keyErrors = useRef({}),
    queue = useRef(Promise.resolve()),
    controller = useRef(null),
    modelController = useRef(null),
    allHistory = useRef(new Map()),
    pending = useRef(new Map()),
    reportRef = useRef(null),
    inflight = useRef(new Map()),
    modelTimer = useRef(null),
    busy = useRef(false),
    mounted = useRef(true);
  function choose(id) {
    const s = scenarios.find((s) => s.id === id) || scenarios[0];
    setScenario(s);
    setText(pretty(s.body));
    setError("");
    setReport(null);
    setRecords([]);
    setLanes({});
    window.history.replaceState(null, "", `#${s.id}`);
  }
  async function refreshModels(useProxy = proxy) {
    modelController.current?.abort();
    const c = new AbortController();
    modelController.current = c;
    setModelsStatus("加载中…");
    try {
      const list = await loadDeepseekModels({
        proxy: useProxy,
        key: useProxy ? undefined : keys.deepseek,
        signal: AbortSignal.any([c.signal, AbortSignal.timeout(16000)]),
      });
      if (c.signal.aborted || !mounted.current) return;
      setModels(list);
      setModelsStatus(list.length ? "" : "列表为空，可手动输入模型 ID");
    } catch (e) {
      if (!c.signal.aborted && mounted.current) setModelsStatus(`模型加载失败：${e.message}`);
    }
  }
  async function refreshHistory(useProxy = proxy) {
    try {
      let values;
      if (useProxy) {
        const r = await fetch("/api/history", {
          cache: "no-store",
          signal: AbortSignal.timeout(5000),
        });
        if (!r.ok) throw Error();
        values = (await r.json()).records;
      } else values = JSON.parse(localStorage.getItem(storageKey) || "[]");
      for (const v of values) {
        const r = historyRecord(v);
        allHistory.current.set(r.id, r);
      }
      setHistory([...allHistory.current.values()]);
      if (!pending.current.size) setHistoryError("");
    } catch {
      setHistoryError("历史读取失败，请重试。");
    }
  }
  async function saveRecord(record) {
    if (inflight.current.has(record.id)) return inflight.current.get(record.id);
    const task = (async () => {
      await Promise.resolve();
      try {
        if (proxy) {
          const r = await fetch("/api/history", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: pretty(record),
            keepalive: true,
            signal: AbortSignal.timeout(10000),
          });
          if (!r.ok) throw Error();
        } else {
          const values = JSON.parse(localStorage.getItem(storageKey) || "[]").map(historyRecord);
          const m = new Map(values.map((r) => [r.id, r]));
          m.set(record.id, record);
          localStorage.setItem(storageKey, pretty([...m.values()]));
        }
        pending.current.delete(record.id);
        if (!pending.current.size) setHistoryError("");
      } catch {
        setHistoryError("部分记录未保存，请保持页面打开并重试。");
      } finally {
        inflight.current.delete(record.id);
      }
    })();
    inflight.current.set(record.id, task);
    return task;
  }
  async function retryHistory() {
    await Promise.all([...pending.current.values()].map(saveRecord));
    await refreshHistory();
  }
  async function saveKey(provider, value) {
    setKeys((k) => ({ ...k, [provider]: value }));
    const version = (keyVersions.current[provider] || 0) + 1;
    keyVersions.current[provider] = version;
    const key = value.trim();
    keyErrors.current[provider] = "";
    if (!key) {
      setKeyStates((s) => ({
        ...s,
        [provider]: saved[provider] ? "已保存" : "未设置",
      }));
      return queue.current;
    }
    if (!/^\S{1,4096}$/.test(key)) {
      keyErrors.current[provider] = "密钥格式错误";
      setKeyStates((s) => ({ ...s, [provider]: "密钥格式错误" }));
      return;
    }
    if (!proxy) {
      setKeyStates((s) => ({ ...s, [provider]: "仅本次使用" }));
      return;
    }
    setKeyStates((s) => ({ ...s, [provider]: "保存中…" }));
    const task = queue.current.then(async () => {
      const r = await fetch("/api/credentials", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: pretty({ [provider]: key }),
        keepalive: true,
        signal: AbortSignal.timeout(5000),
      });
      if (!r.ok) throw Error();
      const config = await r.json();
      setSaved(config.saved);
      if (keyVersions.current[provider] === version) {
        keyErrors.current[provider] = "";
        setKeyStates((s) => ({ ...s, [provider]: "已保存" }));
      }
      if (provider === "deepseek") {
        clearTimeout(modelTimer.current);
        modelTimer.current = setTimeout(() => refreshModels(true), 500);
      }
    });
    queue.current = task.catch(() => {
      if (keyVersions.current[provider] !== version) return;
      keyErrors.current[provider] = "保存失败";
      setKeyStates((s) => ({ ...s, [provider]: "保存失败，请重试" }));
    });
    return task;
  }
  async function clearKeys() {
    try {
      await queue.current;
      if (proxy) {
        const r = await fetch("/api/credentials", { method: "DELETE" });
        if (!r.ok) throw Error();
      }
      keyErrors.current = {};
      setSaved({ jev: false, deepseek: false });
      setKeys({ jev: "", deepseek: "" });
      setKeyStates({ jev: "未设置", deepseek: "未设置" });
      setModels(documentedModels);
    } catch {
      setError("清除失败，请重试。");
    }
  }
  useEffect(() => {
    mounted.current = true;
    choose(location.hash.slice(1));
    const c = new AbortController();
    (async () => {
      let local = false;
      try {
        if (import.meta.env.VITE_COMPASS_STATIC !== "1") {
          const r = await fetch("/api/playground-config", {
            signal: AbortSignal.any([c.signal, AbortSignal.timeout(2000)]),
            cache: "no-store",
          });
          if (r.ok) {
            const conf = await r.json();
            local = conf.relay === "jev-playground-local";
            if (local && !c.signal.aborted) {
              setSaved(conf.saved);
              setKeyStates({
                jev: conf.saved.jev ? "已保存" : "未设置",
                deepseek: conf.saved.deepseek ? "已保存" : "未设置",
              });
              if (conf.saved.deepseek) void refreshModels(true);
            }
          }
        }
      } catch {}
      if (!c.signal.aborted) {
        setProxy(local);
        setReady(true);
        void refreshHistory(local);
      }
    })();
    const unload = (e) => {
      if (busy.current) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", unload);
    return () => {
      mounted.current = false;
      c.abort();
      controller.current?.abort();
      modelController.current?.abort();
      clearTimeout(modelTimer.current);
      window.removeEventListener("beforeunload", unload);
    };
  }, []);
  function parsed() {
    return validateRequest(JSON.parse(text));
  }
  function expected(body) {
    return JSON.stringify({ state: body.state, questions: body.questions }) ===
      JSON.stringify({
        state: scenario.body.state,
        questions: scenario.body.questions,
      })
      ? scenario.expected
      : undefined;
  }
  async function run({ compare = false, rounds = 1, warmup = 0 } = {}) {
    if (busy.current) return;
    setError("");
    let body;
    try {
      body = parsed();
    } catch (e) {
      setError(`请求格式错误：${e.message}`);
      return;
    }
    if (keyErrors.current.jev || (scenario.id === "benchmark" && keyErrors.current.deepseek)) {
      setError("密钥未保存，请在连接设置中重试。");
      return;
    }
    const benchmark = scenario.id === "benchmark";
    if (compare && !expected(body)) {
      setError("前后对照请先恢复案例。");
      return;
    }
    if (
      !(keys.jev || (proxy && saved.jev)) ||
      (benchmark && (!(keys.deepseek || (proxy && saved.deepseek)) || !model))
    ) {
      setError("请在连接设置中填写密钥和模型。");
      return;
    }
    busy.current = true;
    setRunning(true);
    const c = new AbortController();
    controller.current = c;
    try {
      await queue.current;
      if (keyErrors.current.jev || (benchmark && keyErrors.current.deepseek))
        throw Error("密钥未保存，请在连接设置中重试。");
      const runId = crypto.randomUUID();
      const caseHash = benchmark
        ? [
            ...new Uint8Array(
              await crypto.subtle.digest(
                "SHA-256",
                new TextEncoder().encode(
                  JSON.stringify({
                    state: body.state,
                    questions: body.questions,
                    expected: expected(body),
                  }),
                ),
              ),
            ),
          ]
            .map((b) => b.toString(16).padStart(2, "0"))
            .join("")
        : "";
      const plans = compare
        ? [
            {
              id: "before",
              provider: "jev",
              request:
                scenario.id === "baseline" ? body : { ...baselineRequest(), model: body.model },
              expected: expectedOptimized,
            },
            {
              id: "after",
              provider: "jev",
              request:
                scenario.id === "optimized" ? body : { ...optimizedRequest(), model: body.model },
              expected: expectedOptimized,
            },
          ]
        : [
            {
              id: "jev",
              provider: "jev",
              request: body,
              expected: expected(body),
            },
            ...(benchmark
              ? [
                  {
                    id: "deepseek",
                    provider: "deepseek",
                    request: body,
                    expected: expected(body),
                  },
                ]
              : []),
          ];
      const secrets = Object.values(keys),
        newReport = {
          runId,
          startedAt: new Date().toISOString(),
          scenario: scenario.id,
          mode: benchmark ? "benchmark" : compare ? "before-after" : "single",
          requestedRounds: rounds,
          warmupRounds: warmup,
          records: [],
          jobs: [],
        };
      reportRef.current = newReport;
      setReport(newReport);
      setRecords([]);
      setLanes(
        Object.fromEntries(
          plans.map((p) => [
            p.id,
            {
              completed: 0,
              total: rounds + warmup,
              raw: "",
              status: "等待响应",
              started: null,
              ended: null,
              failed: 0,
            },
          ]),
        ),
      );
      const writes = [];
      const jobs = plans.map((p) => {
        const payload = p.provider === "jev" ? p.request : deepseekRequest(p.request, model);
        newReport.jobs.push(scrub({ ...p, payload }, secrets));
        return {
          ...p,
          run: async (context) => {
            setLanes((prev) => ({
              ...prev,
              [p.id]: {
                ...prev[p.id],
                started: prev[p.id].started ?? performance.now(),
                round: context.round,
                status: context.warmup ? "预热中" : "接收中…",
                raw: "",
                model: payload.model,
              },
            }));
            const result = await callProvider({
              provider: p.provider,
              body: payload,
              request: p.request,
              key: proxy ? undefined : keys[p.provider],
              proxy,
              signal: c.signal,
              onProgress: benchmark
                ? (update) => {
                    const text = p.provider === "deepseek" ? update.raw?.content : update.rawText;
                    if (typeof text === "string")
                      setLanes((prev) => ({
                        ...prev,
                        [p.id]: { ...prev[p.id], raw: scrub(text, secrets) },
                      }));
                  }
                : undefined,
            });
            return scrub(
              {
                ...result,
                cancelled: c.signal.aborted && !result.ok,
                pass: p.expected ? (result.ok ? grade(result.answers, p.expected) : false) : null,
              },
              secrets,
            );
          },
        };
      });
      await (benchmark ? independentRun : pairedRun)({
        rounds,
        warmup,
        jobs,
        signal: c.signal,
        onRecord(record) {
          newReport.records.push(record);
          setRecords([...newReport.records]);
          setLanes((prev) => {
            const lane = prev[record.lane];
            return {
              ...prev,
              [record.lane]: {
                ...lane,
                completed: lane.completed + 1,
                failed: lane.failed + (!record.ok && !record.cancelled ? 1 : 0),
                ended: lane.completed + 1 === lane.total ? performance.now() : null,
                raw:
                  record.provider === "deepseek"
                    ? (record.raw?.content ?? record.rawText ?? "")
                    : (record.rawText ?? pretty(record.raw)),
                status: record.ok ? `${Math.round(record.ms)} ms` : record.error,
              },
            };
          });
          if (benchmark) {
            const metric = historyRecord({
              id: `${runId}:${record.provider}:${record.round}`,
              runId,
              createdAt: new Date().toISOString(),
              caseHash,
              provider: record.provider,
              model: record.model,
              requestedModel: record.provider === "jev" ? body.model : model,
              round: record.round,
              warmup: record.warmup,
              ok: record.ok,
              pass: record.pass,
              cancelled: record.cancelled,
              ms: record.ms,
            });
            allHistory.current.set(metric.id, metric);
            pending.current.set(metric.id, metric);
            setHistory([...allHistory.current.values()]);
            writes.push(saveRecord(metric));
          }
        },
      });
      newReport.completedAt = new Date().toISOString();
      newReport.cancelled = c.signal.aborted;
      setReport({ ...newReport });
      await Promise.allSettled(writes);
    } catch (e) {
      setError(`运行中断：${e.message}`);
    } finally {
      setLanes((prev) =>
        Object.fromEntries(
          Object.entries(prev).map(([id, l]) => [
            id,
            { ...l, ended: l.ended ?? performance.now() },
          ]),
        ),
      );
      busy.current = false;
      setRunning(false);
      controller.current = null;
    }
  }
  return {
    scenario,
    text,
    setText,
    choose,
    keys,
    saved,
    keyStates,
    saveKey,
    clearKeys,
    proxy,
    ready,
    model,
    setModel,
    models,
    modelsStatus,
    refreshModels,
    running,
    error,
    setError,
    report,
    records,
    lanes,
    history,
    historyError,
    retryHistory,
    run,
    stop: () => controller.current?.abort(),
    parsed,
    expected,
  };
}
