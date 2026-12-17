import { UiButton } from "@/components/ui/button";
import type { EvalCoverage, EvalCoverageField } from "@/contracts/evalops";
import { coverageStates } from "@/contracts/evalops-registry";
import { valueSets } from "@/contracts/evalops-values";
import type { useRead } from "./client";
import { Reading } from "./widgets";

export type CoverageRead = ReturnType<typeof useRead<EvalCoverage>>;
type Row = EvalCoverageField & {
  status: keyof typeof coverageStates;
  applicable: number;
  missing: number;
};

export function coverageFor(value: EvalCoverage | undefined, key: string): Row | undefined {
  const field = value?.fields[key];
  if (!value || !field) return;
  const applicable = value.total - field.notApplicable;
  const status = !value.total
    ? "empty"
    : !applicable
      ? "na"
      : !field.known
        ? "missing"
        : field.manual === field.known
          ? "manual"
          : field.known === applicable
            ? "full"
            : "partial";
  return { ...field, status, applicable, missing: applicable - field.known };
}

// 只有完全覆盖和完全缺失才展示 100% 与 0%。
function percentage(n: number, base: number) {
  const rounded = Math.round((n / base) * 1000) / 10;
  if (rounded === 0 && n > 0) return "<0.1%";
  if (rounded === 100 && n < base) return ">99.9%";
  return rounded + "%";
}

function Gauge({ count, total }: { count: number; total: number }) {
  return (
    <span className="eval-gauge" aria-hidden="true">
      <i style={{ width: (count / total) * 100 + "%" }} />
    </span>
  );
}

function Status({ row }: { row: Row }) {
  return (
    <span className="eval-collection" data-state={row.status}>
      {coverageStates[row.status]}
    </span>
  );
}

export function CoverageColumns({ row }: { row?: Row }) {
  return (
    <>
      <td>{row ? <Status row={row} /> : "—"}</td>
      <td>
        {row?.applicable ? (
          <div className="eval-rate">
            <strong>{percentage(row.known, row.applicable)}</strong>
            <small>
              {row.known} / {row.applicable}
            </small>
            <Gauge count={row.known} total={row.applicable} />
          </div>
        ) : (
          "—"
        )}
      </td>
    </>
  );
}

export function CoverageNotice({ reading }: { reading: CoverageRead }) {
  if (reading.error)
    return (
      <div role="alert" className="eval-error">
        <span>覆盖率统计暂不可用。{reading.error}</span>
        <UiButton variant="secondary" onClick={reading.retry}>
          重试统计
        </UiButton>
      </div>
    );
  if (!reading.value) return <Reading retry={reading.retry} label="正在统计采集覆盖率…" />;
  return (
    <p className="eval-muted" role="status">
      {reading.value.total
        ? `当前工作区有 ${reading.value.total} 条可见候选样本。覆盖率按有值样本数 ÷ 适用样本数计算。`
        : "当前工作区暂无可见候选样本。可先查看字段定义，入库后再查看覆盖率。"}
    </p>
  );
}

export function CoverageDetail({ reading, fieldKey }: { reading: CoverageRead; fieldKey: string }) {
  const row = coverageFor(reading.value, fieldKey);
  if (!row) return <CoverageNotice reading={reading} />;
  const { known, manual, applicable, missing, notApplicable, reasons } = row;
  return (
    <section aria-label="采集状态与覆盖率" className="eval-coverage">
      <div className="eval-coverage-heading">
        <h3>采集状态</h3>
        <Status row={row} />
        {!!applicable && (
          <span>
            覆盖率 <strong>{percentage(known, applicable)}</strong>（{known} / {applicable}）
          </span>
        )}
      </div>
      {!applicable ? (
        <p>
          {notApplicable
            ? `当前工作区的 ${notApplicable} 条可见样本均不适用。`
            : "暂无可见候选样本，入库后可查看覆盖率。"}
        </p>
      ) : (
        <>
          <Gauge count={known} total={applicable} />
          <p>
            有值 {known} 条（含人工补充 {manual} 条） · 缺失 {missing} 条 · 不适用 {notApplicable}{" "}
            条
          </p>
          {missing > 0 && (
            <>
              <h4>
                缺失原因分布 <span>占 {missing} 条缺失样本的比例</span>
              </h4>
              <dl className="eval-reasons">
                {valueSets.missing.map(({ value, label }) => {
                  if (value === "not_applicable" || !reasons[value]) return null;
                  const count = reasons[value];
                  return (
                    <div key={value}>
                      <dt>{label}</dt>
                      <dd>
                        <Gauge count={count} total={missing} />
                        <span>{count} 条</span>
                        <strong>{percentage(count, missing)}</strong>
                      </dd>
                    </div>
                  );
                })}
              </dl>
            </>
          )}
        </>
      )}
    </section>
  );
}
