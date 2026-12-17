import { BookOpen, ChevronRight } from "lucide-react";
import { useState } from "react";
import { UiButton } from "@/components/ui/button";
import { Modal } from "@/components/ui/dialog";
import { UiPageHeading } from "@/components/ui/page-heading";
import type { EvalCoverage, EvalPool } from "@/contracts/evalops";
import {
  coverageStates,
  dictionaryVersion,
  feasibility,
  levels,
  registry,
  type Feature,
  type Level,
} from "@/contracts/evalops-registry";
import { valueSets } from "@/contracts/evalops-values";
import { useRead, type Client } from "./client";
import { Reading, SearchBox } from "./widgets";
import {
  CoverageColumns,
  CoverageDetail,
  CoverageNotice,
  coverageFor,
  type CoverageRead,
} from "./coverage";

const groups = Array.from(new Set(registry.map((field) => field.group)));
const types = Array.from(new Set(registry.map((field) => field.type)));
const kinds = [...Object.keys(levels), "all"] as (Level | "all")[];
const abilities = [
  ["filterable", "筛选"],
  ["aggregatable", "分布"],
  ["annotatable", "标注"],
] as const;

function matches(field: Feature, keyword: string) {
  const { key, name, group, path, type, source, collection, rule, question, options } = field;
  return [
    key,
    name,
    group,
    path,
    type,
    source,
    collection,
    rule,
    question,
    ...options.flatMap(({ value, label, description }) => [value, label, description]),
  ].some((text) => text.toLowerCase().includes(keyword));
}

function Legend({ onClose }: { onClose: () => void }) {
  return (
    <Modal
      placement="right"
      title="取值与缺失说明"
      open
      onClose={onClose}
      footer={<UiButton onClick={onClose}>知道了</UiButton>}
    >
      <div className="eval-drawer">
        <h3>采集状态与覆盖率</h3>
        <p>
          按当前工作区全部可见候选样本统计。覆盖率的分母为适用样本数，分子包含人工补充的样本。只有人工归类时显示“人工补充”。每次入库冻结当时的特征，后续采集改进只影响新样本。
        </p>
        <p>
          逐个指标判断时，所有适用目标都有值才算这条样本有值。同一字段每条样本最多计一次缺失。多种原因并存时，依次按无权查看、来源已过期、未采集、未知归类。
        </p>
        <h3>首轮条件和实际结果</h3>
        <p>
          按原提问人在提交时的部门、终端、模式和技能来源选题。首个业务动作之前的可见口径、上下文和记忆属于首轮条件。用户后续选择、查询回执与最终交付单列。
        </p>
        <h3>技能选择</h3>
        <p>
          未指定、手动指定、入口预填和混合选择按提交时保留的技能逐项判断。仅有历史 ID 时保留已知
          ID，来源标为未采集。实际激活另查运行记录。
        </p>
        <h3>涉及指标与提到指标</h3>
        <p>“那上个月呢？”可以沿用上文的支付 GMV。本轮没有点名指标，完成任务仍需要指标。</p>
        <h3>口径歧义与冲突</h3>
        <p>
          销售额可指支付 GMV
          或确认收入，条件不足以选择时存在歧义。当用户同时要求只按支付成功、只按确认收入统计，且两者确认事件不同，记录口径冲突和来源。
        </p>
        <p>
          业务口径数量按含义去重。0 个表示无口径，1
          个或多个表示有口径。未知数量时可保留独立的存在性判断。实际可见版本数单独记录。
        </p>
        <h3>缺失原因</h3>
        <dl className="eval-facts">
          {valueSets.missing.map(({ value, label, description }) => (
            <div key={value}>
              <dt>{label}</dt>
              <dd>{description}</dd>
            </div>
          ))}
        </dl>
        <p>否、0 和空列表都是已知值。金标待标注与不适用均不影响特征完整性。</p>
      </div>
    </Modal>
  );
}

function DynamicOptions({ client, kind }: { client: Client; kind: keyof EvalPool["options"] }) {
  const { value, error, retry } = useRead<EvalPool["options"]>(client, "options?kind=run");
  const choices = value?.[kind];
  return (
    <>
      <h3>当前工作区取值{choices && ` · ${choices.length} 项`}</h3>
      <p className="eval-muted">
        按当前工作区可见的候选样本去重。{kind === "skill" && "技能按名称展示，名称缺失时显示 ID。"}
      </p>
      {!choices ? (
        <Reading error={error} retry={retry} label="正在加载工作区取值…" />
      ) : choices.length ? (
        <ul className="eval-field-choices" aria-label="当前工作区取值">
          {choices.map((choice) => (
            <li className="eval-tag" key={choice}>
              {choice}
            </li>
          ))}
        </ul>
      ) : (
        <p role="status">当前工作区暂无可见取值。</p>
      )}
    </>
  );
}

