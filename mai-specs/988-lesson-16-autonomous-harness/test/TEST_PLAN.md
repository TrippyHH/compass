# 988 测试与验收计划

> 需求：[PRD](../spec/PRD.md)｜方案：[TECH_DESIGN](../design/TECH_DESIGN.md)｜评审：[design_review](../review/design_review.md)｜记录日期：2026-12-06
> 判定规则：自动测试只证明受控路径；真实模型、真实发布库与浏览器业务验收分别记录，不以单测替代。

## 1. 范围与依据

本课新增 Agent 受控执行（计划、验证、预算、停止、人工移交、临时查数）与 Web Chat 展示（计划浮条、临时查数、过程摘要、商品 SPU）。M1 的无计划路径、Retail 只读范围、终止与 CSV 必须继续通过。

## 2. 已有与新增测试覆盖

| 需求 / 业务行为 | 测试或入口 | 覆盖范围 | 仍需补验 |
| --- | --- | --- | --- |
| AC-01 直接行动/先列计划/中途规划 | `apps/agent/tests/test_autonomy.py` | 三条路径、计划要求拒绝、同一 Run 复用观察 | 真实模型能否稳定规划 |
| AC-02 依赖与无效更新 | 同上 | 版本冲突、依赖拒绝、无环、终态不可移除、跳过原因 | — |
| AC-03 步骤与结论验证 | 同上 | 规则/Schema/工具结果三层、金额与排名、普通回答拦截 | 真实查询的金额口径 |
| AC-04 有限重查与修订 | 同上 | 失败后改计划、已完成事项保留、重查后提交 | 真实模型的重规划质量 |
| AC-05 预算派发前生效 | 同上 | 四维预算、预留/结算、缺失用量、重试聚合；轮次/时限不限时预算仍收口 | 真实供应商用量与计费 |
| AC-06 期限/失败/无进展 | 同上 | 连续失败、重复调用、标题重写无进展、执行超时、轮次耗尽、无期限运行 | 真实时钟下的长时间运行 |
| AC-07 人工移交 | 同上 | 证据冲突→handoff、保留已验证步骤、停止派发 | 业务上的人工处置流程（后续课） |
| AC-08 课堂复现 | `docs/lesson-16-autonomous-execution.md`、ADR 0003 | 演示步骤、事件、预算与停止对照 | 真实课堂环境复现 |
| AC-09 计划浮条 | `apps/web/src/components/analysis-plan-bar.tsx`、Web 状态机测试 | 事件归并、完成态、键盘/浮层结构 | 浏览器视觉、键盘与 375px |
| AC-10 临时查数 | `test_autonomy.py`、BFF 路由测试 | 单条 SELECT、写/多语句拒绝、行/字节上限、鉴权 | 真实 PostgreSQL 与只读角色 |
| AC-11 进度摘要/用时/预览/渐进 | `analysis-run-turn.tsx`、Web 测试 | 事件字段、预览、预算与计划信息 | 浏览器渐进呈现与读屏 |
| M1 回归 | 既有 `test_analysis_runtime.py`、Web 测试 | 无计划 Run、取消、CSV、旧入口 404 | — |

## 3. 待验业务用例

### TC-01：直接行动完成渠道与商品诊断

- 关联需求：AC-01、AC-03、AC-09
- 前提与数据：已发布 Retail 样本；模型脚本一次渠道查询、一次商品查询、最终回答。
- 操作步骤：发送比较问题；观察 `run.started`、两次 `tool.finished`、`run.finished`。
- 预期结果：无计划事件；回答完成；商品表含品名与 SPU；CSV 可下载。
- 验证方式与证据：Agent 测试 `test_direct_action_without_plan_still_completes`、M1 CSV 用例。

### TC-02：先列计划再执行

- 关联需求：AC-01、AC-02、AC-09
- 前提与数据：`constraints.plan=required`。
- 操作步骤：模型先调用业务工具（应被拒绝），再 replace/select/query。
- 预期结果：首个业务调用前返回 `plan_required` 且零查询；计划事件 accepted=true；计划快照含依赖与状态。
- 验证方式与证据：`test_plan_required_rejects_business_tool_before_plan`、Web 计划事件归并测试。

### TC-03：依赖未满足与无效更新

- 关联需求：AC-02
- 前提与数据：T2 依赖 T1；提交错误版本；完成事项后尝试移除。
- 操作步骤：select T2 → select T1 → query → complete T1 → replace 省略 T1。
- 预期结果：依赖拒绝且派发计数为零；版本冲突保留旧计划；移除返回 `plan_item_locked`。
- 验证方式与证据：`test_dependency_unmet_select_dispatches_no_tool`、`test_plan_version_conflict_keeps_previous_plan`、`test_completed_item_cannot_be_removed`。

### TC-04：验证失败与修正

- 关联需求：AC-03、AC-04
- 前提与数据：渠道结果已成功；商品查询首次失败或结论金额错误。
- 操作步骤：提交错误金额 → 收到 tool_result 失败 → 重查/改计划 → 再次提交。
- 预期结果：失败层级可区分；已核验渠道结果复用；最终成功终态含已验证 claims。
- 验证方式与证据：`test_conclusion_amount_mismatch_then_corrected`、`test_recoverable_failure_refines_plan_and_keeps_completed_item`。

