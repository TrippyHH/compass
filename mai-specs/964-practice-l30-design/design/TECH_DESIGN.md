# 第 30 课｜DataAgent 场景 Skill（下）：脚本协同、文件自进化与高管看板报告构建 技术方案

> Feature：966 | 有效需求来源：[spec/PRD.md](../spec/PRD.md) | Profile：standard | 模板：`mai-specs/_templates/TECH_DESIGN.tmpl.md` | 代码基线：第 29 课（`0023` + NAS `/mnt/skills:ro`） | 状态：已收敛（精简门禁 + NAS 挂载 + 双形态预计算版）

> Compass 项目规则：[数据所有权与 SQL 迁移管理规范](../../../docs/database-migrations.md) · [Agent 局部规则](../../../apps/agent/AGENTS.md) · [Web UI 样式规范](../../../docs/ui-style-guide.md)

## 1. 方案概述

### 1.1 设计目标和设计原则

1. **优先保障任务流畅性与成功率（最小必要控制）**：只保留真正防破坏的底线控制（只读隔离、致命格式阻断、租户与数据权限隔离、版本历史与一键回滚）；将非致命校验降级为可预览、可自主发布的 Warning，不因繁琐格式门禁卡死正常交付。
2. **复用第 29 课 NAS 只读挂载（零镜像重建）**：Skill 脚本与只读模板直接随 Skill 包经第 29 课 Ganesha NFSv4 只读导出挂载至沙箱 `/mnt/skills:ro`，天然满足 OS 级只读防篡改，支持热发布更新，无需重打 Sandbox 镜像。
3. **每日 T-1 增量预计算 + 双形态物化存储（零打源库）**：定时任务把重计算分散到每天，结果落盘至应用侧预计算表；日常打开看板、查看 90 天/365 天趋势图与按多维度自由过滤均直接查预计算表毫秒级响应，不打源业务库，同时避免单行 `snapshot_json` 的 TOAST 膨胀。
4. **机制与场景单向解耦（依赖反转）**：通用平台机制层（`run_skill_script`、预计算查询引擎、轻量文件自进化管道、前端受控渲染容器）零硬编码具体 Skill 名或零售指标；业务场景通过声明式 `skill.yaml` 与静态注册表向上插拔。
5. **最小化改动与全链路可观测**：零新增数据库实例、零 `web/main` 迁移、零权限目录升级；复用 `observability/observer.py`、`privacy.py` 与 `SchedulerRunner`，保持单一扁平工具原语 `run_skill_script` 保护 Prefix Cache。

**明确复用的现有能力**：
- 第 18 课 `SandboxBackend`（[shared.py](../../../apps/agent/src/compass_agent/tools/sandbox/shared.py)）与 `SharedAllocations`（[shared_allocations.py](../../../apps/agent/src/compass_agent/tools/sandbox/shared_allocations.py)）
- 第 20 课 `SchedulerRunner`（[runner.py](../../../apps/agent/src/compass_agent/scheduler/runner.py)）与 `schedule_write` 审批流
- 第 22 课受治理指标查询 `query_metric` 与语义权限清单
- 第 26 课 `observability/`、`privacy.py` 与 `execution_trace.py`
- 第 29 课 `SkillRegistry`、`load_skill` 三级渐进加载、以及 Ganesha NFSv4 `/exports/skills` → Sandbox `/mnt/skills:ro` 只读挂载（[ganesha.py](../../../deploy/sandbox/ganesha.py)、[client.py](../../../apps/agent/src/compass_agent/tools/sandbox/client.py)）

### 1.2 整体架构

本架构严格遵守**单向依赖（L2 场景定制层 → L1 通用平台机制层）**，并将看板展示/过滤与底层源库解耦：

```mermaid
flowchart TB
    subgraph L2["L2 场景定制层（Scene-Specific · 业务独立演进）"]
        WebPages["apps/web 业务页\n看板（总览/渠道/库存）/ 报告空间"]
        SkillPkg["Skill 包：executive_dashboard_and_report\nskill.yaml + SKILL.md + assets/ + scripts/*.py\n（经第 29 课同步至 NAS /mnt/skills:ro）"]
        BizAdapters["场景适配静态注册\nDashboardDraftHandler + 零售指标字典"]
    end

    subgraph L1["L1 通用平台机制层（Scene-Agnostic · 稳定复用底座）"]
        WebEngine["apps/web 通用底座\nBFF 权限复核 + CardRendererRegistry (ECharts SVG)\n+ 全局时间/维度筛选器"]
        ScriptRT["Skill 脚本运行时\nrun_skill_script 单原语（白名单文件名）\n+ 复用 /mnt/skills:ro 热沙箱执行\n+ 分级校验（致命阻断 / 非致命 Warning）"]
        QueryEng["预计算查询与定时引擎\nPOST /dashboards/{id}/query（零打源库）\n+ 复用 SchedulerRunner（每日 T-1 增量 / 模式B复盘）"]
        EvoEngine["轻量文件自进化引擎\nL0 只读内核 × L1 learned/ 隔离\n+ SKIP LOCKED 持久队列 + Advisory Lock\n+ 格式/长度/越权轻量校验 + 一键回滚"]
    end

    subgraph PG["agent/main (PostgreSQL 17 · 0024)"]
        T1["dashboard_asset\n（布局 spec + 绑定 bindings）"]
        T2["dashboard_dataset_point\n（timeseries_cube 按日×维度增量表）"]
        T3["dashboard_dataset_snapshot\n（snapshot_table 最新截面/异构宽表）"]
        T4["report_asset\n（复盘报告资产）"]
        T5["skill_learned_version\n（L1 进化不可变版本库）"]
        T6["skill_evolution_job\n（异步进化持久队列）"]
    end

    WebPages --> WebEngine
    SkillPkg -->|"NAS /mnt/skills:ro + skill.yaml"| ScriptRT
    BizAdapters -->|"静态注册"| ScriptRT
    WebEngine -->|"查询/筛选/发布"| QueryEng
    WebEngine -->|"对话构建"| ScriptRT
    ScriptRT --> T1
    ScriptRT --> T2
    ScriptRT --> T3
    ScriptRT --> T4
    ScriptRT -->|"Run 终态写信号"| T6
    QueryEng -->|"读写预计算结果（零打源库）"| T2
    QueryEng -->|"读写最新截面"| T3
    QueryEng --> T1
    EvoEngine --> T6
    EvoEngine -->|"原子提交/回滚"| T5
    ScriptRT -->|"按清单加载 active learned/"| T5
```

