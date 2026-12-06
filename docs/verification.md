# 脚手架验证记录

## 2026-12-06 · 第 19 课持久会话切片

[Feature 985 实施记录](../mai-specs/985-lesson-19-durable-runtime/IMPLEMENTATION.md)与[测试计划](../mai-specs/985-lesson-19-durable-runtime/test/TEST_PLAN.md)为本次证据真源。Agent 0005 新增 `analysis_session`、`analysis_message`、`analysis_run`、`analysis_wait`；Run 启动/终态写 Session/Message/Run/事件，`RunWaiting` 写等待点；新增会话列表/详情与决定 API，Web 增加历史会话列表和事件回放。

- 真 PostgreSQL：动态 Run `3bfc551c-267e-43da-a8de-76107fa66f1b` completed，Session `6985a254-7d56-418b-9723-2b874feae716` 可读；预算 Run `5b2d7677-af26-4e26-8e7f-7d018c128bd3` waiting → approved（仅记录，不接续）。
- Agent 274 passed / 2 skipped；Web 89 passed；lint/typecheck/build、契约与 SQL 检查通过。
- 未交付：Redis Streams/Outbox、Checkpoint/Resume/Retry、Step/Attempt 全量、审批后动作执行/效果幂等、浏览器验收。

## 2026-12-06 · 分析过程展示与运行策略配置

分析对话移除“先列计划/轮次/时限”控件；复杂任务由 `plan_request` 的多步标记自动触发 plan-and-execute，简单任务直接回答。执行树修复嵌套 `ul` 落入 58px 标签列导致的竖排，统一使用“分析过程”标题展示工作流与 SubAgent。轮次/时限移至“主 Agent”治理页，默认 6 轮/180 秒，可按租户/工作空间在浏览器保存；未配置时沿用默认。

- Agent：274 passed / 2 skipped；Ruff/Pyright 通过。
- Web：89 passed（16 文件）；lint/typecheck/build 通过。
- 说明：治理页当前为浏览器本地策略，租户级数据库持久化仍需后续治理配置接入。

## 2026-12-06 · 第 18 课 OpenSandbox 与工作流 Selector 验证

Agent（127.0.0.1:8000）与 Web（127.0.0.1:3000）启动，`/healthz`、`/readyz`、登录页正常；本机 OpenSandbox Server（127.0.0.1:8080）`/health` 返回 healthy。通过真实 Docker Sandbox 执行 Python、生成 PNG 并由 Agent ArtifactStore 登记，随后 `destroy()` 确认容器删除；测试在 Windows Selector 事件循环下通过。Agent/Web 验证后已停止，3000/8000 端口释放。

- OpenSandbox：`opensandbox==1.2.0`、`tools/sandbox.py`、`deploy/sandbox/`；每次调用独立容器，失败分类为 `sandbox_unavailable` / `analysis_timeout` / `sandbox_cleanup_unconfirmed`。
- 工作流 Selector：`asyncio.create_subprocess_exec` 在 Windows Selector 抛 `NotImplementedError`，已改为线程封装的 `subprocess.Popen/run`；工作流与 Python 分析均有 Selector 回归测试。
- Agent：274 passed / 2 skipped（Sandbox 集成测试需 `COMPASS_SANDBOX_TEST=1`）；真实 Sandbox 测试 1 passed；Ruff/Pyright 通过。
- Web：89 passed（16 文件）；lint/typecheck/build 通过。
- 未验证：NFS-Ganesha/跨进程 Artifact、MCP、审批批准/恢复、真实发布 Retail、浏览器/390px。
- 明确限制：当前是 Docker 计算 Sandbox，不是 NFS 持久卷；Artifact 仍是 Run 内登记字节。

## 2026-12-06 · 失败终态可诊断

