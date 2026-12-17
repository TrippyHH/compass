import { useState, useEffect, useMemo, lazy, Suspense } from "react";
import {
  mechanisms,
  requestFor,
  responseFor,
  lessonFrame,
  sources,
} from "../decision-output-lab/content.mjs";
import { model } from "../decision-output-lab/model.mjs";
import { Button } from "./components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "./components/ui/tabs";
import { CodeBlock } from "./components/CodeBlock";
import { Chart, barOption } from "./components/Chart";
import { Icon } from "./components/Icon";
const SpatialFlow = lazy(() => import("./components/SpatialFlow"));
export function Lab() {
  const [mode, setMode] = useState(0),
    [step, setStep] = useState(0),
    [playing, setPlaying] = useState(false),
    [seconds, setSeconds] = useState(6),
    [loop, setLoop] = useState(false),
    [spatial, setSpatial] = useState(false),
    [state, setState] = useState({
      evidence: 0.15,
      temperature: 1,
      extra: false,
      joint: true,
    }),
    [full, setFull] = useState(false);
  const m = model({ ...state, extra: mode === 3 && state.extra }),
    info = mechanisms[mode],
    frame = lessonFrame(mode, step, state, m);
  useEffect(() => {
    if (!playing) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setPlaying(false);
      return;
    }
    const t = setInterval(
      () =>
        setStep((s) => {
          if (s === 4) {
            if (loop) return 0;
            setPlaying(false);
            return s;
          }
          return s + 1;
        }),
      seconds * 1000,
    );
    return () => clearInterval(t);
  }, [playing, seconds, loop]);
  useEffect(() => {
    function key(e) {
      if (
        /INPUT|TEXTAREA|SELECT|BUTTON/.test(e.target.tagName) ||
        e.metaKey ||
        e.ctrlKey
      )
        return;
      if (e.key === "ArrowRight") {
        e.preventDefault();
        setStep((s) => Math.min(4, s + 1));
      }
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        setStep((s) => Math.max(0, s - 1));
      }
      if (e.code === "Space") {
        e.preventDefault();
        setPlaying((p) => !p);
      }
      if (/^[1-5]$/.test(e.key)) {
        setMode(Number(e.key) - 1);
        setStep(0);
        setPlaying(false);
      }
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
  const option = useMemo(
    () =>
      barOption(
        m.options.map((o) => o.label),
        [
          {
            name: "候选概率",
            data: m.probability.map((p) => Number((p * 100).toFixed(1))),
          },
        ],
        "%",
      ),
    [mode, state.evidence, state.extra, state.joint],
  );
  return (
    <div className={`lab-page container ${full ? "lab-expanded" : ""}`}>
      <header className="tool-heading">
        <div>
          <h1>决策输出实验室</h1>
          <p>同一张工单，五种交回答案的方式。</p>
        </div>
        <Button variant="outline" onClick={() => setFull((v) => !v)}>
          {full ? "恢复布局" : "专注模式"}
        </Button>
      </header>
      <Tabs
        value={String(mode)}
        onValueChange={(v) => {
          setMode(Number(v));
          setStep(0);
          setPlaying(false);
        }}
      >
        <TabsList className="mechanism-tabs" aria-label="输出机制">
          {mechanisms.map((v, i) => (
            <TabsTrigger value={String(i)} key={i}>
              {v.term}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
      <div className="lab-intro">
        <h2>{info.title}</h2>
        <p>{info.summary}</p>
      </div>
      <div className="toolbar lab-controls">
        <label>
          工单
          <select
            value={state.evidence}
            onChange={(e) => {
              setState((s) => ({ ...s, evidence: Number(e.target.value) }));
              setStep(0);
              setPlaying(false);
            }}
          >
            <option value={0.15}>文档过时</option>
            <option value={0.85}>线上故障</option>
          </select>
        </label>
        {mode === 3 && (
          <label>
            <input
              type="checkbox"
              checked={state.extra}
              onChange={(e) =>
                setState((s) => ({ ...s, extra: e.target.checked }))
              }
            />
            增加“其他”候选
          </label>
        )}
        {mode === 4 && (
          <label>
            <input
              type="checkbox"
              checked={state.joint}
              onChange={(e) =>
                setState((s) => ({ ...s, joint: e.target.checked }))
              }
            />
            问题之间交流信息
          </label>
        )}
        <span className="subtle">教学构造数据</span>
      </div>
      <nav className="step-nav" aria-label="处理步骤">
        {info.steps.map((s, i) => (
          <button
            key={s}
            aria-current={step === i ? "step" : undefined}
            onClick={() => {
              setStep(i);
              setPlaying(false);
            }}
          >
            <span>{i + 1}</span>
            {s}
          </button>
        ))}
      </nav>
      <div className="lab-workspace">
        <aside>
          <CodeBlock
            text={JSON.stringify(requestFor(state, mode), null, 2)}
            label="公共 API 请求"
          />
        </aside>
        <section className="lab-frame" aria-live="polite">
          <header>
            <small>{frame.actor}</small>
            <h2>{info.steps[step]}</h2>
            <p>{frame.explain}</p>
          </header>
          <CodeBlock
            text={
              typeof frame.data === "string"
                ? frame.data
                : JSON.stringify(frame.data, null, 2)
            }
            language={frame.type === "text" ? "plaintext" : "json"}
            label={frame.label}
          />
          {frame.type === "probability" && (
            <Chart label="教学候选概率" option={option} height={220} />
          )}
          <p className="frame-next">{frame.next}</p>
          {frame.note && (
            <details>
              <summary>说明与边界</summary>
              <p>{frame.note}</p>
            </details>
          )}
        </section>
      </div>
      <div className="playback-controls">
        <Button
          variant="outline"
          disabled={step === 0}
          onClick={() => {
            setStep((s) => s - 1);
            setPlaying(false);
          }}
        >
          上一步
        </Button>
        <Button
          onClick={() => {
            if (step === 4) setStep(0);
            setPlaying((v) => !v);
          }}
        >
          {playing ? "暂停" : "自动演示"}
        </Button>
        <Button
          variant="outline"
          disabled={step === 4}
          onClick={() => {
            setStep((s) => s + 1);
            setPlaying(false);
          }}
        >
          下一步
        </Button>
        <label>
          每步
          <select
            value={seconds}
            onChange={(e) => setSeconds(Number(e.target.value))}
          >
            {[6, 10, 15].map((n) => (
              <option value={n} key={n}>
                {n} 秒
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={loop}
            onChange={(e) => setLoop(e.target.checked)}
          />
          循环
        </label>
      </div>
      <details
        className="spatial-details"
        onToggle={(e) => setSpatial(e.currentTarget.open)}
      >
        <summary>查看空间流程</summary>
        {spatial && (
          <Suspense fallback={<p>加载视图…</p>}>
            <SpatialFlow step={step} labels={info.steps} />
          </Suspense>
        )}
      </details>
      <section className="mechanism-reference">
        <h2>五种方式怎么区分</h2>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>机制</th>
                <th>主要差别</th>
                <th>收益</th>
                <th>代价</th>
              </tr>
            </thead>
            <tbody>
              {mechanisms.map((v) => (
                <tr key={v.term}>
                  <th>{v.term}</th>
                  <td>{v.difference}</td>
                  <td>{v.gain}</td>
                  <td>{v.cost}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <details>
          <summary>来源与教学边界</summary>
          <p>
            这些数值用于解释输出机制，不代表厂商预测、性能或实际模型思考过程。
          </p>
          <ul>
            {sources.map(([name, url, desc]) => (
              <li key={url}>
                <a href={url}>{name}</a>：{desc}
              </li>
            ))}
          </ul>
        </details>
      </section>
    </div>
  );
}
