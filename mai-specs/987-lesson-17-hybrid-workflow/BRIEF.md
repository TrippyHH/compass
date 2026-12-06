# 987: 第 17 课：从自主循环到混合编排

> Feature 987｜Profile standard｜状态：首个可运行切片实现中；需求包、后端工作流资产/运行器/三场景、Chat 入口与资产页已落地，测试与验收记录见 TEST_PLAN。

| 项 | 值 |
|---|---|
| Phase | review |
| Profile | standard |
| 优先级 | P1 |
| 负责人 | hujianlei |
| 目标日期 | 待填 |
| 涉及子系统 | agent,web |

## 一句话描述

在同一 Autonomous Agent 上演示动态 JS 工作流的生成/保存/复用、固定预算提案双入口，以及复盘 Skill 的确定性脚本。

## 背景

第 16 课已交付自主查数、Todo 计划、验证、预算与停止。第 17 课用三个 Retail 场景验证重复任务沉淀、程序固定流程复用和复盘规则脚本化。

## 有效来源与阶段记录

- 需求来源：[PRD](spec/PRD.md)（FR-01～FR-11、BR-01～BR-06、NFR-01、AC-01～AC-19）。
- 技术方案：[TECH_DESIGN](design/TECH_DESIGN.md)（按本仓库 0003/第 16 课基线与 Node vm runner 适配）。
- 方案评审：[design_review](review/design_review.md)。
- 实施记录：[IMPLEMENTATION](IMPLEMENTATION.md)。
- 代码评审：[code_review](review/code_review.md)（有条件合并；Node vm/确定性 profile 等边界保留）。
- 测试计划：[TEST_PLAN](test/TEST_PLAN.md)。

## 关键决策

- 复用现有 Agent Run、Retail 绑定、RunControl、预算与终态；新增 `HybridWorkflows` 协调三个场景。
- JS 工作流在独立 Node 进程中用 `vm` 执行，guest 无 require/process，禁用代码生成；Host 通过有界 JSON 帧校验 profile 与参数。
- SubAgent 采用确定性只读 profile（渠道、商品、口径复核），不启动额外模型；模型自主子任务留待后续课。
- 工作流资产持久化到 Agent 主库 `workflow_asset`（迁移 0004），按租户/工作区/用户隔离，按入口契约和源码摘要去重。
- 新脚本核验成功后才创建 30 分钟保存邀请；确认只提交名称，资产去重与版本由服务端控制。
- 固定预算提案停在 `RunWaiting`，课堂不写实际预算；复盘 Skill 脚本随代码版本交付。
- Chat 提供三个预设、保存卡、等待卡、执行节点与 Workflow 管理页；MCP/Sandbox 仅保留协议字段位。

## 范围

- Agent：`workflows/`、`workflow_api.py`、`workflow-runner/`、迁移 0004、RunWaiting/执行节点、内置 SKILL 与脚本。
- Web：三预设、保存确认、等待卡、执行树、作者资产页、BFF 工作流路由。
- 不做：完整 QuickJS WASM、模型驱动 SubAgent、MCP、通用 Sandbox、持久审批与 Run 恢复。

## 验收

以 PRD AC-01～AC-19 为准。当前实现覆盖三场景受控路径、资产保存/改名/停用/复用与缺数处理；真实 Retail、真实模型、重启复用与浏览器完整验收见 [TEST_PLAN](test/TEST_PLAN.md)。