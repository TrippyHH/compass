# Compass 主干开发与运行

以下命令在 Compass 主干仓库根目录执行。跟课练习请按[当课手册](guides/lessons/README.md)准备个人工程。

## 本地启动

需要 Node.js 24（`.node-version`）、pnpm `11.3.0`、uv `0.13.0`（按 `.python-version` 准备 Python 3.13）及运行中的 Docker Desktop；Windows 使用 WSL2。

> 如从 `compass/L14-complete-r2` 历史检查点起步，该节点尚未引入 `pnpm start`，日常启动使用 `pnpm dev`，完整步骤见 [第 14 课完成版环境参考](guides/pre-lesson-14-setup.md)。

### 首次安装初始化

从 Compass 根目录准备环境：

```bash
cp -n .env.example .env
pnpm install --frozen-lockfile
pnpm run setup
```

在根 `.env` 中补齐缺失的密钥。已有密钥请保留并安全备份，替换加密密钥会影响已保存的模型凭据和运行状态。每个变量单独生成一次，输出仅保存在本机。

```bash
# 服务令牌，分别用于 COMPASS_AGENT_SERVICE_TOKEN、COMPASS_MEMORY_INTERNAL_TOKEN 和 COMPASS_SCHEDULER_TOKEN
uv run python -c 'import secrets; print(secrets.token_urlsafe(32))'

# Fernet 密钥，分别用于 COMPASS_MODEL_ENCRYPTION_KEY 和 COMPASS_RUNTIME_STATE_KEY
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

首次启动完成后，用平台管理员登录 <http://127.0.0.1:8100/login>，进入「**平台管理 → PromptOps**」，预览并导入随包文件，再执行「**整体发布**」生成首个快照 `S001`。配置模型供应商及分析任务所需的数据连接后，即可提交受管分析任务（详见 [0016 提示词发布与运行上下文](../apps/agent/db/main/README.md#0016-提示词发布与运行上下文)）。另开终端执行 `pnpm smoke --memory` 验证链路。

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

`deploy` 与 pnpm 内置命令重名，需写成 `pnpm run deploy`。部署不读取根 `.env`，本地连接由 Compose 声明，详情见 [部署说明](../deploy/README.md)。

---

## 合成零售业务数据与语义教学包

111,055 单合成零售诊断数据保存在 [`data/retail/`](../data/retail/README.md)（压缩包约 117 MiB，通过 Git LFS 分发）：

```bash
git lfs install
git lfs pull --include="$(git rev-parse --show-prefix)data/retail/compass-retail.sql.gz" --exclude=""
pnpm data:prepare
```

- 导入独立零售库命令与 DBeaver 查表步骤见 [零售数据初始化](../data/retail/README.md#导入) 与 [零售库使用说明](guides/references/retail-data.md)。
- 两租户经营术语、指标及查询绑定教学包（L22+）：完成 Web 教学身份初始化后按序执行 `pnpm db:seed -F web -- --fixture retail-semantics`、`retail-semantics-v2` 与 `retail-semantics-v3`（v1 也可直接运行 [单文件入库 SQL](../apps/web/db/main/seeds/retail-v1.sql)）。
- 离线数据包生成、校验与候选库发布工具使用 `pnpm data:seed`，详见 [tools/data-seed](../tools/data-seed/README.md) 与 [业务数据操作说明](data-seeding.md)。

## 仓库协作

从上层课程仓库开发时，执行 `git submodule update --init learner-kit/code/compass`。先在 Compass 提交并推送，再回到课程仓库更新子模块指针。自动检查见 [Compass CI](../.github/workflows/compass.yml)。

本地演示账号与默认密码仅限本机开发。共享环境需另行配置 HTTPS、独立密钥与备份恢复策略。
