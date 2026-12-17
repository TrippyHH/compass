# 第 14 课完成版 · 环境与观测参考

本文供已经完成第 14 课或希望体验该版本的学员查阅。首次搭建用[公共环境搭建](setup/software.md)。准备开发第 14 课时，请按[第 14 课手册](lessons/lesson-14.md)沿用个人工程或从第 13 课检查点选练。

## 全景目标：跑通后的本地系统长什么样

在 `compass/L14-complete-r2` 节点，Compass 已具备 Web 工程基座（本地登录、租户/工作区、权限、审计）、统一 LLM Runtime（第 11 课）、两级意图分流与多模型路由（第 12 课）、高并发可靠执行与 11 场景模拟测试（第 13 课）、以及基于 OTel + 本地 Langfuse 的调用观测能力（第 14 课）。

| 本机入口       | 默认端口    | 检查内容                                        |
| -------------- | ----------- | ----------------------------------------------- |
| Home / Web     | 8101 / 8100 | 打开官网或在工作台发起请求                      |
| Agent / Memory | 8102 / 8103 | Web 通过内部 HTTP 调用 Agent，Memory 暂为脚手架 |
| PostgreSQL     | 55432       | Web 与 Agent 独立用库，DBeaver 可连接零售教学库 |
| Langfuse       | 8104        | 启用采集后，检查 Agent 调用模型产生的追踪记录   |

---

## 一、硬件、操作系统与软件环境准备

### 1.1 硬件与系统要求

| 项目         | 建议配置                        | 说明                                                                                                                                                                                                                                                                                                       |
| ------------ | ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **内存**     | 16 GB 及以上                    | 仅运行 Compass 与 PostgreSQL 时，建议为 Docker 分配至少 4 GB 内存；同时开启第 14 课 Langfuse 六容器观测栈时，建议为 Docker 分配 **8 GB 及以上**内存。                                                                                                                                                      |
| **磁盘空间** | 预留 15 GB 以上可用空间         | 包含 Node/Python 依赖缓存、Docker 镜像，以及零售数据包（Git LFS 压缩包约 117 MiB，解压后 SQL 约 973 MiB）。                                                                                                                                                                                                |
| **虚拟化**   | 开启硬件虚拟化                  | 确认 BIOS/系统已启用容器虚拟化，Docker 引擎能正常运行。                                                                                                                                                                                                                                                    |
| **操作系统** | macOS / Linux / Windows（WSL2） | **Windows 学员必须使用 WSL2（推荐 Ubuntu 22.04/24.04）**：克隆仓库、安装 Node/pnpm/uv 与执行所有命令均在 WSL2 原生目录（例如 `~/workspace/compass`）内完成，切勿放在 `/mnt/c/` 路径下，避免出现磁盘极慢、文件监听失效与脚本权限异常；同时在 Docker Desktop 开启 `Settings → Resources → WSL Integration`。 |

### 1.2 必装软件与版本核对表

版本以仓库 `.node-version`、`.python-version` 和 `package.json` 为准：

| 软件 / 工具        | 推荐 / 锁定版本                             | 用途                                                       | 验证命令                                  |
| ------------------ | ------------------------------------------- | ---------------------------------------------------------- | ----------------------------------------- |
| **Git**            | 最新稳定版                                  | 拉取代码、切换标签与个人分支                               | `git --version`                           |
| **Git LFS**        | 最新稳定版                                  | 拉取 `data/retail/compass-retail.sql.gz` 零售数据包        | `git lfs version`                         |
| **Node.js**        | **`24.12.0`**（范围 `>=24 <25`）            | 运行根任务脚本、Home 与 Web/BFF                            | `node --version`                          |
| **pnpm**           | **`11.3.0`**                                | 前端 workspace 依赖管理与任务入口                          | `pnpm --version`                          |
| **uv**             | **`0.13.0`**                                | Python 包管理与锁文件安装（自动准备 Python **`3.13.16`**） | `uv --version`                            |
| **Docker**         | Docker Desktop / Docker Engine + Compose v2 | 运行本地 PostgreSQL 17 与可选 Langfuse 观测栈              | `docker compose version` 与 `docker info` |
| **DBeaver**        | 最新社区版                                  | 可视化连接 PostgreSQL，查看应用表与零售数据表              | 启动客户端确认可打开                      |
| **AI Coding 工具** | Codex / Claude Code / Cursor 等             | 阅读仓库上下文、驱动 SDD 开发与代码验证                    | 在 IDE 或终端确认账号可用                 |
| **my-ai-infra**    | 最新版（`@easyuseai/my-ai-infra`）          | 提供课程配套的 SDD Skill 资产与项目同步                    | `mai --version`                           |

