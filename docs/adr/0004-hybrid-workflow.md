# 0004 · 第 17 课混合工作流

日期：2026-12-06。状态：active。依据：第 17 课 [PRD](../../mai-specs/987-lesson-17-hybrid-workflow/spec/PRD.md) 与[方案](../../mai-specs/987-lesson-17-hybrid-workflow/design/TECH_DESIGN.md)。

## 背景

第 16 课已有单一 ReAct Run、Todo、验证、预算与停止。第 17 课需要三个能力：Agent 生成/保存/复用 JS 工作流、程序固定预算提案、Skill 复盘脚本，并在 Chat 中显示统一执行过程。当前仓库 Agent 主库为 0003，没有课程方案引用的 0006/0007 与 tools/harness 体系。

## 决策

1. **场景共用 Run**：新增 `HybridWorkflows`，由 `RunCommand.showcase` 或明确业务意图触发；外层 RunControl 仍持有终态、取消与预算。
2. **JS 运行**：独立 Node 进程使用 `vm` 执行脚本；guest 只有 `args/agent/parallel`，无 require/process/网络，禁用代码生成；JSON 行帧限制 64 KiB、源 16 KiB、最多 3 个子任务、60 秒执行上限。它不是第 18 课的强 Sandbox。
3. **SubAgent profiles**：渠道对比、商品贡献、口径复核与渠道概览为确定性只读 profile，各自持有证据并返回结构化结果；本轮不启动额外模型。
4. **资产**：Agent 0004 新增 `workflow_asset`，按租户/工作区/用户隔离，按入口契约 + 源码摘要去重；保存邀请 30 分钟，确认只提交名称。
5. **待审**：固定提案产出 `RunWaiting`（`budget_decision`），候选调整额 -50 元、上限 100 元，不写实际预算；第 19 课接持久审批。
6. **执行节点**：`compass.run` 追加 `execution.node` 快照，覆盖 Workflow、Skill、SubAgent；主模型/工具继续用既有事件。
7. **课程适配**：迁移编号 0004；资产目录/模型工具选择与 QuickJS 强隔离列为后续增量，不用“已实现”描述。

## 影响

- Node 运行时必须在开发环境或 Agent 镜像内可用；容器构建阶段复制 Node 二进制。
- 资产接口依赖 0004；普通 Chat 与三场景在未迁移库上仍可运行。
- 资产源码以只读文本展示，不注入系统提示词；保存邀请只在成功且新脚本核验通过后发布。
- 真实模型、发布 Retail、重启复用与浏览器验收仍需部署环境补验。

## 验收

- Agent 257 passed / 1 skipped；Web 84 passed；lint/typecheck/build、契约与 SQL 检查通过。
- 受控 Node runner、Fake Retail、SQLite 资产/邀请/API 用例通过。
- 未验证：真实 Retail/模型、重启后复用、浏览器三预设/390px/键盘、工具入口与完整模型 SubAgent。
