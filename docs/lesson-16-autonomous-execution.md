# 第 16 课 · 受控自主执行课堂说明

本课在第 15 课同步 ReAct Run 上加入 Todo 规划、独立验证、预算与停止策略，并在分析 Chat 中展示计划、过程与临时查数。需求与验收见 [PRD](../mai-specs/988-lesson-16-autonomous-harness/spec/PRD.md)，设计见 [TECH_DESIGN](../mai-specs/988-lesson-16-autonomous-harness/design/TECH_DESIGN.md)，决策见 [ADR 0003](adr/0003-controlled-autonomy.md)。

## 1. 本课交付

| 能力      | 入口                                        | 说明                                                                      |
| --------- | ------------------------------------------- | ------------------------------------------------------------------------- |
| Todo 规划 | `todo_write` 工具                           | replace/select/complete/skip + expectedVersion；依赖与状态由 Runtime 校验 |
| 独立验证  | `submit_analysis` 工具                      | 规则、Schema、真实查询结果三层核对金额与排名                              |
| 预算      | `AutonomyBudget`                            | 步数、工具次数、Token、费用；派发前检查，模型预留后结算                   |
| 停止      | `StopPolicy`                                | 连续失败、重复调用、无进展、执行超时、总期限、证据冲突移交                |
| 本次约束  | `POST /v1/analysis/runs` 的 `constraints`   | plan=auto/required；maxSteps/timeoutSeconds 为正整数或 null（不限）       |
| 临时查数  | `retail_catalog` / `retail_sql` 与 BFF 路由 | 授权目录 + 单条只读 SELECT，50 行 / 4 KiB                                 |
| Chat 展示 | 计划浮条、过程卡、商品表                    | 进度环、第 N/M 步、入参/结果预览、用时、SPU 结果                          |

## 2. 前置配置

沿用第 15 课 Retail 绑定；两者都为空时 Chat 仍可用，但没有业务工具与临时查数。

```dotenv
COMPASS_RETAIL_RUN_SCOPE={"tenant_id":"...","workspace_id":"...","retail_tenant_id":101,"release":"...","digest":"<64 hex>","role":"retail_a_east","schema":"core"}
COMPASS_RETAIL_RUN_READONLY_DSN=postgresql://<readonly-role>@127.0.0.1:55432/<release-db>
```

可选预算与临时查数（均有默认值）：

```dotenv
COMPASS_AUTONOMY_MAX_TOOL_CALLS=40
COMPASS_AUTONOMY_TOKEN_BUDGET=160000
COMPASS_AUTONOMY_COST_BUDGET_MICROS=500000
COMPASS_AUTONOMY_MICROS_PER_1K_TOKENS=0
COMPASS_AUTONOMY_EXECUTION_TIMEOUT_S=45
COMPASS_AUTONOMY_HANDOFF_ON=evidence_conflict
COMPASS_ADHOC_MAX_ROWS=50
COMPASS_ADHOC_MAX_BYTES=4096
```

## 3. Run 入参与事件

启动请求在 M1 字段上增加：

```json
{
  "constraints": { "plan": "required", "max_steps": 12, "timeout_seconds": 90 }
}
```

轮次与时限都可以选择不限：

```json
{
  "constraints": { "plan": "auto", "max_steps": null, "timeout_seconds": null }
}
```

不限轮次/时限不绕过工具次数、Token、费用、连续失败、重复调用、无进展与人工移交；单次模型/工具执行仍有 45 秒超时。

新增 SSE 事件：

| 事件                    | 关键字段                           | 用途                                           |
| ----------------------- | ---------------------------------- | ---------------------------------------------- |
| `plan.updated`          | accepted、version、plan、message   | 计划被接受或拒绝；拒绝时 plan 仍是上一有效版本 |
| `verification.finished` | target、status、layer、reason_code | 步骤/结论验证；layer=rule/schema/tool_result   |
| `budget.updated`        | budget                             | 每步结算后的步数、工具、Token、费用与未知用量  |

既有事件追加可选字段：`run.started` 的 plan_mode/max_steps/timeout_seconds，`tool.started` 的 arguments，`tool.finished` 的 preview。

终态新增 `handoff`；`completed` 追加 plan/budget/products/verified，`failed` 追加 stop_reason/plan/budget。

## 4. 预算与停止