### 1.3 关键选型决策索引

| 决策 | 最终方案与理由 | 取舍说明 |
|---|---|---|
| D-01 脚本走 NAS 只读挂载 | 直接复用第 29 课 Ganesha NFSv4 `/exports/skills`（`RO`）→ OpenSandbox `/mnt/skills`（`readOnly=True`），按不可变代次目录 `/mnt/skills/builtin/g{id}_{digest12}/<slug>/scripts/` 直接读取执行。 | OS 级只读天然防篡改，改脚本零重建 Sandbox 镜像；去掉镜像打入与 `manifest.sha256` 双哈希维护。 |
| D-02 双形态预计算存储（零打源库） | 去掉易膨胀的 `dashboard_asset.snapshot_json`，拆分为 **`dashboard_dataset_point`**（`timeseries_cube` 按日×维度增量表，存可加原子量）与 **`dashboard_dataset_snapshot`**（`snapshot_table` 最新截面/排行榜/留存/漏斗异构表），同一看板自由混用。 | 每日定时任务只需 T-1 增量算 1 天，支持 90~365 天趋势图与多维度毫秒级过滤且不打源库，彻底消除 PG TOAST 膨胀。 |
| D-03 分级校验与极简发布 | 校验拆分为 **Blocking（仅 JSON 不可渲染 / 空看板 / 明显恒等式错算）** 与 **Warning（双轴建议、文数对照、配方偏好）**；最多自修 1–2 轮，存在 Warning 仍允许用户预览后自主发布；发布仅校验 `draft_id` 归属与权限。 | 去掉强制 `[[ref:...]]` 语法阻断与宿主 SHA-256 回执签名，优先保障分析任务流畅度与一次交付成功率。 |
| D-04 极简两步文件自进化 | 保留 L0 只读内核 × L1 工作区 `learned/` 隔离 + `SKIP LOCKED` 持久队列 + `pg_advisory_xact_lock` 串行提交 + 完整版本历史与一键回滚；写入前仅做 **格式合法性 + 宽裕长度上限（≤ 3000 Token）+ 最小防越权过滤**。 | 去掉 Gate 3 进程内微回归、自动熔断 `degraded` 与日配额硬限制；用低成本事后一键回滚替代事前重审批。 |
| D-05 宽裕容量兜底与防误杀刷新 | 沙箱脚本通道设宽裕防 OOM 上限（输入 `≤ 2 MiB`、输出 `≤ 1 MiB`），明细超长自动截断提示；定时刷新失败保留旧数据并标 `refresh_failed`，不自动永久禁用计划，单卡异常不连坐整板。 | 避免 128/256 KiB、500 点等严苛阈值误杀正常看板，兼顾系统稳态与用户体验。 |
| D-06 单一原语与双模式调度 | 收口单一扁平工具 `run_skill_script` 保护 Prefix Cache；复用既有 `SchedulerRunner` 支持 **模式 A（`asset_refresh` 每日 T-1 增量预计算，零 LLM 成本，默认）** 与 **模式 B（`agent_run` 定时生成复盘报告）**。 | 零新建调度基础设施，既有 `agent_schedule` 仅追加 3 个兼容列。 |

---

## 2. 详细设计方案

### 2.1 核心结构设计

#### 2.1.1 数据结构与迁移设计

- **数据库所有权**：全部归属 `agent/main`（PostgreSQL 17）；`web/main` **零迁移**。
- **迁移唯一源**：`apps/agent/migrations/versions/0024_dashboard_assets_and_skill_evolution.py`（`down_revision = "0023"`，`revision = "0024"`）。
- **受管 SQL 交付路径**：`apps/agent/db/main/sql/bootstrap.sql`、`apps/agent/db/main/sql/upgrades/0023__0024.sql`、`apps/agent/db/main/sql/manifest.json`（由 `pnpm db:sql -F agent` 生成、`pnpm db:sql:check -F agent` 核验）。
- **运行角色权限**：`compass_agent_runtime` 对新增表授予 `SELECT, INSERT, UPDATE`（对预计算明细滚动清理和过期草稿清理表按需授予受限 `DELETE`，禁止 DDL）。
- **跨 App 逻辑引用**：`tenant_id`、`workspace_id`、`created_by_user_id`、`source_run_id` 均为逻辑 UUID，无跨库外键。

