# 988 实施记录

> 依据：[PRD](../spec/PRD.md)、[技术方案](../design/TECH_DESIGN.md)、[方案评审](../review/design_review.md)
> 日期：2026-12-06｜Profile：standard｜代码基线：`87d5b8f`

## 交付范围

| 任务 | 实际变更 | 结果 |
| ---- | -------- | ---- |
| T1 契约 | `schemas.py` 新增 constraints（轮次/时限可 null）、plan/verification/budget 事件、handoff 终态、ProductRow/BudgetView 与临时查数 DTO；`export-contracts.py`、`contracts.mjs` 与生成契约同步 | 完成 |
| T2 计划与验证 | 新增 `runtime/plan.py`（版本、依赖、环、终态锁、跳过原因）；`runtime/verifier.py`（规则/Schema/工具结果，金额/排名/时窗/冲突） | 完成 |
| T3 预算与停止 | 新增 `runtime/budget.py`（四维准入、预留/结算、缺失用量）与 `runtime/stop_policy.py`（连续失败、重复、无进展、移交）；`settings.py` 增加配置 | 完成 |
| T4 受控执行 | 新增 `runtime/controlled_run.py`；`executor.py` 改为不定长同循环分派、计划/验证/预算/停止；`control.py` 增加 perform(timeout)、ExecutionTimeout 与可选总期限 | 完成 |
| T5 临时查数 | 新增 `runtime/adhoc.py`；`run_api.py` 增加 catalog/query 端点；`model_api.py` 增加错误码 | 完成 |
| T6 Web 契约与 BFF | `contracts/analysis-run.ts`、`client/analysis-run.ts`、`analysis-agent-client.ts`、`analysis-run-handler.ts` 同步事件/约束/临时查数 | 完成 |
| T7 Web Chat | 新增 `analysis-plan-bar.tsx`、`analysis-adhoc.tsx`；改造 composer、run turn 与 `globals.css` | 完成 |
| T8 文档与配置 | ADR 0003、第 16 课课堂说明、Agent README、`.env.example`、Compose 环境变量 | 完成 |
| T9 测试 | 新增 `tests/test_autonomy.py`（46 项）；扩展 Web `analysis-run.test.ts`（18 项）与 `session-suspend.test.ts`（7 项，含滚动位置回归） | 完成 |

## 设计调整与偏差

1. **连续失败口径**：只统计实际执行失败与验证拒绝，参数/计划/依赖拒绝不计入，由无进展规则兜底；避免 AC-02 的修正路径被提前停止。
2. **工具次数**：在参数、绑定与计划前置校验通过后才计入，符合“按实际执行计入”。
3. **步骤完成复用观察**：中途建立计划可复用计划前的成功结果，支撑 AC-01 中途规划。
4. **计划观察有界**：回填模型的计划视图截断标题并限制 4 KiB；事件保留完整。
5. **证据冲突**：只比较同维度、同时窗、同渠道来源，避免渠道/商品汇总天然差异误判。
6. **契约兼容**：新字段为追加；Web 把它们视为可选以兼容旧回放。
7. **文案与 UI 状态**：完成态浮条保留 2 秒；失败/取消/切换工作区立即清除；渐进回答完整文本保留在读屏节点。

## 验证证据

| 检查 | 命令 | 结果 |
| ---- | ---- | ---- |
| Agent 测试 | `uv run --locked pytest apps/agent/tests -q` | 247 passed, 1 skipped（需专用 PostgreSQL 的既有集成用例） |
| Agent 静态 | `pnpm lint -F agent`、`pnpm typecheck -F agent` | 通过 |
| Agent 构建 | `pnpm build -F agent` | wheel + sdist 通过 |
| Web 测试 | `pnpm test -F web` | 79 passed（15 文件） |
| Web 静态 | `pnpm lint -F web`、`pnpm typecheck -F web` | 通过 |
| Web 构建 | `pnpm build -F web` | Next 16 production build 通过 |
| 契约 | `pnpm contracts:check` | 无漂移 |
| 工作区边界 | `uv run --locked python scripts/check-workspace.py` | 通过 |
| 格式 | 对本次变更文件执行 Prettier / Ruff format check | 通过 |

## 未完成与后续

1. 真实模型规划、claims 生成与重规划稳定性未联调；本机以脚本化模型响应覆盖协议。
2. 真实发布库只读角色、RLS、catalog 可见范围与 PostgreSQL 临时查数未执行。
3. 浏览器视觉、键盘、375px、渐进回答读屏未执行；仅状态机/契约/构建覆盖。
4. `pnpm check` 的仓库级前置在 Windows 本机受阻：`node --test scripts/*.test.mjs` 的临时目录 ESM/turbo 解析失败，`data-seed` 测试导入 Unix-only `resource`；与本次功能无关。已分别执行受影响的 app 检查、契约与工作区边界。
5. `apps/web/tests/session-suspend.test.ts` 存在既有 Prettier 格式漂移（本次未修改），未顺带清理。
6. 第 17 课编排、第 18 课执行隔离、第 19 课持久恢复与审批不在本期。
## 页面滚动修复（2026-12-06）

切换窗口后页面回到顶部：后台挂起时 `conceal()` 与 `SessionBoundary` 对受保护根节点使用 `hidden`（display:none），文档高度塌陷导致滚动位置丢失。改为 `visibility: hidden` + `inert` 遮蔽，保留布局与滚动；全局挂起覆盖层改为 `position: fixed`，不参与文档流。`session-suspend.test.ts` 增加断言：挂起时 `root.hidden === false`、`style.visibility === "hidden"`，恢复时还原原 visibility。
