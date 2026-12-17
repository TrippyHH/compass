import { OfflinePool } from "./set-config";
import { useEffect, useState, useRef } from "react";
import { Columns2, Database, Plus, SlidersHorizontal, X } from "lucide-react";
import { UiButton } from "@/components/ui/button";
import { UiPageHeading } from "@/components/ui/page-heading";
import type { EvalPool, EvalRow } from "@/contracts/evalops";
import { address, useRead, type Client, type Address } from "./client";
import {
  formatTime,
  groups,
  labels,
  label,
  summary,
  outcome,
  scenes,
  incomplete,
  type Filter,
  type Picks,
} from "./fields";
import { Reading, SearchBox } from "./widgets";
import { Compare, Detail, RunPicker } from "./drawers";
import { Distribution } from "./distribution";

type Panel = { kind: "select" | "compare" } | { kind: "detail"; row: Address; message?: string };
export type Browse = { query: string; picks: Picks; page: number; advanced: boolean };
export const initial: Browse = { query: "", picks: {}, page: 1, advanced: false };

function Candidate({
  row,
  timeZone,
  chosen,
  disabled,
  select,
  view,
}: {
  row: EvalRow;
  timeZone: string;
  chosen: boolean;
  disabled: boolean;
  select: () => void;
  view: () => void;
}) {
  const { record: r, case_id: id, case_version: v } = row;
  if (!r)
    return (
      <tr>
        <td />
        <td>
          <button className="eval-link" onClick={view}>
            {id} · v{v}
          </button>
        </td>
        <td colSpan={5}>{row.reason ?? "来源已失效"}</td>
      </tr>
    );
  const f = r.features;
  const department = f.departments?.map((d) => d.name).join("、") ?? "未知";
  const scene = f.scenarios?.length ? scenes[f.scenarios[0]] : "未知";
  const terms =
    f.metric_terms?.join("、") ||
    f.metric_checks?.map((c) => c.subject).join("、") ||
    (f.mentions_metric === false ? "未提及" : "未知");
  const status = summary(r);
  return (
    <tr data-picked={chosen}>
      <td>
        <label className="eval-check">
          <input
            type="checkbox"
            aria-label={`选择 ${id} 对比`}
            checked={chosen}
            disabled={disabled}
            onChange={select}
          />
        </label>
      </td>
      <td>
        <button className="eval-link" title={r.question} onClick={view}>
          <strong>{r.question}</strong>
          <small title={id}>
            {id} · v{v}
          </small>
          <small>{incomplete(r) ? "有缺项 · " : ""}金标待标注</small>
        </button>
      </td>
      <td title={department}>
        <span className="eval-clip">{department || "无"}</span>
      </td>
      <td>
        <span className="eval-tag" data-tone={scene === "未知" ? undefined : "scene"}>
          {scene}
          {f.scenarios && f.scenarios.length > 1 ? " +" + (f.scenarios.length - 1) : ""}
        </span>
        <small>{f.requested_outputs?.map((k) => labels.outputs[k]).join("、") ?? "未知"}</small>
      </td>
      <td>
        <span className="eval-tag">{label(labels.mode, f.input_mode)}</span>
        <small>{label(labels.selection, f.skill_selection)}</small>
      </td>
      <td>
        <span
          className="eval-tag"
          data-tone={
            status === "口径明确"
              ? "P0"
              : status === "口径冲突"
                ? "D"
                : status === "不涉及指标"
                  ? ""
                  : "B"
          }
        >
          {status}
        </span>
        <small title={terms} className="eval-clip">
          {terms}
        </small>
      </td>
      <td>
        {outcome(r)}
        <small title={formatTime(r.created_at, timeZone)}>
          {formatTime(r.created_at, timeZone).slice(5, 16)}
        </small>
      </td>
    </tr>
  );
}