**核心 6 张表结构设计（各司其职，零大字段膨胀）**：

1. **`dashboard_asset`（看板定义表，几乎不变）**
   - 作用域与状态：`id UUID PK`、`tenant_id UUID NOT NULL`、`workspace_id UUID NOT NULL`、`category VARCHAR(32) NOT NULL`（`overview | channels | inventory | custom`）、`status VARCHAR(16) NOT NULL`（`draft | published | archived`）、`title VARCHAR(160) NOT NULL`
   - 声明式定义：
     - `spec_json JSONB NOT NULL` + `spec_revision INTEGER NOT NULL DEFAULT 1`：12 列栅格布局、卡片类型/版本、**全局筛选器声明**（`date_range`、`region`、`channel`、`category` 等）与 `dataset_id` 引用。
     - `bindings_json JSONB NOT NULL` + `query_revision INTEGER NOT NULL DEFAULT 1`：声明每个 `dataset_id` 的数据形态（`timeseries_cube | snapshot_table`）、保留天数（默认 `90`，可配至 `365`）、取数计划（`metric_query` 或参数化只读 `sql_query`）与比率公式定义（如 `gross_margin = SUM(gross_profit) / SUM(gmv)`）。
     - `summary_json JSONB NOT NULL`：列表页顶栏 KPI 摘要（专供列表投影，体积 `< 4 KiB`）。
   - 状态与血缘：`refresh_health VARCHAR(24) NOT NULL DEFAULT 'healthy'`（`healthy | partial_failed | refresh_failed`）、`validation_warnings_json JSONB`（非致命提示）、`source_session_id UUID NOT NULL`、`source_run_id UUID NOT NULL`、`skill_name VARCHAR(64) NOT NULL`、`skill_version VARCHAR(32) NOT NULL`、`learned_version_id UUID`、`created_by_user_id UUID NOT NULL`、`published_at TIMESTAMPTZ`、`refreshed_at TIMESTAMPTZ`、`expires_at TIMESTAMPTZ`（草稿默认 7 天过期清理）、`created_at TIMESTAMPTZ NOT NULL`、`updated_at TIMESTAMPTZ NOT NULL`
   - 索引：`idx_dashboard_asset_scope_cat (tenant_id, workspace_id, category, status, published_at DESC)`

2. **`dashboard_dataset_point`（形态 A：`timeseries_cube` 按日×维度增量预计算表）**
   - 字段：`id BIGSERIAL PK`、`dashboard_id UUID NOT NULL REFERENCES dashboard_asset(id) ON DELETE CASCADE`、`dataset_id VARCHAR(64) NOT NULL`、`stat_date DATE NOT NULL`、`dims_json JSONB NOT NULL DEFAULT '{}'`（维度键值，如 `{"region":"华东","channel":"抖音"}`）、`dims_hash CHAR(32) NOT NULL`、`metrics_json JSONB NOT NULL`（当日可加原子度量，如 `{"gmv":125000,"gross_profit":41200,"orders":820}`）、`updated_at TIMESTAMPTZ NOT NULL`
   - 唯一约束：`uq_dashboard_point_key (dashboard_id, dataset_id, stat_date, dims_hash)`（支持每日 T-1 幂等 `UPSERT`）
   - 查询索引：`idx_dashboard_point_range (dashboard_id, dataset_id, stat_date DESC)`、`idx_dashboard_point_dims_gin USING GIN (dims_json jsonb_path_ops)`（支撑任意多维度组合毫秒级过滤，零打源库）

3. **`dashboard_dataset_snapshot`（形态 B：`snapshot_table` 最新截面/异构宽表）**
   - 字段：`id UUID PK`、`dashboard_id UUID NOT NULL REFERENCES dashboard_asset(id) ON DELETE CASCADE`、`dataset_id VARCHAR(64) NOT NULL`、`as_of_date DATE NOT NULL`、`schema_json JSONB NOT NULL`（列定义与类型）、`rows_json JSONB NOT NULL`（最新截面结构化行集，支撑库存现状、TOP-N 排行榜、Cohort 留存矩阵、漏斗与去重 UV/分位数等异构结果）、`row_count INTEGER NOT NULL`、`updated_at TIMESTAMPTZ NOT NULL`
   - 唯一约束：`uq_dashboard_snapshot_key (dashboard_id, dataset_id, as_of_date)`（默认保留最新 1~N 期，每日覆盖刷新零膨胀）

4. **`report_asset`（深度复盘报告资产）**
   - 字段：`id UUID PK`、`tenant_id UUID NOT NULL`、`workspace_id UUID NOT NULL`、`dashboard_id UUID REFERENCES dashboard_asset(id)`、`status VARCHAR(16) NOT NULL`、`title VARCHAR(160) NOT NULL`、`excerpt VARCHAR(300) NOT NULL`、`markdown_body TEXT NOT NULL`、`source_session_id UUID NOT NULL`、`source_run_id UUID NOT NULL`、`learned_version_id UUID`、`created_by_user_id UUID NOT NULL`、`published_at TIMESTAMPTZ`、`created_at TIMESTAMPTZ NOT NULL`、`updated_at TIMESTAMPTZ NOT NULL`
   - 索引：`idx_report_asset_scope (tenant_id, workspace_id, status, published_at DESC)`

