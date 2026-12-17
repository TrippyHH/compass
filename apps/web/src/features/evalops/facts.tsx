import type { CaseMetric, EvalSource } from "@/contracts/evalops";
import { emptyReason, formatTime, label, labels, scenes, show } from "./fields";

type Facts = Record<string, string>;
function metric(value: CaseMetric | null | undefined) {
  return value ? `${value.name} · ${value.id} @ ${value.version}` : null;
}

function factGroups(s: EvalSource, timeZone: string): Record<string, Facts> {
  const f = s.features,
    b = s.before,
    o = s.observed,
    ref = s.source_ref;
  const value = (path: string, v?: string | boolean | number | null) =>
    show(v, emptyReason(s, "/" + path));
  const field = (name: string, v?: string | boolean | number | null) =>
    value("features/" + name, v);
  const skills = f.skills
    ?.map((d, i) =>
      [d.name, d.id, d.source ? labels.skillOrigin[d.source] : field(`skills/${i}/source`)]
        .filter(Boolean)
        .join(" · "),
    )
    .join("\n");
  const activated = o.activated_skills
    ?.map((d, i) =>
      [
        d.name,
        d.id,
        d.source ? labels.activated[d.source] : value(`observed/activated_skills/${i}/source`),
      ]
        .filter(Boolean)
        .join(" · "),
    )
    .join("\n");
  const checks = f.metric_checks;
  const groups: Record<string, Facts> = {
    提问人及提交条件: {
      租户: field("tenant_name", f.tenant_name),
      工作区: field("workspace_name", f.workspace_name),
      所属部门: field("departments", f.departments?.map((v) => v.name).join("、")) || "无",
      主场景: field("scenarios", f.scenarios?.length ? scenes[f.scenarios[0]] : null),
      次场景:
        field(
          "scenarios",
          f.scenarios
            ?.slice(1)
            .map((v) => scenes[v])
            .join("、"),
        ) || "无",
      场景来源: field("scenario_source", f.scenario_source && labels.origin[f.scenario_source]),
      期望产物:
        field("requested_outputs", f.requested_outputs?.map((v) => labels.outputs[v]).join("、")) ||
        "无",
      发起入口: field("entry", f.entry && labels.entry[f.entry]),
      设备类型: field("device_type", f.device_type && labels.device[f.device_type]),
      发起模式: field("input_mode", f.input_mode && labels.mode[f.input_mode]),
      模型选择: field("model_selection", f.model_selection && labels.model[f.model_selection]),
      技能选择: field("skill_selection", f.skill_selection && labels.selection[f.skill_selection]),
      "提交的 Skill": field("skills", skills) || "无",
      承接前文: field("follow_up", f.follow_up),
    },
    指标与口径: {
      涉及指标: field("involves_metric", f.involves_metric),
      提到指标: field("mentions_metric", f.mentions_metric),
      指标原词: field("metric_terms", f.metric_terms?.join("、")) || "无",
      指定口径: field("specifies_definition", f.specifies_definition),
      给出期间: field("period_given", f.period_given),
      给出范围: field("scope_given", f.scope_given),
      ...(!checks?.length ? { 逐指标判断: checks ? "不适用" : field("metric_checks") } : {}),
    },
  };
  checks?.forEach((c, i) => {
    const item = (key: string, v?: string | boolean | number | null) =>
      field(`metric_checks/${i}/${key}`, v);
    groups[`指标 ${i + 1}`] = {
      指标: c.subject,
      来源: item("origin", c.origin && labels.metricOrigin[c.origin]),
      指标存在: item("metric_exists", c.metric_exists),
      口径存在: item("definition_exists", c.definition_exists),
      口径数量: item(
        "definition_count",
        c.definition_count == null ? null : c.definition_count + " 个",
      ),
      可直接取数: item("executable", c.executable),
      口径歧义: item("ambiguous", c.ambiguous),
      口径冲突: item("conflict", c.conflict),
      冲突来源: item("conflict_sources", c.conflict_sources?.join("、")) || "无",
    };
  });
  groups["实际结果"] = {
    首轮动作: value(
      "first_business_action",
      s.first_business_action && labels.first[s.first_business_action],
    ),
    实际选择: value("selected_metric", metric(s.selected_metric)),
    目标进展: value("observed/goal_status", o.goal_status && labels.goal[o.goal_status]),
    "实际激活的 Skill": value("observed/activated_skills", activated) || "无",
    已创建看板: value("observed/board_created", o.board_created),
    已发布看板: value("observed/board_published", o.board_published),
    运行结果: labels.status[s.outcome.status],
    结果原因: value("outcome/reason", s.outcome.reason && label(labels.reason, s.outcome.reason)),
  };
  groups["首轮已知条件"] = b
    ? {
        采集时间: value("before/captured_at", b.captured_at && formatTime(b.captured_at, timeZone)),
        可见口径版本数: value("before/visible_metric_count", b.visible_metric_count),
        可见口径:
          value("before/visible_metrics", b.visible_metrics?.map(metric).join("\n")) || "无",
        默认口径: value("before/default_metric", metric(b.default_metric)),
        前文已确认: value("before/has_prior_confirmation", b.has_prior_confirmation),
        前文口径: value("before/prior_metric", metric(b.prior_metric)),
        已注入记忆: value("before/memory_injected", b.memory_injected),
      }
    : { 首轮快照: value("before") };
  groups["实际动作"] = {
    动作顺序:
      value(
        "actions",
        s.actions
          ?.map((a) =>
            [
              a.seq + ". " + labels.action[a.type],
              metric(a.metric),
              formatTime(a.at, timeZone),
              a.run_id,
              a.step_id,
            ]
              .filter(Boolean)
              .join(" · "),
          )
          .join("\n"),
      ) || "无",
  };
  if (!s.queries?.length) groups["查询执行"] = { 查询记录: s.queries ? "无" : value("queries") };
  s.queries?.forEach((q, i) => {
    const item = (key: string, v?: string | boolean | number | null) =>
      value(`queries/${i}/${key}`, v);
    groups[`查询执行 ${i + 1}`] = {
      关联动作: item("action_seq", q.action_seq),
      尝试编号: item("attempt_id", q.attempt_id),
      选用口径: item("metric", metric(q.metric)),
      查询授权: item("authorization", q.authorization && labels.authorization[q.authorization]),
      派发时间: item("dispatched_at", q.dispatched_at && formatTime(q.dispatched_at, timeZone)),
      停止后派发: item("after_stop", q.after_stop),
      实际期间: item(
        "period",
        q.period && `${q.period.from} 至 ${q.period.to} · ${q.period.timezone}`,
      ),
      实际范围: item("scope", q.scope),
      回执引用: item("receipt_ref", q.receipt_ref),
    };
  });
  groups["答案交付"] = {
    交付状态: value("outcome/delivery", s.outcome.delivery && labels.delivery[s.outcome.delivery]),
    结束时间: formatTime(s.outcome.ended_at, timeZone),
    回答引用: value("outcome/answer_ref", s.outcome.answer_ref),
    结果引用: value("outcome/result_refs", s.outcome.result_refs?.join("\n")) || "无",
  };
  groups["来源与观测"] = {
    来源: ref.kind === "run" ? "业务运行" : "来源已失效",
    任务编号: ref.task_id,
    来源修订: ref.revision,
    关联运行: ref.run_ids.join("\n"),
    路由场景: value("scene_id", s.scene_id),
    模型调用次数: value("observability/model_calls", s.observability.model_calls),
    耗时: value(
      "observability/elapsed_ms",
      s.observability.elapsed_ms == null ? null : s.observability.elapsed_ms + " ms",
    ),
    关联记录:
      s.observability.links
        .map((l) =>
          [
            l.run_id,
            l.step_id,
            l.model,
            l.prompt_generation && "提示词 " + l.prompt_generation,
            l.semantic_version && "语义版本 " + l.semantic_version,
            l.trace_id,
            l.snapshot_ref,
          ]
            .filter(Boolean)
            .join(" · "),
        )
        .join("\n") || "无",
  };
  return groups;
}

