# 988 代码评审

> 评审对象：本次未提交变更（基线 `87d5b8f`）｜需求：[PRD](../spec/PRD.md)｜设计：[TECH_DESIGN](../design/TECH_DESIGN.md)｜评审日期：2026-12-06

## 结论

**有条件通过（建议合并，剩余条件为环境补验）**。未发现 P0；评审中发现 6 项 P1 级实现问题，已在本轮修复并通过测试。剩余 P2 为已记录的边界与后续课范围。真实模型、真实发布库与浏览器验收未执行，不能据此宣称 AC-01/AC-07/AC-09～AC-11 的最终业务验收完成。

## 评审范围

- Agent：`runtime/plan.py`、`budget.py`、`verifier.py`、`stop_policy.py`、`controlled_run.py`、`adhoc.py`、`executor.py`、`control.py`、`run_api.py`、`context.py`、`schemas.py`、`settings.py`。
- Web：`contracts/analysis-run.ts`、`client/analysis-run.ts`、`analysis-run-handler.ts`、`analysis-agent-client.ts`、`analysis-plan-bar.tsx`、`analysis-adhoc.tsx`、`analysis-composer.tsx`、`analysis-run-turn.tsx`、`globals.css`。
- 契约与配置：生成契约、`export-contracts.py`、`contracts.mjs`、`.env.example`、Compose、README/ADR/课堂说明。

## 关键发现

| 优先级 | 发现 | 证据/触发条件 | 影响 | 处理 |
| --- | --- | --- | --- | --- |
| P1 | 临时查数执行超时被收口为 `internal_error` | `_run_catalog/_run_sql` 的 `control.perform(timeout)` 未被捕获 | AC-06 无法区分工具超时与内部错误 | 已修复：捕获 `ExecutionTimeout` 提交 `execution_timeout`；补 `test_adhoc_tool_timeout_is_distinct_from_cancel` |
| P1 | 临时查数工具预算耗尽绕过计划/预算快照 | `admit_tool` 在 `try` 内，`BudgetExhausted` 冒泡到外层兜底 | 终态缺 plan/budget，页面无法定位维度 | 已修复：显式 `RunAbort(controlled.failure(...))` |
| P1 | 商品行可能违反 DTO 最小长度 | 空 `channel_code` 或空名称时构造 `ProductRow` | 成功终态校验异常，Run 变 `internal_error` | 已修复：缺渠道不返回商品行；编码/名称截断并提供回退 |
| P1 | 未知错误码且 message 为空时页面显示空白 | `runErrorText` 使用 `??`，空字符串不触发回退 | 用户看不到失败原因 | 已修复：改用 `||` 回退；补 Web 断言 |
| P1 | 问题文本要求“先列计划”时 `run.started` 仍报 auto | `run_api` 只读取 constraints，执行器另行识别问题 | 事件与执行口径不一致，课堂观察错误 | 已修复：入口把问题识别结果合并进 constraints；补端点断言 |
| P1 | 执行超时的取消等待可能无限延长 | `perform` 取消内部任务后无界 `gather` | 超时约束失效 | 已修复：清理等待上限 1 秒 |
| P2 | 事项完成可复用计划前的成功结果 | `Verifier.verify_step(run_has_results=True)` | 有结果的 Run 中，未实际查询的事项也可能被完成 | 接受：Runtime 无法判断目标语义；已写入设计与课堂限制，后续 Eval/人审补充 |
| P2 | `AgentExecutor(max_steps=...)` 参数不再生效 | 循环由 constraints 与 BudgetLimits 决定 | 误用可能造成“设置了但无效” | 记录：实现以 constraints 为唯一口径，下一轮清理参数 |
| P2 | 进度浮条隐藏定时器在组件卸载时未清理 | `planHide` 只在发送/新建对话清理 | 卸载后触发一次 setState（React 18 无警告） | 记录：影响可忽略，后续统一清理 |
| P2 | 普通回答金额/百分比拦截可能误伤 | “覆盖率 100%”等非零售数字 | 多一次 submit 往返 | 接受：提示词要求引用查询数字时走 submit；测试覆盖放行/拒绝 |
| P2 | 临时 SQL 文本黑名单存在绕过空间 | 注释、函数变体 | 可能误判或漏判 | 已按设计以只读事务/受限角色/语句超时为主控制；黑名单仅快速拒绝 |

## 需求与实现核对

| AC | 实现位置 | 结论 |
| --- | --- | --- |
| AC-01 | 执行器同一循环、`todo_write`、plan_required、中途规划 | 受控脚本通过；真实模型待验 |
| AC-02 | `plan.py` 版本/依赖/环/终态锁、`plan.updated` | 通过 |
| AC-03 | `verifier.py` 三层、`submit_analysis`、普通回答拦截 | 通过 |
| AC-04 | 失败观察回填、`replace` 保留已完成 | 通过 |
| AC-05 | `budget.py` 四维、预留/结算、缺失用量 | 通过（受控单价） |
| AC-06 | StopPolicy、执行超时、总期限 | 通过（受控时钟/慢实现） |
| AC-07 | RunHandoff、已验证步骤、停止派发 | 通过（规则触发） |
| AC-08 | ADR 0003、课堂说明 | 文档完成 |
| AC-09 | 计划浮条、Web 事件归并 | 逻辑通过；浏览器待验 |
| AC-10 | `adhoc.py`、端点、工具 | 单测/端点通过；真实库待验 |
| AC-11 | 用时、预览、渐进、商品表 | 逻辑与构建通过；浏览器待验 |

## 验证证据

- `uv run --locked pytest apps/agent/tests -q`：247 passed, 1 skipped。
- `pnpm test -F web`：80 passed。
- `pnpm lint -F agent`、`pnpm typecheck -F agent`、`pnpm lint -F web`、`pnpm typecheck -F web`：通过。
- `pnpm build -F agent`、`pnpm build -F web`：通过。
- `pnpm contracts:check`、`scripts/check-workspace.py`：通过。
- 本次变更文件 Prettier / Ruff format check：通过。

## 剩余风险与合并条件

1. 真实模型规划、claims 与重规划未联调；合并前在具备 Provider 的环境跑一遍课堂演示。
2. 真实发布库只读角色、RLS、catalog 可见范围与 PostgreSQL 临时查数未执行。
3. 浏览器视觉、键盘、375px、渐进回答读屏未执行。
4. 仓库级 `pnpm check` 的 tooling/data-seed 在 Windows 本机受既有环境限制；未用其失败否定本次 app 级证据。

以上第 1～3 项为部署环境补验，不改变代码合并结论；但对外交付说明必须保留“未验证”标注。

## 评审后需求补充（2026-12-06）

用户要求轮次与时限支持不限制。实现改为：`constraints.max_steps` / `timeout_seconds` 接受 `null` 与任意正整数；执行器使用不定长循环与预算准入；`RunControl` 无期限时 `expired()` 恒为否；`RunPacket.seq` 与 `RunStepStarted.index` 取消固定上限；Web 增加“不限”勾选并在预算中显示“不限”。

复核要点：

- 不限轮次并不等于无资源约束：工具次数、Token、费用、连续失败、重复调用、无进展与人工移交仍生效。
- 新增 `test_unlimited_rounds_can_exceed_twenty_steps`（21 次查询 + 回答，22 步）与 `test_unlimited_steps_and_deadline_are_supported`（无期限/无步数上限）。
- Agent 247 passed / 1 skipped；Web 80 passed；lint/typecheck/build 与契约检查通过。
- 真实长时间运行、真实模型与浏览器验收仍待环境。