5. **`skill_learned_version`（工作区 L1 进化文件不可变版本库）**
   - 字段：`id UUID PK`、`tenant_id UUID NOT NULL`、`workspace_id UUID NOT NULL`、`skill_name VARCHAR(64) NOT NULL`、`file_key VARCHAR(64) NOT NULL`（如 `dashboard_recipes.json`、`chart_and_narrative_rules.md`、`data_pitfalls.md`）、`version_no INTEGER NOT NULL`、`parent_version_id UUID`、`is_active BOOLEAN NOT NULL DEFAULT FALSE`、`content TEXT NOT NULL`、`content_sha256 CHAR(64) NOT NULL`、`token_count INTEGER NOT NULL`、`diff_unified TEXT NOT NULL`、`signal_source VARCHAR(24) NOT NULL`（`user_revision | script_self_heal | admin_edit | admin_rollback`）、`source_run_id UUID`、`actor_user_id UUID`、`created_at TIMESTAMPTZ NOT NULL`
   - 约束：`uq_skill_learned_ver (tenant_id, workspace_id, skill_name, file_key, version_no)`、部分唯一索引 `uq_skill_learned_active (tenant_id, workspace_id, skill_name, file_key) WHERE is_active = TRUE`

6. **`skill_evolution_job`（异步自进化持久队列）**
   - 字段：`id UUID PK`、`tenant_id UUID NOT NULL`、`workspace_id UUID NOT NULL`、`skill_name VARCHAR(64) NOT NULL`、`source_run_id UUID NOT NULL`、`source_trace_id VARCHAR(64)`、`signal_source VARCHAR(24) NOT NULL`、`signal_hash CHAR(64) NOT NULL`、`payload_json JSONB NOT NULL`（经 `privacy.py` 脱敏）、`status VARCHAR(16) NOT NULL`（`queued | running | succeeded | skipped | failed`）、`attempts INTEGER NOT NULL DEFAULT 0`、`lease_owner VARCHAR(64)`、`lease_until TIMESTAMPTZ`、`last_error TEXT`、`created_at TIMESTAMPTZ NOT NULL`、`updated_at TIMESTAMPTZ NOT NULL`
   - 约束：`uq_skill_evo_job_dedup (tenant_id, workspace_id, skill_name, source_run_id, signal_hash)`

7. **既有调度表兼容扩展（复用第 20 课 `SchedulerRunner`）**
   - `agent_schedule` 追加：`target_kind VARCHAR(24) NOT NULL DEFAULT 'agent_run'`（`agent_run | asset_refresh`）、`target_asset_kind VARCHAR(32)`、`target_asset_id UUID`。
   - `agent_schedule_trigger` 追加：`asset_refresh_id UUID`（唯一索引），兼容放宽提交态约束。

#### 2.1.2 核心数据流设计

**主链路 1：对话构建（首次回填）→ NAS 只读脚本编译与分级校验 → 预览与一键发布**

```mermaid
sequenceDiagram
    participant U as 用户(Web)
    participant BFF as Web BFF
    participant RT as Agent Runtime
    participant SB as OpenSandbox (/mnt/skills:ro)
    participant DB as agent/main

    U->>BFF: 请求构建高管看板与复盘报告
    BFF->>RT: 创建 Run（带当前成员授权清单）
    RT->>DB: 读取 L0 内核 + 工作区 active learned/
    RT->>RT: 批量调用 query_metric / database_query 获取历史区间数据（如近 90 天）
    loop 最多 1 次编译 + 1~2 轮自修（仅致命错阻断）
        RT->>SB: run_skill_script(build_dashboard_bundle.py) 直接读取 /mnt/skills:ro
        SB-->>RT: spec_json + bindings_json + 双形态预计算数据(points / snapshots)
        RT->>RT: 撰写复盘报告
        RT->>SB: run_skill_script(validate_dashboard_and_report.py)
        SB-->>RT: blocking 错误列表 + 非致命 warnings 列表
    end
    RT->>DB: 写入 draft 态 dashboard_asset + 批量写入 point / snapshot + report_asset
    RT-->>U: SSE 输出看板预览卡（含 warnings 提示与“发布看板”按钮）
    U->>BFF: 点击发布（可选勾选每日 T-1 定时增量预计算）
    BFF->>DB: 校验归属与权限后原子置 published（按需创建 agent_schedule）
    BFF-->>U: 跳转并点亮「看板」与「报告空间」
```

**主链路 2：每日 T-1 增量预计算 & 看板 90 天+ 多维过滤查询（零打源库）**
1. **每日定时增量（模式 A，零 LLM 成本）**：`SchedulerRunner` 到点投递 `POST /internal/v1/assets/dashboard/{id}/refresh`。
   - 对 `timeseries_cube` 数据集：**只查询昨天（T-1）1 天**的源库聚合数据 → 经 NAS 沙箱脚本计算衍生原子量 → 按 `(dashboard_id, dataset_id, stat_date, dims_hash)` 幂等 `UPSERT` 进 `dashboard_dataset_point`，并清理超出 `retention_days`（如 90/365 天）的过期日期行。
   - 对 `snapshot_table` 数据集：重算最新一天截面并覆盖写入 `dashboard_dataset_snapshot`。
   - 若某数据集刷新失败，保留已有历史数据并标 `partial_failed` / `refresh_failed` 提示维护者，**不自动禁用定时计划**。