export function Pool({
  client,
  state,
  change,
}: {
  client: Client;
  state: Browse;
  change: (state: Browse) => void;
}) {
  const { query, picks, advanced } = state;
  const [checked, check] = useState<Address[]>([]);
  const [panel, open] = useState<Panel | null>(null);
  const importButton = useRef<HTMLButtonElement>(null);
  const results = useRef<HTMLDivElement>(null);
  const changingPage = useRef(false);
  const params = new URLSearchParams({ kind: "run", page: String(state.page) });
  if (query.trim()) params.set("q", query.trim());
  if (Object.keys(picks).length) params.set("filters", JSON.stringify(picks));
  const { value, error, retry } = useRead<EvalPool>(
    client,
    "cases?" + params,
    query.trim() ? 250 : 0,
  );
  useEffect(() => {
    if (!changingPage.current || !value) return;
    changingPage.current = false;
    results.current?.focus();
  }, [value]);
  const timeZone = value?.timeZone ?? "Asia/Shanghai";
  const filterGroups = groups(value?.options);
  const filters = filterGroups.flat();
  const selected = filters.filter((f) => picks[f.key]);
  const pageCount = value ? Math.ceil(value.total / value.pageSize) : 0;
  function move(page: number) {
    changingPage.current = true;
    change({ ...state, page });
  }
  function adjust(next: Partial<Browse>) {
    changingPage.current = false;
    check([]);
    change({ ...state, page: 1, ...next });
  }
  function clear() {
    adjust(initial);
  }
  function update(key: string, v: string) {
    const next = { ...picks };
    if (v) next[key] = v;
    else delete next[key];
    adjust({ picks: next });
  }
  function control({ key, title, options }: Filter, compact = true) {
    return (
      <select
        key={key}
        data-filter={key}
        aria-label={title}
        value={picks[key] ?? ""}
        onChange={(e) => update(key, e.target.value)}
      >
        <option value="">{compact ? (key === "dept" ? "全部部门" : title) : "全部"}</option>
        {picks[key] && !options.includes(picks[key]) && <option>{picks[key]}</option>}
        {options.map((v) => (
          <option key={v}>{v}</option>
        ))}
      </select>
    );
  }
  function group(title: string, n: number) {
    return (
      <fieldset>
        <legend>{title}</legend>
        {filterGroups[n].map((f) => (
          <label key={f.key}>
            {f.title}
            {control(f, false)}
          </label>
        ))}
      </fieldset>
    );
  }
  function openCase(row: Address, message: string) {
    retry();
    clear();
    open({ kind: "detail", row, message });
  }
  function close() {
    open(null);
  }
  const returnFocus = () => importButton.current;
  const props = { client, timeZone, close };
  const noVersion = /^.+@v\d+$/i.test(query.trim()) && !value?.total;
  return (
    <>
      <UiPageHeading title="候选样本库">
        <span className="eval-count" role="status">
          {value &&
            (value.total === value.available
              ? `${value.total} 条`
              : `命中 ${value.total} / ${value.available} 条`)}
        </span>
        <OfflinePool client={client} />
        {checked.length > 0 && (
          <UiButton variant="quiet" onClick={() => check([])}>
            取消选择
          </UiButton>
        )}
        <UiButton
          variant="secondary"
          disabled={!value || checked.length !== 2}
          title="选择两条样本后进行对比"
          onClick={() => open({ kind: "compare" })}
        >
          <Columns2 size={16} aria-hidden="true" />
          对比样本{checked.length ? `（${checked.length}/2）` : ""}
        </UiButton>
        <UiButton ref={importButton} onClick={() => open({ kind: "select" })}>
          <Plus size={16} aria-hidden="true" />
          从运行入库
        </UiButton>
      </UiPageHeading>
      <div
        className="eval-line eval-searches eval-pool-filters"
        role="search"
        aria-label="筛选样本"
      >
        <SearchBox
          label="搜索问题或样本编号"
          placeholder="搜索问题或编号"
          value={query}
          change={(query) => adjust({ query })}
        />
        {filterGroups[0].map((f) => control(f))}
        <UiButton
          variant="secondary"
          aria-expanded={advanced}
          aria-controls="eval-extra"
          onClick={() => change({ ...state, advanced: !advanced })}
        >
          更多筛选
          <SlidersHorizontal size={16} aria-hidden="true" />
        </UiButton>
        <UiButton className="eval-end" variant="quiet" onClick={clear}>
          清空筛选
        </UiButton>
      </div>
      <div className="eval-extra" id="eval-extra" hidden={!advanced}>
        {group("核心特征 · 指标与口径", 1)}
        <details>
          <summary>专项筛选 · P1</summary>
          {group("提交条件与口径数量", 2)}
        </details>
        {group("实际结果与记录状态", 3)}
        <div className="eval-line">
          {value && <small>当前命中 {value.total} 条</small>}
          <UiButton className="eval-end" onClick={() => change({ ...state, advanced: false })}>
            查看样本
          </UiButton>
        </div>
      </div>
      {selected.length > 0 && (
        <div className="eval-line">
          {selected.map((f) => (
            <UiButton
              key={f.key}
              variant="quiet"
              className="eval-chip"
              aria-label={"移除" + f.title + "筛选"}
              onClick={() => update(f.key, "")}
            >
              {f.title} · {picks[f.key]}
              <X size={14} aria-hidden="true" />
            </UiButton>
          ))}
        </div>
      )}
      <Distribution pool={value} filters={filters} picks={picks} update={update} />
      {!value ? (
        <Reading
          error={error && "样本加载失败，请重新加载。" + error}
          label="正在加载样本…"
          retry={retry}
        />
      ) : !value.total ? (
        <div className="eval-empty">
          <Database size={24} aria-hidden="true" />
          <strong>
            {noVersion ? "未找到该版本" : value.available ? "没有符合条件的样本" : "还没有候选样本"}
          </strong>
          {value.available ? (
            <p>请调整关键词或清空筛选。可按样本编号或“编号@v1”查找。</p>
          ) : (
            <p>点击“从运行入库”，选择已结束的运行，核对原问题和最终回答。</p>
          )}
        </div>
      ) : (
        <>
          <div
            ref={results}
            className="eval-table eval-pool"
            tabIndex={0}
            role="region"
            aria-label="候选样本"
          >
            <table>
              <colgroup>
                <col style={{ width: 46 }} />
                <col style={{ width: "25%" }} />
                <col style={{ width: "12%" }} />
                <col style={{ width: "15%" }} />
                <col style={{ width: "15%" }} />
                <col style={{ width: "15%" }} />
                <col />
              </colgroup>
              <thead>
                <tr>
                  <th>
                    <span className="sr-only">选择</span>
                  </th>
                  <th>问题 / 样本编号</th>
                  <th>所属部门</th>
                  <th>场景 / 期望产物</th>
                  <th>模式 / 技能选择</th>
                  <th>指标与口径</th>
                  <th>实际结果</th>
                </tr>
              </thead>
              <tbody>
                {value.items.map((row) => {
                  const key = address(row),
                    chosen = checked.some((entry) => address(entry) === key);
                  const { case_id, case_version } = row;
                  return (
                    <Candidate
                      key={key}
                      timeZone={timeZone}
                      row={row}
                      chosen={chosen}
                      disabled={!chosen && checked.length >= 2}
                      select={() =>
                        check(
                          chosen
                            ? checked.filter((entry) => address(entry) !== key)
                            : [...checked, { case_id, case_version }],
                        )
                      }
                      view={() => open({ kind: "detail", row })}
                    />
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="eval-line eval-pagination">
            <small>
              共 {value.total} 条 · 每页 {value.pageSize} 条 · {timeZone}
            </small>
            <UiButton
              className="eval-end"
              variant="secondary"
              onClick={() => move(value.page - 1)}
              disabled={value.page === 1}
            >
              上一页
            </UiButton>
            <span>
              {value.page} / {pageCount}
            </span>
            <UiButton
              variant="secondary"
              onClick={() => move(value.page + 1)}
              disabled={value.page >= pageCount}
            >
              下一页
            </UiButton>
          </div>
        </>
      )}
      {panel?.kind === "select" && (
        <RunPicker {...props} returnFocus={returnFocus} openCase={openCase} />
      )}
      {panel?.kind === "compare" && checked.length === 2 && <Compare {...props} rows={checked} />}
      {panel?.kind === "detail" && (
        <Detail
          {...props}
          returnFocus={panel.message ? returnFocus : undefined}
          row={panel.row}
          message={panel.message}
        />
      )}
    </>
  );
}
