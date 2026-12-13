# Agent

Agent Runtime 与推理业务应用。FastAPI + SQLAlchemy + psycopg + Alembic，Python 包名 `compass-agent`，导入入口 `compass_agent`。`package.json` 仅将 Python 命令暴露给 Turbo；Python 依赖以 `pyproject.toml` / 根 `uv.lock` 为准。

从工程根运行 `pnpm dev -F agent`，统一加载根 `.env`。本目录 `turbo.json` 为构建和静态检查声明 Python 工具链缓存指纹；开发、迁移及 seed 不缓存。

## 接口

- `/healthz`：进程存活，无数据库依赖。
- `/readyz`：数据库、演示表与模型表可用性；未迁移时返回 503。
- `GET /v1/analysis/sessions`、`GET /v1/analysis/sessions/{id}`：当前主体的持久分析会话、消息与 Run 事件；`POST /v1/analysis/runs/{id}/decision`：记录 HITL 批准/拒绝（本切片不接续执行）。
- `/v1/demo/overview`：固定合成数据聚合；默认关闭，启用后仍只读。
- `/v1/models/*`：平台模型目录、Provider 管理、能力测试、调用记录与观测；契约见 [schemas.py](src/compass_agent/schemas.py) 与 [model_api.py](src/compass_agent/model_api.py)。
- `POST /v1/analysis/runs`：唯一分析推理入口。一次请求创建一个 Run，在同一 ReAct 循环中推进模型与工具（轮次可配到 20 以上或选择不限）；模型可调用 `retail_sales`、`todo_write`、`submit_analysis`、`retail_catalog`、`retail_sql`，返回 `compass.run` v1 SSE。入参 `constraints` 控制 plan=auto/required、轮次与时限（默认 6 / 180 秒，正整数或 null=不限）；`POST /v1/analysis/runs/{run_id}/cancel` 只回执，原流返回清理后的唯一终态。实现见 [runtime/](src/compass_agent/runtime/) 与 [run_api.py](src/compass_agent/run_api.py)，课堂说明见 [docs/lesson-16-autonomous-execution.md](../../docs/lesson-16-autonomous-execution.md)。
- `GET /v1/analysis/workflows`、`GET/PATCH /v1/analysis/workflows/{asset_id}`、`GET /v1/analysis/workflows/drafts/{draft_id}`、`POST .../drafts/{draft_id}/confirm`：当前主体的工作流资产、源码、改名/启停和 30 分钟保存邀请。资产按租户/工作区/用户隔离，同源码去重。
- 第 18 课 M4 工具切片：`python_analysis` 在独立子进程中执行有界代码并登记 PNG Artifact；`read_artifact` 读取本次 Run 已登记产物；`apply_budget` 声明 external_write/approval_required，在派发前返回 `RunWaiting`。启用 `COMPASS_SANDBOX_ENABLED` 时 `python_analysis` 通过 OpenSandbox SDK 创建 Docker Sandbox，执行结束销毁；未启用时回退本地子进程仅用于测试。NFS 工作卷、MCP、审批恢复与完整网络策略仍未交付。
- 第 17 课三个 Chat 预设：`showcase=dynamic_workflow` 执行 JS 工作流并调度渠道/商品/复核 profile；`budget_proposal` 进入固定待审；`weekly_review` 运行内置复盘 Skill 脚本。JS 在独立 Node 进程的 `vm` 中运行，Host 只开放 `args`、`agent`、`parallel`。
- `GET /v1/analysis/retail/catalog`、`POST /v1/analysis/retail/query`：受控临时查数。精确绑定租户/空间与专用只读角色；目录只返回绑定 schema 的表与字段，查询只允许单条 `SELECT/WITH`，最多 50 行、4 KiB、32 列、5 秒语句超时。
- 旧单次推理 `POST /v1/models/calls` 已下线并返回 404；`GET /v1/models/calls/{call_id}` 调用记录读取保留。
- `GET /v1/models/reliability/scenarios`、`POST /v1/models/reliability/runs`、`POST /v1/models/reliability/runs/{call_id}/cancel`：平台管理员可靠性模拟；隔离 Gate 与内置模拟供应商复用生产 Runtime、输出校验和 ReliableExecutor，不访问真实厂商、不写正式调用表。
- `GET /v1/models/observability`：当前实例的观测自诊断（启用/配置模式、采样率、队列深度/容量、丢弃与导出失败计数、最近导出结果）；平台管理员专用，`private, no-store`。
- `GET /v1/models/observability/summary`：固定只读模型对比，仅接受两个不同 Provider UUID 和 `1h/24h/7d` 窗口；由服务端项目 Key 调用 Langfuse 公开 Metrics API，14 个固定聚合查询，未知用量/费用以 `null` 和 `data_state` 表示。
- Chat 与 Provider 测试的响应头在观测启用时附带 `X-Compass-Trace-Id` / `X-Compass-Trace-Sampled`；编号由服务端创建，浏览器只得到本轮关联值。BFF 丢弃浏览器提供的 trace 上下文，Agent 出站不注入上下文。

