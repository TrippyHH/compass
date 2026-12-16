# Web / BFF

Next.js App Router + React + TypeScript。UI 与 BFF 在一个 Node 服务中部署。当前交付 [Feature 995](../../mai-specs/995-web-management-foundation/README.md)：本地账号、数据库会话、租户与工作区、直接成员、固定模板和个人权限、个人设置、通知与审计，以及原型完整导航框架。Feature 993 增加平台模型路由管理、测试与分析 Chat 模型选择；Feature 989 将 Chat 接入同步 Agent Run，展示通用工具过程、最终回答和产物，并支持终止。决策模型仍仅在管理端测试。通用文件上传、报告、看板、插件、定时及其余 Agent/Memory 管理保持待接入状态。

## 启动与账号

第 14 课在平台模型管理页增加“调用观测”、本实例导出状态与两模型只读对比；Trace 详情进入独立登录的本地 Langfuse。Provider 诊断收到响应头后可显示观测编号，分析 Chat 的观测编号可从 Run 响应头取得。平台 API 沿用管理员鉴权，浏览器 Trace Context 不进入内部链路。部署与数据边界见 [观测运行说明](../../deploy/observability/README.md)。

从 Compass 根目录复制 `.env.example` 到 `.env`，安装依赖后执行：

```bash
pnpm db:up
pnpm db:provision -F web
pnpm db:migrate -F web
pnpm db:manage -F web -- create-user --login-name local.admin --display-name 本地管理员 --platform-admin true
pnpm dev -F web
```

账号工具从隐藏终端输入读取密码（12–128 字符），流水线须显式使用 `--password-stdin`；密码不作为命令参数。打开 <http://127.0.0.1:8100/login>，平台管理员创建租户时指定已有账号为初始租户管理员。平台管理员可直接进入所有有效租户及其工作区，获得完整模块与管理权限；登录后恢复最近工作区或首个可用入口，平台页保留完整导航。租户停用、空间归档、资源归属及个人资料/会话边界继续校验。

本地演示可显式设置 `WEB_FIXTURE_PASSWORD` 后执行 `pnpm db:seed -F web -- --fixture teaching`，初始化 `teaching.platform/admin/analyst/viewer/auditor/outsider` 六个合成账号及两租户三空间；重复执行不重置账号或覆盖业务修改。默认 seed 不写演示数据。禁止在共享环境使用此 fixture。

`WEB_DATABASE_URL` 仅供服务端运行；`WEB_MIGRATION_DATABASE_URL` 供迁移和受管账号工具；`WEB_PROVISION_DATABASE_URL` 仅供本地数据库供应。迁移与完整 SQL、权限、恢复见 [web/main](db/main/README.md)。`WEB_PUBLIC_ORIGIN` 必须与浏览器来源完全一致；正式环境使用 HTTPS，本地 HTTP 必须显式设置 `WEB_AUTH_ALLOW_LOCAL_HTTP=true` 并使用 loopback。会话固定有效期默认 12 小时，上限 12 小时。

受管工具另支持 `reset-password --login-name ...`、`set-status --login-name ... --status disabled|active`、`set-platform-admin --login-name ... --platform-admin true|false`，安全变更撤销该用户全部会话并保护最后有效管理员。`cleanup-sessions` 清理过期或撤销超过 30 天的会话。审计不自动清理；部署方须安排受控备份、容量监测和保留策略，普通运行角色不能修改或删除历史。

开发启动 `pnpm dev -F web` 会先停止目标端口的监听进程及当前 Web 目录的旧 Next 开发实例，再启动自身；先正常退出，5 秒后仍未退出则强制结束。默认端口 8100，支持 `PORT` 或 `-- --port 8105`。该入口依赖 macOS / Linux / WSL2 的 `lsof` 和 `ps`，会终止占用目标端口的其他应用。

