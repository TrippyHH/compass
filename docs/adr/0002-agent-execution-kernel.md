# 0002 · 第 15 课 Agent 执行内核

日期：2026-12-06。状态：active。依据：第 15 课 [PRD](../../mai-specs/989-lesson-15-agent-runtime/spec/PRD.md) 与 [技术方案](../../mai-specs/989-lesson-15-agent-runtime/design/TECH_DESIGN.md)，方案评审见 [design_review](../../mai-specs/989-lesson-15-agent-runtime/review/design_review.md)。

## 背景

第四篇已交付统一模型调用、两级路由、有界可靠执行与观测。分析 Chat 仍是一次单轮模型调用，没有多轮工具闭环、可展示进度和终止能力。第 15 课要求一次发送对应一个 Run，在同一个 HTTP 请求内顺序推进模型与固定 Retail 工具，并让浏览器能终止执行、核对清理结果。

## 决策

1. **执行内核**：在 `apps/agent` 内新增进程内 Python async 顺序 ReAct 循环（`runtime/executor.py`），每轮一次逻辑模型调用，最多 6 轮、每批最多 4 条工具调用。复用 `RoutingService.select_route`、`ModelService`、`ReliableExecutor` 和既有 Trace，不引入 Agent SDK、图引擎或第二套执行/资源所有权。
2. **Run 生命周期**：`RunRegistry` 持有最多 8 个活动 `RunControl`，外加 128 条 5 分钟终态摘要。`RunControl` 在无 `await` 的事件循环片段内完成 `running → stopping → finished` 和唯一终态；取消接口只回执，终态只由 Run 主任务写。180 秒总期限、清理上限 8 秒。
3. **网络契约**：`POST /v1/analysis/runs` 返回原生 SSE，首帧 `run.started` 先于分类/推理/工具派发；`compass.run` v1 包信封为 `protocol, version, request_id, run_id, seq, event`。`POST /v1/analysis/runs/{id}/cancel` 单独回执 202/200。BFF 重新校验信封、顺序与单一终态后按包重编号转发。
4. **Retail 工具**：只接受 `dimension=channel|product`、`period`、`compareTo`、`channelCode`；先校验名称/参数/日期/绑定，再以专用只读 DSN 查询。固定 SQL 读取 `core.channel_product_daily` 最新 `report_version`，保留 RLS 与显式租户过滤；单次查询独占连接，终止时 `cancel_safe` 并关闭。未配置绑定时 Chat 正常但零工具。
5. **文件**：只从本 Run 最近一次成功商品查询生成一份 CSV（≤200 行、≤128 KiB、BOM/CRLF、字段转义），Base64 随成功终态返回；不新增数据库表或迁移。
6. **旧入口下线**：Run 链路切换后删除 Web 与 Agent 的 `POST /models/calls`，返回 404；`GET /models/calls/{id}` 调用记录保留。分类回归改为直接调用 `RoutingService.run`。

## 备选与被否理由

- **Agent SDK / 图执行框架**：会引入第二套状态、重试和资源所有权；当前没有图执行或持久恢复需求，留待第 17/19 课比较。
- **持久 Run（数据库/Checkpoint）**：本期 Run 与原 HTTP 请求同生命周期，内存状态已满足推进、取消与去重；第 19 课再引入跨请求恢复。
- **Worker 接管与断线续流**：需要跨进程取消与事件重放，超出第 15 课范围；第 20 课承接。
- **每步一个 HTTP 请求**：会破坏单请求内取消与终态裁决，增加 BFF 与浏览器状态机复杂度。
- **通用 Tool Executor / 并行工具 / Sandbox**：第 18 课范围；本期只有固定函数工具。

## 影响与约束

- 当前部署约束为单 Agent 进程、单副本；多副本或重启后原 Run 不可查询。
- 工具调用依赖 LiteLLM 的纯函数工具路径。当前锁定的构建在携带 `tools` 时会先导入可选 MCP 网关，因此适配器显式传入内部 `_skip_mcp_handler=True`；不引入无关的 `mcp` 依赖。
- 原生 Windows 的默认 Proactor 事件循环不支持 async psycopg。项目支持的运行环境仍为 macOS/Linux/WSL2；本地 Windows 验证使用 Selector 事件循环。
- 新增 Web 依赖 `react-markdown`、`remark-gfm` 渲染最终回答；原始 HTML 被跳过。
- Retail 绑定通过 `COMPASS_RETAIL_RUN_SCOPE` 与 `COMPASS_RETAIL_RUN_READONLY_DSN` 成对配置；部分配置或身份/RLS 校验失败时禁用工具并记录安全错误，不影响其他 Chat。
- 终态事件与文件只来自 Agent 的完成分支；BFF 与页面在 EOF 校验通过后才提交。

## 验收

- 自动：Agent 全量 pytest、Web vitest、lint/typecheck、契约生成与漂移检查、构建。
- 本地实测：用受控 OpenAI 兼容上游与独立 Retail 测试库验证两轮渠道→商品查询、CSV、终止、未知工具、模型失败和旧入口 404；用浏览器验证分析过程折叠、工具卡顺序、Markdown 回答、文件下载与终止状态。
- 待环境：真实发布库 `a_east` 绑定、真实模型工具调用、Compose 五应用与断线续流验收。