分析 Run 连续三次 `submit_analysis` 来源校验失败后，终态只显示“连续执行失败，本次分析已停止”，无法定位原因。现在 `StopPolicy` 在 `consecutive_failures` 消息中附带最后一次失败原因；`Verifier` 的来源校验失败会列出本次 Run 可用的真实 `retail_sales` 调用 ID，并明确 `retail_sql` 结果不能作为 claims 来源；claims.period 现在可引用来源的基准或对比时窗，金额按对应字段核对，排名错误会给出期望顺序；观察结果包含 `toolCallId`，Web 失败文案优先展示服务端具体原因。Agent 259 passed / 1 skipped，Web 22 项 analysis-run 测试通过。

## 2026-12-06 · 第 17 课混合编排（MVP 切片）

[Feature 987 实施记录](../mai-specs/987-lesson-17-hybrid-workflow/IMPLEMENTATION.md)与[方案评审](../mai-specs/987-lesson-17-hybrid-workflow/review/design_review.md)为本次证据真源。新增 Agent 工作流资产表 0004、资产/邀请 API、Node vm 脚本 runner、三个 Retail 场景、RunWaiting 与 execution.node；Web 增加三预设、保存/等待卡、执行树与 Workflow 资产页。

- Agent：Agent 259 passed / 1 skipped（既有 PostgreSQL 集成跳过）；Ruff/Pyright 通过；迁移链与 SQL 生成检查通过。
- Web：Vitest 84 passed（16 文件）；lint/typecheck/build 通过。
- 未验证：真实发布 Retail、真实模型、重启后复用、浏览器三预设/390px/键盘；Node vm 与确定性 SubAgent 属课程方案的课堂替代实现。

## 2026-12-06 · 第 16 课受控自主执行

[Feature 988 实施记录](../mai-specs/988-lesson-16-autonomous-harness/IMPLEMENTATION.md) 与[代码评审](../mai-specs/988-lesson-16-autonomous-harness/review/code_review.md)为本次证据真源。Agent 在同一 ReAct 循环中加入 Todo 规划、独立验证、四维预算、停止策略、人工移交与受控临时查数；Web 增加计划浮条、临时查数面板、过程预览/用时/商品 SPU 与渐进回答。

- Agent：Ruff/格式通过，Pyright 0 error；`uv run --locked pytest apps/agent/tests -q` 247 passed / 1 skipped（需专用 PostgreSQL 的既有集成用例）。新增 `tests/test_autonomy.py` 覆盖计划版本/依赖/环/终态锁、步骤与结论三层验证、金额/排名/时窗、四维预算与预留结算、缺失用量、连续失败/重复调用/无进展/执行超时、人工移交、临时 SQL 单语句与行/字节上限及端点鉴权；轮次/时限接受 null（不限）且可超过 20 步。
- Web：ESLint 0 warning、TypeScript 0 error；Vitest 15 个文件 80 项通过（新增计划/验证/预算事件归并、handoff、constraints、BFF 临时查数路由）；Next 16 生产构建通过。
- 契约与边界：`pnpm contracts:check` 无漂移，`scripts/check-workspace.py` 通过；本次变更文件 Prettier / Ruff format check 通过。
- 页面滚动修复：后台挂起不再使用 `hidden`（display:none），改为 `visibility: hidden` + `inert`，全局覆盖层改为固定定位；`session-suspend.test.ts` 7 项通过，覆盖挂起不塌陷布局与恢复原 visibility。
- 未验证：真实模型规划/claims/重规划、真实发布库只读角色与 RLS、PostgreSQL 临时查数、浏览器视觉/键盘/375px/渐进回答读屏；仓库级 `pnpm check` 仍被既有 Windows tooling/`data-seed` 环境问题阻断（与本次变更无关）。
- 本次不新增数据库表、迁移或 SQL。

## 2026-12-02 · 模型调用可观测与运营治理

