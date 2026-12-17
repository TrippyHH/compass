"use client";

import { useId, useMemo, useState } from "react";
import {
  BookOpen,
  Bot,
  Box,
  BrainCircuit,
  Check,
  ChevronDown,
  CircleAlert,
  CirclePause,
  GitFork,
  LoaderCircle,
  MessageSquareText,
  Plug,
  Workflow,
  Wrench,
} from "lucide-react";
import { executionActive, type ExecutionNode } from "@/contracts/execution-node";
import { UiCodeBlock } from "./code-block";

const icons = {
  model: BrainCircuit,
  narration: MessageSquareText,
  tool: Wrench,
  workflow: Workflow,
  skill: BookOpen,
  subagent: Bot,
  group: GitFork,
};
const labels = {
  model: "分析",
  narration: "说明",
  tool: "工具",
  workflow: "Workflow",
  skill: "Skill",
  subagent: "SubAgent",
  group: "执行分组",
};
const statuses = {
  preparing: "准备中",
  running: "进行中",
  completed: "完成",
  empty: "无数据",
  failed: "未完成",
  canceled: "已停止",
  waiting: "待处理",
  incomplete: "结果待确认",
};

function NodeCard({
  node,
  childrenByParent,
  nodesById,
  active,
  defaultExpanded,
}: {
  node: ExecutionNode;
  childrenByParent: ReadonlyMap<string | null, ExecutionNode[]>;
  nodesById: ReadonlyMap<string, ExecutionNode>;
  active: boolean;
  defaultExpanded: boolean;
}) {
  const panelId = useId();
  const [open, setOpen] = useState(
    defaultExpanded || ["model", "workflow", "group"].includes(node.kind),
  );
  const children = childrenByParent.get(node.id) ?? [];
  const Icon = icons[node.kind];
  const status = !active && executionActive(node) ? "incomplete" : node.status;
  const spinning = status === "running" || status === "preparing";
  const display = node.display;
  const parallel = node.kind === "group" && node.scheduling === "parallel";
  const elapsed =
    node.endedAtMs == null ? null : Math.max(0, (node.endedAtMs - node.startedAtMs) / 1000);
  const badge = node.kind === "group" ? (parallel ? "并行" : "顺序") : labels[node.kind];
  return (
    <li
      className="ui-execution-node"
      data-kind={node.kind}
      data-status={status}
      data-node-id={node.id}
    >
      <button
        className="ui-execution-heading"
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
      >
        <span className="ui-execution-icon">
          <Icon size={18} aria-hidden="true" />
        </span>
        <span className="ui-execution-heading-content">
          <span className="ui-execution-title">{node.title}</span>
          <span className="ui-execution-meta">
            <span>{badge}</span>
            {node.origin?.kind === "mcp" && (
              <span>
                <Plug size={12} aria-hidden="true" /> MCP ·{" "}
                {node.origin.serverName ?? node.origin.serverId}
              </span>
            )}
            {node.origin?.kind === "builtin" && node.kind === "tool" && <span>内置</span>}
            {node.executor?.kind === "sandbox" && (
              <span>
                <Box size={12} aria-hidden="true" /> Sandbox
                {node.executor.runtime ? ` · ${node.executor.runtime}` : ""}
              </span>
            )}
            {node.executor?.kind === "quickjs" && (
              <span>
                <Box size={12} aria-hidden="true" /> QuickJS
              </span>
            )}
            {node.workflow && (
              <span>
                {
                  { generated: "本次生成", reused: "资产复用", fixed: "固定流程" }[
                    node.workflow.mode
                  ]
                }
                {node.workflow.version ? ` · v${node.workflow.version}` : ""}
              </span>
            )}
            {node.skill && (
              <span>
                v{node.skill.version} · {node.skill.stage === "load" ? "加载" : "脚本"}
              </span>
            )}
            {children.length > 0 && (
              <span>
                {children.length} 个{parallel ? "分支" : "步骤"}
              </span>
            )}
            {elapsed !== null && <span>{elapsed < 1 ? "< 1" : elapsed.toFixed(1)} 秒</span>}
          </span>
        </span>
        <span className="ui-execution-status">
          {spinning ? (
            <LoaderCircle className="analysis-loading-spinner" size={14} aria-hidden="true" />
          ) : status === "completed" ? (
            <Check size={14} aria-hidden="true" />
          ) : status === "failed" || status === "incomplete" ? (
            <CircleAlert size={14} aria-hidden="true" />
          ) : status === "waiting" ? (
            <CirclePause size={14} aria-hidden="true" />
          ) : null}
          {statuses[status]}
        </span>
        <ChevronDown className="ui-execution-chevron" size={16} aria-hidden="true" />
      </button>
      <div id={panelId} className="ui-execution-body" hidden={!open}>
        {node.summary && <p className="ui-execution-summary">{node.summary}</p>}
        {Boolean(node.dependsOn?.length) && (
          <p className="ui-execution-dependencies">
            依赖：{node.dependsOn?.map((id) => nodesById.get(id)?.title ?? "前序步骤").join("、")}
          </p>
        )}
        {display?.policy === "preview" && (display.inputPreview || display.outputPreview) && (
          <div className="ui-execution-previews">
            {display.inputPreview && (
              <UiCodeBlock
                title="调用输入摘要"
                language={display.language}
                code={display.inputPreview}
              />
            )}
            {display.outputPreview && (
              <UiCodeBlock
                title="调用结果摘要"
                language={display.language}
                code={display.outputPreview}
              />
            )}
          </div>
        )}
        {children.length > 0 && (
          <ol
            className={
              parallel ? "ui-execution-children ui-execution-parallel" : "ui-execution-children"
            }
            aria-label={parallel ? "并行分支" : `${node.title}的执行步骤`}
          >
            {children.map((child) => (
              <NodeCard
                key={child.id}
                node={child}
                childrenByParent={childrenByParent}
                nodesById={nodesById}
                active={active}
                defaultExpanded={defaultExpanded}
              />
            ))}
          </ol>
        )}
        {!node.summary && !children.length && !display?.inputPreview && !display?.outputPreview && (
          <p className="ui-execution-summary">
            {spinning ? "正在执行，进度将自动更新。" : statuses[status]}
          </p>
        )}
      </div>
    </li>
  );
}

export function UiExecutionTree({
  nodes,
  active = true,
  defaultExpanded = false,
}: {
  nodes: readonly ExecutionNode[];
  active?: boolean;
  defaultExpanded?: boolean;
}) {
  const { childrenByParent, nodesById } = useMemo(() => {
    const childrenByParent = new Map<string | null, ExecutionNode[]>();
    const nodesById = new Map(nodes.map((node) => [node.id, node]));
    for (const node of nodes) {
      const key = node.parentId ?? null;
      childrenByParent.set(key, [...(childrenByParent.get(key) ?? []), node]);
    }
    return { childrenByParent, nodesById };
  }, [nodes]);
  return (
    <ol className="ui-execution-tree" aria-label="执行过程">
      {(childrenByParent.get(null) ?? []).map((node) => (
        <NodeCard
          key={node.id}
          node={node}
          childrenByParent={childrenByParent}
          nodesById={nodesById}
          active={active}
          defaultExpanded={defaultExpanded}
        />
      ))}
    </ol>
  );
}
