import { useEffect, useRef, useState } from "react";
import { ArrowRight } from "lucide-react";
import type { EvalDetail, EvalPreview, EvalRuns, EvalScenario } from "@/contracts/evalops";
import { ApiError } from "@/client/request-scope";
import { UiButton } from "@/components/ui/button";
import { Modal } from "@/components/ui/dialog";
import { address, messageFor, useRead, type Address, type Client } from "./client";
import { formatTime, label, labels, scenes } from "./fields";
import { FeatureFacts } from "./facts";
import { Review } from "./review";
import { SearchBox, Reading } from "./widgets";

type Base = {
  client: Client;
  timeZone: string;
  close: () => void;
  returnFocus?: () => HTMLElement | null;
};
type Selection = Base & {
  openCase: (saved: Address, message: string) => void;
};

function Preview({
  client,
  timeZone,
  close,
  openCase,
  id,
  back,
  returnFocus,
}: { id: string; back: () => void } & Selection) {
  const { value, error, retry } = useRead<EvalPreview>(
    client,
    "preview?" + new URLSearchParams({ kind: "run", run_id: id }),
  );
  const [scenario, select] = useState<EvalScenario | "">("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{ message: string; status: number }>();
  const submitting = useRef<AbortController | null>(null);
  useEffect(() => () => submitting.current?.abort(), []);
  const source = value?.source;
  const existing = value?.existing_id;
  const unavailable = failure?.status === 404,
    stale = failure?.status === 409;
  const eligible =
    source?.source_ref.kind === "run" && !value?.run.reason && !stale && !unavailable;
  function refresh() {
    setFailure(undefined);
    if (stale) select("");
    retry();
  }
  async function confirm() {
    if (!eligible || !value || submitting.current) return;
    if (existing) {
      openCase({ case_id: existing, case_version: 1 }, "该任务已入库，已打开原样本。");
      return;
    }
    const c = new AbortController();
    submitting.current = c;
    setPending(true);
    setFailure(undefined);
    try {
      const saved = await client.confirm(
        {
          run_id: id,
          revision: source.source_ref.revision,
          ...(scenario && !source.features.scenarios?.length ? { scenario } : {}),
        },
        c.signal,
      );
      if (!c.signal.aborted) openCase(saved, "已保存为候选样本。");
    } catch (e) {
      if (!c.signal.aborted)
        setFailure({ message: messageFor(e), status: e instanceof ApiError ? e.status : 0 });
    } finally {
      submitting.current = null;
      if (!c.signal.aborted) setPending(false);
    }
  }
  const controls = (
    <>
      {failure && (
        <p role="alert" className="eval-alert eval-failure">
          {stale
            ? "运行记录已更新，请重新预览。"
            : unavailable
              ? failure.message
              : "入库失败，已保留本次选择。" + failure.message}
        </p>
      )}
      <UiButton variant="quiet" onClick={close} disabled={pending}>
        取消
      </UiButton>
      <UiButton variant="secondary" onClick={back} disabled={pending}>
        重新选择
      </UiButton>
      {stale ? (
        <UiButton onClick={refresh}>重新预览</UiButton>
      ) : (
        <UiButton busy={pending} disabled={!eligible} onClick={confirm}>
          {pending ? "正在入库…" : existing ? "查看已有样本" : "确认入库"}
        </UiButton>
      )}
    </>
  );
  return (
    <Modal
      title="预览样本"
      placement="right"
      open
      onClose={close}
      returnFocus={returnFocus}
      busy={pending}
      footer={controls}
    >
      <div className="eval-drawer">
        {!value ? (
          <Reading error={error} retry={refresh} />
        ) : (
          <>
            {value.run.reason && (
              <p className="eval-message" role="alert">
                暂不可入库 · {value.run.reason}
              </p>
            )}
            {source && source.source_ref.kind !== "run" && (
              <p role="alert">来源已失效，请选择其他运行。</p>
            )}
            {source?.source_ref.kind === "run" && !unavailable && !stale && (
              <>
                <p className="eval-muted">目标库 · 候选样本库</p>
                <p className="eval-muted">
                  入库后，本工作区的平台管理员和获授 EvalOps 权限的产品人员可查看原问题与特征。
                </p>
                {existing ? (
                  <p className="eval-message">已入库 · {existing}</p>
                ) : (
                  !source.features.scenarios?.length && (
                    <label className="eval-line">
                      业务场景
                      <select
                        aria-label="补选业务场景"
                        value={scenario}
                        onChange={(e) => select(e.target.value as EvalScenario | "")}
                        disabled={pending}
                      >
                        <option value="">未知，暂不填写</option>
                        {Object.entries(scenes).map(([value, name]) => (
                          <option key={value} value={value}>
                            {name}
                          </option>
                        ))}
                      </select>
                    </label>
                  )
                )}
                <Review
                  source={
                    scenario && !source.features.scenarios?.length
                      ? {
                          ...source,
                          features: {
                            ...source.features,
                            scenarios: [scenario],
                            scenario_source: "product",
                          },
                        }
                      : source
                  }
                  review={value.review}
                  timeZone={timeZone}
                  preview
                  admission={!existing && !value.run.reason}
                  retry={refresh}
                />
              </>
            )}
            {!source && !value.run.reason && <p role="alert">缺少原始问题，请选择其他运行。</p>}
          </>
        )}
      </div>
    </Modal>
  );
}

export function RunPicker(props: Selection) {
  const { client, close, timeZone } = props;
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState(""),
    [q, search] = useState("");
  const [cursors, page] = useState<string[]>([]);
  const [picked, pick] = useState(""),
    [preview, setPreview] = useState("");
  const searchParams = new URLSearchParams({ kind: "run", q });
  if (cursors.length) searchParams.set("cursor", cursors[cursors.length - 1]);
  const { value, error, retry } = useRead<EvalRuns>(client, "runs?" + searchParams);
  const selected = value?.items.find((r) => r.run_id === picked) ?? value?.items[0];
  useEffect(() => {
    if (query === q) return;
    const timer = setTimeout(() => {
      page([]);
      pick("");
      search(query);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, q]);
  if (preview) return <Preview {...props} id={preview} back={() => setPreview("")} />;
  return (
    <Modal
      placement="right"
      title="选择业务运行"
      initialFocus={input}
      returnFocus={props.returnFocus}
      open
      onClose={close}
      footer={
        <>
          <UiButton variant="quiet" onClick={close}>
            取消
          </UiButton>
          <UiButton
            disabled={!selected || !!selected.reason || q !== query}
            onClick={() => selected && setPreview(selected.run_id)}
          >
            预览样本
            <ArrowRight size={16} aria-hidden="true" />
          </UiButton>
        </>
      }
    >
      <div className="eval-drawer">
        <div className="eval-line">
          <SearchBox ref={input} value={query} change={setQuery} label="搜索问题或运行编号" />
        </div>
        {q !== query || !value ? (
          <Reading error={error} retry={retry} />
        ) : (
          <>
            <div className="eval-options" role="radiogroup" aria-label="可选择的运行">
              {value.items.map((r) => (
                <label key={r.run_id} data-picked={selected?.run_id === r.run_id}>
                  <input
                    type="radio"
                    name="eval-run"
                    checked={selected?.run_id === r.run_id}
                    onChange={() => pick(r.run_id)}
                  />
                  <span>
                    <strong>{r.question ?? "缺少原始问题"}</strong>
                    <small>{r.run_id}</small>
                    <small>
                      {r.scene_id ?? "场景未采集"} ·{" "}
                      {r.ended_at ? formatTime(r.ended_at, timeZone) : "尚未结束"} ·{" "}
                      {label(labels.status, r.status)}
                    </small>
                    {r.reason && <span className="eval-alert">{r.reason}</span>}
                  </span>
                </label>
              ))}
            </div>
            {!value.items.length && (
              <p className="eval-empty">
                {q ? "没有匹配的运行，请调整关键词。" : "当前工作区暂无业务运行。"}
              </p>
            )}
            {(!!cursors.length || !!value.next_cursor) && (
              <div className="eval-line">
                <UiButton
                  variant="secondary"
                  disabled={!cursors.length}
                  onClick={() => {
                    pick("");
                    page(cursors.slice(0, -1));
                  }}
                >
                  上一页
                </UiButton>
                第 {cursors.length + 1} 页
                <UiButton
                  variant="secondary"
                  disabled={!value.next_cursor}
                  onClick={() => {
                    pick("");
                    if (value.next_cursor) page([...cursors, value.next_cursor]);
                  }}
                >
                  下一页
                </UiButton>
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}

export function Detail({
  client,
  timeZone,
  close,
  row,
  message,
  returnFocus,
}: Base & { row: Address; message?: string }) {
  const { value, error, retry } = useRead<EvalDetail>(client, address(row));
  return (
    <Modal
      title="样本详情"
      returnFocus={returnFocus}
      placement="right"
      open
      onClose={close}
      footer={
        <UiButton variant="secondary" onClick={close}>
          返回
        </UiButton>
      }
    >
      <div className="eval-drawer">
        {message && (
          <p className="eval-message" role="status">
            {message}
          </p>
        )}
        <p className="eval-id">
          {row.case_id} · v{row.case_version}
        </p>
        {!value ? (
          <Reading error={error} retry={retry} />
        ) : value.record?.source_ref.kind === "run" ? (
          <>
            <Review
              source={value.record}
              review={value.review}
              reason={value.reason}
              timeZone={timeZone}
              retry={retry}
            />
            <p className="eval-id">
              入库 · {formatTime(value.record.created_at, timeZone)} · {value.record.created_by}
            </p>
          </>
        ) : (
          <p role="alert">{value.reason ?? "来源已失效。"}</p>
        )}
      </div>
    </Modal>
  );
}

export function Compare({ client, rows, timeZone, close }: Base & { rows: Address[] }) {
  // 跨页选择只保留编号和版本。每次打开都复核两个来源的当前权限。
  const left = useRead<EvalDetail>(client, address(rows[0]));
  const right = useRead<EvalDetail>(client, address(rows[1]));
  const a = left.value,
    b = right.value;
  function retry() {
    left.retry();
    right.retry();
  }
  return (
    <Modal
      title="对比样本"
      placement="right"
      open
      onClose={close}
      footer={
        <UiButton variant="secondary" onClick={close}>
          返回
        </UiButton>
      }
    >
      <div className="eval-drawer">
        {!a || !b ? (
          <Reading label="正在核对样本来源…" error={left.error ?? right.error} retry={retry} />
        ) : a.record?.source_ref.kind === "run" && b.record?.source_ref.kind === "run" ? (
          <>
            <div className="eval-pair">
              {[a, b].map(({ record, case_id, case_version }) => (
                <div key={case_id}>
                  <small>
                    {case_id} · v{case_version}
                  </small>
                  <strong>{record?.question}</strong>
                </div>
              ))}
            </div>
            <p className="eval-muted">浅橙色标出两条样本取值不同的字段。</p>
            <FeatureFacts source={a.record} compare={b.record} timeZone={timeZone} />
          </>
        ) : (
          <p role="alert">来源暂不可用，请重新选择样本。</p>
        )}
      </div>
    </Modal>
  );
}
