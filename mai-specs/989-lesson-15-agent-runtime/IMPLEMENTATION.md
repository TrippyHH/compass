# 989 实施记录

> 依据：[PRD](../spec/PRD.md)、[技术方案](../design/TECH_DESIGN.md)、[方案评审](../review/design_review.md)
> 日期：2026-12-06｜Profile：standard

## 交付范围

| 任务 | 实际变更 | 结果 |
| ---- | -------- | ---- |
| T1 模型接缝 | `llm/contracts.py` 新增 `agent_dispatch`；`capabilities.py` 说明；`litellm_chat.py` 仅 Run 延后工具语义校验、显式跳过 MCP 网关、拒绝重复 ID/超大/空批次；`routing/service.py` 提取 `select_route`；`models/service.py` 支持 `capability_mode` | 完成 |
| T2 Retail/CSV | 新增 `runtime/retail.py`、`retail_sql.py`、`artifact.py`；`settings.py` 增加绑定与只读 DSN；固定 SQL、参数校验、RLS/身份检查、`cancel_safe`、108/128KiB 有界 CSV | 完成 |
| T3 Run 与契约 | 新增 `runtime/control.py`、`executor.py`、`context.py`、`run_api.py`；`schemas.py` 新增 Run/事件/终态/取消 DTO；`main.py` 装配注册表与执行器；删除旧 `POST /v1/models/calls`；契约导出与 `contracts.mjs` 增加两个 JSON Schema | 完成 |
| T4 BFF | 新增 `analysis-agent-client.ts`、`http/analysis-run-handler.ts`、`contracts/analysis-run.ts`、`lib/analysis-run-contracts.ts`；`handler.ts` 接入开始/终止；`model-routes.ts` 只保留 available 与 call record，旧 POST 404 | 完成 |
| T5 Chat | 新增 `client/analysis-run.ts`、`components/analysis-run-turn.tsx`；重写 `analysis-composer.tsx`；`request-scope.ts` 增加 Run 流式读取与文件下载；CSS 增加过程/工具卡/回答/文件样式；新增 `react-markdown@10.1.0`、`remark-gfm@4.0.1` | 完成 |
| T6 课堂与发布 | `.env.example`、`deploy/compose/compose.yaml`、Agent/Web/Deploy README、`docs/adr/0002-agent-execution-kernel.md`、`docs/lesson-15-agent-run.md` | 完成 |
| T7 验证门禁 | 新增 `apps/agent/tests/test_analysis_runtime.py`（22 项）、`apps/web/tests/analysis-run.test.ts`（7 项）；更新 routing/model/observability 测试；本机 HTTP 与 Playwright 联调 | 完成；真实发布库待验 |

## 设计调整与偏差

1. **协议字段使用 snake_case**（`request_id/run_id/final_answer/tool_call_id`），与现有 Compass DTO 一致；方案中的 camelCase 仅作语义描述。
2. **Run 流由独立任务生产**：`start_run` 先启动 runner 再返回 SSE；HTTP 生成器只消费队列与终态。断流时触发 `request_stop`，runner 继续有界清理，终态写回注册表，避免生成器被取消导致状态丢失。
3. **模型生成同步返回**（`stream=False` 对上游）：Run 不向浏览器转发 token；`generate_input` 仍按能力选择 `stream=True` 时内部消费，进度不外发。实际实现选择 `stream` 需模型能力支持；本机受控上游与真实 Provider 均验证了工具批次。
4. **Retail 绑定增加 `retail_tenant_id`**：方案只列出 Web 租户/空间 UUID，但固定 SQL 的显式租户过滤需要零售侧 smallint 租户号；该字段由部署方从发布记录填写。
5. **LiteLLM MCP 规避**：当前锁定构建在携带 `tools` 时无条件导入可选 MCP 网关，环境缺少 `mcp` 会令所有工具调用失败；适配器对纯函数工具传内部 `_skip_mcp_handler=True`，不新增依赖。
6. **预算浮点修正**：`CallPolicy` 的 180 秒上限在 datetime→monotonic 转换后可能出现亚微秒溢出；仓库与策略分别夹取上限并容忍 `1e-6`，避免合法调用被拒。
7. **Windows 联调限制**：原生 Windows 默认 Proactor 循环不支持 async psycopg；联调脚本显式使用 Selector 循环，产品支持环境仍为 macOS/Linux/WSL2。

## 验证证据

| 检查 | 命令 | 结果 |
| ---- | ---- | ---- |
| Agent 测试 | `uv run --locked pytest apps/agent/tests -q` | 198 passed, 1 skipped（需专用 PostgreSQL 的集成用例） |
| Agent 静态 | `pnpm lint -F agent`、`pnpm typecheck -F agent` | 通过 |
| Agent 构建 | `pnpm build -F agent` | wheel + sdist 通过 |
| Web 测试 | `pnpm test -F web` | 71 passed |
| Web 静态 | `pnpm lint -F web`、`pnpm typecheck -F web` | 通过 |
| Web 构建 | `pnpm build -F web` | Next standalone 通过 |
| 契约 | `pnpm contracts:check` | 无漂移 |
| 本机 Agent 联调 | 受控上游 + 独立 Retail 测试库 | 两轮工具、单段渠道/商品 SQL、CSV 3 行、取消 202→canceled、未知工具、模型失败、旧 POST 404 |
| 浏览器 | Playwright | 登录、工具卡顺序、折叠/展开、Markdown、CSV 下载、终止状态 |

截图：`work/verify-shots/run-complete.png`、`run-cancelled.png`（临时目录，不提交）。

## 未完成与后续

1. 真实发布源 `a_east` 的课堂验收（AC-01/AC-13），需要部署方提供绑定、DSN、对照 SQL 执行结果。
2. 真实模型工具调用稳定性与断线续流的浏览器专项。
3. Compose 五应用与真实 Langfuse Trace。
4. 第 16/17/18/19/20 课的规划、Workflow、并行工具/Sandbox、持久 Run 与 Worker 接管不在本期。