### 1.3 核心工具快速安装参考（macOS / Linux / WSL2）

如果上述基础工具尚未就绪，可按以下方式准备：

```bash
# 1. Node.js 24.12.0（推荐使用 nvm 管理版本）
nvm install 24.12.0
nvm use 24.12.0

# 2. pnpm 11.3.0（推荐通过 corepack 或 npm 全局固定版本）
npm install --global pnpm@11.3.0

# 3. uv 0.13.0（macOS / Linux / WSL2 通用安装脚本）
curl -LsSf https://astral.sh/uv/0.13.0/install.sh | sh

# 4. Git LFS（以 macOS Homebrew / Ubuntu 为例，安装后务必执行 git lfs install）
# macOS:  brew install git-lfs
# Ubuntu: sudo apt-get update && sudo apt-get install -y git-lfs
git lfs install

# 5. my-ai-infra 全局 CLI
npm install --global @easyuseai/my-ai-infra
```

### 1.4 本机端口规划（启动前确认空闲）

| 端口    | 对应服务             | 说明                                                              |
| ------- | -------------------- | ----------------------------------------------------------------- |
| `8100`  | Web 工作台与 BFF     | 产品主入口（`http://127.0.0.1:8100`）                             |
| `8101`  | Home 独立官网        | 课程说明、脚手架说明与随课技术方案阅读（`http://127.0.0.1:8101`） |
| `8102`  | Agent API（FastAPI） | 模型 Runtime 与推理后端，API 文档在 `/docs`                       |
| `8103`  | Memory 脚手架        | 独立记忆服务健康检查入口                                          |
| `8104`  | 本地 Langfuse UI     | 第 14 课本地可观测后台（按需开启）                                |
| `55432` | PostgreSQL 17        | Compose 本地数据库宿主机端口，仅监听 `127.0.0.1`                  |
| `8110`  | Web E2E 保留端口     | 运行 Playwright 浏览器自动化测试时使用                            |

---

## 二、克隆仓库、安装依赖与接入 `my-ai-infra`

### 2.1 确认演示版本

本页对应 `compass/L14-complete-r2` 的环境。请在独立体验目录核对版本，保留个人练习分支。

### 2.2 安装依赖并执行环境体检

以下命令均从 Compass 根目录执行：

```bash
# 1. 按锁文件安装前端与工程脚本依赖
pnpm install --frozen-lockfile

# 2. 按 uv.lock 安装全部 Python 包并生成前后端契约
pnpm run setup

# 3. 执行工具链与 Docker 体检（确认所有项显示 OK）
pnpm doctor
```

`pnpm doctor` 会依次验证 `node`、`pnpm`、`uv`、`docker compose` 和 `docker info`；若提示 Docker unavailable，请先启动 Docker Desktop 并等待引擎就绪。

### 2.3 初始化 `my-ai-infra` 资产

仓库已包含 `.my-ai-infra.json`（声明了 11 个 SDD Skill），本地技能文件由 `mai init` 安装并忽略提交：

```bash
# 在 Compass 根目录按交互提示勾选你使用的 AI Coding 工具（Codex / Claude Code / Cursor 等）
mai init

# 核对本地 Skill 与工具入口是否就绪
mai doctor
```

---

## 三、环境变量（`.env`）完整配置详解

### 3.1 创建根 `.env` 与三条安全红线

```bash
# 保留已有 .env，仅在缺失时从模板创建
cp -n .env.example .env
```

配置 `.env` 时务必遵守三条约束：

1. `.env` 只保存在 Compass 根目录，由根任务入口（`pnpm dev`、`pnpm db:*`、`pnpm smoke` 等）统一加载。
2. 禁止将 `.env` 复制到 `apps/web/` 或提交到 Git。
3. 执行子应用任务统一写成 **`pnpm <任务> -F <应用短名>`**（例如 `pnpm dev -F web`）；写成 `pnpm -F web dev` 会绕过根 `.env` 加载与 Turbo 编排。