[Feature 990 实施记录](../mai-specs/990-lesson-14-model-governance/IMPLEMENTATION.md)为本次证据真源。Agent 增加显式 OTel 句柄、安全字段白名单、受限正文采集、W3C 传播、有界导出与固定 Langfuse Metrics 对比；Web 增加响应头关联、调用信息复制、平台“调用观测”小节与固定对比表；部署侧增加独立 6 服务 Langfuse Compose 与运维脚本。

- Agent：Ruff 与格式检查通过，Pyright 0 error；默认 pytest 180 passed / 1 skipped（PostgreSQL 集成未设置专用连接）。新增 30 项观测测试覆盖 trace/span 父子、重试 1 Logical/2 Attempt、取消保留编号、record_write_failed 提升根失败、首片段与非流式差异、未知用量/费用不写 0、正文哨兵与截断、GuardedExporter 丢弃未登记字段/事件/tracestate、导出失败计数、ParentBased 采样继承、固定 14 查询与 partial/unavailable。
- Web：ESLint 0 warning、TypeScript 与生产构建通过；Vitest 14 个文件 62 项通过，新增观测 DTO、响应头过滤、固定对比查询与 Langfuse 入口校验 6 项；`contracts:check` 无漂移。
- 部署实测：经 `127.0.0.1:7897` 代理拉取 6 个固定 tag@digest 镜像；观测栈六服务启动（Web 与四类存储 healthy，Worker running），Langfuse 4.75.0 健康、管理员登录、项目与 Key 初始化通过；`down` 保留 5 个卷，再次 `up` 后 59 条 observation 保留；恢复 Docker 原代理设置并重启后，使用缓存镜像离线启动成功。
- 真实观测链路：一轮 Chat 产生 request/route/2 logical/wait/attempt/finalize 共 10 个 Span；429 恢复为 1 Logical/2 Attempt（首次 failed，第二次 completed）；401 单 Attempt 不重试；流式 Attempt 写 TTFT/completion_start，非流式不写；未知价格模型 cost_state=unknown 且 summary 的 `known_estimated_usd=null`；可信 traceparent 采样继承、非法头新建根、两个 Agent 实例 instance_id 独立；导出栈停止时 Chat 仍 completed 且状态 `export_errors=1/last_export=failure`，恢复后 success；正文关闭时哨兵在 observation 与 Agent 日志均 0 命中。
- Web BFF 与固定对比：BFF 单元测试与 Agent 直连 14 查询实测通过；Langfuse v4 Metrics v2 使用单 `query` JSON、`aggregation_measure` 键与毫秒 latency。
- 未验证：浏览器视觉与交互、Web BFF 管理入口端到端、512 队列/33 秒关闭压测、真实供应商价格与缓存细类、SystemOne 真实服务、v4 events_only 下 `/api/public/traces`（404，使用 v2 Observations 核对）、客户端断流时记录写被取消的边界。
- 本次不改业务库结构，不新增迁移或 SQL。

## 2026-11-29 · 可靠模型执行与可靠性模拟

[Feature 991 实施记录](../mai-specs/991-lesson-13-reliable-model-execution/IMPLEMENTATION.md)为本次证据真源。Agent 增加主生成两次同快照尝试、进程共享 K/N Gate、清理隔离、执行摘要与管理员可靠性模拟；Web 增加 BFF 中继、可靠性面板与 Chat 两阶段提交。

