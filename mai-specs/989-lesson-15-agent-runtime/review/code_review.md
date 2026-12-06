# 989 代码评审

> 对象：第 15 课 Agent Runtime 实现｜基线：工作区（HEAD `f1e1d60` + 本次变更）
> 需求/方案：[PRD](../spec/PRD.md)、[TECH_DESIGN](../design/TECH_DESIGN.md)、[方案评审](design_review.md)
> 日期：2026-12-06｜结论：**有条件合并**。核心链路、终态所有权、契约校验与页面交互符合方案；下列 P1 条件与真实环境验收完成前不宣称全部 AC 通过。

## 1. 范围与证据

- Agent：`runtime/control.py`、`runtime/executor.py`、`runtime/retail.py`、`runtime/retail_sql.py`、`runtime/artifact.py`、`runtime/context.py`、`run_api.py`；模型接缝 `llm/contracts.py`、`llm/litellm_chat.py`、`routing/service.py`、`models/service.py`。
- Web：`server/analysis-agent-client.ts`、`server/http/analysis-run-handler.ts`、`client/analysis-run.ts`、`components/analysis-run-turn.tsx`、`components/analysis-composer.tsx`；旧 `/models/calls` 下线。
- 契约：`schemas.py` 的 Run DTO、`contracts/analysis-run-packet.schema.json`、`contracts/analysis-cancel-ack.schema.json` 与 generated。
- 证据：Agent 198 passed / 1 skipped；Web 68 passed；lint/typecheck/build 通过；`pnpm contracts:check` 无漂移；受控上游 + 独立 Retail 测试库 HTTP 联调与 Playwright 联调通过（见 [TEST_PLAN](../test/TEST_PLAN.md)、[IMPLEMENTATION](../IMPLEMENTATION.md)）。

## 2. 关键发现

### P1-1 Retail 终止的“清理确认”仍是尽力而为（阻断 AC-13/AC-15 的真实库结论）

**位置**：`apps/agent/src/compass_agent/runtime/retail.py:386`（`_cancel_and_close`）、`:316`（`_query_pg`）。
**机制**：任务取消后发送 `cancel_safe`，随后关闭连接；只要报文发送和关闭未抛错，即标记 `cleanup_confirmed=True`。没有等待原 SQL 返回/出现 `QueryCanceled`，也没有独立观察连接确认 PID 退出。
**影响**：真实慢查询下可能把“取消请求已发”当作“源端已退出”，违反 BR-12 的退出判定口径；AC-15 的“清理未确认”分支只在报文失败时触发。
**最小修复**：在专用测试连接上注入慢查询，取消后轮询 `pg_stat_activity`（测试观察角色）直到 query/transaction 消失；产品代码改为依据原命令退出或源端超时确认，无法确认时返回 `cleanup_unconfirmed`。**复验**：真实 PostgreSQL 专项 + 后续普通查询成功。

### P1-2 模型准备阶段的取消可能留下 running 调用记录（BR-11/AC-12 边界）

**位置**：`apps/agent/src/compass_agent/models/service.py:414`（`prepare`）与 `runtime/executor.py` 的 `invoke`。
**机制**：`place_call` 先写入 running 记录，随后才执行 `models.run`；若终止恰好落在 `prepare` 与 `run` 之间，`finish_call` 不会被调用，记录保持 running 到期限。
**影响**：页面终态正确，但调用记录与“在途调用退出”的核对不一致；概率低，窗口为一次数据库往返。
**最小修复**：把 `prepare + run` 放入不可取消的 shield 段，或在取消路径对已准备调用补写 canceled 终态；补一条“准备后取消”的受控测试。

### P1-3 BFF 运行路由缺少自动化路由级用例（已修复）

**位置**：`apps/web/src/server/http/analysis-run-handler.ts:47`。
**原问题**：开始/终止的权限、范围剥离与响应头只有手工联调覆盖。
**修复**：新增 3 个 handler 测试，覆盖合法请求的授权与范围剥离、未授权时上游零调用、取消回执 202 与空请求体；断言 `private, no-store`、SSE 头与 trace 透传。复验：`pnpm exec vitest run tests/analysis-run.test.ts` 10 passed。

### P2-1 `_skip_mcp_handler` 依赖 LiteLLM 内部参数

**位置**：`apps/agent/src/compass_agent/llm/litellm_chat.py`（`_params`）。
**说明**：当前锁定构建在携带 `tools` 时无条件导入可选 MCP 网关，缺 `mcp` 会失败；内部参数规避是当前最小可行修复。升级 LiteLLM 时需回归“真实工具调用”，或改为显式依赖 `mcp`。

### P2-2 旧 routed 诊断中继与类型保留

**位置**：`apps/web/src/server/model-agent-client.ts`（`relayModelEvents` 的 routed 分支）、`apps/web/src/contracts/models.ts` 的 legacy 类型。
**说明**：产品旧 POST 已下线，但诊断中继和测试仍在用 routed 事件契约。保留能避免无收益改动，后续可随诊断页面收敛删除。

### P2-3 Windows 原生运行限制

**说明**：async psycopg 需要 Selector 循环；产品支持环境是 macOS/Linux/WSL2，Windows 联调脚本显式切换。若未来要支持 Windows 原生，需在进程启动层固定事件循环策略，而不是只改测试脚本。

## 3. 已确认的正面结论

- **唯一终态**：`RunControl.request_stop/commit` 在无 `await` 区间转换；取消只回执，终态只由 runner 写；HTTP 生成器断流先记录 stop 再等待 watcher（`run_api.py:129`）。对应 AC-12/AC-14 的控制层测试通过。
- **契约**：SSE 包字段、seq 单调、首帧、唯一终态、EOF 在两处校验；BFF 重编号；文件只在 completed 分支产生。
- **Retail 边界**：未知工具/重复键/非法日期/维度/渠道编码在连接前拒绝；只读身份与 RLS 在每次查询的同一事务内核对；结果 201 行检测与 200 行导出上限。
- **UI**：工具卡按调用 ID 更新、自动折叠一次、按钮 `aria-expanded`、焦点回退、Markdown 跳过 HTML、文件短寿命 Blob；浏览器实测符合 AC-09/AC-10/AC-12。
- **旧入口**：Agent 与 BFF 的 `POST /models/calls` 均返回 404，GET 记录保留；调用分类测试改为直接调用 `RoutingService.run`。

## 4. 待验证事项

1. 真实发布库与 `a_east` 的 AC-01/AC-13/AC-15 执行（P1-1 的前置）。
2. 真实模型两轮工具调用稳定性；当前受控上游覆盖协议。
3. 浏览器断线（关闭连接/断网）与 BFF 中止的专项；现有 Web 单测覆盖校验，但没有真实断流演练。
4. 第 P1-3 路由级测试补齐后复评。

## 5. 合并建议

核心功能与自动检查满足本期 MVP，可有条件合并。P1-3 已修复复验；P1-1/P1-2 在真实库验收前保留为已知限制，不得在课堂材料中宣称 AC-13/AC-15 已通过。