### 3.2 必须手动生成的两项安全密钥（关键！）

在 `.env.example` 中，`COMPASS_AGENT_SERVICE_TOKEN` 和 `COMPASS_MODEL_ENCRYPTION_KEY` 默认留空。**两项留空时，登录与 M0 示例仍可访问，但「平台模型管理」与「分析 Chat 调用模型」会返回不可用。**

在 Compass 根目录执行以下命令分别生成，再填入 `.env`：

```bash
# 1. 生成 Web 与 Agent 内部通信的随机服务令牌（COMPASS_AGENT_SERVICE_TOKEN）
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"

# 2. 生成加密存储模型 API Key 的 Fernet 对称密钥（COMPASS_MODEL_ENCRYPTION_KEY）
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

> **妥善备份 `COMPASS_MODEL_ENCRYPTION_KEY`**：你在 Web 后台录入的所有模型 API Key 与连接参数，都由 Agent 用这把密钥加密存进 `compass_agent` 数据库。更换这把密钥会导致库里已有 Provider 密文无法解密。

### 3.3 `compass/L14-complete-r2` 全量环境变量逐项说明

#### A. 数据库连接配置（本地开发默认即可，无需修改）

| 变量名                         | 默认值 / 示例                                                                                                  | 作用与注意事项                                                           |
| ------------------------------ | -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| `DATABASE_URL`                 | `postgresql+psycopg://compass_agent_runtime:compass_agent_runtime_local_only@127.0.0.1:55432/compass_agent`    | Agent 运行与 `db:seed` 使用的低权限运行账号（无 DDL 权限）。             |
| `AGENT_MIGRATION_DATABASE_URL` | `postgresql+psycopg://compass_agent_migrator:compass_agent_migration_local_only@127.0.0.1:55432/compass_agent` | Agent 迁移账号，由 `pnpm db:migrate -F agent` 使用。                     |
| `AGENT_PROVISION_DATABASE_URL` | `postgresql://compass:compass_local_only@127.0.0.1:55432/compass`                                              | 本地超级管理连接，仅在首次 `pnpm db:provision -F agent` 时创建库与角色。 |
| `WEB_DATABASE_URL`             | `postgresql://compass_web_runtime:compass_web_runtime_local_only@127.0.0.1:55432/compass_web`                  | Web/BFF 运行账号（只操作 `web` schema）。                                |
| `WEB_MIGRATION_DATABASE_URL`   | `postgresql://compass_web_migrator:compass_web_migration_local_only@127.0.0.1:55432/compass_web`               | Web 迁移与 `db:manage` 账号管理工具使用。                                |
| `WEB_PROVISION_DATABASE_URL`   | `postgresql://compass:compass_local_only@127.0.0.1:55432/compass`                                              | 本地超级管理连接，仅在首次 `pnpm db:provision -F web` 时使用。           |

#### B. 应用地址、登录与演示开关

| 变量名                      | 默认值 / 建议值                 | 作用与注意事项                                                                           |
| --------------------------- | ------------------------------- | ---------------------------------------------------------------------------------------- |
| `AGENT_API_URL`             | `http://127.0.0.1:8102`         | Web BFF 服务端调用 Agent 的内部地址（仅服务端读取）。                                    |
| `MEMORY_API_URL`            | `http://127.0.0.1:8103`         | `pnpm smoke --memory` 检查 Memory 脚手架就绪的地址。                                     |
| `WEB_PUBLIC_ORIGIN`         | `http://127.0.0.1:8100`         | Web 公开访问源地址，用于登录会话与 CSRF 校验。                                           |
| `WEB_AUTH_ALLOW_LOCAL_HTTP` | `true`                          | 允许本地 `127.0.0.1` HTTP 写入登录 Cookie（仅本地开发开启）。                            |
| `WEB_SESSION_TTL_SECONDS`   | `43200`                         | 登录会话有效期（默认 12 小时）。                                                         |
| `COMPASS_DEMO_ENABLED`      | `true`                          | 开启 `/demo` 与 `/api/demo/overview` 合成数据演示接口，`pnpm smoke` 依赖此开关。         |
| `WEB_FIXTURE_PASSWORD`      | 留空（建议设为 12～128 位密码） | 执行 `pnpm db:seed -F web -- --fixture teaching` 一键导入教学租户与 6 个演示账号时必填。 |