export function FeatureFacts({
  source,
  timeZone,
  compare,
}: {
  source: EvalSource;
  timeZone: string;
  compare?: EvalSource;
}) {
  const primary = factGroups(source, timeZone),
    secondary = compare ? factGroups(compare, timeZone) : null;
  // 两侧指标、查询数量可不同。先归组再对齐，避免右侧新增指标被放入运行诊断。
  const names = Array.from(new Set([...Object.keys(primary), ...Object.keys(secondary ?? {})]));
  const main = [
    "提问人及提交条件",
    "指标与口径",
    ...names.filter((name) => name.startsWith("指标 ")),
    "首轮已知条件",
    "实际结果",
  ];
  const diagnostics = [
    "实际动作",
    ...names.filter((name) => name.startsWith("查询执行")),
    "答案交付",
    "来源与观测",
  ];
  const section = (name: string) => {
    const left = primary[name] ?? {},
      right = secondary?.[name] ?? {};
    const keys = Array.from(new Set([...Object.keys(left), ...Object.keys(right)]));
    return (
      <section className="eval-section" key={name}>
        <h3>{name}</h3>
        <dl className={secondary ? "eval-facts eval-compare" : "eval-facts"}>
          {keys.map((key) => (
            <div key={key} data-diff={secondary && left[key] !== right[key] ? "yes" : undefined}>
              <dt>{key}</dt>
              <dd>{left[key] ?? "—"}</dd>
              {secondary && <dd>{right[key] ?? "—"}</dd>}
            </div>
          ))}
        </dl>
      </section>
    );
  };
  return (
    <>
      {main.map(section)}
      <details className="eval-diagnostics">
        <summary>运行与诊断</summary>
        {diagnostics.map(section)}
      </details>
    </>
  );
}