模型接口要求 BFF 服务身份与可信上下文：`Authorization: Bearer $COMPASS_AGENT_SERVICE_TOKEN` 加 `X-Compass-Context`（base64url 的 TrustedContext JSON）。Agent 不直连 Web 库，也不接受浏览器声明的角色作为权限。平台管理与测试路由只接平台作用域；Chat 只接租户作用域，并在出站前校验启用、Chat 可见性与“生成模型输入”。统一 Chat 流为 `start → classification_status/route_selected → text_delta/tool_delta/reasoning_meta → final`，同一 call_id 最多一个 final，final 使用整轮五段响应且不重复正文。Provider 诊断仍使用原有 `start → ... → final` 单次调用协议。

调用路径固定为：ModelService 准入与占位 → ReliableExecutor 共享 Gate 与尝试循环 → Runtime 能力检查与期限 → ProviderAdapter（LiteLLM 生成 / System One 决策）→ 安全终态与调用元记录。主生成最多两次同快照尝试；分类、诊断与决策各一次。取消向连接、任务与根 runner 传播；资源清理由 Runtime 统一收尾，关闭未确认时执行槽在当前进程内隔离。

## 配置

异步分析默认每租户最多排队 24 条 Job、并发执行 2 条。设置 `COMPASS_TENANT_RUN_LIMITS` 可按可信租户 UUID 覆盖队列、并发和顺序执行器的单次 Run 预算。例如 `{"00000000-0000-0000-0000-000000000001":{"queue":8,"concurrent":1,"run_tokens":12000}}`。