- Agent：Ruff 与格式检查通过，Pyright 0 error；默认 pytest 148 passed / 1 skipped，设置专用 `compass_agent_l13_integration` 后 149 passed，0 skipped。覆盖 429/503 恢复、401 停止、已发送超时、已展示片段、Schema/断流、取槽后到期、退避超出期限、取消不归还他人槽、清理隔离、用量未知、路由分类次数不变、演示 shutdown 收束与 11 个模拟场景。
- PostgreSQL 17：真实库验证 `0002 → 0003` 旧库升级保留既有 Provider 与调用且 `execution` 为 null；空库 `bootstrap.sql` 与 `0001 → 0003` 增量重放均得到版本 0003 与可空 JSON 列；`db:sql:check` 无漂移；连续两次 seed 后 `/readyz` 200。
- 迁移就绪门禁：`/readyz` 现在读取 `model_call.execution`；0002 库返回 503，升级到 0003 后返回 200。本地 `compass` 运行库已从 0002 升至 0003，74 条旧调用保留；升级后 3 条真实 Chat 调用 completed 并写入执行摘要。升级前该库缺少 `execution` 列，模型调用会以 `internal_error` 结束并在页面显示“调用未能完成，请稍后重试。”，属于未执行迁移的部署缺口。
- Web：ESLint 0 warning、TypeScript 与生产构建通过；Vitest 13 个文件 56 项通过，新增可靠性中继 5 项；`contracts:check` 无漂移。
- 真实 HTTP：uvicorn 上目录返回 11 场景；recover_429 流为 `start → progress → final`，含两次尝试摘要；并发第二次提交 409、非法场景 422、停止 204 且原流交付 canceled final。
- 未验证：浏览器视觉/窄屏截图、100 客户端 / 1,000 调用负载与容器部署未执行；全仓 `format:check` 仍被既有 `.claude/settings.json` 软链接内容阻断，`test:tooling` 仍有既有 Windows 临时目录失败，本次变更文件已单独格式化。

## 2026-11-24 · 两级意图分类与模型路由

[Feature 992 实施记录](../mai-specs/992-lesson-12-multi-model-routing/IMPLEMENTATION.md)为本次证据真源。Agent 新增 `routing/` 薄应用服务、40 场景只读字典与字典导出脚本，统一 `models/calls` 完成 JEV → Flash 兜底 → 字典特征 → fixed/auto/SC-39 选模 → 一次 Runtime 推理；Web BFF 归一化新旧主模型选择并校验 routed JSON/SSE，Chat 展示分类、字典特征、实际模型、选择原因与分项消耗。

- Agent：Ruff 与格式检查通过，Pyright 0 error；设置专用测试库后 pytest 126 passed，0 skipped（默认未设置 `COMPASS_TEST_DATABASE_URL` 时该项明确跳过）。新增 57 项路由测试、1 项工作簿导出回归与 1 项决策概率舍入回归，覆盖 JEV 采用、低置信兜底、非法/额外字段拒绝、双路失败零推理、L1/L3、fixed/auto、SC-39、能力拒绝、派生 call_id、SSE 顺序与 40 场景特征完整性。
- PostgreSQL：复用 Compose PostgreSQL 17 容器（127.0.0.1:55432）创建专用 `compass_agent_test` 库；`test_models_integration.py` 的真实 DDL、决策模型隐藏约束、调用元数据与 `usage` 写入通过。测试会删除目标库 ORM 表，不能指向 `compass` 运行库。
- Web：ESLint 0 warning、TypeScript 通过，Vitest 12 个文件 51 项通过，含 routed 响应/事件契约、BFF 中继、fixed 选模校验、事件顺序与 40 场景显示标签；`contracts:check` 无漂移。
- 构建：Agent wheel/sdist 与 Web Next.js 生产构建通过，wheel 内含 `routing/scenes.json`；字典 `--check` 输出 40 场景、10 分类与 `sha256:e5bd5357…bcae`。
- 真实供应商联调：本机 PostgreSQL 17 与 Agent 上验证 auto L1（JEV → SC-02 → Flash）、auto L3（JEV → SC-03 → Pro）、固定 Pro L1 与 SC-39（JEV 一级置信不足 → Flash 兜底 → `off_topic_flash`），四例均 completed；数据库核对分类物理 ID 为 `uuid5(call_id, stage)`，JEV 上游 request_id 与分项 token/耗时已落库。真实决策 Provider 两位小数概率合计 0.99，适配器已做舍入归一化并加回归测试。
- 浏览器：Web + Agent + PostgreSQL 实测 1440px 自动分类与 fixed Pro SC-39。1440/375px 均展示分类、特征、实际模型、JEV 主路/Flash 兜底、版本与分项耗时，375px 无横向溢出；每轮只发出 1 次 `/api/web/v1/models/calls`。截图见 `work/chat-routing-1440.png`、`work/chat-routing-375.png` 与 `work/chat-sc39-1440.png`。
- 未验证：TypeSafe 官方 JEV 账号、768px 中间断点与完整键盘 Tab 顺序；控制台有一条非阻塞 404 资源告警。正式留出集准确率、门槛校准与性能收益不在本课范围。全仓 `pnpm format:check` 被既有 `.claude/settings.json` 软链接内容阻断，`pnpm test:tooling` 也仍有同一环境与临时目录 workspace 发现的既有失败；本次文件已单独格式化，未发现本次 `turbo.json` 测试缓存变量引入的新失败。

