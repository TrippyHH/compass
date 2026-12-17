# Agent

从原 `apps/agent-api` 迁入，定位为 Agent Runtime 与推理相关业务应用。FastAPI + SQLAlchemy + psycopg + Alembic，Python 包名 `compass-agent`，导入入口 `compass_agent`。`package.json` 仅将 Python 命令暴露给 Turbo；Python 依赖以 `pyproject.toml` / 根 `uv.lock` 为准。

从工程根运行 `pnpm dev -F agent`，统一加载根 `.env`。本目录 `turbo.json` 为构建和静态检查声明 Python 工具链缓存指纹；开发、迁移及 seed 不缓存。

- `/healthz`：进程存活，无数据库依赖。
- `/readyz` 检查数据库版本 0019、运行表、模型与数据连接、工作流资产和提示词表。迁移、Runtime 密钥、Redis、运行协议或共享策略检查失败时返回 503。
- `/v1/demo/overview`：固定合成数据聚合；默认关闭，启用后仍只读。空数据或数据库故障返回 503。

Feature 993 增加进程内 LLM Runtime、平台模型 Provider 配置、能力测试和 Chat 调用。`models/` 拥有配置与元记录，`llm/` 统一参数、适配器、结果和错误；`api/models.py` 提供内部 HTTP 入口。账户、租户与权限由 Web / BFF 拥有，每次调用先完成短事务鉴权，再携服务令牌及可信上下文调用 Agent。Agent 校验上下文与 Provider 状态，不访问 Web 业务表。Feature 989 在此基础上增加进程内 Run / Step、顺序 ReAct、固定 Retail 查询、SSE 进度、CSV 与在途终止；第 16～18 课补充计划预算、Workflow、统一工具调度、MCP 与独立 Sandbox；第 19 课接入持久 Session/Run、Redis 投影与人工确认，见 [运行说明](../../docs/lesson-19-durable-runtime.md)。

数据库迁移唯一源为 `migrations/`，受管入口和 SQL 交付见 [agent/main](db/main/README.md)。首次运行 `pnpm db:provision -F agent`，再执行 `pnpm db:migrate -F agent`。供应、迁移与运行凭据分离；`pnpm db:seed -F agent` 使用运行账号幂等写入三天虚构数据。

单元测试使用内存 SQLite 验证聚合、seed 幂等、开关和错误行为；PostgreSQL 差异通过真实迁移、seed 和根 `pnpm smoke` 验收。迁移与运行初始化分开，模块导入和 OpenAPI 导出不会连接数据库。

## 模型接入

在根 `.env` 设置 `COMPASS_AGENT_SERVICE_TOKEN`（Web 与 Agent 一致）、`COMPASS_MODEL_ENCRYPTION_KEY`（Fernet 密钥）和 `COMPASS_MODEL_ALLOWED_ORIGINS`（逗号分隔的精确 HTTPS origin）。可分别用 `uv run python -c 'import secrets; print(secrets.token_urlsafe(32))'` 与 `uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` 在本机生成前两项，妥善保存。密钥留空时模型入口返回不可用，既有工程演示保持独立。

模型凭据从平台管理页面录入，数据库只保存密文。加密密钥须与数据库备份独立保存；直接替换加密密钥会使旧配置无法解密。本期没有在线密钥轮换工具。

目录读取锁定版本 LiteLLM 的本地清单，并补充课程重点模型及 System One 决策预设。DeepSeek API 标识为 `deepseek-v4-pro`、`deepseek-flash`；别称可使用课程名称。阿里云决策服务配置工作区 Base URL `https://<工作区>.<地域>.maas.aliyuncs.com/compatible-mode/v1`；JEV 官方使用 `https://api.typesafe.ai/v1`。通用 `SystemOneDecisionAdapter` 追加 `/systemone`，两家均需 Bearer API Key，并将对应 origin 加入允许列表。目录含 `aliyun/decision-model-preview` 与 `typesafe/jev-latest` 预设，也可手工使用 `aliyun/<model>`、`typesafe/<model>`、`systemone/<model>`，API 模型名无白名单。支持 Choice/Noul/Score、结构化指令及判据、实际输入/输出用量；图片与 Box 实验能力暂未开放。升级前备份 Agent 库与加密密钥，运行 `pnpm db:migrate -F agent` 到 0003 后启动新版应用，旧阿里云配置自动保留。平台测试和 Chat 复用 LiteLLM 支持的生成模型协议，决策模型在管理端测试。各租户管理员须显式授予 `models.invoke`，旧权限模板不会自动获得该动作。

每个生成调用执行一次 LiteLLM SDK 推理调用，关闭重试与 fallback；认证及协议交互由 SDK 处理，超时上限 180 秒；取消与错误保留安全元记录，不保存对话正文。工具测试只接收手工填写的结果，Thinking 只显示开关与强度元信息。复杂路由、重试、Fallback、代理服务和 Agent Loop 未包含在本期。

V2 按 [Runtime 目录说明](src/compass_agent/llm/README.md)和[模型应用服务说明](src/compass_agent/models/README.md)划分生命周期：Runtime 管模型执行、绝对期限、取消和资源关闭；ModelService 管配置快照、凭据与调用记录；HTTP 层管 SSE 队列和事件编码。两类适配器实现同一类型化入口，Runtime 可通过 FakeAdapter 独立验证。数据库已升级至 0003，公共 HTTP DTO 与事件名保持兼容。