2. **日常展示与任意维度过滤（零打源库）**：
   - 用户打开看板或切换 `date_range`（7天/30天/90天/自定义）与维度筛选（`region`、`channel`、`category` 等），前端调用 `POST /internal/v1/dashboards/{id}/query`。
   - 服务端直接对 `dashboard_dataset_point` 执行 `WHERE stat_date BETWEEN ... AND dims_json @> ... GROUP BY stat_date` 并按 `bindings_json` 公式计算比率（如 `SUM(gross_profit) / SUM(gmv)`），或对 `dashboard_dataset_snapshot` 按筛选条件过滤排序，**完全不访问源业务库**。
3. **手动点“刷新今日”**：仅重算当天（T+0）或用户选定日期区间并 `UPSERT` 回预计算表，立刻生效。

**主链路 3：极简异步文件自进化（不阻塞主响应）**
1. Run 终态（用户提出规则修订或脚本报错自愈后）`< 5 ms` 写入一行 `skill_evolution_job`（按 `signal_hash` 幂等去重）。
2. 后台 Worker 通过 `FOR UPDATE SKIP LOCKED` 领取任务 → 提炼增量规则 → **轻量两步校验**（① JSON/Markdown 格式合法 + 长度 `≤ 3000 Token` + 最小防越权关键词检查；② 与现有 `learned/` 合并去重）→ 获取 `pg_advisory_xact_lock` 原子提交新版本并生成 unified Diff。
3. 新会话立即生效；若管理员发现某次进化不符合预期，在历史记录中**一键回滚**至任意旧版本。

#### 2.1.3 接口设计

**1. 模型可见工具原语（登记至 `tools/catalog.py`）**
- **`run_skill_script`**：单一扁平原语（保持 `tools[]` 恒定前缀），参数：
  - `skill_name` (`string`, required)：已激活的 Skill 标识。
  - `script_name` (`string`, required)：`skill.yaml` 白名单内脚本文件名（仅允许单段文件名，防路径穿越）。
  - `source_query_ids` (`array[string]`, optional)：当前 Run 已授权的查询结果句柄列表。
  - `params_json` (`string`, required)：序列化 JSON 参数对象。
- **`schedule_write`（兼容扩展）**：追加可选 `targetAssetId` 与 `refreshMode`（`data_only | agentic_report`，默认 `data_only`）。

**2. Agent 内部 HTTP API（同步至 `contracts/` 与 Web）**

| 方法与路径 | 职责 | 权限与约束 |
|---|---|---|
| `POST /internal/v1/dashboards/publish` | 将草稿发布至「看板」与「报告空间」，可选创建定时计划 | 需 `module.analysis + module.boards/reports`；按 `draft_id` 校验归属并幂等 |
| `GET /internal/v1/dashboards` | 按 `category` 查询看板摘要列表（仅返 `summary_json`） | 需 `module.boards` |
| `GET /internal/v1/dashboards/{id}` | 获取看板结构 `spec_json`、筛选器定义、关联 `report_id` 与默认视角数据 | 需 `module.boards`；校验租户/工作区归属 |
| `POST /internal/v1/dashboards/{id}/query` | **核心查询接口**：按前端 `date_range` 与多维度 `filters` 查 `point` / `snapshot` 预计算表 | 需 `module.boards`；**完全不打源业务库**，毫秒级返回各卡片聚合结果 |
| `POST /internal/v1/dashboards/{id}/refresh` | 手动补算当天（T+0）或指定区间并 `UPSERT` 回预计算表 | 需 `module.analysis + module.boards`；单数据集失败不覆盖已有历史 |
| `POST /internal/v1/assets/{asset_kind}/{asset_id}/refresh` | `SchedulerRunner` 投递每日 T-1 增量预计算的通用入口 | 仅限内部服务令牌；按 `trigger_id` 幂等 |
| `GET /internal/v1/reports` & `GET /internal/v1/reports/{id}` | 「报告空间」统一检索（`all\|reports\|charts\|data`）与报告全文 | 需 `module.reports` |
| `GET /internal/v1/skills/{name}/scripts` & `GET\|PUT\|POST .../learned` | 查看只读脚本源码、工作区 `learned/` 版本历史/Diff、人工修订与一键回滚 | 读需 `module.plugins`；写与回滚仅限租户/平台管理员 |

### 2.2 配置变更

复用 `apps/agent/src/compass_agent/settings.py`，仅新增 4 项宽裕防 OOM 与默认保留期配置：

| 配置项 | 用途 | 默认值 |
|---|---|---|
| `COMPASS_SKILL_SCRIPT_INPUT_MAX_BYTES` | 沙箱脚本通道防 OOM 输入上限 | `2097152`（2 MiB） |
| `COMPASS_SKILL_SCRIPT_RESULT_MAX_BYTES` | 沙箱脚本通道防 OOM 输出上限 | `1048576`（1 MiB） |
| `COMPASS_DASHBOARD_DEFAULT_RETENTION_DAYS` | `timeseries_cube` 默认历史保留天数 | `90`（可按看板配至 `365`） |
| `COMPASS_SKILL_LEARNED_MAX_TOKENS` | 单份 `learned/` 文件防上下文膨胀上限 | `3000` |