页面地址使用稳定短标识，例如 `/t/yuanshan/w/huadong/analysis`。创建租户或空间时填写地址短标识；改名保持地址不变。旧 UUID 链接自动跳转，API 与权限上下文继续使用 UUID。分析侧栏仅保留新建按钮及按时间/主题的会话分组选项；侧栏顶部仅在分析模块显示“Compass / 分析空间”；其他模块直接显示一级导航标题，正文不重复标题。导航图标直接使用原型 SVG 图形，一级与二级菜单逐项映射；按钮、菜单行、浮层和移动抽屉按 [导航 UI 对照规范](../../mai-specs/995-web-management-foundation/design/NAVIGATION_UI.md) 维护。

## 工程边界

[服务端模块](src/server/README.md) 按 identity/access/audit/notifications 划分，运行时 SQL 和连接使用 `server-only`。受保护页面通过 Next App Router 局部导航，共享布局保留侧栏与顶部框架；搜索、分页、空间切换及保存后刷新保持 SPA 交互。首次进入与每次切页均校验当前权限后显示内容；断线、身份变化、超时立即清屏，恢复时重新加载文档。业务写入、审计与通知共用一个事务，普通查询使用可重复读快照，审计导出提交记录后才返回 CSV。

`GET /healthz` 检查进程，`GET /readyz` 检查配置及 Web 迁移版本；`/api/web/v1/*` 是严格校验的本地业务 API，响应 `private, no-store`。Web 基座运行只依赖自己的 PostgreSQL。Agent、Memory、Worker、IdP、模型和文件服务无需在线。

`/demo` 与 `/api/demo/overview` 保留原工程演示，需要 `COMPASS_DEMO_ENABLED=true`；后者经服务端 `AGENT_API_URL` 调用 Agent，超时或契约不兼容返回 503、始终 no-store。演示类型由根 `pnpm contracts` 生成，禁止直接修改 `src/generated`。Web build/typecheck 的静态契约生成仍需 Python 工具环境。

样式扫描限定在 `src/`，避免开发日志、测试产物与缓存变化触发热更新。

## UI 规范与组件演示

[Compass UI 样式规范](../../docs/ui-style-guide.md)统一基础样式、组件状态、代码展示和交互。启动 Web 并登录后，在「体验指南」（`/guide`）查看和操作实际组件。

## 验证

```bash
pnpm lint -F web
pnpm typecheck -F web
pnpm test -F web
pnpm build -F web
pnpm db:sql:check -F web
```

数据库与浏览器测试必须提供专用的 `WEB_TEST_DATABASE_URL`、`WEB_TEST_MIGRATION_DATABASE_URL`，库名限定 `compass_web_test_*`；迁移与恢复另需 `WEB_TEST_ADMIN_URL`。测试会重置专用测试库，绝不使用日常库。`WEB_TEST_PG_CONTAINER` 可指定同一测试 PostgreSQL 容器执行 17 版 pg_dump/pg_restore；未设置时使用宿主对应工具。

```bash
pnpm test:setup -F web
pnpm test:integration -F web
# 浏览器使用另一专用测试库，并设置 WEB_TEST_PASSWORD
pnpm test:setup -F web -- --fixture teaching
pnpm --filter @compass/web exec playwright install chromium
pnpm test:e2e -F web
```

浏览器测试自行启动 8110 端口 Web，截图与失败 trace 放入忽略 Git 的 `work/995-playwright/`。只在已明确启动对应测试服务器时设置 `WEB_TEST_EXTERNAL_SERVER=true`。实际运行结果与验收映射见 [实施记录](../../mai-specs/995-web-management-foundation/IMPLEMENTATION.md)。

## 模型 Runtime 集成

