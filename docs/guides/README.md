# Compass 学员逐课跟随开发总指南

从第 11 课开始动手，请先打开[跟课工具包](follow-along/README.md)。可以连续开发自己的 Compass，也可以从前一课的检查点选练。

本指南采用 **「总—分」结构**，面向《企业级Agent工程架构实战营》学员：

- **总文档（本文 + 3 份前置与方法参考）**：讲清楚三个信息源的分工、多路径对照学习法、本地与检查点协同底座、全局前置准备与跨 Tag 数据库原则。
  - [Compass 学员对照实战学习指南](./comparative-learning-guide.md)（强烈推荐先读：双远程 + `git worktree` 协同方案、4 套高留存对照学习法、AI-Native / 传统深耕双轨路径与可复制 Prompt 模板）
- **分文档（`lessons/lesson-15.md` ～ [第 35 课](./lessons/lesson-35.md)）**：**每一课各自独立成篇**，从起点分支、本课环境变量、数据库迁移与 SQL、SDD 规格、开发步骤到验收调优全部按执行顺序写在一页里。做哪一课，只打开对应的那一篇文档即可。

---

## 一、先理清三个信息源（告别到处拼上下文）

| 信息源                | 访问位置                                                                                                                                                                       | 负责什么                                                                                                                  | 什么时候看                               |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------- |
| **课程在线官网**      | [学习指南](https://shanggqm.github.io/compass/learning) · [随课技术方案](https://shanggqm.github.io/compass/resources) · [课程地图](https://shanggqm.github.io/compass/course) | 理解架构思路与图解版技术方案（`/course` 为总大纲视角，工程落地以 `/resources` 和 `mai-specs/` 为准）                      | 动手前 15～20 分钟，先懂“为什么这样设计” |
| **仓库 `mai-specs/`** | `origin/main` 下的 `mai-specs/NNN-lesson-XX-*/`                                                                                                                                | **当课唯一 SDD 规格真源**（`BRIEF.md`、`spec/PRD.md`、`design/TECH_DESIGN.md` / `.html`、专项设计与 `test/TEST_PLAN.md`） | 本课设计、编码与验收全过程               |
| **老师源码与检查点**  | `origin/main` 与各远端 Tag（`compass/L14-complete`、`lesson-23`～`35`）                                                                                                        | 完整参考实现、排查卡点、课后复盘或单课切入的新基线                                                                        | 卡点排查、课后对照复盘、跳过中间课次时   |

---

## 二、一次性全局前置准备（开始第 15 课前只做一次）

在进入第 15 课之前，请先依次完成以下两项前置准备，并挂载只读参考目录：

1. **跑通第 14 课基线**：按 [第 14 课前完整环境搭建与系统跑通指南](./pre-lesson-14-setup.md) 完成软件环境、`.env` 安全密钥、PostgreSQL 应用库与 111,055 单零售业务库（`compass_retail`）、`my-ai-infra` 接入、模型配置及可选 Langfuse 观测，跑通 `compass/L14-complete` 并打下本地标签 `my/L14-baseline`。
2. **熟悉模型对接与省钱策略**：按需查阅 [模型供应商接入、路由与成本控制实战指南](./model-providers.md)（覆盖 DeepSeek / OpenAI / 阿里云百炼 / OpenRouter / 兼容网关配置、自动路由与第 23 课 Embedding）。
3. **挂载只读参考目录（强烈推荐）**：切回 `compass/L14-complete` 后，当前目录只有第 14 课及之前的 `mai-specs/`。用 `git worktree` 在同级目录挂一份指向 `origin/main` 的只读参考目录，随时查阅或复制第 15～35 课的 SDD 与参考代码：
   ```bash
   # 在 compass 根目录执行一次
   git fetch --all --tags
   git worktree add --detach ../compass-ref origin/main
   # 后续同步老师最新更新：在 compass/ 执行 git fetch origin，在 ../compass-ref 执行 git checkout origin/main
   ```

---

## 三、两种跟随开发方案（每课按精力二选一，可自由混用）

```mermaid
flowchart LR
  S["打开当课独立手册\nlessons/lesson-XX.md"] --> P["Step 1~3\n切分支 · 配 .env · 对齐 DB"]
  P --> R["Step 4\n先读图解方案理解设计"]
  R --> M{"选择本课路径"}
  M -->|路径 A: 完整 SDD| A["/my-create-feature → PRD → Design\n→ Review → Test Plan → Implement"]
  M -->|路径 B: 复用 SDD| B["复制当课 SDD(隔离 IMPLEMENTATION.md)\n现状对齐 → /my-implement-code 分批实现"]
  A --> V["Step 6\n工程门禁 · 真实业务验收与调优 · 打 Tag"]
  B --> V
```

| 对比维度     | 路径 A：完整走 SDD 开发流程（深度实践）                                                                | 路径 B：复用当课 SDD 直接实现与调优（高效复现）                                                                                                                                                                                             |
| ------------ | ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **适合场景** | 时间充裕，想完整练习需求拆解、架构设计与方案评审                                                       | 想跳过整理上下文与重写 spec，把精力集中在**理解设计、代码把关、真实联调与效果调优**                                                                                                                                                         |
| **每课耗时** | 约 3～5 小时                                                                                           | 约 1.5～2.5 小时                                                                                                                                                                                                                            |
| **核心操作** | 只参考当课背景与 `PRD.md`，用 `/my-auto-feature` 或逐个阶段 Skill 走完立项到验收，做完后与老师方案对比 | 直接把 `../compass-ref/mai-specs/<目录>` 的 `BRIEF.md`、`spec/`、`design/`、`test/` 复制到当前分支，移除 `IMPLEMENTATION.md` 与 `review/code_review.md`、把 `Phase` 改为 `dev`，再用 `/my-implement-code` 分批落地与 `/my-review-code` 审查 |

> **不知道如何结合自身基础上手，或希望在审方案、看核心代码、故障注入与量化调优上做得更扎实？** 请优先查阅 [Compass 学员对照实战学习指南](./comparative-learning-guide.md)，内含 **4 套高留存对照学习法（兼容 AI-Native 与传统深耕双轨）**、`origin` + `upstream` + `git worktree` 完整协同命令及拿来即用的 AI Prompt 模板。

---

## 四、起点选择与跨 Tag 数据库对齐原则（3 条铁律）

由于远端仓库当前已发布 `v0.0.1`、`compass/L14-complete` 与 `lesson-23-checkpoint-20261122` ～ `lesson-35-checkpoint-20261213`（第 15～22 课中间缺少独立远端 Tag；第 29 / 30 课请统一使用最新修订版 `lesson-29-checkpoint-20261205` 与 `lesson-30-checkpoint-20261205`），学员主要有两种跟练节奏：

- **连贯演进流（推荐）**：基于 `compass/L14-complete` 切出个人分支 `my-practice`，按 `lesson-15` → `lesson-35` 逐课累加；每完成一课打个人标签 `my/LXX-done`。
- **单课直切流（适合时间有限或跳过卡点）**：第 24～35 课任意一课，均可直接基于**上一课的远端 checkpoint Tag** 新开分支起步（具体命令写在每课独立手册的 Step 1～3）。

切换 Tag 时，数据库结构对齐遵守以下 **3 条铁律**：

1. **每个 Tag 自带精确匹配的迁移与 SQL**：检出任意 Tag 后，该版本的迁移源、完整建库 SQL（`bootstrap.sql`）与任意区间增量 SQL（`upgrades/<from>__<to>.sql`）都在当前目录中，统一通过 `pnpm db:provision` + `pnpm db:migrate`（或 `pnpm db:apply-sql`）执行，不要用 `psql` 绕过受管校验手改表结构。
2. **零售业务库只需准备一次**：111,055 单合成零售数据（无论是 `compass-retail.sql.gz` 导入的扁平 `compass_retail`，还是第 15 课用 `pnpm data:seed publish` 发布的带 `core` + RLS + `*_a_east` 受限库）从 `v0.0.1` 到第 31 课结构未变，切 Tag 时切勿随意 `docker compose down -v` 把数据卷删掉。
3. **高版本回切低版本、或个人魔改分支对齐官方 Tag 时，使用「按 Tag 独立分库」**：Compass 从 L14 起原生支持带后缀的库名（`compass_web_<suffix>`、`compass_agent_<suffix>` 与 L31 起新增的 `compass_mcp_gateway_<suffix>`，例如 `_l14`、`_l27`、`_l31`）。在 `.env` 给业务/迁移/调度连接加上后缀（`PROVISION_DATABASE_URL` 保持 `/compass` 不变，L19+ 可把 `COMPASS_REDIS_URL` 换到 `/1`），一套本地 PostgreSQL 容器即可无损并行托管多个 Tag 的独立库。

---

## 五、第 15～35 课独立跟随手册索引

> 点击任意课次，即可进入该课**唯一且完整**的按步操作手册（含起点分支、增量 `.env`、数据库迁移与 SQL、SDD 规格复制、实施拆分与业务验收）。

### 第五篇：Agent 核心与运行系统（第 15～20 课）

| 课次    | 独立跟随手册                                                         | 本课核心能力                                                                  | 起步基线               | 关联专项 Feature / 备注                                            |
| ------- | -------------------------------------------------------------------- | ----------------------------------------------------------------------------- | ---------------------- | ------------------------------------------------------------------ |
| **L15** | [第 15 课｜搭建 Agent 执行内核](./lessons/lesson-15.md)              | 同步 ReAct 循环、SSE 进度流、Retail 只读查询、CSV 产物与在途终止              | `compass/L14-complete` | 建议顺带完成 `982-managed-data-connections`                        |
| **L16** | [第 16 课｜受控自主执行（Plan-and-Execute）](./lessons/lesson-16.md) | Todo 计划面板、通用 `database_query`、轮次/时限/Token 硬预算                  | 个人 `my/L15-done`     | —                                                                  |
| **L17** | [第 17 课｜混合编排（Workflow + Agent）](./lessons/lesson-17.md)     | QuickJS Workflow Runner、动态工作流保存复用、独立 SubAgent                    | 个人 `my/L16-done`     | 合并参考 `977-dynamic-workflow-subagent`                           |
| **L18** | [第 18 课｜统一工具执行、MCP 与 Sandbox](./lessons/lesson-18.md)     | 统一 Tool Executor、个人 MCP、OpenSandbox + NFS 隔离 Python、串并行批次       | 个人 `my/L17-done`     | 架构参考 `979-tool-catalog`、`978-showcase-isolation`              |
| **L19** | [第 19 课｜持久运行、Checkpoint 与 HITL](./lessons/lesson-19.md)     | Session/Run 全量持久化、PostgreSQL Outbox + Redis Streams、刷新恢复与人工审批 | 个人 `my/L18-done`     | 可选增强 `981-session-management`                                  |
| **L20** | [第 20 课｜异步调度、多副本接管与资源治理](./lessons/lesson-20.md)   | 多副本持久队列与租约接管、同镜像 Scheduler 定时任务、升级 `pnpm start`        | 个人 `my/L19-done`     | 架构参考 `980-generic-agent-runtime`、`976-runtime-model-metadata` |

### 第六篇：Context、语义与证据（第 21～26 课）

| 课次    | 独立跟随手册                                                                 | 本课核心能力                                                                 | 起步基线（连贯 / 直切）                                            | 关联专项 Feature / 备注               |
| ------- | ---------------------------------------------------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------ | ------------------------------------- |
| **L21** | [第 21 课｜系统提示词与 Context Runtime / PromptOps](./lessons/lesson-21.md) | 四类经营任务上下文动态装配、Web PromptOps 资产管理与快照 `S001` 发布         | 个人 `my/L20-done`                                                 | 首次启动必做 PromptOps 导入发布       |
| **L22** | [第 22 课｜企业经营语义治理](./lessons/lesson-22.md)                         | 指标口径维护、双人审批发布、同名指标澄清取数与开放分析沉淀草稿               | 个人 `my/L21-done`                                                 | 必装 `retail-semantics` v1→v3 教学包  |
| **L23** | [第 23 课｜Agentic Search 与企业知识库](./lessons/lesson-23.md)              | pgvector 企业知识库混合检索、跨业务域自主补查与循证交付                      | 个人 `my/L22-done`（完成后有远端 `lesson-23-checkpoint-20261122`） | 需 `pgvector` 与可选 OpenAI Embedding |
| **L24** | [第 24 课｜动态上下文选择与压缩](./lessons/lesson-24.md)                     | 大工具结果外置按需回读、按当前问题选历史、高水位摘要压缩                     | 个人 `my/L23-done` 或直切 `lesson-23-checkpoint-20261122`          | 依赖模型上下文窗口元数据（`976`）     |
| **L25** | [第 25 课｜长任务上下文治理](./lessons/lesson-25.md)                         | Goal 目标账本、跨轮自动续接、并发 Child Run 交接与轨迹抽屉下钻               | 个人 `my/L24-done` 或直切 `lesson-24-checkpoint-20261123`          | 含独立提示词方案 `PROMPT_DESIGN.md`   |
| **L26** | [第 26 课｜ContextOps 与上下文安全体系](./lessons/lesson-26.md)              | 复用 Langfuse 底座、在线安全拦截 PEP、只读 ContextOps MCP、加密快照与 Replay | 个人 `my/L25-done` 或直切 `lesson-25-checkpoint-20261125`          | 推荐 `pnpm start --langfuse` 启动     |

### 第七篇：工具治理、插件生态与场景 Skill（第 27～31 课）

| 课次    | 独立跟随手册                                                                         | 本课核心能力                                                                                     | 起步基线（连贯 / 直切）                                   | 关联专项 Feature / 备注                                                  |
| ------- | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------ | --------------------------------------------------------- | ------------------------------------------------------------------------ |
| **L27** | [第 27 课｜内建工具体系诊断与场景化动态组装](./lessons/lesson-27.md)                 | 20 工具极简单一原语 ACI、`ActionableToolError` 自愈、三通道组装与 20 题基准                      | 个人 `my/L26-done` 或直切 `lesson-26-checkpoint-20261126` | 同期合并重构 `968-intent-taxonomy-global-assembly`                       |
| **L28** | [第 28 课｜轻量插件市场、云端 MCP 与 Tool Search](./lessons/lesson-28.md)            | 点亮 Web 插件市场、云端/内网 Streamable HTTP MCP、双轨机审与 `tool_search`                       | 个人 `my/L27-done` 或直切 `lesson-27-checkpoint-20261128` | —                                                                        |
| **L29** | [第 29 课｜场景 Skill（上）：渐进式加载与归因调优](./lessons/lesson-29.md)           | Skill L1–L3 渐进加载、PromptOps/NAS 不可变代次挂载、四维触发与 12 题归因调优                     | 个人 `my/L28-done` 或直切 `lesson-28-checkpoint-20261129` | 含 `SKILL_SOP_AND_TUNING.md`；最新检查点 `lesson-29-checkpoint-20261205` |
| **L30** | [第 30 课｜场景 Skill（下）：脚本协同、文件自进化与高管看板](./lessons/lesson-30.md) | 点亮 Web 看板与报告空间、`DashboardSpec` 引擎、只读 `scripts/` 硬校验与 `learned/` 受控自进化    | 个人 `my/L29-done` 或直切 `lesson-29-checkpoint-20261205` | 最新检查点 `lesson-30-checkpoint-20261205`                               |
| **L31** | [第 31 课｜企业级 MCP 工具网关、默认数据场景接入与 MCP App](./lessons/lesson-31.md)  | 独立 `apps/mcp-gateway`（RBAC/ABAC/凭据代理/防投毒/L3 HITL/审计）、三套数据 MCP 与 Chat MCP Apps | 个人 `my/L30-done` 或直切 `lesson-30-checkpoint-20261205` | 最新远端检查点 `lesson-31-checkpoint-20261206`                           |

### 第八篇：记忆系统（第 32 课起）

| 课次    | 独立跟随手册                                                      | 本课核心能力                                      | 起步基线（连贯 / 直切）                               | 参考检查点                         |
| ------- | ----------------------------------------------------------------- | ------------------------------------------------- | ----------------------------------------------------- | ---------------------------------- |
| **L32** | [第 32 课｜Memory 分层架构与独立服务边界](./lessons/lesson-32.md) | 跨会话保存、召回与遗忘，个人与工作区记忆隔离      | 个人 `my/L31-done` 或 `lesson-31-checkpoint-20261206` | `lesson-32-checkpoint-20261209-r2` |
| **L33** | [第 33 课｜分层记忆抽取与存储架构](./lessons/lesson-33.md)        | 显式保存、后台提炼、版本替代与撤销                | `lesson-32-checkpoint-20261209-r2`                    | `lesson-33-checkpoint-20261210`    |
| **L34** | [第 34 课｜多源记忆的自适应检索与应用](./lessons/lesson-34.md)    | 路径 A 收敛、极简双只读工具、三路 RRF 与 A/B 评测 | `lesson-33-checkpoint-20261210`                       | `lesson-34-checkpoint-20261211`    |
| **L35** | [第 35 课｜MemoryOps](./lessons/lesson-35.md)                     | 六环节观测、两处 JEV 判别、三组评测、演化与遗忘   | `lesson-34-checkpoint-20261211`                       | `lesson-35-checkpoint-20261213`    |