#### C. 模型安全边界、多模型路由与并发容量（第 11～13 课）

| 变量名                              | 默认值 / 建议值                                    | 作用与注意事项                                                                                                                                                                                                                                                   |
| ----------------------------------- | -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `COMPASS_AGENT_SERVICE_TOKEN`       | **必填**（3.2 生成）                               | Web 与 Agent 之间的共享鉴权令牌。                                                                                                                                                                                                                                |
| `COMPASS_MODEL_ENCRYPTION_KEY`      | **必填**（3.2 生成）                               | Agent 加密 Provider 凭据的 Fernet 密钥。                                                                                                                                                                                                                         |
| `COMPASS_MODEL_ALLOWED_ORIGINS`     | `https://api.deepseek.com,https://api.typesafe.ai` | **自定义 Base URL 的 HTTPS Origin 白名单**（逗号分隔，只填 `https://<域名>`，不带 `/v1` 路径和尾斜杠）。使用阿里云百炼、OpenAI 兼容中转、OpenRouter、硅基流动等自定义端点时，必须把对应 Origin 加入此处并重启 Agent；留空 Base URL 走 SDK 默认端点时不受此限制。 |
| `COMPASS_ROUTING_MODE`              | `jev_with_flash` 或 `flash_only`                   | 第 12 课两级意图路由模式。有 JEV/阿里云决策模型时保持 `jev_with_flash`；**只有普通大模型（无独立决策模型）时，改为 `flash_only`**，直接由轻量模型完成意图分类。                                                                                                  |
| `COMPASS_ROUTING_JEV_PROVIDER_ID`   | 可选（Provider UUID）                              | 显式指定决策模型 Provider UUID（未填时自动查找已启用的决策模型）。                                                                                                                                                                                               |
| `COMPASS_ROUTING_FLASH_PROVIDER_ID` | 可选（Provider UUID）                              | 显式指定轻量分类/闲聊模型 Provider UUID。**若你接入的模型名与默认 `deepseek-flash` / `deepseek-v4-flash` 不同（例如 `openai/gpt-4.1-mini`、`dashscope/qwen-turbo` 等），创建 Provider 后把其 UUID 填到这里。**                                                   |
| `COMPASS_ROUTING_PRO_PROVIDER_ID`   | 可选（Provider UUID）                              | 显式指定复杂推理主模型 Provider UUID。**若你接入的模型名与默认 `deepseek-v4-pro` 不同，创建后把其 UUID 填到这里。**                                                                                                                                              |
| `COMPASS_MODEL_MAX_CONCURRENCY`     | `8`                                                | 单个 Agent 进程并发执行槽上限（1～64）。                                                                                                                                                                                                                         |
| `COMPASS_MODEL_MAX_INFLIGHT`        | `32`                                               | 单个 Agent 进程在途请求上限（须 `>= COMPASS_MODEL_MAX_CONCURRENCY`）。                                                                                                                                                                                           |
| `LITELLM_LOCAL_MODEL_COST_MAP`      | `True`                                             | 使用 LiteLLM 本地内嵌模型目录与费率表，避免启动时额外访问公网拉取清单。                                                                                                                                                                                          |

#### D. 第 14 课模型调用观测（本地 Langfuse，按需开启）