### 2.3 分模块详细设计

#### 2.3.1 复用第 29 课 NAS 只读挂载与 `runner.py` 扩展
- **零镜像重建交付**：`executive_dashboard_and_report` 包内的 `scripts/*.py` 与 `assets/` 直接随第 29 课 PromptOps 代次物化同步到 `/exports/skills/builtin/g{id}_{digest12}/executive_dashboard_and_report/`，容器内通过既有 `/mnt/skills:ro` 直接访问。
- **`runner.py` 受控脚本通道**：当收到 `--skill <slug> --generation <gen> --script <name>` 时，直接定位 `/mnt/skills/builtin/<gen>/<slug>/scripts/<name>`（校验路径解析后仍严格位于该只读目录下，防 `..` 穿越）并执行；未带 `--skill` 时完全保持既有 `python_analysis` 逻辑零变更。

#### 2.3.2 `executive_dashboard_and_report` Skill 包与分级校验
- **目录结构**：`skill.yaml`、`SKILL.md`（规划高层 `DashboardIntent` 与叙事，不强求手写 12 列坐标或特殊锚定语法）、`references/dashboard_patterns.md`、`assets/component-catalog.json`、`assets/templates/*.json`、`scripts/build_dashboard_bundle.py`、`scripts/validate_dashboard_and_report.py`。
- **双形态编译输出**：`build_dashboard_bundle.py` 将模型高层意图与授权数据编译为 `spec_json`（含全局筛选器）、`bindings_json`（声明各数据集为 `timeseries_cube` 或 `snapshot_table` 及比率公式）以及首批落盘的 `points` / `snapshots` 数据集。
- **分级校验器**（公共规则位于 `deploy/sandbox/lib/dashboard_validator_core.py`，脚本薄封装）：
  - **Blocking（阻断修复）**：JSON 结构非法 / 缺必填字段、全板空数据、明显的分项加总与总计恒等式错算；
  - **Warning（非阻断提示，不拦发布）**：同轴量纲跨度过大建议改双轴、逆向指标涨跌配色建议、报告正文与看板数字偏差提示、工作区偏好配方未完全命中。

#### 2.3.3 预计算查询引擎（`dashboards/query_service.py`）
- 收到 `POST /internal/v1/dashboards/{id}/query`（含 `date_range`、`filters`）后，按 `bindings_json` 并行读取对应卡片数据集：
  - **`timeseries_cube`**：查 `dashboard_dataset_point`，用 `stat_date BETWEEN :start AND :end` 与 `dims_json @> :filters` 过滤，按目标粒度（日/周/月）或维度分组 `SUM()` 聚合原子量，再在服务端按公式计算派生比率（如 `SUM(gross_profit) / SUM(gmv)`），保证任意维度过滤下比率 100% 精确。
  - **`snapshot_table`**：取最新 `as_of_date` 的 `dashboard_dataset_snapshot`，按 `filters` 在内存/SQL 过滤并排序返回（超长明细自动分页/截断提示，不报错）。

#### 2.3.4 Web「看板」与「报告空间」交互
- 点亮 `apps/web/src/lib/page-catalog.ts` 中的 7 个路由（`boards-overview`、`boards-channels`、`boards-inventory` 与 `reports-all`、`reports-documents`、`reports-charts`、`reports-data`）。
- 复用 `echarts/core` + `SVGRenderer` 与静态注册表 `CardRendererRegistry` 渲染 5 类标准卡片；看板顶栏内置**时间范围选择器（7天/30天/90天/自定义）**、**动态维度筛选器**与**“刷新今日”按钮**，切换筛选即刻调用 `/query` 毫秒级更新图表。
- 对话预览卡仅保留简洁的 Warning 折叠提示与单一“发布看板”按钮；发布弹窗支持可选勾选每日 T-1 定时增量预计算。

---

### 2.4 供评审的核心代码设计（拟议代码）

#### 片段 A：复用 NAS `/mnt/skills:ro` 的 `run_skill_script` 原语（零业务硬编码）
拟新增：`apps/agent/src/compass_agent/tools/builtin/run_skill_script/handler.py`