验证入口：`pnpm lint -F agent`、`pnpm typecheck -F agent`、`pnpm test -F agent`、`pnpm test:integration -F agent`。最后一项需要独立 PostgreSQL 配置，见数据库说明。`tests/e2e_app.py` 是显式测试宿主，以真实 API/数据库配合受控上游 HTTP 验证 Web 调用链；生产入口使用 `compass_agent.main:app`。真实供应商验收另外使用已授权账号与密钥，状态见 [993 实施记录](../../mai-specs/993-lesson-11-llm-runtime/IMPLEMENTATION.md)。

## 离线业务数据准备

完整零售业务数据由独立的 [tools/data-seed](../../tools/data-seed/README.md) 生成、校验和发布，使用 `pnpm data:seed`。工具及其零售迁移、测试已移出 Agent；Agent 包和运行镜像只携带自身代码。

`AGENT_API_URL` 为 Web 的内部 HTTP 接口地址配置，Compose 内服务地址为 `http://agent:8102`。统一 Dispatcher、个人 MCP 与本地 Sandbox 控制见下文第 18 课；跨会话记忆见下文第 32 课。

本期顺序执行内核位于 `src/compass_agent/runtime/`；已交付的单次模型调用仍位于 `src/compass_agent/llm/runtime.py`。持久任务、状态、恢复与人工确认由 runtime 内部模块分工管理；模块职责和目录规则见 [LLM Runtime 说明](src/compass_agent/llm/README.md#目录演进)。

## 第 15 课 Agent Run

`POST /v1/analysis/runs` 返回 `compass.run` v1 SSE，首包在任何外部派发前提供 Run ID；`POST /v1/analysis/runs/{run_id}/cancel` 受理同一所有者的停止请求。执行内核位于 `src/compass_agent/runtime/`，最多 20 个模型 Step、每步 4 条顺序工具调用，Run 总期限 180 秒。原模型管理、诊断和单次 Chat API 保持原契约。

默认工具为 `todo_write`、授权连接可用时的 `database_query` 和沙箱可用时的 `python_analysis`，另按个人配置发现 MCP。模型通过表、字段和只读 SQL 自主查数，按需执行 Python。数据连接仓储位于 `data_connections/`，保留已有配置、凭据、租户限制和默认连接初始化。普通 PostgreSQL 连接通过 `COMPASS_DATA_ALLOWED_ENDPOINTS` 配置允许端点，历史 Retail 连接沿用专用端点和只读身份。当前 MySQL 仅支持配置与连通性测试。
开发配置、课堂问题、对照数字、终止与真实 PostgreSQL 验收见 [课堂复现](../../docs/lesson-15-agent-run.md)。执行内核选择与后续边界见 [ADR 0002](../../docs/adr/0002-agent-execution-kernel.md)。

## 供应商协议与连接配置

生成模型复用当前锁定的 LiteLLM Core 协议和供应商注册表，目录包含 SDK 的 Chat / Completion / Responses 桥接模型，支持手工 `provider/model`。DeepSeek 的两款型号和阿里云决策模型是课程重点联调对象；接入与 Chat 没有型号白名单。SDK 负责原生协议、参数映射、认证、响应和流事件归一，Compass 负责配置/权限、期限/取消、可见结果边界及元记录。

Base URL 可留空使用 SDK 默认端点；自定义端点须在 `COMPASS_MODEL_ALLOWED_ORIGINS` 中配置 HTTPS origin，路径按供应商接口填写。API Key 可留空，使用供应商原生认证或 SDK 服务端凭据。添加窗口的供应商连接参数 JSON 直接承接 SDK 连接字段，例如 `api_version`、`aws_region_name`、`aws_access_key_id`、`aws_secret_access_key`、`vertex_project`、`vertex_location`、内联 `vertex_credentials`；已声明 boto3、google-auth、azure-identity 原生认证依赖，以及 Responses 桥接所需的 mcp 2.x；其他供应商可选依赖按 SDK 文档安装。执行参数、SDK 客户端/回调、模型绑定及重试字段由应用维护。

连接参数与 Key 使用已有 Fernet envelope 加密保存，旧密文兼容；接口仅返回是否配置。编辑留空保留，连接参数 `{}` 清空。SDK 自有连接池由 SDK 管理，Runtime 关闭自己持有的流。原生非流式响应由 SDK 缓冲，应用校验归一后结果和续接大小；旧 DeepSeek 分支保留锁定 SDK 版本的 HTTP 守卫，原生协议不套用 OpenAI 的流结束格式。

## 两级意图与模型路由

`POST /v1/analysis/runs` 是业务推理入口，根据场景与任务特征选模，再通过 Agent Runtime 推进模型和工具。请求通过 `selection` 选择固定 Provider 或自动路由，服务端通过 `run.routed` 返回实际模型、场景和工具可用状态。旧 `POST /v1/models/calls` 已下线，Provider 诊断和 `GET /v1/models/calls/{call_id}` 继续可用。

业务问题使用同一通用工具装配。Agent 在执行时检查当前工作区的授权连接，以及实际选中的模型是否支持工具调用。连接在 Web 的「数据连接」管理，模型工具能力在「平台模型管理」查看。纯闲聊仍引导回经营分析，明确的经营问题可执行已授权查询。

[路由模块说明](src/compass_agent/routing/README.md) 登记角色配置、字典派生和次数/时限。`SC-39` 仍使用 Flash。路由模块沿用既有模型与调用表。

## 第 13 课可靠执行

主生成最多两次尝试，分类/诊断/决策各一次；整轮 Chat 共用 180 秒父期限。进程默认 K=8、N=32。已输出片段的中断不自动重试，失败片段不进入后续上下文；取槽后到期正常形成超时摘要，关闭未确认时隔离执行槽。

平台管理员的 `/v1/models/reliability/scenarios` 和 `/v1/models/reliability/runs` 提供固定模拟演示，运行真实 SDK/Runtime/执行器，无真实供应商出站或业务表写入。入口由 BFF 平台权限及可信上下文保护；运行每进程最多一个、最多 20 条调用/20 秒。详见 [演示模块](src/compass_agent/reliability/README.md)。可靠性摘要由 0004 引入，当前数据库版本为 0019，升级和恢复见 [agent/main](db/main/README.md)。

## 第 14 课调用观测

Agent 使用 OTel 1.45.2 显式关联请求、分类、路由、逻辑调用、排队、尝试和收尾；观测为可选的进程内异步路径。服务鉴权后提取 W3C carrier，多实例通过唯一 instance_id 和同一项目/Trace 关联，Provider 请求不透传内部上下文。状态与固定模型聚合接口执行平台 manage 权限，普通用户只通过响应头获取本轮编号。

模块、采集边界和测试见 [observability](src/compass_agent/observability/README.md)，本地后端、凭据和持久卷见 [运行说明](../../deploy/observability/README.md)。调用记录由 0009 扩展持久尝试与加密内容；观测样本不承担正式账单或强审计职责。

## 第 16 课受控分析

分析 Run 支持进程内 Todo、逐次模型预算和停止策略。启用与课堂演示步骤见 [第 16 课运行说明](../../docs/lesson-16-controlled-autonomy.md)。

通用 Todo、数据库查询与 Python 分别位于 `tools/builtin/` 下各自的同名目录。`harness/AgentExecutor` 统一推进模型循环、调用工具和回填消息；`runtime/RunService` 装配路由、工具、运行状态与结果检查。可选核验钩子由调用方注册。最终分析正文来自模型回答，工具结果和下载产物独立发布。

服务端装配 `RunService` 时，可用 `verifiers` 注册全局检查，用 `task_verifiers` 按展示任务或场景 ID 注册检查。代码调用 `run(..., verifiers=(check,))` 可追加单次检查。钩子接收候选结果的副本和可信调用上下文，可抛出 `VerificationRejected` 拒绝。钩子应只读且可重复执行，持久 Run 恢复时可再次核验。默认钩子列表为空。

## 第 17 课混合工作流

第 17 课的两个 Chat 预置分别用于探索并保存、换周期复盘。模型调用 `create_workflow` 提交 JavaScript 编排、函数参数 JSON Schema 和试跑入参。QuickJS 运行脚本，`sub_agent` 在独立进程内使用自己的上下文和授权只读查询。用户确认后源码与工具契约写入个人资产库，新的 Run 按当前主体加载可用资产，由模型决定是否调用并生成新参数。

在「插件 → Workflow」查看源码、改名、启停或导出。旧零售契约资产保留管理和导出。课程场景资料见 [Showcase 目录](../../examples/showcases/README.md)。

切换版本前运行 `uv run --env-file .env --package compass-agent python apps/agent/scripts/check_runtime_upgrade.py`。有受影响的非终态 Run 时，该只读检查退出 1；先在旧版本完成或通过现有控制接口明确取消，再切换。该脚本不修改 Run 或用户资产。

## 执行过程公开投影

`runtime/execution_trace.py` 持有本次 Run 的统一执行节点，将主循环、现有工具、Workflow、Skill 和临时 SubAgent 的安全状态发布为 `compass.execution.node@1`。来源、环境和并行关系有独立字段，完整参数、私有推理与工具观察仍留在执行侧。QuickJS 任务函数的派发可携并行 groupId；完整工具执行及异步调度上下文在第 18 课完善。当前节点无需新增迁移，节点由第 19 课共享事件协议保存并恢复。

## 第 18 课统一工具执行

运行与配置见 [工具执行说明](../../docs/lesson-18-tool-runtime.md)。`routing/` 管意图、模型和确定性任务分流，`runtime/` 管 Run 生命周期及应用装配，`harness/` 管通用模型循环、上下文、系统提示词和核验钩子，`workflows/` 管理动态编排、执行与资产。[工具目录](src/compass_agent/tools/README.md)区分 `tools/builtin/` 通用工具与 `tools/business/` 业务工具，每个工具独立目录并在 `tools/catalog.py` 统一注册；`tools/mcp/`、`tools/sandbox/` 拥有远端连接和执行后端。

0008 增加个人 MCP 配置与 Sandbox 分配租约。OpenSandbox + NFS-Ganesha 本地启动入口为 `pnpm sandbox up`。工具的环境、副作用、审批和批次策略分别配置；审批与原 Run 接续由第 19 课持久服务处理。

在独立沙箱运行 `pnpm test:integration -F agent` 时，用 `COMPASS_SANDBOX_TEST_DOMAIN`、`COMPASS_SANDBOX_TEST_HOST`、`COMPASS_SANDBOX_TEST_VOLUME_PREFIX` 和 `COMPASS_SANDBOX_TEST_SLOTS` 指定控制端、主机和私有卷。启用 `COMPASS_SANDBOX_FAULT_TESTS=true` 后，可通过 `COMPASS_SANDBOX_TEST_CONTROL_CONTAINER` 与 `COMPASS_SANDBOX_TEST_NAS_CONTAINER` 指定中断测试的两个容器。测试会核对容器的 `compass.acceptance.owner` 标签与测试主机名。

第 20 课多副本消费、Scheduler、0015 迁移与恢复入口见 [运行说明](../../docs/lesson-20-production-runtime.md)。

遇到 `runtime.cleanup_overdue` 告警时，按[回收阻塞任务](../../docs/lesson-20-production-runtime.md#回收阻塞任务)核实旧执行已停止。已释放资源且外部结果待核对的任务会隔离保存，后续提问可以继续。

会话首次受理时保存由首条消息生成的临时标题。Agent 后台用已选模型或 Auto 的 Flash 模型生成短标题，持久化到会话。手动改名优先，已结束会话支持软删除。数据库升级与恢复见 [agent/main](db/main/README.md)。

## 通用 Agent 装配

目录边界见 [Harness](src/compass_agent/harness/README.md) 和 [Runtime](src/compass_agent/runtime/README.md)。当前执行入口统一为 `runtime/service.py`；HTTP 路径中的 `/analysis/` 保持兼容。

`AgentDefinition` 提供系统提示词、`RegisteredTool` 集合和启用的内置能力。Runtime 默认定义为空工具集；产品 HTTP 入口通过 `compass_definition()` 显式装配 Todo、数据库、Python 与 Workflow 能力。任务可以提供自己的提示词与工具，个人 MCP 工具继续通过同一 Registry 加载。单纯使用自定义工具的 Agent 不加载 Retail 连接。

课程案例与手输问题使用同一请求结构和模型循环。新请求拒绝 showcase 和 constraints.verification。已受理的旧请求由仅回读回执的兼容边界处理；旧历史解码不重新启用已移除能力。通用工具策略、审批、预算和持久恢复继续共用 Runtime。

模型指令、场景 SOP 和工具描述遵循 [Prompt 资产格式规范](../../docs/prompt-format.md)，按 LangGPT 结构组织并注明模板变量；格式修订保持原有约束、输出协议与工具 Schema。

平台管理员可在 Web 的 Prompts 导入随包 Markdown 与 JSON 资产并整体发布首个版本。场景说明集中为一份 JSON，工具显示完整声明，参数 Schema 以代码为权威来源，在线可编辑描述、参数说明和调用示例。阶段、公共规则与前端示例按职责归组。每次发布生成完整生效清单，受管 Context Runtime 在新 Run 受理时固定该清单。[资产结构与显式数据升级](../../mai-specs/975-lesson-21-context-runtime-promptops/design/ASSET_MODEL_UPDATE.md)说明了历史保留、草稿迁移和旧格式快照恢复；表结构说明见 [Agent 数据库 0016](db/main/README.md#0016-提示词发布与运行上下文)。

## 第 22 课语义查询

Agent 在受理时固定工作区的发布清单。正式查询通过 Registry 解析指标版本、允许的维度和执行绑定，再使用当前主体的受限连接取数。模型根据工具回执继续查询、澄清或交付已有结果。缺少可执行绑定时，可按用户指定的定义从获准明细试算，并说明计算方式。报告和回看会核对实际权限。开放分析结果可经本人确认转为私有指标草稿。七个工具、启用条件和部署顺序见[工具目录](src/compass_agent/tools/README.md)和[第 22 课发布说明](../../deploy/README.md#工作区经营语义-registry)。

## 第 23 课跨源检索

普通 Chat 的新 Run 使用同一个 AgentLoop，自由选择语义、数据库、知识库、代码执行、MCP 和现有委派工具。没有搜索模式开关。Run 固定语义与 PromptOps 版本；文档工具首次调用时固定资料，空库返回空状态，访问权限继续由工具及来源 owner 执行。

工具结果通过注册的 evidence_adapter 接入 after_tool_batch。模型调用 final_answer 提交 plain / evidence 候选；before_delivery 检查结构、引用与计算，再由同主模型在既有 Loop 中执行 purpose=verify 审阅。缺口回到工作步骤；合格的部分回答可以交付。最终正文、引用、附件与出箱事件原子保存，前端按 answerMode 划分正文呈现。

第 23–26 课的存量 Run 使用 answerProtocol=2，候选与 Review 使用既有私有运行记录。旧 Run 保留原协议恢复。模型上游需支持工具调用或结构化输出，提示词更新沿既有 PromptOps 发布入口进行。通用方法和工具说明随源码提供，运行前核对发布版本。

课堂资料、受限数据库、教学分析员的资产授权及独立金标准由[第 23 课课堂入口](../../examples/showcases/lesson-23-agentic-search/README.md)装配。当前实现与验证见[技术方案](../../mai-specs/973-lesson-23-agentic-search/design/TECH_DESIGN.md)。

## 第 24 课上下文选择与压缩

`COMPASS_CONTEXT_OPTIMIZATION_ENABLED=true` 为新 Run 固定优化版本。小工具结果直接追加；超过 2,048 的 UTF-8 token 上界时保存完整原件，模型收到至多 512 的回执，通过 `read_tool_result` 分页读取。数据库 SELECT 在同次快照中流式保存全部实际返回行。

历史达到 8 个完整轮或请求达到有效输入容量的 70% 时先用 JEV 选择旧轮，最近 3 轮受保护。JEV 不可用或完整共享背景超窗时保留未判断轮；仍有容量压力则剪枝、摘要并按预算回填最近完整轮。系统提示词和内置材料沿原装配逻辑保留。

JEV 复用平台启用的 decision Provider；可通过 `COMPASS_ROUTING_JEV_PROVIDER_ID` 显式指定。在 `COMPASS_AUTONOMY_MODEL_PROFILES` 中登记 Provider、服务地址、模型、输入输出预算及费率。生成模型按 `sdk_model` 匹配，决策模型可配置 `sdk_model: null` 和实际 `api_model`；仅含旧绑定版本的决策档案继续按版本校验。新 Run 自动记录当次匹配的绑定版本。平台模型编辑器的「分析预算」可随生成模型保存单次 Token 上限和每百万 Token 美元单价，优先用于该部署。更换型号或地址后需确认对应预算，轮换密钥自动沿用。预算缺失只跳过可选选择调用。选择与摘要按原 Journal 结算、取消及恢复。

`COMPASS_CONTEXT_RESULTS_ROOT` 应设置为所有 Agent Worker 可访问的同一绝对路径；目录权限 0700、文件 0600，禁止映射为公开静态目录。原件引用随会话删除清理，跨 Run 回读重新检查身份、会话重置点及来源权限。关闭优化只影响新 Run；旧 Run 继续按受理时的版本恢复。本课新增 0 张表，修改 0 张表。

## 第 25 课长任务目标与委派

模型使用单个 `goal` 工具提出目标草案；用户确认后，Goal 控制循环按已交付终态结算并提交下一轮。默认上限为 12 轮、200 万 Token、2,000 万微美元。目标、验收项、约束、未完成待办与失败记录在每次主模型调用前重新装配，历史压缩保留这些内容。运行权限、来源权限和连接修订号在恢复与复用时重新核对。连续三轮无进展或失败会停止自动推进。

`goal` 支持 `propose / record / complete / block`。完成核验检查验收项支撑、必需待办、冲突和失效事实；缺口形成补救待办。查询与 Python 结果按工具指纹复用，证据复制到当前 Run 后继续通过既有交付核验。账本属于本会话，每个目标最多 400 条。

`sub_agent.tasks` 一次提交 1–4 个独立任务，同时运行至多 2 个，每个任务最多 3–8 步。每个子任务使用独立进程，只继承父任务允许的只读工具、连接和显式输入。`report_to_parent` 的 progress 更新进度，final 立即结束并单次交付；宿主核对证据归属后合入账本。历史 prompt 入参继续兼容。

父子任务共用 Run 的 Token 和费用余额；每次模型调用按配置上界预留，并把所有在途子任务的预留额计入总上限，返回后按实际用量结算，未知用量保守结算。子任务继续使用独立的步数和工具次数额度。预算准入拒绝的停止原因随私有模型回执保存，恢复时还原；旧回执中的 `autonomy_admission_denied` 也按预算失败恢复，保持子任务交付一致。

检查点不一致、损坏、私有状态无效或预算策略不兼容会将 Run 停在 `paused / blocked`，调度任务进入 `parked` 并保留原因，释放执行槽位。关联的进行中 Goal 同步进入受阻状态并给出说明，用户主动暂停的目标保持暂停。自动恢复不重复领取这些任务；普通租约到期和进程中断仍走原恢复路径。

目标控制接口为 `GET /v1/analysis/sessions/{id}/goal` 和 `POST /v1/analysis/sessions/{id}/goal/actions`。子任务详情通过 `GET /v1/analysis/runs/{id}/children/{childId}` 按当前权限读取独立执行子树与完整交付回答（`answer`）；回答从已接受的私有回执读取，并在每次请求复核来源权限。尚未交付时 `answer` 为 `null`，主 SSE 契约保持兼容。

升级至 [agent/main 0019](db/main/README.md#0019-目标与进度账本)，导入并发布随包 Goal、委派与子任务回传提示词。Goal 需要调度消费者、受控自主预算和答案协议 2 或 3 同时启用。课程对比实验见[三种上下文策略](../../examples/showcases/lesson25_context_strategies/README.md)。

## 第 26 课 ContextOps

每次普通 Chat、意图分类、历史选择、摘要及答案复核在模型入口同步执行 Context PEP：信任分层、来源权限校验、注入拦截与出口脱敏。工具调用参数保留 JSON 结构，用户合法查询键可进入模型；快照和审计统一脱敏。摘要按来源权限域分段，派生读取要求满足全部受限来源。

`agent/main` 升级至 [0020](db/main/README.md#0020-contextops)。四张表保存无正文决策摘要、加密脱敏快照、只追加安全事件和 Badcase。投影使用有界后台队列，写入失败计数并降级；快照查看先实时复核来源，再同步提交审计，审计失败返回 503。快照密钥从 `COMPASS_MODEL_ENCRYPTION_KEY` 以独立 HKDF 用途派生，备份恢复需保留同一主密钥。

- `COMPASS_CONTEXT_SNAPSHOT_TTL_DAYS=14`：Scheduler 每日清理到期且未被 Badcase 引用的快照；到期的引用快照保留记录，拒绝读取。
- `COMPASS_CONTEXT_SECURITY_MODE=enforce`：`audit_only` 仅供 local/test，跨租户检查始终拒绝。
- `COMPASS_CONTEXTOPS_MCP_ENABLED=true`：开放鉴权后的 `/v1/contextops/mcp`，提供四个只读工具。

REST 位于 `/v1/contextops`，由 Web BFF 传递当前身份。内部用途 `contextops_read` 使用已有分析权限并限制本人；`contextops_admin` 复核平台管理员身份，查询仍限定当前租户与工作区。原运行用量鉴权保持独立。Badcase 写入与回放限管理员；回放使用冻结输入和纯装配器，不发起模型或工具执行。

外部 MCP 客户端使用专用一小时令牌。管理员在已注入 Agent 环境的受控终端执行以下命令，把输出保存在客户端秘密配置中。每次使用仍复核当前账户、工作区和权限，`--administrator` 仅对当前平台管理员有效：

```bash
uv run --locked --package compass-agent python -m compass_agent.context_ops.mcp_token \
  --actor <user-uuid> --tenant <tenant-uuid> --workspace <workspace-uuid> --administrator
```

连接 `<Agent 地址>/v1/contextops/mcp`，设置 `Authorization: Bearer <专用令牌>`。协议版本为 `2025-06-18`，支持 initialize、tools/list、tools/call 与 ping；GET 返回 405。工具为 `contextops_list_runs`、`contextops_get_run_flow`、`contextops_get_stats`、`contextops_list_badcases`，不暴露快照解密或写操作。调用落 `mcp_queried` 审计；浏览器 Origin 须与 Agent 地址同源。

Context spans 使用 `compass.context.retrieve` / `compass.context.guardrail` / `compass.context.compile`，挂在真实 `compass.logical` 下，遵循字段白名单，Context 调用关闭正文采集。Langfuse 导出不可用时，本地摘要与统计继续可用。

## 第 27 课工具契约、装配与流式交付

新 Run 固定 `answerProtocol=3`。19 个静态工具与子任务回传采用扁平模型参数；适配层生成服务端幂等键、当前版本、时区和会话模型。运行状态机与审批乐观锁保持原契约。`database_query(sql)` 支持授权元信息聚合、唯一连接路由及列名错误恢复；指标结果与 SQL 结果均可作为 Python 的授权输入。

工具按常驻、手选和场景三通道确定性装配。授权注册池最多 128 项，单步最多 32 项 / 64 KiB；手选工作流与 MCP 的实际工具总数最多 12。未选择的 MCP 连接不探测。工作入口与交付阶段决定持久冻结，恢复保留工具顺序；旧协议继续使用原冻结声明。详见[工具说明](src/compass_agent/tools/README.md)。

`final_answer(mode, artifactFormat?)` 打开独立的 plain / evidence Answer Prompt，先复核来源再流式输出，结束后再次复核并保存正文、双格式引用与 Markdown / CSV / Dashboard 附件。回答 Prompt 使用至多 128 项排序来源的有界预览，完整记录保留在私有存储。混批中的完成调用返回延期回执，工作工具正常执行；流式答案接受后直接结束。`SC-33/37/39/41` 在没有扩展选择、必需工具和活动目标时直接进入回答。直接回答沿用本轮的历史选择、预算压缩和来源权限校验，生成正文时可引用同一会话的早先问答。经过工作阶段后，正文沿用已经装配的消息和本轮工具回执。

协议 3 的文本回调只写入受 32 KiB 正文上限约束的内存缓冲；首批立即提交，后续按 100 毫秒合并，由单个串行任务将加密正文和 Outbox 引用同事务保存。发布复用执行租约校验、发布租约及 Redis 原子索引，SSE 在投影提交并复核读取权限后还原 `message.delta`。运行结束先收束缓冲，再按最新已提交消息版本保存最终回答；普通发布失败由既有发布扫描补发，已接受的模型结果保持完成。取消或进程退出保留已提交片段，未确认的模型调用沿用人工恢复流程。旧回答协议继续使用原有交付路径。

文本发布专项测试为 `apps/agent/tests/test_stream_publication_integration.py`，已纳入 `test:integration`，覆盖跨进程发布接管、重复提交、发布失败、过期写入、取消、授权回放及 HTTP SSE 延迟。执行需要专用 PostgreSQL / Redis 测试环境，禁止对正在使用的 Redis 注入故障。

上线前通过既有 PromptOps 导入并发布随包工具声明与 `answer/plain.md`、`answer/evidence.md`。本课无 DDL；ContextOps 的原 JSONB 决策摘要兼容保存工具装配明细。专项检查为 `uv run --locked --package compass-agent pytest apps/agent/tests/test_tool_assembly.py apps/agent/tests/test_tool_slim_contracts.py apps/agent/tests/tool_eval`；真实数据库验收使用配置好的专用 `AGENT_TEST_*` 环境运行 `pnpm test:integration -F agent`。

### 共享 Sandbox 运行契约

Agent/main 0021 后，生产入口 `tools/sandbox/shared.py` 按 tenant/workspace/actor 复用环境，两个 worker 共用 PostgreSQL 租约和 OpenSandbox ID。环境空闲 600 秒回收；各次命令最多 20 秒、并发默认 2，独立取消。`python_analysis` 的输入字段和 `data`/`result` 保持；PNG 用 `chart_path` 或相对 `chart.png`，跨 Run 文件用 `shared_dir`。工作目录是有期限上下文，下载产物使用原 ArtifactStore。

脚本型 Skill 随 PromptOps 代次发布。宿主开发入口 `pnpm start` 在启用 Sandbox 时，将已完成的本地代次同步到 NFS 的 `/exports/skills/builtin/`；Compose Agent 直接将代次写入 NAS 共享卷。沙箱使用 `COMPASS_SANDBOX_SKILLS_VOLUME` 指定的只读卷读取对应脚本，默认名为 `compass-skills-ro`。

镜像提供 matplotlib、NumPy、pandas。修改镜像后按 `deploy/compose/sandbox.yaml` 重建 python-image；重建前已有环境仍使用旧镜像，发布时排空活动调用并完成回收。历史 unknown 无 ID 记录经远端空列表和最大存活期限核对后收敛，清理不消耗计算配额；控制面不可达时保持隔离，不手工清表释放卷。

### 看板、定时刷新和复盘报告

在普通分析会话中选择“高管经营看板与深度复盘报告构建”并描述经营问题、周期与筛选维度。Agent 将本轮授权查询结果交给 Skill 包的构建和校验脚本，保存可以预览的草稿。发布时可同时保存报告、开启每日更新。看板显示最新预计算值，报告保留发布时的正文。

日计划按自己的时区刷新前一日。销量等流量指标按日和维度保存，毛利率由分子、分母分别汇总后相除，日均使用有观测值的日期数。库存、期末余额和排名可以单独保存最新截面。读取与筛选查询 Agent 自有表。数据源授权复核可能读取源端权限元数据。部分数据集更新失败时保留该数据集已有值，其余数据集可以继续更新。

工作区可将可复用的修订保存在 Skill 的 `learned/` 白名单文件中。正常完成的 Run 才会提交修订。管理员可读取差异、修改与回滚，历史版本保留。[Skill 使用说明](src/compass_agent/prompts/skills/executive_dashboard_and_report/SKILL.md) · [0024 迁移](db/main/README.md) · [业务验收](../../mai-specs/966-lesson-30-self-evolving-dashboard-skill/test/TEST_PLAN.md)

## 第 32 课跨会话记忆

Agent 从本库的会话消息构建近期提问窗口，通过 `MEMORY_API_URL` 和 `COMPASS_MEMORY_INTERNAL_TOKEN` 访问[独立 Memory 服务](../memory/README.md)。用户可在普通 Chat 显式保存偏好、记录带有效期的业务例外或要求遗忘。新增记忆保存在当前租户、工作区和用户的个人范围内。按关键词遗忘时仅匹配当前用户创建的生效记忆，多项同词需先明确目标。经营问答按需预加载偏好、有效业务例外与目标及近期关注，三个区块合计最多 2000 Tokens。查询历史决策、经验或别名时使用 `memory_search`，取得 ID 后可用 `memory_get` 查看证据摘录和可见的一跳版本。记忆依赖超时后，分析使用其余可用上下文继续。

新安装在 PromptOps 导入随包资产并整体发布。已有发布库升级时，先备份 Agent 库并停止该库的 Agent 副本与 Scheduler，待执行租约释放，从根目录运行以下命令。第一条预览，第二条备份提示词、同步新声明并允许服务按新版策略注册。已有在线修改如发生冲突，先在 PromptOps 合并对应资产。

```bash
uv run --env-file .env --locked python -m compass_agent.promptops.sync
uv run --env-file .env --locked python -m compass_agent.promptops.sync --apply --reset-runtime-policy
```

启动后打开新会话。先升级 Memory 至 0003，再发布 Memory Policy、关联延展片段和四份记忆工具声明。新 Run 固定该代次，进行中的 Run 沿用原代次。

`COMPASS_MEMORY_ENABLED=false` 可关闭新 Run 的记忆供给。`COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED=false` 可单独关闭回答末尾延展。查询向量使用现有 Embedding Provider，由 `COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS` 限定查询向量生成的等待时间，默认 250 毫秒，范围 1–1,500 毫秒。按在线参与率、尾延迟与备用读取次数调整配置，重载进程后生效。回退旧版本前先恢复为 250 毫秒或更低。Provider 不可用时使用词法与标签召回，服务端候选、排名和耗时存入受限 ContextOps 快照。

在现有 ContextOps 的 Run 明细中，模型快照的 `memoryPreload` 记录实际送达的区块、条目和预算。记忆检索快照记录各通道的候选与最终选择。两类快照通过 Web 的 `/api/web/v1/contextops/snapshots/{ref}` 读取，含个人记忆的快照按原运行人和当前授权复核。普通 Chat 的对照验收入口在 [memory_eval](tests/memory_eval/)。

## 第 33 课可信记忆写入与演化

已完成并通过验证的个人 Chat 和 Goal 可在终态发布后，由 Flash 模型按意图与实际查询结果提炼记忆。每个 Run 最多补录一条用户明确表达的偏好或别名，以及一条有日期和查询依据的归因。简单业务问答、拒绝、转交和澄清跳过提炼。来源及提炼时间可在 Web 的「我的记忆」查看。

`COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED` 控制服务级启停，`COMPASS_MEMORY_EXTRACT_MIN_CONFIDENCE` 缺省 0.85，`COMPASS_MEMORY_EXTRACT_MAX_ITEMS` 缺省 2。个人开关由 Memory 保存。终态事务同时登记后台任务及来源回执 ID，后台消费者按 90 秒租约领取，在使用历史查询结果前重验权限。进程停止后其他实例可以补领，每个 Run 共尝试至多三次。升级已有 PromptOps 发布库时沿用上一节的预览与同步步骤，新发布包括提炼提示词、记忆工具说明及分析首页四道第 33 课题卡。

后两张题卡分别需要华东分渠道的收入、退款、成本，以及所有获准区域的同口径明细。验收使用单独授权的零售教学只读财务连接。验收用 Pro 做财务分析，Flash 提炼归因，两张财务题卡的数据取自[教学财务渠道月报](../../examples/showcases/lesson-33-memory-write-pipeline/README.md)。成本权限不足时，保留缺失说明；可在具备相应权限的教学工作区重跑。

普通 Chat 默认读取一份个人档案。用户的背景、基本信息、与助手的关系、称谓和长期回答风格都写在这份档案中。用户补充、纠正或移除某项信息时，助手保留其余内容，用 `memory_save` 提交合并后的正文并引用当前版本。产品帮助和澄清只加载档案，业务问答按路由追加其他记忆。

## 第 34 课记忆搜索与应用

普通 Chat 在新代次中按主对话阶段、身份和授权直接提供搜索与详情，显式写入或遗忘意图才开放对应操作。首轮可以并行核实多个条件，后续只补查一次缺失信息。配置中的记忆总开关仍可关闭新会话的记忆读取。

已有 PromptOps 环境先升级兼容节点，再核对发布预览。首次启用时一并发布四份记忆工具声明、通用记忆规则、应用规则和路由说明。回退到旧快照前先将向量等待恢复至 250 毫秒以内，保留兼容节点供在途请求使用。评测配置、复算及恢复步骤见[第 34 课独立评测](../../mai-specs/960-memory-search-application/test/README.md)。

每次检索先为 Memory 读取预留最多 1.5 秒，预算紧张时直接走词法与标签查询。向量窗口剩余约 100 毫秒时可预发同一身份和范围的备用读取。向量及时返回时只交付混合查询的结果，向量失败时复用备用结果。已知权限拒绝或 Memory 故障直接终止本次检索。受限快照记录最终候选、配置读取、向量服务与校验耗时，另记失败阶段、备用读取和实际读取次数。

## 第 35 课 MemoryOps

Agent 将预加载、混合检索与异步应用判别上报 Memory。JEV 复用当前路由模型，`COMPASS_MEMORY_JEV_ENABLED` 控制语义判别，单次超时由 `COMPASS_MEMORY_JEV_TIMEOUT_MS` 设置。修复回放经 `/internal/v1/memory-ops/supply-replay` 重新核验原作用域及来源授权，调用记忆供给与渲染路径。离线三组对照使用 `uv run --locked python apps/agent/scripts/memory_eval.py --help`，需要独立的本机 Memory 测试服务、对应迁移测试库及配置好的生成和向量模型。评测写入通过现有内部令牌与专用调用角色授权。

[第 35 课联调参考](../../docs/guides/references/memoryops.md)给出隔离测试库和三组评测步骤。`scripts/memory_eval.py` 运行固定题集或独立安全探针，`scripts/memory_search_latency.py` 分别测量已有向量与在线向量请求。

## 第 36 课 EvalOps 运行取样

[第 36 课跟随开发](../../docs/guides/lessons/lesson-36.md) · [取样与权限复验](../../docs/guides/references/evalops.md)

候选库、特征字典和产品授权位于 Web。Agent 仅向受信 BFF 提供当前租户与工作区的运行事实，要求内部凭证和 `purpose=evalops` 回调授权。跨成员可见起始问题和业务摘要。原回答按本人 Chat 权限和来源权限复核，团队轨迹额外要求 ContextOps 管理权限。

- `GET /v1/evalops/runs` 按 `q`、`limit` 和 `cursor` 查找用户主动提交的根任务。未结束、未完成投影或缺少 Goal 原文时附上暂不可取样原因。
- `GET /v1/evalops/runs/{run_id}` 按同一目标连续的自动续轮聚合，遇到下一次独立输入结束。保存前传 `review=false` 只取业务快照和来源修订。
- `POST /v1/evalops/availability` 每次按 `run_ids` 复核 1 至 100 个根任务，返回仍可见的根 ID、全部关联运行 ID 和修订。运行删除或失权后由 Web 隐藏关联内容。

首次受理沿用 `POST /v1/analysis/sessions/submit`。可选 `X-Compass-Submission` 为不超过 4096 字符的 base64url JSON，独立保存于运行快照。缺失、超长或非法值直接忽略。重试保留原受理信息。业务查询的授权与派发记录附在既有尝试或加密批次回执中，元信息读取、指纹复核和内部语义解析单独处理。旧回执缺少派发时间时保留缺项。

部门、发起模式和技能来源按受理快照读取。语义解析复用用户获准查看的目录，完整的指标匹配结果最多保留 8 个目标，存入已有的加密帧。补采不增加模型调用或目录查询，不参与业务决策和重放。取样时按首轮动作截断，一条 SQL 读取首尾各 3 个模型帧，结合原问题判断业务场景、提到指标、指标存在与可直接取数。缺少可信记录时保留未知。历史样本保持原值。

来源摘要使用只读事务和 3 秒单条 SQL 超时。每进程最多并发两项 EvalOps 读取，繁忙时返回 503。取消请求后，仍在进行的数据库读取占用原名额直至退出。无需新增 Agent 数据表、迁移、常驻任务或环境变量。