function FeatureDetail({
  field,
  coverage,
  client,
  onClose,
}: {
  field: Feature;
  coverage: CoverageRead;
  client: Client;
  onClose: () => void;
}) {
  return (
    <Modal
      placement="right"
      title={field.name}
      open
      onClose={onClose}
      footer={<UiButton onClick={onClose}>知道了</UiButton>}
    >
      <div className="eval-drawer eval-field-detail">
        <code className="eval-id">{field.path}</code>
        <div className="eval-line">
          <span>{field.group}</span>
          <span className="eval-tag" data-tone={field.level}>
            {field.level} {levels[field.level][0]}
          </span>
          <span className="eval-tag">{field.type}</span>
        </div>
        <CoverageDetail fieldKey={field.key} reading={coverage} />
        {field.question && (
          <>
            <h3>评测问题</h3>
            <p>{field.question}</p>
          </>
        )}
        {field.dynamic && <DynamicOptions client={client} kind={field.dynamic} />}
        {field.options.length > 0 && (
          <>
            <h3>取值列表 · {field.options.length} 项</h3>
            <div className="eval-table eval-field-values">
              <table aria-label="取值列表">
                <colgroup>
                  <col style={{ width: "28%" }} />
                  <col style={{ width: "21%" }} />
                  <col />
                </colgroup>
                <thead>
                  <tr>
                    <th>编码</th>
                    <th>名称</th>
                    <th>含义</th>
                  </tr>
                </thead>
                <tbody>
                  {field.options.map(({ value, label, description }) => (
                    <tr key={value}>
                      <td>
                        <code>{value}</code>
                      </td>
                      <td>{label}</td>
                      <td>{description}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
        <h3>采集与使用</h3>
        <dl className="eval-facts">
          <div>
            <dt>采集方式</dt>
            <dd>{field.collection}</dd>
          </div>
          <div>
            <dt>现有来源</dt>
            <dd>{field.source}</dd>
          </div>
          <div>
            <dt>取值规则</dt>
            <dd>{field.rule}</dd>
          </div>
          <div>
            <dt>接入前评审</dt>
            <dd>{feasibility[field.status]}</dd>
          </div>
          <div>
            <dt>候选筛选</dt>
            <dd>{field.filterable ? "支持" : "不支持"}</dd>
          </div>
          <div>
            <dt>分布统计</dt>
            <dd>{field.aggregatable ? "支持" : "不支持"}</dd>
          </div>
          <div>
            <dt>人工标注</dt>
            <dd>{field.annotatable ? "仅在入库预览时补充缺失的业务场景" : "不支持"}</dd>
          </div>
        </dl>
      </div>
    </Modal>
  );
}

function valuePreview(field: Feature) {
  if (field.dynamic) return "动态选项";
  const names = field.options
    .slice(0, 2)
    .map((option) => option.label)
    .join("、");
  return field.options.length > 2 ? `${names}等\u00a0${field.options.length}\u00a0项` : names;
}

export function Dictionary({ active, client }: { active?: string; client: Client }) {
  const level = kinds.find((k) => k === active) ?? "P0";
  const coverage = useRead<EvalCoverage>(client, "coverage?kind=run");
  const [query, setQuery] = useState(""),
    [group, setGroup] = useState(""),
    [status, setStatus] = useState(""),
    [type, setType] = useState(""),
    [ability, setAbility] = useState("");
  const [open, setOpen] = useState<"legend" | Feature | null>(null);
  const keyword = query.trim().toLowerCase();
  const capability = abilities.find(([key]) => key === ability)?.[0];
  const match = registry.filter(
    (field) =>
      (!group || group === field.group) &&
      (!status || !coverage.value || status === coverageFor(coverage.value, field.key)?.status) &&
      (!type || type === field.type) &&
      (!capability || field[capability]) &&
      (!keyword || matches(field, keyword)),
  );
  const rows = match.filter((row) => level === "all" || row.level === level);
  const core = level === "P0";
  function clear() {
    setQuery("");
    setGroup("");
    setStatus("");
    setType("");
    setAbility("");
    location.hash = "dictionary/all";
  }
  return (
    <>
      <UiPageHeading title="特征字典">
        <span className="eval-count">v{dictionaryVersion}</span>
        <UiButton variant="secondary" onClick={() => setOpen("legend")}>
          <BookOpen size={16} aria-hidden="true" />
          取值与缺失说明
        </UiButton>
      </UiPageHeading>
      <div className="eval-line" role="group" aria-label="评测价值等级">
        {kinds.map((key) => (
          <UiButton
            key={key}
            data-level={key}
            variant="quiet"
            aria-pressed={key === level}
            onClick={() => {
              location.hash = "dictionary/" + key;
            }}
          >
            {key === "all" ? "全部" : key + " " + levels[key][0]}{" "}
            <span>
              {key === "all" ? match.length : match.filter((item) => item.level === key).length}
            </span>
          </UiButton>
        ))}
        <span className="eval-end" role="status">
          共 {rows.length} 项
        </span>
      </div>
      <p className="eval-muted">
        {level === "all" ? "可按评测价值、分组、类型和使用能力组合筛选。" : levels[level][1]}
      </p>
      <div className="eval-line eval-searches">
        <SearchBox label="搜索特征、字段或枚举值" value={query} change={setQuery} />
        <select aria-label="特征分组" value={group} onChange={(e) => setGroup(e.target.value)}>
          <option value="">全部分组</option>
          {groups.map((g) => (
            <option key={g}>{g}</option>
          ))}
        </select>
        <select
          aria-label="采集状态"
          value={coverage.value ? status : ""}
          disabled={!coverage.value}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">采集状态</option>
          {Object.entries(coverageStates).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
        <select aria-label="数据类型" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">全部类型</option>
          {types.map((item) => (
            <option key={item}>{item}</option>
          ))}
        </select>
        <select aria-label="使用能力" value={ability} onChange={(e) => setAbility(e.target.value)}>
          <option value="">全部能力</option>
          {abilities.map(([key, label]) => (
            <option key={key} value={key}>
              支持{label}
            </option>
          ))}
        </select>
        <UiButton variant="quiet" onClick={clear}>
          清空筛选
        </UiButton>
      </div>
      <CoverageNotice reading={coverage} />
      {rows.length ? (
        <div
          className="eval-table eval-fields"
          tabIndex={0}
          role="region"
          aria-label="特征价值与采集情况"
        >
          <table>
            <colgroup>
              <col style={{ width: "20%" }} />
              <col style={{ width: 82 }} />
              <col style={{ width: 88 }} />
              <col style={{ width: 128 }} />
              <col style={{ width: "16%" }} />
              <col style={{ width: 128 }} />
              <col />
            </colgroup>
            <thead>
              <tr>
                <th>特征 / 字段</th>
                <th>评测价值</th>
                <th>采集状态</th>
                <th>覆盖率</th>
                <th>类型 / 取值</th>
                <th>使用能力</th>
                <th>{core ? "评测问题" : "采集方式 / 来源"}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((field) => (
                <tr key={field.key}>
                  <td>
                    <button
                      className="eval-link"
                      aria-label={field.name}
                      aria-haspopup="dialog"
                      onClick={() => setOpen(field)}
                    >
                      <strong>
                        {field.name}
                        <ChevronRight size={14} aria-hidden="true" />
                      </strong>
                      <small>{field.group}</small>
                      <code>{field.path}</code>
                    </button>
                  </td>
                  <td>
                    <span className="eval-tag" data-tone={field.level}>
                      {field.level} {levels[field.level][0]}
                    </span>
                  </td>
                  <CoverageColumns row={coverageFor(coverage.value, field.key)} />
                  <td>
                    {field.type}
                    <small>{valuePreview(field)}</small>
                  </td>
                  <td>
                    {abilities
                      .filter(([key]) => field[key])
                      .map(([, name]) => name)
                      .join(" · ") || <small>仅查看</small>}
                  </td>
                  <td>
                    {core ? (
                      field.question
                    ) : (
                      <>
                        {field.collection}
                        <small>{field.source}</small>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="eval-empty">没有符合条件的特征，可切换价值等级或清空筛选查看全部。</p>
      )}
      {open === "legend" ? (
        <Legend onClose={() => setOpen(null)} />
      ) : (
        open && (
          <FeatureDetail
            field={open}
            coverage={coverage}
            client={client}
            onClose={() => setOpen(null)}
          />
        )
      )}
    </>
  );
}