| 配置                                    | 用途                                                                               | 缺失行为                     |
| --------------------------------------- | ---------------------------------------------------------------------------------- | ---------------------------- |
| `DATABASE_URL`                          | Agent 运行库                                                                       | 依赖数据库的操作拒绝         |
| `COMPASS_AGENT_SERVICE_TOKEN`           | BFF → Agent 服务身份                                                               | 模型接口返回 503             |
| `COMPASS_WORKER_SERVICE_TOKEN`          | Worker → Agent 内部任务接口身份                                                    | Worker API 返回 503          |
| `COMPASS_WORKER_API_ENABLED`            | 显式启用已部署的 Worker 执行器协议                                                 | 默认关闭并返回 503           |
| `COMPASS_MODEL_ENCRYPTION_KEY`          | 凭据与续接密文保护（Fernet 信封）                                                  | 不能保存或调用模型           |
| `COMPASS_MODEL_ALLOWED_ORIGINS`         | 精确 HTTPS origin 白名单，逗号分隔                                                 | 默认 DeepSeek 与 JEV 官方    |
| `COMPASS_MODEL_ALLOW_LOCAL_HTTP`        | 本地回环 HTTP 诊断                                                                 | 默认允许 loopback，仅本地    |
| `COMPASS_ROUTING_MODE`                  | `jev_with_flash` / `flash_only`                                                    | 默认 `jev_with_flash`        |
| `COMPASS_ROUTING_JEV_PROVIDER_ID`       | JEV 两题分类角色                                                                   | 不可用时 Flash 兜底          |
| `COMPASS_ROUTING_FLASH_PROVIDER_ID`     | Flash 分类兜底、auto L1/待定与 SC-39 主模型                                        | 明确 `route_binding_missing` |
| `COMPASS_ROUTING_PRO_PROVIDER_ID`       | auto L2/L3 主模型角色                                                              | 明确 `route_binding_missing` |
| `COMPASS_RETAIL_RUN_SCOPE`              | Retail 课堂绑定 JSON（Web 租户/空间、零售租户号、release、摘要、只读角色、schema） | 与 DSN 任一为空时零工具 Chat |
| `COMPASS_RETAIL_RUN_READONLY_DSN`       | 专用受限只读连接，只连所选发布源                                                   | 与绑定成对校验，失败禁用工具 |
| `COMPASS_AUTONOMY_MAX_TOOL_CALLS`       | 业务工具与临时查数次数上限                                                         | 默认 40                      |
| `COMPASS_AUTONOMY_TOKEN_BUDGET`         | Run Token 上限（含预留）                                                           | 默认 160000                  |
| `COMPASS_AUTONOMY_COST_BUDGET_MICROS`   | Run 费用上限（微美元）                                                             | 默认 500000                  |
| `COMPASS_AUTONOMY_MICROS_PER_1K_TOKENS` | 费用估算单价；0 表示不启用费用限制                                                 | 默认 0                       |
| `COMPASS_AUTONOMY_EXECUTION_TIMEOUT_S`  | 单次模型/工具执行超时                                                              | 默认 45 秒                   |
| `COMPASS_AUTONOMY_HANDOFF_ON`           | 触发人工移交的验证原因，逗号分隔                                                   | 默认 evidence_conflict       |
| `COMPASS_ADHOC_MAX_ROWS` / `..._BYTES`  | 临时查数结果行数与内容上限                                                         | 默认 50 / 4096               |
| `COMPASS_EXECUTION_CAPACITY`            | 进程共享执行槽 K（默认 8）                                                         | 启动时拒绝非法容量           |
| `COMPASS_EXECUTION_INFLIGHT`            | 进程逻辑调用名额 N（默认 32）                                                      | 启动时拒绝非法容量           |
| `COMPASS_OBSERVABILITY_ENABLED`         | 调用观测开关                                                                       | 默认关闭，NoOp 且无网络      |
| `COMPASS_OBSERVABILITY_SAMPLE_RATIO`    | 根采样率 0–1                                                                       | 显式启用时非法值阻止启动     |
| `COMPASS_LANGFUSE_BASE_URL`             | 固定 Langfuse 地址（Docker/本机）                                                  | 启用时为空显示 unconfigured  |
| `COMPASS_LANGFUSE_PUBLIC_KEY`           | 项目公开 Key（仅服务端）                                                           | 缺一项即 NoOp + unconfigured |
| `COMPASS_LANGFUSE_SECRET_KEY`           | 项目密钥（仅服务端，不落日志）                                                     | 缺一项即 NoOp + unconfigured |
| `COMPASS_OBSERVABILITY_ENVIRONMENT`     | local/test/staging/production/showcase                                             | 非法值在显式启用时阻止启动   |
| `COMPASS_OBSERVABILITY_CAPTURE_CONTENT` | 受限正文采集；留空按环境默认                                                       | local 默认开，其他环境默认关 |
| `COMPASS_OBSERVABILITY_INSTANCE_ID`     | 实例标识                                                                           | 留空生成启动 UUID            |
| `COMPASS_DEMO_ENABLED`                  | 演示接口开关                                                                       | 返回 404                     |
| `LITELLM_LOCAL_MODEL_COST_MAP`          | SDK 离线目录                                                                       | 由部署环境在导入 SDK 前设置  |

调用观测依赖已声明的 `opentelemetry-sdk==1.45.2` 与 `opentelemetry-exporter-otlp-proto-http==1.45.2`，由 `uv.lock` 固定。模型执行还需要 `httpx`、`cryptography`、`jsonschema` 与 `litellm-core 1.106.6`；当前开发环境已安装这些包，但离线环境无法刷新 `uv.lock`，因此 `pyproject.toml` 暂未声明。在有网络的环境执行：

```bash
uv add --package compass-agent httpx cryptography jsonschema litellm-core==1.106.6
```

并提交锁文件后作为正式运行依赖。运行时导入为按需加载：缺少 `cryptography` 时保存/调用返回安全失败，缺少 `jsonschema` 时结构或工具校验返回安全失败，缺少 `litellm-core` 时生成调用返回安全失败；管理接口、可用模型与契约导出仍可用。相关测试在缺少依赖时通过 `pytest.importorskip` 明确跳过，跳过不计作通过。

## 调用观测

