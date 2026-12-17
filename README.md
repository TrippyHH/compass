<p align="center">
  <img src="docs/assets/readme/compass-hero-banner.jpg" alt="Compass · 电商经营分析 DataAgent（《企业级Agent工程架构实战营》贯穿实战项目）" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/readme/compass-logo.svg" alt="Compass Logo" width="24" align="absmiddle" />
  &nbsp;
  <strong>Compass</strong> — 电商经营分析 DataAgent ·《企业级Agent工程架构实战营》贯穿实战项目
</p>

<p align="center">
  <a href="docs/guides/README.md"><strong>📚 学员逐课跟随总指南</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/guides/follow-along/README.md"><strong>第 11 课起跟课工具包</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/guides/pre-lesson-14-setup.md"><strong>🚀 零基础环境搭建（L14 前）</strong></a>
  &nbsp;·&nbsp;
  <a href="https://shanggqm.github.io/compass/learning"><strong>🌐 课程官网</strong></a>
  &nbsp;·&nbsp;
  <a href="https://shanggqm.github.io/compass/resources"><strong>📖 随课图解技术方案</strong></a>
  &nbsp;·&nbsp;
  <a href="mai-specs/ROADMAP.md"><strong>🗺️ SDD 路线图</strong></a>
</p>

<p align="center">
  <code>Node 24.12</code> &nbsp;·&nbsp;
  <code>pnpm 11.3</code> &nbsp;·&nbsp;
  <code>Python 3.13</code> &nbsp;·&nbsp;
  <code>uv 0.13</code> &nbsp;·&nbsp;
  <code>PostgreSQL 17 + pgvector</code> &nbsp;·&nbsp;
  <code>Redis 8</code> &nbsp;·&nbsp;
  <code>最新检查点 L35</code>
</p>

---

[第 35 课跟练](docs/guides/lessons/lesson-35.md) · `lesson-35-checkpoint-20261213`。从「管理与治理 → MemoryOps」追踪一次回答的记忆供给，核对 JEV 判别、授权修复、等价整合和主动遗忘回执。

## 核心文档目录

### 1. 学员上手与逐课跟随指南