```python
import json
from pathlib import Path

async def execute_run_skill_script(args: dict, ctx) -> dict:
    skill_name, script_name = args["skill_name"], args["script_name"]
    script_spec = ctx.skill_registry.get_script_spec(skill_name, script_name)
    if script_spec is None or "/" in script_name or ".." in script_name:
        raise ActionableToolError(
            code="skill_script_not_allowed",
            category="permission",
            field="script_name",
            candidates=ctx.skill_registry.list_script_names(skill_name),
            next_action="仅调用当前已激活 Skill 清单白名单内的单段只读脚本名。",
        )

    datasets = ctx.resolve_authorized_sources(args.get("source_query_ids") or [])
    learned_payloads, learned_version_ids = await ctx.skill_learned_repo.load_active_files(
        ctx.tenant_id, ctx.workspace_id, skill_name, script_spec.inject_learned_files
    )

    # 直接指向第 29 课已同步的 NAS 只读代次目录 /mnt/skills/builtin/<gen>/<skill>/scripts/<script>
    sandbox_out = await ctx.sandbox_backend.execute_skill_script(
        skill_name=skill_name,
        generation_dir=ctx.skill_registry.current_generation_dir(skill_name),
        script_name=script_name,
        datasets=datasets,
        params=json.loads(args["params_json"]),
        learned_files=learned_payloads,
        context=ctx,
    )

    if script_spec.mode == "validate":
        blocking = [v for v in (sandbox_out.get("violations") or []) if v.get("severity") == "blocking"]
        warnings = [v for v in (sandbox_out.get("violations") or []) if v.get("severity") != "blocking"]
        if blocking:
            raise ActionableToolError(
                code="skill_validation_blocking",
                category="validation",
                field=blocking[0].get("target_id", "artifact"),
                candidates=[f"{v.get('target_id')}:{v.get('rule_code')}:{v.get('fix')}" for v in blocking[:8]],
                next_action="请修复致命结构或恒等式错误后重试。",
            )
        if script_spec.artifact_kind:
            handler = ctx.artifact_draft_registry.get(script_spec.artifact_kind)
            return await handler.save_draft(
                ctx=ctx, sandbox_out=sandbox_out, warnings=warnings, learned_version_ids=learned_version_ids
            )
    return sandbox_out
```

#### 片段 B：看板预计算查询服务（90 天+ 趋势与多维过滤，零打源库）
拟新增：`apps/agent/src/compass_agent/dashboards/query_service.py`

```python
from datetime import date
from sqlalchemy import text

async def query_timeseries_cube(
    db, *, dashboard_id, dataset_id: str, start_date: date, end_date: date,
    filters: dict[str, str], metric_keys: list[str], ratio_formulas: dict[str, tuple[str, str]],
) -> list[dict]:
    # 直接查 agent/main 预计算表，利用 (dashboard_id, dataset_id, stat_date) + GIN(dims_json) 索引，零打源库
    rows = await db.execute(
        text("""
            SELECT stat_date, metrics_json
            FROM dashboard_dataset_point
            WHERE dashboard_id = :did
              AND dataset_id = :ds
              AND stat_date BETWEEN :start_d AND :end_d
              AND dims_json @> CAST(:filters AS jsonb)
            ORDER BY stat_date ASC
        """),
        {"did": dashboard_id, "ds": dataset_id, "start_d": start_date, "end_d": end_date, "filters": json.dumps(filters)},
    )
    by_date: dict[date, dict[str, float]] = {}
    for stat_date, metrics in rows:
        bucket = by_date.setdefault(stat_date, {k: 0.0 for k in metric_keys})
        for k in metric_keys:
            bucket[k] += float(metrics.get(k, 0.0))

    # 汇总原子量后再计算派生比率，保证任意维度过滤下比率准确
    series = []
    for d in sorted(by_date):
        point = {"stat_date": d.isoformat(), **by_date[d]}
        for ratio_key, (num_k, den_k) in ratio_formulas.items():
            den = point.get(den_k, 0.0)
            point[ratio_key] = round(point.get(num_k, 0.0) / den, 6) if den else 0.0
        series.append(point)
    return series
```

#### 片段 C：每日 T-1 增量预计算（模式 A，零 LLM 成本）
拟新增：`apps/agent/src/compass_agent/dashboards/refresh_service.py`

```python
async def execute_incremental_dashboard_refresh(*, dashboard_id, owner_ctx, target_dates: list[date], deps) -> dict:
    asset = await deps.dashboard_repo.get_published(owner_ctx.tenant_id, owner_ctx.workspace_id, dashboard_id)
    succeeded, failed = [], []

    for ds_id, binding in asset.bindings_json["datasets"].items():
        try:
            kind = binding["kind"]  # "timeseries_cube" | "snapshot_table"
            if kind == "timeseries_cube":
                # 仅查询 T-1（或指定日期），分散计算压力
                raw = await deps.semantic_executor.query_binding(owner_ctx, binding, target_dates[0], target_dates[-1])
                points = await deps.sandbox_backend.run_dataset_compute(asset.skill_name, binding, raw, owner_ctx)
                await deps.dashboard_repo.upsert_dataset_points(dashboard_id, ds_id, points)
                retention = binding.get("retention_days", deps.settings.default_retention_days)
                await deps.dashboard_repo.prune_old_points(dashboard_id, ds_id, keep_days=retention)
            else:
                # snapshot_table：刷新最新一天截面（库存/排行/留存/漏斗等）
                raw = await deps.semantic_executor.query_binding(owner_ctx, binding, target_dates[-1], target_dates[-1])
                snap = await deps.sandbox_backend.run_dataset_compute(asset.skill_name, binding, raw, owner_ctx)
                await deps.dashboard_repo.upsert_dataset_snapshot(dashboard_id, ds_id, target_dates[-1], snap)
            succeeded.append(ds_id)
        except Exception as exc:
            # 单数据集失败不连坐整板，也不自动禁用定时计划
            failed.append({"dataset_id": ds_id, "error": str(exc)[:200]})

    health = "healthy" if not failed else ("partial_failed" if succeeded else "refresh_failed")
    await deps.dashboard_repo.mark_refresh_result(dashboard_id, health=health, refreshed_at=deps.clock.now_utc())
    return {"dashboard_id": str(dashboard_id), "health": health, "succeeded": succeeded, "failed": failed}
```