| 变量名                                    | 默认值 / 启用值                        | 作用与注意事项                                                                                               |
| ----------------------------------------- | -------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `COMPASS_OBSERVABILITY_ENABLED`           | 默认 `false`（启用改 `true`）          | 关闭时无需启动 Langfuse，系统可完整运行。                                                                    |
| `COMPASS_OBSERVABILITY_SAMPLE_RATIO`      | `1`                                    | 采样率（`0`～`1`），本地开发建议保持 `1` 全量采样。                                                          |
| `COMPASS_OBSERVABILITY_ENVIRONMENT`       | `local`                                | 环境标识，在 Langfuse 中按环境过滤 Trace。                                                                   |
| `COMPASS_OBSERVABILITY_CAPTURE_CONTENT`   | 未配置时 `local` 默认开启              | 是否采集截断脱敏后的输入/输出预览，设为 `false` 可关闭正文采集。                                             |
| `COMPASS_OBSERVABILITY_CONTENT_MAX_BYTES` | `16384`                                | 单次 Attempt 输入与输出各自最大采集字节数（16 KiB）。                                                        |
| `COMPASS_OBSERVABILITY_INSTANCE_ID`       | 留空                                   | 留空时每次启动自动生成唯一实例 ID；多副本部署时分别配置不同值。                                              |
| `COMPASS_LANGFUSE_BASE_URL`               | `http://127.0.0.1:8104`                | **宿主机 `pnpm dev` 开发必须使用 `http://127.0.0.1:8104`**（Docker 容器内才用 `http://langfuse-web:3000`）。 |
| `COMPASS_LANGFUSE_PUBLIC_KEY`             | 从 `work/observability/agent.env` 复制 | 执行 `pnpm observability init` 后自动生成。                                                                  |
| `COMPASS_LANGFUSE_SECRET_KEY`             | 从 `work/observability/agent.env` 复制 | 执行 `pnpm observability init` 后自动生成。                                                                  |
| `COMPASS_LANGFUSE_PROJECT_URL`            | 从 `work/observability/web.env` 复制   | Web 后台展示的 Langfuse 项目跳转链接（不含密钥）。                                                           |

### 3.4 本地首次启动 `.env` 最小改动示例

复制 `.env.example` 为 `.env` 后，只需重点修改以下几行即可启动（先保持观测关闭，待主系统跑通后再按第五节开启 Langfuse）：

```dotenv
# 替换为 3.2 生成的实际随机值
COMPASS_AGENT_SERVICE_TOKEN=<粘贴你生成的随机令牌>
COMPASS_MODEL_ENCRYPTION_KEY=<粘贴你生成的Fernet密钥>

# 按你实际使用的模型供应商域名补充白名单（示例加入阿里云百炼与 OpenAI）
COMPASS_MODEL_ALLOWED_ORIGINS=https://api.deepseek.com,https://api.typesafe.ai,https://dashscope.aliyuncs.com,https://api.openai.com

# 若暂未申请 JEV / 阿里云决策模型，改为 flash_only
COMPASS_ROUTING_MODE=flash_only

# 如需一键导入教学租户与 6 个演示账号，设置一个 12~128 位密码
WEB_FIXTURE_PASSWORD=CompassLocalTeach2026!
```

---

## 四、数据库准备全流程

Compass 遵循严格的**按应用与职责分离的数据所有权**规范（详见 [数据库迁移管理规范](../database-migrations.md)）。本地仅需启动 **1 个** PostgreSQL 17 容器（`127.0.0.1:55432`），内部按独立数据库清晰隔离：

| 数据库名         | 归属                         | 创建入口                         | 内容说明                                                                                                                                                                                                                                                             |
| ---------------- | ---------------------------- | -------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `compass`        | Compose 初始管理库           | `pnpm db:up`                     | 仅用于 `db:provision` 创建目标库与受限账号，不存业务表。                                                                                                                                                                                                             |
| `compass_web`    | `apps/web`（`web/main`）     | `pnpm db:provision -F web`       | Web 账号、会话、租户、工作区、权限、审计与通知表（迁移至 `0003`）。                                                                                                                                                                                                  |
| `compass_agent`  | `apps/agent`（`agent/main`） | `pnpm db:provision -F agent`     | 演示样本表、模型 Provider 密文配置、变更与调用记录表（Alembic 迁移至 `0004`）。                                                                                                                                                                                      |
| `compass_retail` | 合成零售诊断业务库           | 按 4.3 导入 `compass-retail.sql` | 111,055 单合成零售数据（71 张业务表 + 1 张课程材料表，扁平 `retail_course` schema，无受限角色与 RLS），供 DBeaver 探查与普通 SQL 练习使用；第 15 课接入 Agent 受限只读链路时另按第 15 课指南执行 `pnpm data:seed publish` 发布带 `core` 与 `*_a_east` 角色的独立库。 |

### 4.1 启动本地 PostgreSQL 并初始化 Web 与 Agent 应用库