| 入口         | 文档                                                                               | 解决的问题与适用时机                                                                                                                     |
| ------------ | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| **总指南**   | [学员逐课跟随开发总指南](docs/guides/README.md)                                    | 选择跟练方式、查找各课资料，了解切换检查点时如何配置独立数据库                                                                           |
| **前置 1**   | [第 14 课前完整环境搭建与系统跑通指南](docs/guides/pre-lesson-14-setup.md)         | 首次从空白环境配齐工具链、`.env` 安全密钥、PostgreSQL 应用库与 111,055 单零售库、模型接入及本地 Langfuse，跑通 `compass/L14-complete`    |
| **前置 2**   | [模型供应商接入、路由与成本控制实战指南](docs/guides/model-providers.md)           | DeepSeek / OpenAI / 阿里云百炼 / OpenRouter / 兼容网关接入配方、自动路由、`text-embedding-3-small` 向量配置与全程 Token 成本控制         |
| **分课手册** | [第 15～35 课逐课独立跟随手册](docs/guides/README.md#五第-1535-课独立跟随手册索引) | **每课 1 篇独立文档**（`docs/guides/lessons/lesson-15.md` ～ `lesson-35.md`），按序包含该课分支、`.env`、数据库迁移/SQL、SDD、实现与验收 |

### 2. 数据初始化与单课运行说明

| 文档                                                                        | 内容范围                                                             |
| --------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| [合成零售业务数据导入](data/retail/README.md)                               | Git LFS 拉取、SHA-256 校验解压与 111,055 单零售诊断库导入步骤        |
| [业务数据生成、发布与权限操作](docs/data-seeding.md)                        | `pnpm data:seed` 离线生成、候选库发布、源侧受限只读身份与失败回切    |
| [本地 Langfuse 观测栈说明](deploy/observability/README.md)                  | 第 14 课本地 OTel + Langfuse 六服务启动、私有配置与多实例传播        |
| [第 15 课：Agent Run 课堂复现](docs/lesson-15-agent-run.md)                 | 同步 ReAct 执行内核、Retail 数据连接与在途终止复现                   |
| [第 16 课：受控自主执行](docs/lesson-16-controlled-autonomy.md)             | Todo 计划面板、临时 SQL 查询与 Token / 费用预算档案配置              |
| [第 18 课：统一工具与 Sandbox](docs/lesson-18-tool-runtime.md)              | 内置工具、个人 MCP、OpenSandbox + NFS-Ganesha 隔离 Python 启停与验收 |
| [第 19 课：持久运行与 HITL](docs/lesson-19-durable-runtime.md)              | PostgreSQL Outbox + Redis Streams、刷新恢复与人工审批配置            |
| [第 20 课：多副本 Agent 与定时任务](docs/lesson-20-production-runtime.md)   | 持久队列、跨副本租约接管、Scheduler 触发与集群配额/策略指纹          |
| [第 21 课：Context Runtime 与 PromptOps](docs/lesson-21-context-runtime.md) | 部门口径差异、提示词版本发布演示与追踪定位                           |

### 3. 工程规范、数据库与架构决策

| 文档                                                                    | 职责说明                                                                                                                                                                                                                                  |
| ----------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [项目协作规则（AGENTS.md）](AGENTS.md)                                  | 仓库长期约束、架构边界、工程约定与变更验证门禁                                                                                                                                                                                            |
| [工程文档总索引](docs/README.md)                                        | `docs/` 目录下全部指南、规范与记录汇总                                                                                                                                                                                                    |
| [数据所有权与 SQL 迁移规范](docs/database-migrations.md)                | 跨 app 数据归属、完整/增量 SQL 与恢复规范（另见 [Web 主库](apps/web/db/main/README.md) · [Agent 主库](apps/agent/db/main/README.md) · [Memory 主库](apps/memory/db/main/README.md) · [MCP 网关主库](apps/mcp-gateway/db/main/README.md)） |
| [Compass UI 样式规范](docs/ui-style-guide.md)                           | 设计变量、通用组件、执行时间线与技术方案离线 HTML 阅读版规范                                                                                                                                                                              |
| [编码规范与格式化](docs/coding-style.md)                                | ESLint、Prettier、Ruff、Pyright 与编辑器保存动作约定                                                                                                                                                                                      |
| [提示词格式约定](docs/prompt-format.md)                                 | PromptOps Markdown / JSON 资产格式约束                                                                                                                                                                                                    |
| [Agent 局部开发规则](apps/agent/AGENTS.md)                              | Agent 工具 ACI 契约、目录分层与 `runtime/` / `harness/` 隔离约束（另见 [工具目录规范](apps/agent/src/compass_agent/tools/README.md)）                                                                                                     |
| [临时演示（Showcase）规范](examples/showcases/README.md)                | 课堂案例专属能力的目录隔离、准入与退出约束                                                                                                                                                                                                |
| 架构决策记录（ADR）                                                     | [0001 Workspace](docs/adr/0001-workspace.md) · [0002 Agent 执行内核](docs/adr/0002-agent-execution-kernel.md) · [0003 工具与沙箱](docs/adr/0003-tool-sandbox.md) · [0005 生产调度与多副本](docs/adr/0005-production-run-scheduler.md)     |
| [本机容器部署说明](deploy/README.md) · [验证记录](docs/verification.md) | Docker Compose 全栈部署入口、端口与历史基线验证记录                                                                                                                                                                                       |

### 4. SDD 规格工作区与产品设计源

- [SDD 需求路线图（ROADMAP）](mai-specs/ROADMAP.md)：按规划中 / 进行中 / 已完成索引全部课次与工程 Feature。
- [SDD 工作区规范](mai-specs/README.md)：`mai-specs/NNN-<slug>/` 目录契约、Profile 档位与逐课交付规范。
- [产品立项与交互原型（Feature 999）](mai-specs/999-compass-product-course-landing-app/README.md)：Compass 产品 PRD、信息架构与原型真源。

---

## 课程实战演进进度

<p align="center">
  <img src="docs/assets/readme/course-progress.svg" alt="Compass 实战课程演进进度：第 11～43 课已交付 24 / 33 课（73%）" width="100%" />
</p>

| 篇目与课次                 | 交付进度            | 核心能力                                                                              | 远端检查点 / 跟练入口                                                                                                           |
| -------------------------- | ------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| **前置基座（M0）**         | `██████████` `100%` | 双语言 Monorepo、Web 管理基座与 M0 验证链路                                           | [`v0.0.1`](https://github.com/shanggqm/compass/releases/tag/v0.0.1)                                                             |
| **第四篇（L11～L14）**     | `██████████` `4/4`  | LLM Runtime、多模型路由、可靠执行、Langfuse 可观测                                    | `compass/L14-complete` · [L14 前搭建指南](docs/guides/pre-lesson-14-setup.md)                                                   |
| **第五篇（L15～L20）**     | `██████████` `6/6`  | ReAct 执行内核、Todo、Workflow、Sandbox、HITL、多副本调度                             | [L15～L20 独立手册](docs/guides/README.md#第五篇agent-核心与运行系统第-1520-课)                                                 |
| **第六篇（L21～L26）**     | `██████████` `6/6`  | Context Runtime / PromptOps、经营语义、RAG、压缩、长任务、ContextOps                  | [L21～L26 独立手册](docs/guides/README.md#第六篇context语义与证据第-2126-课)                                                    |
| **第七篇（L27～L31）**     | `██████████` `5/5`  | 20 工具 ACI 重构、插件市场与 Tool Search、渐进 Skill、自进化看板、MCP 网关与 MCP Apps | [L27～L31 独立手册](docs/guides/README.md#第七篇工具治理插件生态与场景-skill第-2731-课)                                         |
| **第八～十篇（L32～L43）** | `████░░░░░░` `4/12` | Memory 长期记忆（L32～L35）、EvalOps 受控发布（L36～L40）、系统集成演示（L41～L43）   | [L32～L35 独立手册](docs/guides/README.md#第八篇记忆系统第-32-课起) · [课程任务地图](https://shanggqm.github.io/compass/course) |

---

## 技术栈与工程全景

<p align="center">
  <img src="docs/assets/readme/compass-tech-stack.jpg" alt="Compass 技术栈与工程全景：TypeScript + Python 双语言 Monorepo" width="100%" />
</p>

> 产品名 **Compass**，工程名 `compass`，包命名空间 `@compass/*` / `compass-*`。详细分层与运行时边界见 [系统架构图](https://shanggqm.github.io/compass/architecture) 与 [ADR 0001](docs/adr/0001-workspace.md)。

---

## 本地启动

需要 Node.js 24（`.node-version`）、pnpm `11.3.0`、uv `0.13.0`（按 `.python-version` 准备 Python 3.13）及运行中的 Docker Desktop；Windows 使用 WSL2。

> 如从 `compass/L14-complete` 历史检查点起步，该节点尚未引入 `pnpm start`，日常启动使用 `pnpm dev`，完整步骤见 [第 14 课前完整环境搭建与系统跑通指南](docs/guides/pre-lesson-14-setup.md)。

### 日常一键启停（当前主干）

完成首次初始化后，日常只需以下命令：

```bash
pnpm start                 # 启动 Web、Agent（默认两副本）、Home、Memory、MCP Gateway 及 PG/Redis/Sandbox
pnpm start --langfuse      # 同时启动本地 Langfuse 并开启应用观测
pnpm stop                  # 停止受管应用与依赖容器，保留全部数据卷
pnpm restart               # 清理应用端口占用并重启全部服务（默认不启 Langfuse）
pnpm restart -- --langfuse # 重启并启用 Langfuse
```

配置 `COMPASS_SCHEDULER_DATABASE_URL` 和 `COMPASS_SCHEDULER_TOKEN` 后，启动器也会运行 Scheduler。Docker API 不可用时，`pnpm start` 会尝试自动拉起 Docker Desktop 并轮询等待就绪（每次最多 120 秒），自动加载根 `.env` 与 `work/sandbox/local.env` 并执行 Web、Agent、Memory 和 MCP 网关迁移；`Ctrl+C` 停止应用进程并保留容器与数据卷。

### 首次安装初始化

从 Compass 根目录准备环境：

```bash
cp -n .env.example .env
pnpm install --frozen-lockfile
pnpm setup
```

按[前置环境指南](docs/guides/pre-lesson-14-setup.md#32-必须手动生成的两项安全密钥关键)生成服务令牌和模型加密密钥，分别填入根 `.env` 的 `COMPASS_AGENT_SERVICE_TOKEN` 和 `COMPASS_MODEL_ENCRYPTION_KEY`。再运行一次下面的命令，将独立生成的密钥填入 `COMPASS_RUNTIME_STATE_KEY` 并备份。

```bash
uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

初始化数据库、创建管理员并启动服务：

```bash
pnpm doctor
pnpm sandbox init
pnpm db:up
pnpm db:provision -F web
pnpm db:provision -F agent
pnpm db:provision -F mcp-gateway
pnpm db:provision -F memory
pnpm db:migrate
pnpm db:seed
pnpm db:manage -F web -- create-user --login-name local.admin --display-name 本地管理员 --platform-admin true
pnpm start
```

首次启动完成后，用平台管理员登录 <http://127.0.0.1:8100/login>，进入「**平台管理 → PromptOps**」，预览并导入随包文件，再执行「**整体发布**」生成首个快照 `S001`。配置模型供应商及分析任务所需的数据连接后，即可提交受管分析任务（详见 [0016 提示词发布与运行上下文](apps/agent/db/main/README.md#0016-提示词发布与运行上下文)）。另开终端执行 `pnpm smoke --memory` 验证链路。

### 按应用筛选开发与默认端口

统一使用 `pnpm <任务> -F <应用短名>`（把 `-F` 写在任务名之后，确保根入口加载 `.env` 与 Turbo 编排）：

```bash
pnpm dev -F home        # 独立官网（8101），仅需 Node.js 与 pnpm
pnpm dev -F web         # 产品 Web / BFF（8100）
pnpm dev -F agent       # Agent 推理后台（8102）
pnpm dev -F memory      # 独立记忆服务（8103）
pnpm dev -F mcp-gateway # 企业级 MCP 工具网关（8105）
```

| 端口    | 服务 / 入口   | 说明                                                                      |
| ------- | ------------- | ------------------------------------------------------------------------- |
| `8100`  | Web / BFF     | 登录 <http://127.0.0.1:8100/login> · M0 演示 <http://127.0.0.1:8100/demo> |
| `8101`  | Home 独立官网 | 课程文档、原型与随课技术方案 <http://127.0.0.1:8101>                      |
| `8102`  | Agent API     | FastAPI 文档 <http://127.0.0.1:8102/docs>                                 |
| `8103`  | Memory 服务   | 记忆读写、作用域检索、MemoryOps 治理与就绪检查                            |
| `8104`  | 本地 Langfuse | 模型调用观测后台（按需开启）                                              |
| `8105`  | MCP Gateway   | 企业级 MCP 工具网关                                                       |
| `8110`  | Web E2E       | Playwright 浏览器测试保留端口                                             |
| `8112`  | OpenSandbox   | 本地隔离沙箱控制面（数据段预留 `20000～29999`）                           |
| `55432` | PostgreSQL 17 | 本地 Compose 数据库（仅绑定 `127.0.0.1`）                                 |
| `56379` | Redis 8       | 持久 Run Streams（仅绑定 `127.0.0.1`）                                    |

> `.env` 只保存在仓库根目录，禁止复制到 `apps/web/` 或提交 Git；Scheduler 不监听 HTTP 端口。

---

## 检查、契约与容器部署

### 静态检查、测试与契约

```bash
pnpm check           # 工具测试、格式、脚本 lint、契约漂移、依赖边界、应用 lint / 类型 / 单测
pnpm format          # Prettier + Ruff 自动格式化（仅前端用 pnpm format:frontend）
pnpm format:check    # 只检查格式，不修改文件
pnpm build           # 生成契约，构建 Next.js standalone 与 Python wheel/sdist
pnpm contracts       # Python DTO / FastAPI 路由 → OpenAPI / JSON Schema → Web TypeScript
pnpm contracts:check # 在临时目录重新生成并比对，检测契约漂移
pnpm test:tooling    # 验证短名转发、环境隔离与 Turbo 依赖图
```

`contracts/*.json` 与 `apps/web/src/generated/` 均为自动派生产物，禁止手工编辑；修改 Agent DTO 或路由后运行 `pnpm contracts` 同步。

### 本机容器部署

```bash
pnpm run deploy        # 构建、迁移、启动并验证全部受管应用
pnpm run deploy home   # 仅部署指定应用（可选 home / web / agent / memory / mcp-gateway）
pnpm deploy:status     # 查看容器状态
pnpm deploy:logs web   # 查看最近日志
pnpm deploy:down       # 停止整个 Compose 项目，保留数据卷与镜像
```

`deploy` 与 pnpm 内置命令重名，需写成 `pnpm run deploy`。部署不读取根 `.env`，本地连接由 Compose 声明，详情见 [部署说明](deploy/README.md)。

---

## 合成零售业务数据与语义教学包

111,055 单合成零售诊断数据保存在 [`data/retail/`](data/retail/README.md)（压缩包约 117 MiB，通过 Git LFS 分发）：

```bash
git lfs install
git lfs pull --include="$(git rev-parse --show-prefix)data/retail/compass-retail.sql.gz" --exclude=""
pnpm data:prepare
```

- 导入独立零售库命令与 DBeaver 查表步骤见 [零售数据初始化](data/retail/README.md#导入) 与 [第 14 课前环境指南](docs/guides/pre-lesson-14-setup.md#43-准备并导入合成零售诊断业务数据111055-单)。
- 两租户经营术语、指标及查询绑定教学包（L22+）：完成 Web 教学身份初始化后按序执行 `pnpm db:seed -F web -- --fixture retail-semantics`、`retail-semantics-v2` 与 `retail-semantics-v3`（v1 也可直接运行 [单文件入库 SQL](apps/web/db/main/seeds/retail-v1.sql)）。
- 离线数据包生成、校验与候选库发布工具使用 `pnpm data:seed`，详见 [tools/data-seed](tools/data-seed/README.md) 与 [业务数据操作说明](docs/data-seeding.md)。

---

## 工程结构

| 目录                                               | 职责说明                                                                             |
| -------------------------------------------------- | ------------------------------------------------------------------------------------ |
| [apps/home](apps/home/README.md)                   | 独立产品官网与课程指南（Next.js / React / TypeScript / shadcn/ui，端口 `8101`）      |
| [apps/web](apps/web/README.md)                     | 产品工作台与 BFF、自有主库与迁移、生成类型与运行时校验（端口 `8100`）                |
| [apps/agent](apps/agent/README.md)                 | Agent Runtime、LLM 路由、工具执行、ContextOps、Skill 加载与 Scheduler（端口 `8102`） |
| [apps/memory](apps/memory/README.md)               | 跨会话记忆服务（FastAPI、独立 PostgreSQL，端口 `8103`）                              |
| [apps/mcp-gateway](apps/mcp-gateway/README.md)     | MCP 工具网关，负责工具检索、调用授权与审计（端口 `8105`）                            |
| [packages](packages/README.md)                     | 共享包准入规则（至少两个独立 app 真实消费时提取）                                    |
| [contracts](contracts/README.md)                   | 从 Agent API DTO 生成的版本化 OpenAPI / JSON Schema                                  |
| [data](data/README.md)                             | 已验收学员零售数据包、Git LFS 压缩包与初始化说明                                     |
| [deploy](deploy/README.md)                         | Docker Compose、各应用镜像、本地 Langfuse 与 OpenSandbox/NFS 配置                    |
| [tools](tools/README.md)                           | 独立离线工具（业务数据生成、校验、导出与候选发布）                                   |
| [scripts](scripts/README.md)                       | 根任务编排、契约生成、依赖边界检查、一键启停与 smoke 脚本                            |
| [docs](docs/README.md)                             | 学员指南（`docs/guides/`）、单课复现说明、ADR、数据库与 UI/编码规范                  |
| [mai-specs](mai-specs/README.md)                   | SDD 需求、PRD、技术方案、评审与验收工作区                                            |
| [examples/showcases](examples/showcases/README.md) | 与生产包严格隔离的课堂临时演示与案例导入脚本                                         |

---

## 仓库协作与能力边界

- **课程子模块协作**：本仓库 CI 见 [Compass workflow](.github/workflows/compass.yml)。从上层课程仓库开发时执行 `git submodule update --init learner-kit/code/compass`；先在本仓库提交并推送，再回到课程仓库更新子模块指针。
- **当前边界**：本地演示账号与默认密码仅限本机开发，Compose 宿主机端口默认绑定 `127.0.0.1`；[第 36 课 EvalOps](apps/web/README.md#第-36-课-evalops) 已开放候选样本库与特征字典，评测集、评估标准、评测任务、企业 OIDC 和云端隔离部署留待后续课次。共享或生产环境需另行配置 HTTPS、独立密钥与备份恢复策略。
- **许可说明**：本工程没有授予开源许可证；第三方依赖许可证由各自上游项目提供。