#### 片段 D：极简文件自进化提交（轻量校验 + 事务级串行 + 一键回滚）
拟新增：`apps/agent/src/compass_agent/skills/evolution_worker.py`

```python
def commit_learned_version_atomic(
    engine, *, tenant_id, workspace_id, skill_name: str, file_key: str,
    new_content: str, content_sha256: str, token_count: int,
    signal_source: str, source_run_id, actor_user_id,
):
    if token_count > 3000:
        raise ValueError("learned_file_exceeds_3000_tokens")
    validate_basic_syntax_and_safety(file_key, new_content)  # 仅查 JSON/MD 可解析与最小防越权关键词

    lock_key = f"skill-learned:{tenant_id}:{workspace_id}:{skill_name}:{file_key}"
    with Session(engine) as tx, tx.begin():
        tx.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": lock_key})
        current = fetch_active_version(tx, tenant_id, workspace_id, skill_name, file_key)
        if current and current.content_sha256 == content_sha256:
            return current.id
        if current:
            current.is_active = False
        created = SkillLearnedVersion(
            tenant_id=tenant_id, workspace_id=workspace_id, skill_name=skill_name, file_key=file_key,
            version_no=(current.version_no + 1) if current else 1,
            parent_version_id=current.id if current else None,
            is_active=True, content=new_content, content_sha256=content_sha256,
            token_count=token_count,
            diff_unified=build_unified_diff(current.content if current else "", new_content, file_key),
            signal_source=signal_source, source_run_id=source_run_id, actor_user_id=actor_user_id,
        )
        tx.add(created)
        tx.flush()
        return created.id
```

---

## 3. 风险评估与兼容性

| 风险 | 影响 | 缓解措施 |
|---|---|---|
| 看板首次回填 90 天多维度数据查询较慢 | 首次构建耗时增加 | 首次构建默认按天聚合（低基数维度），大区间分批查询并展示 SSE 进度；日常 T-1 仅算 1 天 |
| 高基数维度误配入 `timeseries_cube` 导致行数过多 | 预计算表体积增长 | 在 `SKILL.md` 明确高基数明细/榜单（如 SKU 级）归入 `snapshot_table`，按天立方体仅保留低/中基数分析维度 |
| `learned/` 自动写入了不够理想的规则 | 后续看板风格偏离预期 | 保留完整版本历史与 unified Diff，管理员通过 API 一键回滚至任意历史版本 |
| 存量 Run 与既有定时计划（`0023`）升级至 `0024` | 兼容性 | 完全向后兼容：`agent_schedule.target_kind` 默认 `'agent_run'`，存量 `python_analysis` 与 `schedule_write` 零破坏；发布前 `pg_dump` 备份 `0023`，回退采用恢复独立新库切换连接，不做破坏性 `downgrade` |

---

## 4. 任务分解

| 任务 | 变更文件（新增/修改） | 交付物与验收要点 |
|---|---|---|
| T1：数据库迁移与 6 张核心表 | `apps/agent/migrations/versions/0024_*.py`、ORM 与仓储、`bootstrap.sql`、`0023__0024.sql`、`manifest.json` | `pnpm db:migrate -F agent`、`pnpm db:sql:check -F agent` 与 PG 17 空库/旧库/权限/恢复验收通过 |
| T2：复用 NAS `/mnt/skills:ro` 脚本通道 | 修改 `deploy/sandbox/runner.py`、`collector.py`、`tools/sandbox/shared.py`；新增 `deploy/sandbox/lib/dashboard_validator_core.py` | 沙箱直接读取 `/mnt/skills/builtin/<gen>/<slug>/scripts/` 执行，防路径穿越，输入 `≤2MiB` / 输出 `≤1MiB` |
| T3：看板 Skill 包与双形态编译/分级校验 | 新增 `apps/agent/src/compass_agent/skills/executive_dashboard_and_report/`（`skill.yaml`、`SKILL.md`、`assets/`、`scripts/`） | 编译输出 `timeseries_cube` + `snapshot_table`；致命错阻断、非致命给 Warning |
| T4：`run_skill_script`、预计算查询与 T-1 定时刷新 | 新增 `tools/builtin/run_skill_script/`、`dashboards/{query_service,refresh_service}.py`；更新 `catalog.py`、`schemas.py`、`scheduler/client.py`；执行 `pnpm contracts` | 90 天趋势 + 多维度过滤零打源库、比率原子量重算准确、T-1 增量 `UPSERT` 幂等、单数据集失败不连坐 |
| T5：轻量文件自进化与版本回滚 | 新增 `skills/{evolution_worker,overlay_loader}.py` 与 `/internal/v1/skills/{name}/learned` 接口 | 异步入队 `<5ms`、格式/3000T/防越权校验、串行提交与一键回滚 |
| T6：Web 看板与报告空间点亮 | 更新 `apps/web/src/lib/page-catalog.ts`；新增 `apps/web/src/features/{boards,reports}/` 与 `CardRendererRegistry` | 7 路由点亮、顶栏时间与维度筛选联动 `/query`、预览 Warning 与发布弹窗完整可用 |