### TC-05：预算四维与停止

- 关联需求：AC-05、AC-06
- 前提与数据：分别设置 maxSteps=1、maxToolCalls=1、低 Token、低费用；注入三次失败与重复调用。
- 操作步骤：运行并读取终态与 `budget.updated`。
- 预期结果：派发前拒绝、错误码可定位维度；停止后调用计数不再增长。
- 验证方式与证据：`test_step_budget_stops_after_configured_rounds`、`test_tool_budget_is_checked_before_second_dispatch`、`test_token_budget_rejects_before_model_dispatch`、`test_cost_budget_rejects_before_model_dispatch`、`test_consecutive_execution_failures_stop`、`test_repeated_identical_call_stops_before_dispatch`、`test_title_only_plan_rewrites_count_as_no_progress`。

### TC-10：切换窗口保留滚动位置

- 关联需求：AC-09、AC-11（页面可用性）
- 前提与数据：分析页已有多轮对话并滚动到底部。
- 操作步骤：切换到其他窗口/标签，再切回浏览器。
- 预期结果：页面仍停留在原来的滚动位置；后台期间内容不可见，恢复后不需要重新滚动。
- 验证方式与证据：`session-suspend.test.ts` 断言挂起不设置 `hidden`、使用 `visibility` 遮蔽并恢复原值；浏览器实测待环境。

### TC-09：轮次与时限不限

- 关联需求：AC-05、AC-06、AC-11（2026-12-06 用户补充）
- 前提与数据：`constraints.max_steps=null`、`timeout_seconds=null`；脚本 21 次查询后回答；低 Token 预算样例。
- 操作步骤：运行并读取 `budget.updated`、`run.finished` 与 `budget.steps_limit`。
- 预期结果：Run 可超过 20 步完成；无总期限；Token/工具/停止策略仍能收口；预算快照显示不限。
- 验证方式与证据：`test_unlimited_rounds_can_exceed_twenty_steps`、`test_unlimited_steps_and_deadline_are_supported`。

### TC-06：人工移交

- 关联需求：AC-07
- 前提与数据：两个渠道查询对同一时窗给出不同总额；结论引用两者。
- 操作步骤：提交结论。
- 预期结果：`handoff/manual_review`；保留已验证步骤；不再派发。
- 验证方式与证据：`test_evidence_conflict_hands_off_to_human`。

### TC-07：临时查数

- 关联需求：AC-10
- 前提与数据：绑定租户/空间与 fake 查询实现；另准备写操作与多语句。
- 操作步骤：读取 catalog、执行 SELECT、执行 DELETE、跨租户访问。
- 预期结果：目录按表分组；结果最多 50 行/4 KiB；写与多语句 422；未绑定 409；未授权 401。
- 验证方式与证据：`test_validate_sql_*`、`test_adhoc_query_limits_rows_and_values`、`test_retail_sql_tool_*`、`test_adhoc_http_endpoints_are_authorized_and_bounded`。

### TC-08：Chat 计划浮条与过程

- 关联需求：AC-09、AC-11
- 前提与数据：可登录的本地 Web + Agent + Retail 绑定。
- 操作步骤：发送计划问题；hover/点击/键盘展开；完成后观察隐藏；切换工作区。
- 预期结果：进度环与第 N/M 步更新；浮层不推挤输入框；完成后 2 秒隐藏；失败/取消/切换立即清除。
- 验证方式与证据：Web 状态机与契约测试；浏览器人工验收待环境。

## 4. 执行结果

| 用例 / 已有测试引用 | 结果 | 实际观察与证据 | 问题或复验事项 |
| --- | --- | --- | --- |
| Agent 全量 pytest | 通过 | 247 passed, 1 skipped（需专用 PostgreSQL 的既有集成用例） | 见执行记录 |
| Web vitest | 通过 | 80 passed（15 个文件） | — |
| TC-01～TC-05、TC-07 | 通过 | 受控模型脚本与 fake Retail/adhoc 覆盖 | 真实模型与发布库待验 |
| TC-06 | 通过 | handoff 终态与停止派发 | 后续课人工审批未接入 |
| TC-09 | 通过 | 超过 20 步仍完成；无期限控制与预算不限展示 | 长时间真实运行待环境 |
| TC-08 | 未执行（浏览器） | 仅状态机、契约与 lint/build 覆盖 | 需可登录本地环境 |
| 真实 PostgreSQL 临时查数 | 未执行 | 无发布库只读角色 | 部署环境补验 |
| 真实模型规划/claims | 未执行 | 无可用 Provider 凭据 | 部署环境补验 |

## 5. 已执行命令（2026-12-06）

```bash
uv run --locked pytest apps/agent/tests -q
pnpm test -F web
pnpm lint -F agent && pnpm typecheck -F agent
pnpm lint -F web && pnpm typecheck -F web
pnpm contracts:check
```

## 6. 未验证与原因

1. 真实发布库的只读角色、RLS 与 catalog 可见范围：本机没有该受限账号。
2. 真实模型是否稳定产生 Todo、claims 与重规划：受控脚本只证明协议路径。
3. 浏览器视觉、键盘、375px 与渐进回答读屏：需要可登录的本地 Web/Agent 环境。
4. 费用预算使用配置单价估算，未与供应商账单对账。