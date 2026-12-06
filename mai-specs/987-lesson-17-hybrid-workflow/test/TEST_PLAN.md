# 987 测试与验收计划

> 需求：[PRD](../spec/PRD.md)｜方案：[TECH_DESIGN](../design/TECH_DESIGN.md)｜评审：[design_review](../review/design_review.md)｜日期：2026-12-06

## 范围

三个场景（动态 JS、固定预算提案、复盘 Skill）、资产保存/复用/管理、RunWaiting、execution.node、Chat 预设/保存卡/资产页。M1/M2 原有的无计划、Todo、预算、停止与取消必须继续通过。

## 自动化覆盖

| 需求 | 测试 | 状态 |
| --- | --- | --- |
| 资产保存/去重/改名/停用/作用域 | `test_workflows.py::test_asset_*`、`test_workflow_api_assets_and_drafts` | 通过 |
| 保存邀请/过期/归属 | `test_drafts_are_owner_scoped_and_expire` | 通过 |
| JS runner/并行/非法脚本 | `test_runner_supports_parallel_and_rejects_invalid_script` | 通过（Node 可用时） |
| 动态脚本/三 profile/保存邀请/复用 | `test_dynamic_workflow_runs_profiles_and_creates_draft` | 通过（Fake Retail） |
| 固定提案待审 | `test_budget_proposal_waits_for_human` | 通过 |
| 复盘两周期/缺数 | `test_weekly_review_handles_two_periods_and_gap` | 通过 |
| Run 触发 showcase | `test_weekly_showcase_bypasses_model_loop`、`test_budget_showcase_commits_waiting_terminal` | 通过 |
| SSE execution.node / waiting / save | Web `analysis-run.test.ts` | 通过 |
| 既有 M1/M2 回归 | Agent 全量、Web 全量 | 通过 |

## AC 状态

| AC | 结果 | 说明 |
| --- | --- | --- |
| AC-01、AC-03～AC-06、AC-08、AC-09、AC-12、AC-14 | 受控通过 | Fake Retail / API / Node runner |
| AC-02 | 受控通过 | 跨作用域与 API 校验 |
| AC-07、AC-11、AC-15 | 部分 | 无模型目录/工具注册；自动复用为关键词启发 |
| AC-10、AC-13、AC-16、AC-18 | 部分 | Chat/资产页逻辑与构建；浏览器未执行；工具入口未接 |
| AC-17、AC-19 | 部分 | 基础执行树；MCP/Sandbox 仅字段位 |

## 待验

1. 真实发布 Retail、真实模型、重启后资产复用。
2. 浏览器三条预设、保存/改名/停用、并行树、390 px 与键盘。
3. 固定提案工具入口与综合分析触发阈值。
4. 资产目录作为模型工具的自动发现/调用。