```bash
# 1. 启动 PostgreSQL 17 容器并等待健康检查通过
pnpm db:up

# 2. 为 Web 与 Agent 创建独立数据库及 owner / migrator / runtime 三层角色
pnpm db:provision -F web
pnpm db:provision -F agent

# 3. 执行 Web (0003) 与 Agent (0004) 全部应用迁移
pnpm db:migrate

# 4. 写入 Agent 3 天工程演示样本（幂等，重复执行安全）
pnpm db:seed
```

### 4.2 创建登录账号与租户工作区

下面两种方式可任选其一，也支持同时执行：

#### 方式 A：一键导入教学租户、工作区与 6 个角色账号（强烈推荐）

先确认 `.env` 中已设置 12～128 位的 `WEB_FIXTURE_PASSWORD`，然后执行：

```bash
pnpm db:seed -F web -- --fixture teaching
```

成功后将自动生成以下开箱即用的环境（所有账号初始密码均为你设置的 `WEB_FIXTURE_PASSWORD`）：

- **2 个租户**：`远山零售`（`yuanshan`）、`星河商贸`（`xinghe`）
- **3 个工作区**：远山零售下的 `经营总部`（`zongbu`）与 `华东区域`（`huadong`），星河商贸下的 `电商运营`（`dianshang`）
- **6 个角色账号**：
  - `teaching.platform`：平台管理员（拥有 `/platform/models` 模型管理及全部租户工作区访问权）
  - `teaching.admin`：远山零售租户管理员
  - `teaching.analyst`：远山零售经营分析师（所属经营总部、华东区域）
  - `teaching.viewer`：业务查看者
  - `teaching.auditor`：审计员
  - `teaching.outsider`：星河商贸租户管理员（用于验证租户数据隔离）

#### 方式 B：手动创建个人平台管理员账号

```bash
pnpm db:manage -F web -- create-user \
  --login-name local.admin \
  --display-name 本地管理员 \
  --platform-admin true
```

终端会隐藏提示输入密码（**必须 12～128 位字符**）。若未执行方式 A 导入教学数据，使用 `local.admin` 登录后可先在「平台管理」中新建自己的第一个租户和工作区。

### 4.3 准备并导入合成零售诊断业务数据（111,055 单）

完整的零售经营数据通过 Git LFS 随仓库分发（压缩包约 117 MiB，解压后约 973 MiB），第 15 课起做真实 DataAgent 分析就会用到，建议此时一次性准备好：

```bash
# 1. 拉取 Git LFS 压缩包（路径前缀命令同时兼容独立 Compass 仓库与课程子模块）
git lfs install
git lfs pull --include="$(git rev-parse --show-prefix)data/retail/compass-retail.sql.gz" --exclude=""

# 2. 校验压缩包 SHA-256、解压生成 data/retail/compass-retail.sql 并校验 SQL SHA-256
pnpm data:prepare
```

接着在本地 PostgreSQL 中创建独立数据库 `compass_retail` 并导入 SQL（**不要导入到 `compass_web` 或 `compass_agent`**）：

```bash
# 方式 1：直接借用已运行的 Docker PostgreSQL 容器导入（无需本机安装 psql 客户端）
docker compose -f deploy/compose/compose.yaml exec -T postgres \
  psql -U compass -d compass -c "CREATE DATABASE compass_retail;"

docker compose -f deploy/compose/compose.yaml exec -T postgres \
  psql -X -U compass -d compass_retail -v ON_ERROR_STOP=1 < data/retail/compass-retail.sql

# 方式 2：若本机已安装 PostgreSQL psql 客户端，也可直接执行（提示输入密码 compass_local_only）
# psql -h 127.0.0.1 -p 55432 -U compass -d compass -c "CREATE DATABASE compass_retail;"
# psql -X -h 127.0.0.1 -p 55432 -U compass -d compass_retail -v ON_ERROR_STOP=1 -f data/retail/compass-retail.sql
```

> 若更习惯用 DBeaver 导入 973 MiB 大文件，请使用 SQL Editor 菜单中的 **Execute SQL Script natively**（调用本地 `psql` 原生执行），不要直接把近 1 GiB 文件拖进编辑器纯文本解析。

导入完成后执行快速核验（确认 3 个租户合计约 111,055 单，主案例租户 `101` 数据完整）：

```bash
docker compose -f deploy/compose/compose.yaml exec -T postgres \
  psql -U compass -d compass_retail -c \
  "SELECT tenant_id, count(*) AS orders FROM retail_course.order_header GROUP BY tenant_id ORDER BY tenant_id;"
```