- 每轮已鉴权请求创建一个根 Span，分类/主模型各一个 Logical Call，实际 Runtime 尝试各一个 generation Attempt；队列、退避、路由与元记录收尾各有独立 Span。父子关系由显式句柄传递，不依赖 ContextVar。
- 仅 Attempt 写原生 usage/cost；父级只写 `known_*` / `unknown_*` 元信息。估价缺失、用量不全或结果未知一律记 unknown，禁止用 0 代替。
- BatchSpanProcessor 队列 512、每批 64、调度 1 秒；OTLP HTTP 超时 2 秒。导出失败只更新本进程计数，不改变模型重试、取消或提交结果；关闭预算上限 33 秒。
- 默认本机全采样；可信远程父上下文的采样决定由 `ParentBased` 继承。根采样率小于 1 时仍返回有效 trace_id，采样标记为 0。
- 关闭正文采集时只导出白名单元信息；开启时仅对已采样 Attempt 写入受限输入/输出（每侧 16 KiB，凭据过滤与截断），程序仍可能保留业务正文，真实数据环境应保持关闭。
- 本地 Langfuse 栈与运行说明见 [deploy/observability/README.md](../../deploy/observability/README.md)。

## 数据库

迁移唯一源为 [migrations/versions](migrations/versions/)：0001 演示样本不可改写，0002 新增 `model_provider`、`model_change`、`model_call`，0003 为 `model_call` 追加可空 `execution` 摘要，0004 新增 `workflow_asset`，0005 新增 `analysis_session`、`analysis_message`、`analysis_run`、`analysis_wait`。运行、迁移和完整/增量 SQL 的说明见 [agent/main](db/main/README.md)。

升级到第 19 课后必须先执行 `pnpm db:migrate -F agent`。应用不会在启动时隐式迁移；资产接口需要 0004，缺少 `workflow_asset` 时保存/列表不可用，但普通分析与三场景执行仍可运行。

```bash
pnpm db:migrate -F agent
pnpm db:sql -F agent
pnpm db:sql:check -F agent
pnpm db:seed -F agent
```

模型表只保存配置、版本、调用状态、耗时、用量、安全错误与有界执行摘要（尝试序号、状态、错误码、发送/清理标记、排队与耗时）；不保存 Prompt、回复正文、决策正文、工具参数、凭据、续接密文或原始 Thinking。凭据与连接参数保存在 Fernet 信封中，读取接口只返回“是否已配置”。应用启动、模块导入与契约导出不会隐式迁移。

## 测试

```bash
pnpm lint -F agent
pnpm typecheck -F agent
pnpm test -F agent
```

第 17 课的 JS runner 需要本地 `node`（workspace 已固定 Node 24）；Agent 镜像通过构建阶段复制 Node 二进制。Agent 进程找不到 Node 时可用 `COMPASS_NODE_BINARY` 显式指定，Windows 还会尝试常见安装路径。Windows 本地使用 Selector 事件循环；工作流 runner 与 Python 分析通过线程封装 subprocess 运行，不依赖仅 Proactor 支持的 `asyncio.create_subprocess_exec`。

单元测试使用内存 SQLite 与注入的 Fake Adapter，覆盖 Runtime 生命周期、取消、单次出站、能力拒绝、配置幂等与版本冲突、密钥往返、SSE 事件与调用元记录。路由测试另覆盖 JEV/Flash 分类、字典特征、fixed/auto/SC-39 选模、分类兜底与派生调用 ID。第 16 课另有 `tests/test_autonomy.py`，覆盖计划版本/依赖/环、步骤与结论验证、四维预算、停止策略、人工移交、临时查数 SQL 防护与端点。

PostgreSQL 集成测试会先删除并重建目标库的 ORM 表，必须指向专用测试库，不能使用 `compass` 运行库。Compose 的 PostgreSQL 已暴露在 `127.0.0.1:55432`，可复用同一容器创建测试库：

```bash
docker exec compass-postgres-1 createdb -U compass compass_agent_test
COMPASS_TEST_DATABASE_URL=postgresql+psycopg://compass:compass_local_only@127.0.0.1:55432/compass_agent_test \
  uv run --locked pytest tests
```

未设置 `COMPASS_TEST_DATABASE_URL` 时该项明确跳过；跳过不能计作通过。

真实模型调用需要有效账号、API Key、端点与额度，按供应商独立验证；stub 或单元测试成功不代表真实联调完成。账户、租户、权限与通用配置由 Web / BFF 拥有；Agent 只校验委托上下文与自身资源。

完整零售业务数据由独立的 [tools/data-seed](../../tools/data-seed/README.md) 生成、校验和发布。普通分析 Runner、Dispatcher、Sandbox 控制与 Memory Tools 按后续切片接入；当前提供健康检查、演示查询、样本初始化与 LLM Runtime。