| 条件                                 | 结果 error_code / stop_reason |
| ------------------------------------ | ----------------------------- |
| 步数耗尽                             | step_budget_exhausted         |
| 工具次数耗尽                         | tool_budget_exhausted         |
| Token 不足（含预留）                 | token_budget_exhausted        |
| 费用不足                             | cost_budget_exhausted         |
| 连续 3 次执行失败                    | consecutive_failures          |
| 同参数第 3 次调用（派发前）          | repeated_call                 |
| 连续 3 步无进展（仅改标题/顺序不算） | no_progress                   |
| 单次模型/工具超过执行超时            | execution_timeout             |
| Run 超过本次时限                     | run_timeout                   |
| 证据冲突命中 handoff_on              | handoff / manual_review       |

预算在模型或工具派发前检查；停止后不再派发。计划与预算快照随终态返回。

## 5. 课堂演示步骤

### 5.1 直接行动（AC-01）

1. 在 Chat 提问“比较 2025-11-17 至 2025-11-24 与 2025-11-24 至 2025-12-01 的渠道实付”。
2. 预期：没有 `plan.updated`，出现两次 `tool.finished`（渠道→商品）与最终回答；商品表显示品名和 SPU。

### 5.2 先列计划（AC-01/02/09）

1. 点击示例“先列计划 · 渠道与商品诊断”，或打开“先列计划”开关。
2. 预期：首个业务调用前出现 `plan.updated accepted=true`；输入框上方浮条显示“第 1 / N 步”和当前事项；hover/点击可看依赖与状态。
3. 推进时步骤数与进度环变化；完成后浮条短暂显示完成态后隐藏。

### 5.3 验证失败后修正（AC-03/04）

1. 让模型提交一个与查询结果不一致的金额，或在测试脚本注入 `claim_mismatch`。
2. 预期：`verification.finished status=failed layer=tool_result`，submit 调用收到错误观察；模型重查或改计划后再次提交。
3. 被拒绝的完成申请不会把事项标为 completed；已完成事项在计划修订后仍保留。

### 5.4 预算耗尽（AC-05/06）

1. 把轮次设为 1，或把 `COMPASS_AUTONOMY_TOKEN_BUDGET` / `COMPASS_AUTONOMY_MAX_TOOL_CALLS` 调低后重跑；不限轮次时仍会被这些预算收口。
2. 预期：下一次派发前返回 `step_budget_exhausted` 或 `token_budget_exhausted`，`budget.updated` 显示对应维度；页面显示停止原因。
3. 重复同一调用 3 次可观察 `repeated_call`；只改计划标题可观察 `no_progress`。

### 5.5 人工移交（AC-07）

1. 让两个来源查询对同一指标给出不同金额（测试脚本），提交引用两者的结论。
2. 预期：`handoff` 终态，reason=manual_review，保留已验证步骤与草案；后续模型/工具调用停止。

### 5.6 临时查数（AC-10）

1. 点击 Chat 标题区“临时查数”。
2. 查看授权 schema 的表与字段；执行 `select * from core.channel_product_daily limit 5`。
3. 预期：结果表显示列与行、行数与耗时；写操作、多语句与越权查询被拒绝。

### 5.7 不限轮次与时限

1. 在运行设置中勾选轮次“不限”和/或时限“不限”，发送需要多步诊断的问题。
2. 预期：Run 不受 20 轮或 180 秒上限约束，但仍会在工具次数、Token、费用、连续失败、重复调用或无进展时停止；终态的预算快照显示“不限”。
3. 不勾选时默认仍为 6 轮 / 180 秒，行为与之前一致。

### 5.8 过程与回答（AC-11）

1. 展开“分析过程”，逐张展开工具卡查看入参与结果预览。
2. 预期：过程标题显示用时；加载中的工具卡显示旋转图标；回答确认后渐进呈现；按 `prefers-reduced-motion` 设置计划光晕退化为静态高亮。

## 6. 本地验证命令

```bash
uv run --locked pytest apps/agent/tests -q
pnpm test -F web
pnpm lint -F agent && pnpm typecheck -F agent && pnpm build -F agent
pnpm lint -F web && pnpm typecheck -F web && pnpm build -F web
pnpm contracts:check
```

## 7. 已知限制与待环境项

- 真实模型是否稳定产生计划、claims 与重规划，需要真实 Provider 联调；本机以脚本化模型覆盖协议。
- 真实发布库的只读角色、RLS 与 `information_schema` 可见范围需要在部署环境核对；临时 SQL 的 PostgreSQL 路径未在本机执行。
- 计划与预算不跨进程持久化；第 19 课再接入恢复。
- 轮次/时限不限时没有总期限与轮次上限，但仍受 Token/工具/费用预算与停止策略约束；部署方应保留这些预算配置。
- 费用按配置单价估算，不读取供应商账单。
- 浏览器视觉与键盘验收（1440/375 像素）需要在可登录的本地环境执行；本课自动测试只覆盖状态机与契约。