> **数据形态边界**：上述 `compass-retail.sql.gz` 是方便 DBeaver 探查和 SQL 练习的**扁平单文件版**（schema 为 `retail_course`，不含 `core` schema、RLS 与 `*_a_east` 受限只读角色）。到**第 15 课**接入 Agent 受限只读查询时，按 [零售教学数据准备](references/retail-data.md) 使用仓库自带的 `pnpm data:seed publish`（`compass-retail-3`）在本机发布一套带 `core` + RLS + `*_a_east` 的独立受限库即可。更多时间字段、`available_at` 与课程参考 SQL（`retail_course.course_asset`）说明见 [零售数据导入说明](../../data/retail/README.md) 与 [业务数据操作说明](../data-seeding.md)。

### 4.4 使用 DBeaver 连接查看本地数据库

在 DBeaver 中新建 PostgreSQL 连接，填写以下参数即可直接浏览表结构与数据：

| 连接项                  | 填写值                                                                                                                                     |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| **Host**                | `127.0.0.1`                                                                                                                                |
| **Port**                | `55432`                                                                                                                                    |
| **Database**            | 按需分别新建：`compass_web`、`compass_agent`、`compass_retail`                                                                             |
| **Username / Password** | 查看应用库推荐用只读/运行账号，或本地教学管理账号 `compass` / `compass_local_only`（可在连接设置中勾选 Show all databases 一次浏览全部库） |

---

## 五、启动应用、接入模型与联调第 14 课 Langfuse 观测

### 5.1 启动服务并执行全链路 Smoke 验收

> **节点命令说明**：在 `compass/L14-complete-r2` 节点，启动全部应用使用 **`pnpm dev`**（`pnpm start` / `pnpm restart` 是第 20 课引入多副本与 Scheduler 后新增的命令）。

```bash
# 在 Compass 根目录启动全部五个应用（Home / Web / Agent / Memory / Worker）
pnpm dev

# 如果只需要核心主链路（官网 + 工作台 + Agent），可按需筛选：
# pnpm dev -F home -F web -F agent
```

保持服务运行，**另开一个终端**执行全链路验收：

```bash
pnpm smoke --memory
```

看到以下两行输出，代表 Web → BFF → Agent → PostgreSQL 与 Memory 脚手架全部连通：

- `Smoke passed: Web → BFF → API → seeded PostgreSQL.`
- `Smoke passed: Memory scaffold readiness.`

此时浏览器可以直接打开并确认 4 个基础入口：

1. Home 官网与课程资料：<http://127.0.0.1:8101>
2. M0 合成数据工程链路演示：<http://127.0.0.1:8100/demo>（点击「查看示例数据」返回 3 天 397 单合成数据）
3. Agent FastAPI 接口文档：<http://127.0.0.1:8102/docs>
4. 产品工作台登录页：<http://127.0.0.1:8100/login>

### 5.2 在平台管理页接入真实模型 Provider（第 11～12 课验收）

1. 打开 <http://127.0.0.1:8100/login>，使用平台管理员账号（`teaching.platform` 或 `local.admin`）登录。
2. 进入左侧导航「**平台管理 → Agent 与模型**」（路径 `/platform/models`）。
3. 点击新增模型 Provider，按 LiteLLM 协议配置至少一个**支持 Tool Calling 的主生成模型**：
   - 示例标识：`deepseek/deepseek-chat`、`deepseek/deepseek-reasoner`、`openai/gpt-4.1-mini`、`openai/gpt-4.1`、`dashscope/qwen-plus` 等（也支持在弹窗中选择内置目录预设）。
   - **Base URL**：使用官方默认端点时留空；若使用兼容接口或中转地址，填写完整端点（如 `https://dashscope.aliyuncs.com/compatible-mode/v1`），并确保其 Origin（`https://dashscope.aliyuncs.com`）已登记在根 `.env` 的 `COMPASS_MODEL_ALLOWED_ORIGINS` 中且已重启 `pnpm dev`。
   - **API Key**：录入对应供应商密钥（提交后立即 Fernet 加密存储，界面只写不回显）。
   - 开启**启用状态**与**平台可见性**，点击「测试连接 / 诊断」验证模型能正常返回文本。
