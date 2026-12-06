# 986: 第 18 课：统一工具执行、MCP 与 Sandbox

> Feature 986｜Profile standard｜状态：M4 垂直切片已实现；OpenSandbox 计算已接入，NFS/MCP/审批恢复未交付。

| 项 | 值 |
|---|---|
| Phase | review |
| Profile | standard |
| 优先级 | P1 |
| 负责人 | hujianlei |
| 目标日期 | 待填 |
| 涉及子系统 | agent,web |

## 一句话描述

把内置工具纳入统一注册/策略/派发，增加受限 Python 分析、Artifact 登记读取和副作用审批等待，并为批次与故障分类提供可验证入口。

## 有效来源

- 需求：[PRD](spec/PRD.md)（FR-01～FR-09、AC-01～AC-13）。
- 适配方案：[TECH_DESIGN](design/TECH_DESIGN.md)（当前分支已接入本机 OpenSandbox Docker runtime；NFS/MCP 未交付）。
- 评审：[design_review](review/design_review.md)、[code_review](review/code_review.md)。
- 测试：[TEST_PLAN](test/TEST_PLAN.md)。
- 实施：[IMPLEMENTATION](IMPLEMENTATION.md)。

## 关键决策

- 新增 `tools/`：`ToolRegistry`、`ToolDispatcher`、`ToolPolicy`、`ArtifactStore`，新工具走统一 preflight/审批/预算/派发。
- `python_analysis` 在启用时通过 OpenSandbox SDK 创建独立 Docker Sandbox，写入固定 runner/输入并执行；结束 `destroy()`，Artifact 字节在 Run 内登记。未启用时保留本地子进程用于无 Docker 的单元测试。
- `apply_budget` 为 external_write + approval_required：Dispatcher 在调用 handler 前抛审批，Executor 提交 `RunWaiting`，零副作用。
- 批次支持 serial/parallel 与失败停止/继续；本切片只接入 Dispatcher 单元测试，Agent 主循环仍串行派发。
- 分析对话不再暴露计划/轮次/时限；复杂任务由 Agent 的多步入口自动列计划，轮次/时限进入“主 Agent”治理页默认策略。
- 执行树嵌套列表跨列展示，工作流与 SubAgent 统一位于“分析过程”标题下。
- OpenSandbox 使用本机 Docker runtime；NFS-Ganesha、MCP、持久审批/恢复不实现。

## 交付范围

- Agent：`tools/`、`python-runner/`、RunWaiting approval、RunCompleted artifacts、系统提示。
- Web：审批等待卡、Artifact 图片卡、Artifact/Approval 契约。
- 不做：MCP 配置/发现/调用、NFS 工作卷、跨进程 Artifact、审批 API/恢复、完整资源/网络策略。

## 当前验收

`python_analysis` 计算/图表、Artifact 读取、审批零副作用、未知/非法工具、批次顺序与并发上限均有测试。真实 OpenSandbox 计算与 PNG 产物已通过 Docker 验证；MCP、NFS、重启后审批恢复未验证；详见 [TEST_PLAN](test/TEST_PLAN.md)。