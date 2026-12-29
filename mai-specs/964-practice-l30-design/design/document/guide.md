## 1. 设计目标与工程原则

本方案面向第 30 课「DataAgent 场景 Skill（下）：脚本协同、文件自进化与高管看板报告构建」，在复用第 18、20、22、26、29 课既有底座的前提下，交付声明式看板资产引擎、NAS 只读脚本协同执行、双形态预计算查询与轻量工作区文件自进化能力，并点亮 Compass Web「看板」与「报告空间」。

方案遵循五项核心原则：

- **最小必要控制，保障交付流畅度**：只保留真正防破坏的底线控制（只读隔离、致命格式阻断、租户与权限隔离、版本历史与一键回滚）；将非致命校验降级为可预览、可自主发布的 Warning。
- **复用第 29 课 NAS 只读挂载（零镜像重建）**：Skill 脚本与只读模板随 Skill 包经 Ganesha NFSv4 只读导出挂载至沙箱 `/mnt/skills:ro`，满足 OS 级只读防篡改且支持热发布更新。
- **每日 T-1 增量预计算 + 双形态物化存储（零打源库）**：重计算分散到每日定时任务，结果落盘至应用侧预计算表；日常查看 90~365 天趋势图与多维度自由过滤均直接查预计算表毫秒级响应，不打源业务库，彻底避免单行 JSONB TOAST 膨胀。
- **机制与场景单向解耦（依赖反转）**：通用平台机制层（`run_skill_script`、预计算查询引擎、轻量文件自进化管道、前端受控渲染容器）零硬编码具体 Skill 名或零售指标；场景定制层通过声明式 `skill.yaml` 与静态注册表向上插拔。
- **最小化改动与全链路可观测**：`web/main` 零迁移、权限目录零升版；复用 `observability/observer.py`、`privacy.py` 与 `SchedulerRunner`，保持单一扁平工具原语 `run_skill_script` 保护 Prefix Cache。

## 2. 总体架构与关键决策

架构遵守**单向依赖（L2 场景定制层 → L1 通用平台机制层）**，并将看板展示/多维过滤与底层源业务库彻底解耦：