4. **绑定自动路由角色（第 12 课「系统优化」模式）**：
   - 若你接入的模型标识不是默认的 `deepseek-flash` / `deepseek-v4-pro`，在 `/platform/models` 列表复制对应 Provider 的 UUID，填入根 `.env`：
     ```dotenv
     COMPASS_ROUTING_MODE=flash_only
     COMPASS_ROUTING_FLASH_PROVIDER_ID=<轻量分类/快速模型 Provider UUID>
     COMPASS_ROUTING_PRO_PROVIDER_ID=<主力分析模型 Provider UUID>
     ```
     （仅有一个模型时，两项可先填同一个 Provider UUID。）保存后重启 `pnpm dev`。
5. **在分析 Chat 实测真实对话**：
   - 进入「远山零售 → 经营总部 → 分析」，分别尝试选择**静态主模型**与**系统优化**发送两条消息：
     - 业务问题（如“对比一下华东和华南近两周的销售趋势，请给出分析框架”）→ 展开回答下方的「意图分类与响应结构」，确认 `intent`、`features`、`routing`、`metrics` 均有真实输出。
     - 闲聊问题（如“你好，讲个笑话”）→ 验证命中闲聊分流并引导回经营分析场景。
   - **普通成员权限提醒**：若使用 `teaching.analyst` 等非平台管理员账号体验 Chat，需由管理员在租户/工作区成员权限中确认已勾选 `models.invoke` 权限（第 11 课 `0003` 迁移后显式授予，旧默认模板不自动赋予）。

### 5.3 验证第 13 课可靠执行模拟测试（零模型费用）

在 `/platform/models` 页面找到「**可靠性模拟测试**」入口，选择任意场景（如 429/503 恢复、重试耗尽、超时、断流、Schema 拦截、并发过载等共 11 个内置固定场景）点击运行。该测试走真实 Runtime 与执行器但不请求外部厂商接口，看到真实事件流与 `execution` 尝试摘要即通过。

### 5.4 开启第 14 课本地 Langfuse 调用观测（可选但推荐）

> 保持 `.env` 中 `COMPASS_OBSERVABILITY_ENABLED=false` 时可跳过本步；想完整体验第 14 课调用链追踪（并在第 26 课复用同一底座做 ContextOps）建议现在跑通。执行前确认 Docker 已分配 **8 GB 以上内存**。

```bash
# 1. 在 work/observability/ 下生成私有配置文件（stack.env / agent.env / web.env，权限 0600）
pnpm observability init

# 2. 启动本地 Langfuse 六服务栈（Langfuse Web/Worker + PG + ClickHouse + Redis + MinIO）
pnpm observability up

# 3. 查看六服务健康状态
pnpm observability status
```

接着把生成的本地观测密钥接入宿主机开发用的根 `.env`：

1. 查看 `work/observability/agent.env`，复制其中的 `COMPASS_LANGFUSE_PUBLIC_KEY` 和 `COMPASS_LANGFUSE_SECRET_KEY` 到根 `.env`。
2. 查看 `work/observability/web.env`，复制其中的 `COMPASS_LANGFUSE_PROJECT_URL` 到根 `.env`。
3. 在根 `.env` 中确认以下两行：
   ```dotenv
   COMPASS_OBSERVABILITY_ENABLED=true
   # 宿主机 pnpm dev 必须保持 loopback 地址（不要写成容器内的 http://langfuse-web:3000）
   COMPASS_LANGFUSE_BASE_URL=http://127.0.0.1:8104
   ```
4. 按 `Ctrl+C` 停掉原有 `pnpm dev` 并重新执行 `pnpm dev`。
5. 在分析 Chat 发一条真实消息，复制回答区域的观测编号；打开 <http://127.0.0.1:8104>，使用初始化账号 `local.admin@compass.invalid`（密码查看 `work/observability/stack.env` 中的 `LF_ADMIN_PASSWORD`）登录，确认可以看到 `compass.attempt` 等 OTel Span 与模型对比指标。
6. 平时不需要观测时，可执行 `pnpm observability down` 释放内存（保留全部历史数据卷与配置），Compass 应用继续正常工作。

---

## 继续学习

[排查常见问题](references/troubleshooting.md) · [第 15 课手册](lessons/lesson-15.md)
