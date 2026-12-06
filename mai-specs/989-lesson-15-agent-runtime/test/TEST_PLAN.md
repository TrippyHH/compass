# 989 测试与验收计划

> 需求：[PRD](../spec/PRD.md)｜方案：[TECH_DESIGN](../design/TECH_DESIGN.md)｜记录日期：2026-12-06
> 判定规则：自动测试只证明受控路径；真实发布库、真实模型和浏览器业务验收分别记录，不以单测替代。

## 1. 测试分层

| 层                       | 入口                                             | 覆盖                                                         |
| ------------------------ | ------------------------------------------------ | ------------------------------------------------------------ |
| Agent 单元/契约          | `uv run --locked pytest apps/agent/tests -q`      | 执行器、Run 控制、Retail 参数/SQL/CSV、端点、取消、旧入口 404 |
| Web 单元/契约            | `pnpm test -F web`                               | 信封/顺序/EOF/终止校验、状态归并、BFF 路由、旧路由下线、模型契约 |
| 静态与构建               | `pnpm lint -F agent/web`、`typecheck`、`build`    | Ruff/Pyright、ESLint/tsc、Next standalone、Python wheel      |
| 契约                     | `pnpm contracts` / `pnpm contracts:check`         | OpenAPI、JSON Schema 与 generated 无漂移                     |
| 本机联调（受控上游）     | `work/verify-agent-run.mjs`（验证脚本，不入库）    | 真实 HTTP、两轮工具、CSV、终止、故障、404                    |
| 浏览器联调（受控上游）   | Playwright（本地 Chromium）                        | 工具卡顺序、折叠/键盘、Markdown、下载、终止状态              |
| 真实发布库 / 真实模型     | 部署环境                                          | AC-01/AC-13 的最终业务验收                                   |

## 2. AC 对应与结果

| AC                                | 场景                                   | 证据                                                                 | 状态                 |
| --------------------------------- | -------------------------------------- | -------------------------------------------------------------------- | -------------------- |
| AC-01 多轮真实 Retail             | 渠道汇总→POS 商品                     | 本机独立 Retail 测试库 + HTTP 联调：2 次工具、金额/CSV 对照一致；单段渠道/商品 SQL 实测 | 受控库通过；发布库待验 |
| AC-02 同轮多调用按 ID 续接        | 两个调用一批                           | `test_same_batch_calls_are_executed_in_order_with_original_ids`      | 通过                 |
| AC-03 参数拒绝与失败可回传        | 未知工具/坏日期/坏渠道/失败           | Agent 单测 + HTTP 联调 unknown_tool 零查询                            | 通过                 |
| AC-04 模型失败收口                | 上游 5xx                               | 单测与 HTTP 联调 failed 终态                                          | 通过                 |
| AC-05 记录可关联且隔离            | 两个 Run 独立                          | 执行器/控制单测、Run ID 与 step 事件                                  | 通过                 |
| AC-06 统一推理入口                | 旧 POST 404                            | Agent/Web 单测与 HTTP 404；调用记录 GET 保留                          | 通过                 |
| AC-07 课堂交付可复现              | 架构/样本/对照 SQL/ADR                 | `docs/lesson-15-agent-run.md`、ADR 0002、本机联调                    | 文档通过；发布库待验 |
| AC-08 BFF 鉴权与运行契约          | 未授权/伪造范围/非法事件               | BFF 复用 `models.authorize`；Web 契约/信封单测；HTTP 403 实测         | 通过                 |
| AC-09 Chat 按轮展示               | 工具卡、折叠、键盘、Markdown、追问     | Playwright：2 卡顺序、aria-expanded、下载、答案；追问逻辑单测          | 通过                 |
| AC-10 显示并下载 CSV              | 正常/无文件/超限                       | HTTP 联调 CSV 3 行；artifact 单测 unavailable/行数上限                 | 通过                 |
| AC-11 断流和失败收口              | 连接中断/失败终态                      | Run 控制与 BFF 校验单测；失败 HTTP 联调；浏览器断流未专项              | 部分通过             |
| AC-12 终止在途模型                | 点击停止→202→canceled                  | HTTP 联调 202 + canceled；Playwright 正在终止→已终止，工具卡保留       | 通过                 |
| AC-13 终止 Retail 查询            | 真实慢查询退出                         | Retail 取消代码与清理标记单测；真实库未执行                           | 待环境               |
| AC-14 终止权限/重复/竞态          | 越权/重复/先停后完                     | 端点 owner 404、重复 200、控制提交单测                                | 通过                 |
| AC-15 清理未确认                  | 模拟清理失败                           | `test_control_cleanup_unconfirmed_is_reported`                        | 通过（控制层）       |

## 3. 已执行命令

```bash
uv run --locked pytest apps/agent/tests -q        # 198 passed, 1 skipped
pnpm lint -F agent && pnpm typecheck -F agent      # 通过
pnpm lint -F web && pnpm typecheck -F web && pnpm test -F web   # 71 passed
pnpm build -F agent && pnpm build -F web           # 通过
pnpm contracts:check                               # 通过
```

本机联调（2026-12-06）：受控 OpenAI 兼容上游 + 独立 Retail 测试库；正常两轮、CSV、取消、未知工具、模型失败、旧入口 404 全部符合预期。浏览器：登录、发送、两张工具卡、自动折叠、展开、Markdown、CSV 下载、终止状态符合预期。

## 4. 未验证与原因

1. 真实发布库 `a_east` 绑定：本机没有该受限角色与发布源，AC-01/AC-13 的最终 SQL、RLS、事务取消待部署环境执行。
2. 真实模型工具调用：受控上游覆盖协议；真实 Provider 是否稳定产生两轮依赖调用待联调。
3. 断线续流与 BFF 中止的浏览器专项：未单独注入连接中断；相关校验在 Web 单测覆盖。
4. Compose 五应用、真实 Langfuse 与容器内 Native 依赖：未在本次执行。