## 2026-11-22 · LLM Runtime 与平台模型路由

[Feature 993 实施记录](../mai-specs/993-lesson-11-llm-runtime/IMPLEMENTATION.md)为本次证据真源。Agent 的 LLM Runtime、LiteLLM 生成适配与 System One 决策适配、三表配置与调用元记录、模型 HTTP/SSE 接口，Web 的平台模型管理、能力测试、租户只读摘要与 Chat 选模调用，以及契约、迁移与 SQL 交付已落地。

- Agent：Ruff、格式检查、Pyright 0 error；pytest 64 passed，1 项 PostgreSQL 集成测试因缺少专用连接跳过。包含 Runtime 生命周期、取消、单次出站、密钥往返、多轮工具续接、LiteLLM 与 System One 适配器及 SSE 契约。
- Web：TypeScript 与 ESLint（含导入边界、a11y）通过；契约重新生成并逐文件比对无差异，9 份 JSON Schema 通过 Ajv 2020 编译与样例校验。Vitest 受本机沙箱子进程限制未执行，真实模型调用未执行，均不记作通过。
- `web/main` 升至 `0003_model_invocation_permission`，`agent/main` 升至 `0002_model_runtime`；两份 manifest 登记源摘要与恢复方式。两个库均在本机 PostgreSQL 17（`compass-postgres-1`，127.0.0.1:55432）完成旧库升级，`/readyz` 返回 200；空库 bootstrap、SQL 文件重放与恢复仍待专用库验收。
- 模型接入只有「Agent 与能力 → 模型路由」一个页面入口；BFF 资源前缀不变。本机 Chromium 已实际打开该页与添加 Provider 弹窗，Agent 模型接口与 BFF 路由冒烟通过（含 401/422 边界）。
- `litellm-core` 锁文件声明与受管 Agent 数据库角色供应留作后续环境步骤，详见实施记录。

## 2026-10-26 · 独立业务数据准备工具