```mermaid 总体架构：NAS 只读挂载、双形态预计算与单向分层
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

### 关键选型决策

| 决策 | 最终方案与理由 | 取舍说明 |
| --- | --- | --- |
| D-01 脚本走 NAS 只读挂载 | 复用第 29 课 Ganesha NFSv4 `/exports/skills`（`RO`）→ OpenSandbox `/mnt/skills`（`readOnly=True`），按不可变代次目录直接读取执行 | OS 级只读天然防篡改，改脚本零重建 Sandbox 镜像；去掉镜像打入与双哈希维护 |
| D-02 双形态预计算存储 | 拆分为 `dashboard_dataset_point`（`timeseries_cube` 按日×维度增量表）与 `dashboard_dataset_snapshot`（`snapshot_table` 最新截面宽表），同一看板自由混用 | 每日 T-1 仅增量算 1 天，支持 90~365 天趋势与多维毫秒级过滤且不打源库，消除 TOAST 膨胀 |
| D-03 分级校验与极简发布 | 拆分为 **Blocking**（JSON 非法 / 空看板 / 明显恒等式错算）与 **Warning**（双轴建议、文数对照、配方偏好）；存在 Warning 仍可预览后自主发布 | 去掉强制 `[[ref:...]]` 阻断与宿主 SHA-256 回执签名，保障一次交付成功率 |
| D-04 极简两步文件自进化 | L0 只读内核 × L1 `learned/` 隔离 + `SKIP LOCKED` 队列 + `pg_advisory_xact_lock` 串行提交 + 一键回滚；写入前做格式、长度（`≤ 3000 Token`）与最小防越权检查 | 去掉 Gate 3 微回归、自动熔断与日配额硬限制，用低成本事后一键回滚替代事前重审批 |
| D-05 宽裕容量与防误杀刷新 | 沙箱通道上限放宽至输入 `≤ 2 MiB`、输出 `≤ 1 MiB`；刷新失败保留旧数据并标 `refresh_failed`，不自动永久禁用计划，单数据集失败不连坐整板 | 避免严苛阈值误杀正常看板，兼顾系统稳态与体验 |
| D-06 单一原语与双模式调度 | 收口单一扁平工具 `run_skill_script`；复用 `SchedulerRunner` 支持模式 A（`asset_refresh` 每日 T-1 增量，零 LLM 成本，默认）与模式 B（`agent_run` 定时生成复盘报告） | 零新建调度设施，既有 `agent_schedule` 仅追加 3 个兼容列 |

## 3. 核心数据模型与持久化（`agent/main · 0024`）

全部新增表归属 `agent/main`（PostgreSQL 17），唯一迁移源为 `apps/agent/migrations/versions/0024_dashboard_assets_and_skill_evolution.py`（`0023 → 0024`），派生 `bootstrap.sql`、`0023__0024.sql` 与 `manifest.json` 经 `pnpm db:sql:check -F agent` 核验；`web/main` 零迁移。

```mermaid 核心数据模型 ER 关系（6 张核心表 + 调度扩展）
erDiagram
    dashboard_asset ||--o{ dashboard_dataset_point : "timeseries_cube"
    dashboard_asset ||--o{ dashboard_dataset_snapshot : "snapshot_table"
    dashboard_asset ||--o{ report_asset : "associates"
    dashboard_asset }o--o| skill_learned_version : "traces_learned_ver"
    skill_evolution_job }o--o{ skill_learned_version : "commits"
    agent_schedule ||--o{ agent_schedule_trigger : "fires"
    agent_schedule }o--o| dashboard_asset : "refreshes_optional"

    dashboard_asset {
        uuid id PK
        uuid tenant_id
        uuid workspace_id
        varchar category
        varchar status
        jsonb spec_json
        jsonb bindings_json
        jsonb summary_json
        varchar refresh_health
        timestamptz expires_at
    }
    dashboard_dataset_point {
        bigserial id PK
        uuid dashboard_id FK
        varchar dataset_id
        date stat_date
        jsonb dims_json
        char dims_hash
        jsonb metrics_json
    }
    dashboard_dataset_snapshot {
        uuid id PK
        uuid dashboard_id FK
        varchar dataset_id
        date as_of_date
        jsonb schema_json
        jsonb rows_json
        int row_count
    }
    report_asset {
        uuid id PK
        uuid dashboard_id FK
        varchar status
        varchar title
        text markdown_body
    }
    skill_learned_version {
        uuid id PK
        varchar skill_name
        varchar file_key
        int version_no
        boolean is_active
        int token_count
        text diff_unified
    }
    skill_evolution_job {
        uuid id PK
        uuid source_run_id
        varchar signal_source
        char signal_hash
        varchar status
        timestamptz lease_until
    }
    agent_schedule {
        uuid id PK
        varchar target_kind
        varchar target_asset_kind
        uuid target_asset_id
    }
```

### 表职责与关键索引

| 表名 | 核心职责 | 关键约束与索引 |
| --- | --- | --- |
| `dashboard_asset` | 看板定义（`spec_json`、`bindings_json`、`summary_json`）与状态血缘，几乎不变 | `idx_dashboard_asset_scope_cat (tenant_id, workspace_id, category, status, published_at DESC)` |
| `dashboard_dataset_point` | 形态 A `timeseries_cube`：按日×维度存可加原子度量，支撑 90~365 天趋势与多维过滤 | `uq_dashboard_point_key (dashboard_id, dataset_id, stat_date, dims_hash)` + `GIN(dims_json jsonb_path_ops)` |
| `dashboard_dataset_snapshot` | 形态 B `snapshot_table`：存最新截面、TOP-N 排行榜、留存矩阵、漏斗等异构宽表 | `uq_dashboard_snapshot_key (dashboard_id, dataset_id, as_of_date)` |
| `report_asset` | 深度复盘报告资产，关联看板 ID 与来源会话 | `idx_report_asset_scope (tenant_id, workspace_id, status, published_at DESC)` |
| `skill_learned_version` | 工作区 L1 进化文件不可变版本库与 unified Diff | `uq_skill_learned_active (tenant_id, workspace_id, skill_name, file_key) WHERE is_active = TRUE` |
| `skill_evolution_job` | 异步自进化持久队列 | `uq_skill_evo_job_dedup (tenant_id, workspace_id, skill_name, source_run_id, signal_hash)` |
| `agent_schedule` / `trigger` | 既有调度表兼容扩展：`target_kind` 默认 `'agent_run'`，新增 `'asset_refresh'` | 存量计划平滑向后兼容，`trigger` 追加 `asset_refresh_id` 唯一索引 |

## 4. 对话构建、NAS 只读脚本与分级校验

对话构建主链路将首次历史区间数据（如近 90 天）编译落盘为双形态预计算数据，并将非致命校验降级为可预览 Warning：

```mermaid 对话构建、NAS 只读脚本编译与一键发布链路
sequenceDiagram
    participant U as 用户(Web)
    participant BFF as Web BFF
    participant RT as Agent Runtime
    participant SB as OpenSandbox (/mnt/skills:ro)
    participant DB as agent/main

    U->>BFF: 请求构建高管看板与复盘报告
    BFF->>RT: 创建 Run（带当前成员授权清单）
    RT->>DB: 读取 L0 内核 + 工作区 active learned/
    RT->>RT: 批量调用 query_metric / database_query 获取历史区间数据
    loop 最多 1 次编译 + 1~2 轮自修（仅致命错阻断）
        RT->>SB: run_skill_script(build_dashboard_bundle.py) 直接读取 /mnt/skills:ro
        SB-->>RT: spec_json + bindings_json + 双形态预计算数据(points / snapshots)
        RT->>RT: 撰写复盘报告
        RT->>SB: run_skill_script(validate_dashboard_and_report.py)
        SB-->>RT: blocking 错误列表 + 非致命 warnings 列表
    end
    RT->>DB: 写入 draft 态 dashboard_asset + 批量写入 point / snapshot + report_asset
    RT-->>U: SSE 输出看板预览卡（含 warnings 提示与单一“发布看板”按钮）
    U->>BFF: 在统一发布弹窗确认保存设置与可选每日 T-1 定时计划
    BFF->>DB: 校验归属与权限后原子置 published（按需创建 agent_schedule）
    BFF-->>U: 跳转并点亮「看板」与「报告空间」
```

### 复用 NAS `/mnt/skills:ro` 的 `run_skill_script` 原语（设计示意）

`tools/builtin/run_skill_script/handler.py` 保持单一扁平原语保护 Prefix Cache，仅允许单段白名单脚本名防路径穿越，致命错误转 `ActionableToolError`，非致命 Warning 随草稿透传给用户预览决策。

{{code:script_handler}}

## 5. 预计算查询引擎与每日 T-1 增量刷新

### 90 天+ 趋势与多维过滤查询（零打源库 · 设计示意）

用户打开看板或切换时间范围（7 天 / 30 天 / 90 天 / 自定义）及多维度筛选器时，前端调用 `POST /internal/v1/dashboards/{id}/query`。服务端直接查 `dashboard_dataset_point`（利用日期范围与 `GIN(dims_json)` 索引）汇总可加原子量后再按公式计算派生比率，保证任意维度过滤下比率精确且完全不访问源业务库；`snapshot_table` 直接读取最新 `as_of_date` 截面并按筛选条件排序分页。

{{code:query_cube}}

### 每日 T-1 增量预计算（模式 A，零 LLM 成本 · 设计示意）

`SchedulerRunner` 到点投递 `POST /internal/v1/assets/dashboard/{id}/refresh`：对 `timeseries_cube` 仅查询昨天（T-1）1 天数据并幂等 `UPSERT`，同时按 `retention_days` 滚动清理过期行；对 `snapshot_table` 刷新最新一天截面。单数据集失败保留历史并标 `partial_failed` / `refresh_failed`，不连坐整板也不自动禁用定时计划。

{{code:incremental_refresh}}

## 6. 轻量异步文件自进化与版本回滚

Run 终态 `< 5 ms` 写入 `skill_evolution_job`（按 `signal_hash` 幂等去重），后台 Worker 以 `FOR UPDATE SKIP LOCKED` 领取并提炼增量规则，经两步轻量校验（① JSON/Markdown 语法合法 + `≤ 3000 Token` + 最小防越权关键词检查；② 与现有 `learned/` 合并去重）后，在 `pg_advisory_xact_lock` 短事务内原子提交新版本并记录 unified Diff。管理员通过后端治理接口可随时一键回滚至任意历史版本。

{{code:evo_commit}}

## 7. 接口契约、配置与任务分解

### Agent 内部 HTTP API

| 方法与路径 | 职责 | 权限与约束 |
| --- | --- | --- |
| `POST /internal/v1/dashboards/publish` | 将草稿发布至「看板」与「报告空间」，可选同事务创建定时计划 | `module.analysis + module.boards/reports`；按 `draft_id` 幂等 |
| `GET /internal/v1/dashboards` | 按 `category` 查询看板摘要列表（仅返 `summary_json`） | `module.boards` |
| `GET /internal/v1/dashboards/{id}` | 获取看板结构 `spec_json`、筛选器定义、关联 `report_id` 与默认视角数据 | `module.boards`；校验租户/工作区归属 |
| `POST /internal/v1/dashboards/{id}/query` | 按 `date_range` 与多维度 `filters` 查 `point` / `snapshot` 预计算表 | `module.boards`；**完全不打源业务库** |
| `POST /internal/v1/dashboards/{id}/refresh` | 手动补算当天（T+0）或指定区间并 `UPSERT` 回预计算表 | `module.analysis + module.boards`；单数据集失败不覆盖旧历史 |
| `POST /internal/v1/assets/{asset_kind}/{asset_id}/refresh` | `SchedulerRunner` 投递每日 T-1 增量预计算的通用入口 | 内部服务令牌；按 `trigger_id` 幂等 |
| `GET /internal/v1/reports` & `GET /internal/v1/reports/{id}` | 「报告空间」四视图检索（`all\|reports\|charts\|data`）与报告全文 | `module.reports` |
| `GET /internal/v1/skills/{name}/scripts` & `GET\|PUT\|POST .../learned` | 只读脚本源码、工作区 `learned/` 历史/Diff、人工修订与一键回滚 | 读需 `module.plugins`；写与回滚仅限租户/平台管理员 |

### 运行配置项（`settings.py`）

| 配置项 | 用途 | 默认值 |
| --- | --- | --- |
| `COMPASS_SKILL_SCRIPT_INPUT_MAX_BYTES` | 沙箱脚本通道防 OOM 输入上限 | `2097152`（2 MiB） |
| `COMPASS_SKILL_SCRIPT_RESULT_MAX_BYTES` | 沙箱脚本通道防 OOM 输出上限 | `1048576`（1 MiB） |
| `COMPASS_DASHBOARD_DEFAULT_RETENTION_DAYS` | `timeseries_cube` 默认历史保留天数 | `90`（可配至 `365`） |
| `COMPASS_SKILL_LEARNED_MAX_TOKENS` | 单份 `learned/` 文件防上下文膨胀上限 | `3000` |

### 实施任务分解

| 任务 | 变更范围 | 核心验收要点 |
| --- | --- | --- |
| T1：数据库迁移与 6 张核心表 | `0024_*.py`、ORM 与仓储、`bootstrap.sql`、`0023__0024.sql`、`manifest.json` | PG 17 空库安装、旧库 `0023 → 0024` 升级、最小权限与备份恢复演练通过 |
| T2：复用 NAS `/mnt/skills:ro` 脚本通道 | `deploy/sandbox/{runner,collector}.py`、`tools/sandbox/shared.py`、`dashboard_validator_core.py` | 沙箱直接读取 `/mnt/skills/builtin/<gen>/<slug>/scripts/`，防路径穿越，输入 `≤2MiB` / 输出 `≤1MiB` |
| T3：看板 Skill 包与双形态编译/分级校验 | `skills/executive_dashboard_and_report/`（`skill.yaml`、`SKILL.md`、`assets/`、`scripts/`） | 编译输出 `timeseries_cube` + `snapshot_table`；致命错阻断、非致命给 Warning |
| T4：`run_skill_script`、预计算查询与 T-1 定时刷新 | `tools/builtin/run_skill_script/`、`dashboards/{query_service,refresh_service}.py`、`schemas.py`、`scheduler/client.py` | 90 天趋势 + 多维过滤零打源库、比率重算准确、T-1 增量 `UPSERT` 幂等、单数据集失败不连坐 |
| T5：轻量文件自进化与版本回滚 | `skills/{evolution_worker,overlay_loader}.py` 与 `/internal/v1/skills/{name}/learned` | 异步入队 `<5ms`、格式/3000T/防越权校验、串行提交与一键回滚 |
| T6：Web 看板与报告空间点亮 | `page-catalog.ts`、`features/{boards,reports}/`、`CardRendererRegistry` | 7 路由点亮、顶栏时间与维度筛选联动 `/query`、预览 Warning 与统一发布弹窗完整可用 |