平台入口 `/platform/models` 不要求租户成员身份；租户“Agent 与能力 → 模型路由”仅提供开放摘要。Chat 同时要求分析入口与 `models.invoke`，升级不自动授予新动作。BFF 在授权事务结束后调用 Agent，使用服务端 `AGENT_API_URL` 与 `COMPASS_AGENT_SERVICE_TOKEN`，不接收浏览器声明的内部身份。Provider 凭据只由 Agent 加密保存，Web 数据库不保存副本。配置步骤见 [Agent 模型接入](../agent/README.md#模型接入)。

模型浏览器测试需要额外启动 `apps/agent/tests/e2e_app.py`，配置专用 Agent 测试数据库、同一服务令牌和加密密钥，并使 `AGENT_API_URL` 指向该宿主。它只替换上游 HTTP，Web、BFF、Agent API 与数据库均实际运行。Playwright 使用 `.next-e2e-<端口>` 独立输出目录，保留日常开发服务。真实供应商验收单独记录在 [993 实施记录](../../mai-specs/993-lesson-11-llm-runtime/IMPLEMENTATION.md)。

模型目录复用 LiteLLM 支持的生成模型协议，添加 Provider 支持手工 `provider/model` 标识。Base URL 留空使用 SDK 默认；API Key 与供应商连接参数均只写不回显。连接参数 JSON 可配置 Azure 版本、Bedrock 区域及原生认证等，留空保留，`{}` 清空。Chat 按生成模型类型、启用状态、平台可见性和用户权限开放。

## 工作区资料检索

受管 Chat 使用 `search_documents` 检索制度、历史材料和外部资料，用 `read_document` 回读原文。Web 的内部路由先校验服务令牌和工作区访问权限，再按文档授权、可知时间与业务日期过滤，最后用 BM25 词法排序。文档正文是外部数据。

1. 在根 `.env` 中启用 `COMPASS_CONTEXT_RUNTIME_ENABLED=true`，沿用 `COMPASS_AGENT_SERVICE_TOKEN` 与 `COMPASS_WEB_AUTHZ_URL`。为 Web 设置两个独立的绝对路径。资料目录 `COMPASS_DOCUMENTS_ROOT` 仅发布者可写，快照目录 `COMPASS_DOCUMENTS_PIN_DIR` 由 Web 写入。二者放在静态资源目录之外，各 Web 实例共享，所在文件系统须支持硬链接。两个变量都留空时返回 `no_library`。
2. 发布者准备 UTF-8 JSON。参见[输入契约](src/server/modules/documents/contracts.ts)。顶层包含 `tenantId`、`workspaceId`、`grants` 和 `documents`。授权项用 `actorId` 和 `docIds` 指定可查的文档及其版本。可选的 `knownAt` 是带时区的时间上限。
3. 文档提供 `docId`、`version`、`kind`（knowledge、history 或 external）、`title`、`issuer`、带时区的 `publishedAt`、`effectiveFrom` 和 `sections`。有效区间按工作区日期计算，含起日，不含可选的 `effectiveTo` 当天。每段提供 `sectionId`、`heading` 和 `text`。可另填 `aliases` 和 `entities`。
4. 在仓库根用 Node 24 执行 `node --env-file=.env apps/web/scripts/publish-documents.mjs <包路径>`。更新或撤权时在命令末尾追加上次输出的 `bindingDigest`。校验失败时保留原绑定。更新权限时可移除授权项或清空 `grants`，不再可见的资料将无法回读。保留旧集合与快照供历史复核。
5. 启动 Web 和 Agent，在允许使用工具的普通对话中要求检索文号并核对原文。未指定日期时使用固定可知时间所在的工作区日期，`historical=true` 且未传日期时仅查已失效版本。资料包和授权变化对新 Run 生效，已有 Run 只能缩小可读范围。

## 切换应用与页面状态

切换 App 或标签页时界面、滚动位置、草稿、附件、聊天与在途生成保持原样。离开和返回不触发遮蔽、禁用、刷新或恢复复验；定时会话检查静默执行，临时失败不影响当前界面。登录失效、权限变更、离线及文档离开仍清理旧内容；分析会话从 Agent Message 恢复到稳定 URL；整页刷新保留已提交消息、执行过程、审批和产物，未提交草稿与附件仍保存在页面内存。参见 [第 19 课](../../docs/lesson-19-durable-runtime.md)。

## 意图分流与响应

分析输入框可选择静态主模型或“系统优化”，每次发送创建一个 Run。Agent 先分类和选模，再用 `run.routed` 返回实际模型、场景和工具启用状态。闲聊命中 `SC-39` 后使用独立提示词调用 Flash 婉拒，并询问业务数据任务。

旧 `POST /api/web/v1/models/calls` 已下线。Provider 诊断继续使用 `ModelEvent` / `CallResponse`，调用记录仍可按 ID 查询。浏览器路由验收位于 `tests/e2e/intent-routing.spec.ts`，使用独立 Web / Agent PostgreSQL 库和受控上游。

## Agent Run 与通用分析

分析 Chat 的发送入口为 `POST /api/web/v1/analysis/runs`，停止入口为 `POST /api/web/v1/analysis/runs/{runId}/cancel`。两者复用同源、CSRF、有效工作区、`module.analysis` 与 `models.invoke` 检查；授权事务提交后，BFF 才携服务端可信主体请求 Agent。浏览器不能传内部身份、Retail 账号或连接信息。

BFF 严格校验 `compass.run` v1 的 UTF-8 SSE、包 Schema、序号、Run / Step / ToolCall 生命周期、唯一终态、文件来源和干净 EOF，再重新编号转发。页面显示简短进度，按执行顺序展示查询卡片。完整 EOF 后提交成功终态，以 Markdown 渲染 `finalAnswer` 并展示可用文件，追问历史保存回答原文。重置对话、退出、权限版本变化或范围切换会中止活动请求并撤销下载 URL。

排查时从 Run 的 `step.started` 事件取得模型调用编号，按 ID 查询调用记录。

平台管理员可在工作区的「数据与语义 → 数据连接」新增、编辑和测试多条 PostgreSQL 或 MySQL 连接。配置保存在 Agent 应用库，Web 校验活跃工作区、数据模块权限及管理权限后转发请求。PostgreSQL 查询工具发现当前工作区获授权的连接与表，模型自行查询；现有 Retail 连接继续保留。当前部署要求 Agent 单进程、单副本。默认连接初始化、对照 SQL 和停止演示见 [第 15 课复现说明](../../docs/lesson-15-agent-run.md)。

## 可靠性模拟测试

平台管理员进入 `/platform/models`（Agent 与模型）即可运行 11 个固定场景：正常、429/503 恢复、次数耗尽、认证失败、超时、半途断流、Schema 拦截、取消、并发过载及关闭失败隔离。页面展示真实事件、预览、尝试摘要、未知用量、容量及可提交结果；无需模型密钥。普通租户用户不能访问模拟接口。

Chat Run 与流式 Provider 诊断均在唯一终态及干净 EOF 后提交成功结果。普通调用详情展示 execution 摘要，旧记录没有明细时保持原显示。浏览器验收位于 `tests/e2e/reliability.spec.ts`，使用独立 PostgreSQL 测试库及 Agent。

## 分析计划面板

分析 Chat 将当前 Run 的 Todo 显示在输入框上方。用「先列计划 · 渠道与商品诊断」填入预置问题。Agent 启用与课堂配置见 [第 16 课运行说明](../../docs/lesson-16-controlled-autonomy.md)。

## 统一执行过程

分析 Chat 使用 `UiExecutionTimeline` 展示运行事件。运行时默认折叠，单行显示最近更新的事件和用时。展开后按时间排列思考与工具等事件，支持独立查看公开详情。完成时自动折叠为完成状态和总用时。`/guide#ui-execution` 演示同一个组件的状态和详情交互。样式遵循[全局 UI 规范](../../docs/ui-style-guide.md)。

课程案例按钮只填普通问题和通用约束。默认工具为 Todo、数据库查询与可用时的 Python，另按用户配置加载 MCP。Workflow 页面保留历史资产查看、改名、启停和脚本导出，旧执行契约已停止。临时课程能力按 [Showcase 规范](../../examples/showcases/README.md) 独立管理。