生成器与零售候选迁移已移入 `tools/data-seed/`，home 脚手架页同步。根 `pnpm check`、`pnpm build` 和实际 CLI 生成 / 校验 / 导出 / 快照重放通过；Docker 存储 I/O 错误阻断容器与真实 PostgreSQL 验证，11 项集成测试因无专用凭据跳过。完整范围、证据与待验项见 [998 本次实施记录](../mai-specs/998-business-data-seeding-tool/IMPLEMENTATION.md#独立数据准备工具迁移2026-10-26)。

## 2026-10-26 · 本机 Docker 部署入口

[Feature 994 实施与验证记录](../mai-specs/994-local-docker-deploy/IMPLEMENTATION.md) 为本次证据真源。根部署命令、五应用选择、home 镜像和官网 CI/CD 说明已交付；项目 check/build、56 项工具测试及 home standalone smoke 通过。实际 Docker 部署受已有容器磁盘 I/O 错误和开发端口占用阻碍，容器验收保持待完成。

## 2026-10-26 · Web 工程基座与完整界面框架

[Feature 995 实施与验收记录](../mai-specs/995-web-management-foundation/IMPLEMENTATION.md) 为本次证据真源，含 21 项 AC、环境、命令及日志；[代码评审](../mai-specs/995-web-management-foundation/review/code_review.md)记录 C01–C07 修复和复核结论。

- 本地身份/数据库会话、租户与空间、直接成员/个人权限、设置、通知、总览和 Web 审计已交付，原型完整导航与页面框架接入真实应用。Agent/Memory 业务保持空页。
- `pnpm check`、`pnpm build` 通过；Web 19 项单元/边界测试、15 项真实 PG 集成测试、12 项生产容器浏览器测试通过；全 profiles smoke、独立 Web、迁移/完整 SQL/恢复和受管账号实际创建登录通过。
- 生产浏览器运行时 Agent、Memory、Worker 停止。375/390/768/900/1440px 及原型截图对照已检查；后台端口冲突使用隔离映射，保留用户原有进程与数据。
- 远程 CI 未触发；原零售数据库 11 项测试缺专用凭据而跳过，本次不计为通过。剩余传递依赖扫描告警及当前不可达依据见代码评审，不宣称全依赖零告警。

## 2026-10-25 · Python 三应用脚手架

- `apps/agent-api` / `compass_api` 已迁移为 `apps/agent` / `compass_agent`；新增 Memory FastAPI 入口与 Worker asyncio 常驻进程。三个 app 均接入 uv workspace、Turbo 独立任务、Ruff / Pyright / pytest、wheel / sdist 和非 root 容器。已有业务代码经改动前快照核对，仅名称、任务入口及必要格式调整。
- `uv sync --locked --all-packages`、`pnpm install --frozen-lockfile` 通过；锁文件仅变更本地应用成员，现有第三方依赖版本保持不变。`pnpm check` 通过：11 项工程工具测试、home 16 项、Web 9 项、Agent 37 项、Memory 1 项、Worker 2 项；五个 app 的格式、lint 与类型检查，以及契约一致性、workspace 依赖边界通过。
- 默认 Agent 测试跳过 11 项需显式凭据的 PostgreSQL 集成测试；另在本次新建的隔离 Compose 项目 `compass-scaffold-check` 中执行这 11 项，全部通过，覆盖真实账号、迁移、数据装载、发布、失败恢复与回切。未使用用户零售库连接。
- `pnpm build` 通过：两个 Next.js app 生产构建及三个 Python app 的 wheel / sdist 完成；`pnpm data:seed --help` 正常进入迁移后的 CLI。
- 通过根 `pnpm dev -F agent / memory / worker` 分别实际启动，使用临时端口检查 HTTP 入口并停止进程；worker 验证启动日志和正常退出。单元测试另覆盖 SIGINT / SIGTERM 两种信号。
- 三个 Python 镜像与 Web 镜像构建成功；Compose 的迁移 / seed、Agent / Memory / Web 健康检查通过。容器版 `pnpm smoke --memory` 验证 Web → BFF → Agent → PostgreSQL 合成数据及 Memory readiness。Worker 容器收到停止信号后退出码为 0。
- 服务拆分使官网系统模型包含跨服务逻辑引用；同步解析与展示，保留 REF 标识，Memory 内部外键继续按 FK 展示。模型保留 94 张表、1,091 字段、344 条关联，其中 14 条为逻辑引用；新增拒绝丢失引用、目标错配和误标 FK 的回归检查。
- 官网十二域的完整字段 / 关键字段共 24 张图在 Chromium 中实际解析、渲染通过，节点与关系数量保持完整；27 份关联文档的 309 个内部链接、36 个锚点与两个 manifest 的 51 个登记路径有效。`git diff --check` 及新增 app / 容器文件空白检查通过。
- 课程根 `npm test` 通过。CI 已同步三应用容器与 Memory smoke；本次验证在本机执行，尚未触发远程 CI。

验证后已停止本次启动的本地进程与隔离容器，清理本次创建的测试卷和网络；用户原有开发服务与数据卷保留。

本次范围为工程脚手架：Memory 只返回标明 `stage=scaffold` 的健康信息，Worker 尚无消费者；普通分析 Runner、记忆存储 / 检索 / 编辑、Runtime 工具与持久编排仍待实施。FastAPI TestClient 保留既有 HTTPX 弃用提示，未放宽检查规则。

## 2026-10-22 · 统一编码风格配置

- 新增根 EditorConfig、Prettier 与 VS Code / Cursor 设置；两个前端接入 `eslint-config-prettier`，ESLint 要求零 warning。Ruff 显式固定 4 空格、双引号、LF，API lint 扩展到两套迁移，根 Python 工程脚本加入 `lint:tooling`。配置入口见 [编码规范](coding-style.md)。
- `pnpm install --frozen-lockfile`、`pnpm format:check`、`pnpm lint:tooling`、契约一致性与 workspace 边界检查通过。格式检查已接入根 `pnpm check`，现有 CI 随之执行。
- `pnpm check` 中工具测试 10 项、home 测试 3 项、Web 测试 9 项，以及三个应用的 lint、两个前端的类型检查通过。整体检查失败：既有 `apps/agent-api/src/compass_api/data_seed/access.py` 第 197、200、204、212 行出现 4 处 `reportOptionalSubscript`；`fetchone()` 的返回值可能为 `None`。该 Python 文件与改动前完全一致，本次保留该问题，未放宽类型规则。
- stdin 正反例验证通过：两个前端接受规范 TSX，拒绝条件调用 Hook 与显式 `any`；Prettier 拒绝不规范排版并接受规范输入；Ruff 拒绝未排序导入、未使用导入、未定义名称与不规范缩进。
- 完整检查中断后单独运行 `pnpm test -F agent-api`：36 项通过；11 项 PostgreSQL 集成测试因未提供专用测试连接而跳过。保留一条既有 TestClient / HTTPX 弃用提示。
- 与改动前快照比对，62 个已有文件仅发生 Prettier 格式调整；其他文件按明确配置和说明变更处理。生成契约、外部输入、临时输出和上游 React Bits 源文件均验证为格式化排除项。
- `pnpm build -F home`、课程根 `npm test`、`git diff --check` 和受影响文档链接 / manifest 路径检查通过。官网工程规范说明同步至实际配置。

## 2026-10-21 · 应用短名启动规范

- `pnpm dev -F home` 实际启动通过，Turbo 只选择 `@compass/home`，Next.js 就绪；`http://127.0.0.1:3001` 返回 HTTP 200。验证后停止本次启动的服务，释放端口。
- `pnpm test:tooling`：10 项通过，覆盖各类短名参数、排除筛选、未知名和重名错误、原生复合筛选透传、新 workspace app 自动发现，以及全部现有 app 的真实 pnpm / Turbo dry-run。
- 新增 app 的目录、包名短名、唯一性与 dev 脚本由工具测试自动校验，随 `pnpm check` 执行；规范见 [应用 README](../apps/README.md)。
- 课程根 `npm test`、`git diff --check` 和受影响文档链接检查通过。

## 2026-10-20 · Turbo 任务入口调整

- `pnpm test:tooling`：5 项通过；隔离目录不提供 uv / Python，验证 home 任务转发和环境行为；真实 Turbo dry-run 验证 home 无契约依赖、Web build / typecheck 共享一次契约生成。
- `pnpm check`：契约一致性、依赖边界、三个应用的 lint / typecheck / test 全部通过；工具脚本 5 项、home 3 项、Web 9 项、API 5 项测试通过。
- `pnpm build`：home / Web 的 Next.js 生产构建及 API wheel / sdist 全部通过；契约任务执行一次，Web 构建等待其完成。
- `pnpm dev:home --dry-run=json`：快捷入口只选择 `@compass/home#dev`，保持不缓存、常驻任务配置。
- `pnpm build:home`：只选择 home，复用统一入口产生的构建缓存，结果为 `1 cached, 1 total`。
- 课程根 `npm test`、`git diff --check`、受影响 Markdown 链接与 manifest 路径检查通过。

本次未重启已有开发服务，也未重跑数据库或容器 smoke。API 测试仍有下文记录的上游 HTTPX 弃用提示。

## M0 基线验收

日期：2026-10-15。范围：Compass M0 工程脚手架；完整产品功能按后续里程碑实现。

## 已验证

| 项目                      | 证据 / 复现入口                                                                                        |
| ------------------------- | ------------------------------------------------------------------------------------------------------ |
| Node 依赖冻结安装         | `pnpm install --frozen-lockfile` 通过                                                                  |
| Python workspace 冻结安装 | `uv sync --locked --all-packages` 通过                                                                 |
| 契约一致性                | `pnpm contracts:check`；Python DTO → OpenAPI / JSON Schema → TS 无漂移                                 |
| 工程检查                  | `pnpm check`；lint、TypeScript、Pyright、跨 app 导入与双依赖图检查通过                                 |
| 单元测试                  | Python 5 项 + Web 9 项通过；包含 seed 幂等、空库、关闭演示、依赖故障、契约错误和 BFF 错误边界          |
| 生产构建                  | `pnpm build`；Next.js standalone、Python wheel / sdist 通过                                            |
| PostgreSQL                | `pnpm db:up`、`pnpm db:migrate`、`pnpm db:seed` 通过；重复 seed 不增加记录；`alembic check` 无模型漂移 |
| 环境诊断                  | `pnpm doctor` 全部通过                                                                                 |
| 本机端到端                | `pnpm smoke` 通过；Web → BFF → API → 实际 PostgreSQL 返回三天合成数据                                  |
| 浏览器交互                | Chrome 点击“查看示例数据”，显示 ¥40,000、397 笔、3 天；页面排版检查通过                                |
| API 容器                  | Dockerfile 构建、非 root 运行、迁移一致性检查与 PostgreSQL 查询通过；生产依赖使用 uv frozen 安装       |
| Web 容器                  | Next.js standalone 镜像构建、浏览器静态资源加载与交互通过                                              |
| 完整 Compose              | 单次迁移 / seed → API healthy → Web healthy；容器版 `pnpm smoke` 通过                                  |
| 课程仓库                  | 根 `npm test`、`git diff --check`、受影响链接与 manifest 路径检查通过                                  |

本机验收：macOS arm64，Node 24.12.0、pnpm 11.3.0、uv 0.13.0、Python 3.13.16；API 镜像使用摘要固定的 Python 3.13 基础镜像（实际解释器 3.13.11），Web 镜像固定 Node 24.16.0。Python workspace 支持 3.13 系列，缓存按实际版本隔离。

## 限制与环境说明

- 当前 API 测试依赖组合有一条上游 TestClient 关于 HTTPX 的弃用提示，测试正常通过；后续更新测试客户端依赖时处理。
- Docker Hub 在本机配置的镜像源返回 403。数据库采用摘要固定的已有 pgvector 镜像，Python 基础镜像使用可正常获取的官方 uv GHCR 镜像；没有修改全局 Docker 镜像源。
- CI 工作流已写入课程根 `.github/workflows/compass.yml`，尚未推送触发 GitHub 托管运行。
- Web 容器构建使用 `COMPASS_NPM_REGISTRY=https://registry.npmmirror.com/` 完成验证。官方 npm 源的大包下载多次超时；镜像安装复用缓存，依赖版本与锁文件 integrity 校验保持一致。默认 registry 仍为官方源，替换方式见部署说明。
- 验证后已停止本次开发服务与 Compose 服务，保留 `compass_postgres-data` 示例数据卷。按 README 可重新启动。
