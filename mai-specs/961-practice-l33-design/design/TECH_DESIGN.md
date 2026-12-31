# 第 33 课｜可信记忆写入与演化 技术方案

> Feature：`963-lesson-33-memory-write-pipeline`（[返回 BRIEF](../BRIEF.md)） | 有效需求来源：[spec/PRD.md](../spec/PRD.md)（v3 审慎收敛版）、[spec/MEMORY_TAXONOMY.md](../spec/MEMORY_TAXONOMY.md)（v3 审慎收敛版）与分析首页 Showcase 需求 | Profile：standard | 模板：`mai-specs/_templates/TECH_DESIGN.tmpl.md` | 代码基线：`compass/main @ 1296c8c`（已含 L32 `apps/memory` `0001_memory_foundation`） | 状态：待评审

> Compass 项目规则：[数据所有权与 SQL 迁移管理规范](../../../docs/database-migrations.md) · [临时演示规范](../../../examples/showcases/README.md)。本方案涉及 `memory/main` 增量迁移 `0001 → 0002`，严格遵循单迁移源、零 DDL 运行账号与可逆 `downgrade()` 要求；首页 Showcase 复用既有 PromptOps Starter 机制，零专用工具与零硬编码分支。

---

## 需求依据与验收

- **需求来源**：[PRD.md](../spec/PRD.md)（FR-01..FR-06、BR-01..BR-06、NFR-01..NFR-02、AC-01..AC-04）、[MEMORY_TAXONOMY.md](../spec/MEMORY_TAXONOMY.md)（短/中/长分层与意图分流规范）以及在分析首页补充第 33 课 Showcase 演示入口的要求。
- **核心验收闭环**：
  1. **AC-01（双轨写入、意图分流与写前零误伤）**：`refuse / handoff / clarify` 与 `L1 business_qa` 零异步抽取调用；显式 `memory_save` 无内容拦截误伤直接落盘并展示可撤销轻提示条；`data_analysis` 终态异步仅沉淀 ≤ 2 条高置信度（≥ 0.85）个人记忆（含最多 1 条带时间锚点的 `decision_trace` 且严禁进 `/preload`），未确认口头讨论不被误抽为 `action_tracking`。
  2. **AC-02（相对时间归一化与写入幂等）**：相对时间表达（如“年底前 / Q4”）按会话基准时间准确换算为 `valid_to`；同一 `source_run_id` 重复投递 3 次数据库仅存 1 条。
  3. **AC-03（冲突 `SUPERSEDE`、权威保护与撤销回滚）**：新旧冲突偏好单事务生成 `v2` 并标记 `v1` 为 `superseded`（写 `superseded_by`）；低权威隐式抽取不覆盖高权威 `explicit / manual_ui`；点击「撤销」软删 `v2` 并自动恢复 `v1` 为 `active`，负反馈仅拦截后台隐式重抽、绝不拦截用户后续显式交代。
  4. **AC-04（Web「我的记忆」全交互与隔离）**：`settings/memory` 支持按类型/来源/`#标签`筛选、编辑升格权威度、生效中/已过期切换与续期、「自动提炼记忆」总开关控制，以及跨用户访问返回 `403`。
  5. **首页 Showcase 演示闭环**：分析首页新增「第 33 课 · 分层记忆抽取与存储架构」案例分组，一键触发偏好写入与相对时间归一化、偏好冲突 `SUPERSEDE` 与撤销回滚、深度归因克制异步抽取及防负向污染验证。

---

## 1. 方案概述

### 1.1 设计目标和设计原则

- **宁可漏抽，绝不错抽（Precision >> Recall）**：显式 `memory_save` 承担主力写入；后台异步抽取收紧为“漏调偏好/别名兜底补录（≤ 1 条）+ 深度归因/报告有证归档（≤ 1 条）”双职责守门员，彻底关闭 `action_tracking / analytical_heuristic / business_exception` 隐式猜测。
- **写前放开内容级拦截（防误伤）**：第 33 课 Write Pipeline 仅执行字段非空、长度上限、枚举白名单与身份隔离校验，不引入正则或分类硬拦截器；四类不建议沉淀内容作为 Extractor Prompt 软约束，强治理与红队防投毒留待第 35 课。
- **纯个人级聚焦 + 团队扩展位预留**：写入链路固定 `scope_level = 'user'`，取消团队候选审批台；数据表保留 `scope_level` 与 `workspace_id` 列，待未来群聊/团队协作场景零迁移成本启用。
- **最小增量演进**：复用 L32 `memory_items` 主表通过 `0002` 增量补齐版本链、幂等键与负反馈指纹，仅新增 1 张极简 `memory_user_settings` 表持久化「自动提炼记忆」总开关，保持 `apps/memory` 数据所有权闭环（零跨库耦合 `web/main`）。
- **冷热路径严格解耦**：同步热路径仅服务显式 `memory_save` 与 UI 操作；隐式抽取完全运行在 Run/Goal 终态后的后台异步任务中，主对话 P95 延迟增量为 0ms。

### 1.2 整体架构

```mermaid
flowchart LR
    subgraph Agent["apps/agent（热路径 + 极克制异步冷路径 + 首页 Showcase）"]
        SC["analysis_showcases.json\n+ lesson33-*.md (首页4张案例卡)"]
        T1["memory_save 工具（显式热路径）"]
        POL["memory-policy.md\n(BR-06 防负向污染铁律)"]
        RC["durable_service / run_consumer\n终态钩子"] --> GATE{"意图门禁 + 自动提炼开关\n(response_mode + deliverable)"}
        GATE -->|跳过: refuse/handoff/clarify/L1 qa| SKIP["零成本跳过"]
        GATE -->|命中: data_analysis/report/dashboard| EX["MemoryExtractor\n(双职责 · 置信度>=0.85 · <=2条)"]
    end

    subgraph WebBFF["apps/web（个人记忆管理 + Chat 轻反馈）"]
        UI1["个人设置 → 我的记忆\nsettings/memory"] --> BFF["/api/memory/* BFF\n(服务端会话鉴权 · 仅本人)"]
        UI2["Chat 底部轻提示条\n已记住 · 撤销"] --> BFF
    end

    subgraph MemorySvc["apps/memory（四步 Write Pipeline · 无内容硬拦截）"]
        API["FastAPI /internal/v1/memory/*"]
        P1["1. 基础 Schema 校验\n(非空/长度/枚举/租户隔离)"]
        P2["2. Normalize\n(相对时间转 valid_to + 标签规范)"]
        P3["3. 幂等键 + 隐式负反馈防重抽"]
        P4["4. 冲突裁决 & 原子演化\n(ADD/UPDATE/SUPERSEDE/NOOP + 撤销回滚)"]
        PG[("PostgreSQL 17 memory/main\nmemory_items + memory_user_settings (0002)")]
        API --> P1 --> P2 --> P3 --> P4 --> PG
    end

    T1 --> API
    EX --> API
    BFF --> API
```

### 1.3 关键决策与 Review 索引

| 决策 | 推荐及理由 | 代价与备选 | 确认状态 | 详情 |
| --- | --- | --- | --- | --- |
| **D1：纯个人级聚焦，取消团队审批台，保留 `workspace` 列** | 当前 Chat 为 1v1 场景，无团队记忆自然生成场合；省去审批队列与复杂 RBAC，聚焦把个人记忆体验做透 | 团队共享记忆延后至群聊/协作场景开启（备选：保留管理员手工录入 `workspace` 页，当前无真实使用场景） | 已确认 | §2.1.1, §2.3.3 |
| **D2：写前放开内容级红线拦截，仅保留基础 Schema 校验** | 避免过早正则/分类器误杀含数字或“毛利口径”字样的合法记忆；四类不建议沉淀内容写入 Extractor Prompt 软约束 | 极少数显式输入可能写入非预期内容，靠 Chat「撤销」与「我的记忆」一键删除兜底；强防投毒留归 L35 | 已确认 | §2.3.1 |
| **D3：隐式抽取绑定线上真实路由（`response_mode` + `deliverable` + `difficulty`）** | 968 意图重构尚未合入代码，直接绑定 [intent.py](../../../apps/agent/src/compass_agent/routing/intent.py) 线上字段零前置依赖；双职责限 ≤ 2 条/Run、置信度 ≥ 0.85 | 未来 968 上线后只需调整路由映射函数 1 处即可平滑切换 | 待评审 | §2.3.2, §2.4 |
| **D4：新增极简 `memory_user_settings` 表存「自动提炼开关」** | 由 `apps/memory` 自有库持久化，Web BFF 与 Agent 异步抽取器共用单一真源，避免跨库改 `web/main` 或硬塞进 `memory_items` | 增加 1 张 3 列极简配置表，零查询负担 | 待评审 | §2.1.1, §2.1.3 |
| **D5：单事务 `SUPERSEDE` + 撤销自动恢复旧版 `v1` + 隐式负反馈** | 撤销时若查到 `superseded_by = deleted_id` 的旧版，同事务恢复 `v1` 为 `active`；负反馈仅查 `status='deleted'` 的 `content_hash` 且仅拦截 `implicit_*` | 依赖局部索引 `memory_superseded_by_idx` 保持毫秒级回滚；改写措辞仍可能重抽，对 MVP 足够 | 待评审 | §2.1.1, §2.4 |
| **D6：分析首页 Showcase 复用 PromptOps Starter 机制** | 与第 32 课保持完全一致的接入方式（`analysis_showcases.json` + `lesson33-*.md`），严格遵守 `examples/showcases/README.md`，零生产代码污染 | 纯提示词驱动，演示效果依赖模型按 `memory-policy.md` 与工具说明稳定执行 | 已确认 | §2.3.2 |

---

## 2. 详细设计方案

### 2.1 核心结构设计

#### 2.1.1 数据结构设计（`memory/main` 增量迁移 `0001 → 0002`）

- **owner / database-key**：`apps/memory` / `memory/main`（PostgreSQL 17 + `pgvector`）
- **唯一迁移源**：Alembic `apps/memory/db/main/migrations/versions/0002_write_pipeline_evolution.py`（`down_revision = "0001_memory_foundation"`）
- **配套 SQL 产物**：刷新 `apps/memory/db/main/sql/bootstrap.sql`、新增 `apps/memory/db/main/sql/upgrades/0001__0002_write_pipeline_evolution.sql`、更新 `apps/memory/db/main/sql/manifest.json`
- **存量数据兼容**：L32 既有记录默认回填 `version = 1`、`source_type = 'explicit'`、`confidence = 1.0`、`content_hash = left(encode(digest(lower(btrim(content)), 'sha256'), 'hex'), 32)`（或 `md5` 过渡，应用层统一写入 SHA-256 前 32 位）、`idempotency_key = NULL`，零停机升级。

```mermaid
erDiagram
    memory_items {
        uuid id PK
        varchar tenant_id "租户ID (既有)"
        varchar workspace_id "工作区ID (既有 · 扩展保留)"
        varchar user_id "用户ID (既有)"
        text scope_level "user | workspace (既有 · 本课固定写 user)"
        text memory_tier "mid_term | long_term (既有)"
        text memory_type "6类白名单 (既有)"
        text status "active | superseded | expired | deleted (扩展)"
        text content "精炼正文 <= 500字 (既有)"
        jsonb entity_tags "prefix:value 标签数组 <= 8个 (既有)"
        varchar source_run_id "来源Run ID (既有)"
        timestamptz valid_from "生效开始 (既有)"
        timestamptz valid_to "生效结束 (既有)"
        integer version "新增: 版本号 DEFAULT 1"
        uuid superseded_by FK "新增: 指向替代新版ID"
        text source_type "新增: explicit | implicit_run | implicit_goal | manual_ui"
        real confidence "新增: 置信度 0.0~1.0 DEFAULT 1.0"
        text evidence_snippet "新增: 原文或查证依据 <= 300字"
        varchar idempotency_key "新增: 写入幂等键"
        varchar content_hash "新增: 规范化正文SHA-256前32位"
        timestamptz invalidated_at "新增: 被替代或撤销时间"
        timestamptz created_at "创建时间 (既有)"
        timestamptz updated_at "更新时间 (既有)"
        vector_1536 embedding "L34启用 (既有)"
    }
    memory_user_settings {
        varchar tenant_id PK
        varchar workspace_id PK
        varchar user_id PK
        boolean auto_extract_enabled "自动提炼记忆开关 DEFAULT true"
        timestamptz updated_at "更新时间"
    }
    memory_items ||--o| memory_items : "superseded_by"
```

**新增约束、索引与最小权限授权**：
1. 扩展 `memory_items.status` CHECK 约束为 `IN ('active', 'superseded', 'expired', 'deleted')`，新增 `source_type` CHECK 约束为 `IN ('explicit', 'implicit_run', 'implicit_goal', 'manual_ui')`。
2. `CREATE UNIQUE INDEX memory_tenant_idempotency_uk ON memory_items (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;`（保障同 Run 重复投递 100% 幂等）。
3. `CREATE INDEX memory_deleted_hash_idx ON memory_items (tenant_id, workspace_id, user_id, content_hash) WHERE status = 'deleted';`（快速拦截后台隐式重抽已撤销记忆）。
4. `CREATE INDEX memory_superseded_by_idx ON memory_items (superseded_by) WHERE superseded_by IS NOT NULL;`（支持撤销 `v2` 时毫秒定位并恢复旧版 `v1`）。
5. `CREATE INDEX memory_entity_tags_gin ON memory_items USING gin (entity_tags);`（支撑「我的记忆」按 `#标签` 快速过滤）。
6. 最小列级运行权限扩展：
   - `GRANT UPDATE (status, superseded_by, invalidated_at, content, content_hash, entity_tags, valid_to, source_type, confidence, updated_at) ON memory_items TO compass_memory_runtime;`
   - `GRANT SELECT, INSERT, UPDATE (auto_extract_enabled, updated_at) ON memory_user_settings TO compass_memory_runtime;`

#### 2.1.2 数据流设计（双轨写入、撤销回滚与失败恢复）

```mermaid
sequenceDiagram
    participant U as 业务用户
    participant A as apps/agent（热路径 / 终态钩子）
    participant W as apps/web BFF
    participant M as apps/memory（四步 Write Pipeline）
    participant DB as PostgreSQL memory/main

    Note over U,DB: 轨道 A：显式热路径（memory_save · 零内容硬拦截）
    U->>A: “我只管华东区，先给动作清单”
    A->>M: POST /internal/v1/memory/items (scope_level=user, source_type=explicit)
    M->>M: 基础 Schema 校验 → Normalize → 冲突裁决
    M->>DB: 单事务 INSERT v2 + UPDATE v1(superseded, superseded_by=v2)
    M-->>A: {saved: true, operation: "SUPERSEDE", version: 2, superseded_id: v1}
    A-->>U: 回复 + 底部轻提示条「已记住（v2 替代 v1）· 撤销」

    Note over U,DB: 轨道 A-Undo：点击「撤销」自动回滚旧版 + 隐式防重抽
    U->>W: DELETE /api/memory/items/{v2_id}
    W->>M: DELETE /internal/v1/memory/items/{v2_id}
    M->>DB: 单事务 UPDATE v2(deleted) + 恢复 v1(status=active, superseded_by=NULL)
    M-->>W: {deleted_count: 1, restored_id: v1}

    Note over A,DB: 轨道 B：Run / Goal 终态极克制异步冷路径（零阻塞主对话）
    A->>A: 校验 Completed & Verified + 意图门禁（跳过 refuse/handoff/clarify/L1 qa）
    A->>M: GET /internal/v1/memory/settings（检查 auto_extract_enabled）
    A->>A: 后台调用轻量模型抽取 <= 2 条（兜底补录 <= 1 + 有证归因 <= 1，置信度 >= 0.85）
    A->>M: POST /internal/v1/memory/items (idempotency_key, source_type=implicit_run)
    M->>DB: 幂等命中 / 负反馈命中 / 高权威保护均返回 NOOP，零污染写入
```

**失败恢复约束**：
- 异步抽取任务发生 LLM 超时或 `apps/memory` 短暂不可用时，按有界重试（最多 3 次指数退避）执行，最终失败仅记结构化警告日志，**绝不影响主 Run 终态或向用户弹报错**（NFR-01）。
- `SUPERSEDE` 写新标旧、以及「撤销」删新复旧均在单个数据库事务内原子提交，任何异常整体回滚，杜绝双 `active` 冲突副本。

#### 2.1.3 接口设计

**A. `apps/memory` 内部端点增量（复用现有 `X-Compass-Internal-Token` 与 `X-Compass-{Tenant,Workspace,User}-Id` 中间件）**

| 端点 | 变更类型 | 请求 / 响应核心契约 | 权限与幂等约束 |
| --- | --- | --- | --- |
| `POST /internal/v1/memory/items` | 扩展 | `NewItem` 新增可选字段：`source_type`（默认 `explicit`）、`confidence`（默认 `1.0`）、`evidence_snippet`、`idempotency_key`、`reference_time`（ISO 时间基准）。<br>`Saved` 新增：`operation`（`ADD \| UPDATE \| SUPERSEDE \| NOOP`）、`version`、`superseded_id`（可空）。 | 本课业务写入固定 `scope_level='user'`；`idempotency_key` 租户内唯一；**不做内容级红线拦截**，仅做字段/长度/枚举校验。 |
| `GET /internal/v1/memory/items` | 新增 | Query：`status_group`（`active \| expired`，默认 `active`）、`memory_type`、`source_type`、`tag`、`q`、`limit`（默认 50，最大 100）。返回 `{items: ItemDetail[]}`，含 `version / source_type / evidence_snippet / source_run_id / updated_at`。 | 强制按当前 `(tenant_id, workspace_id, user_id)` 过滤，`expired` 包含 `status='expired'` 及 `status='active' AND valid_to <= now()` 记录。 |
| `PATCH /internal/v1/memory/items/{item_id}` | 新增 | Body：`content`、`memory_type`、`entity_tags`、`valid_to`、`reactivate`（bool，用于过期续期）。<br>编辑正文或字段时将 `source_type` 升格为 `manual_ui`、`confidence=1.0`；`reactivate=true` 时校验新 `valid_to > now()` 并将 `status` 恢复为 `active`。 | 仅记录所属 `user_id` 本人可改，跨用户返回 `404/403`。 |
| `DELETE /internal/v1/memory/items/{item_id}` | 增强 | 单事务软删目标记录（`status='deleted', invalidated_at=now()`），同时若存在 `superseded_by = item_id` 的旧版记录，将其恢复为 `status='active', superseded_by=NULL, invalidated_at=NULL`。返回 `{deleted_ids, deleted_count, restored_id}`。 | 仅记录所属 `user_id` 本人可删；保留 `content_hash` 供 90 天隐式防重抽。 |
| `GET /internal/v1/memory/preload` | 确认约束 | 保持既有契约：仅返回 `user_preference`（≤ 8）与有效中期记忆（`business_exception / action_tracking`，≤ 8），**严禁返回 `decision_trace`**（BR-06）。 | 强制按 `user_id` 隔离。 |
| `GET / PUT /internal/v1/memory/settings` | 新增 | 请求/响应 `{auto_extract_enabled: bool, updated_at: str}`；无记录时默认返回 `true`。 | 强制按 `(tenant_id, workspace_id, user_id)` 隔离。 |

**B. `apps/web` BFF 路由（`/api/memory/items`、`/api/memory/items/[id]`、`/api/memory/settings`）**
- 所有请求经 Web 服务端 Session 鉴权解析真实 `tenantId / workspaceId / userId`，严禁透传前端自定义身份头（NFR-02），固定以个人作用域调用 `apps/memory`。

### 2.2 配置变更

| 配置项 | 用途与来源 | 默认值 / 缺失行为 | 生效时机 |
| --- | --- | --- | --- |
| `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED` | 全局开关：控制 `apps/agent` 是否在 Run/Goal 终态派发异步记忆抽取 | `true`（关闭时仅保留显式 `memory_save`） | `apps/agent` 启动读取 |
| `COMPASS_MEMORY_EXTRACT_MIN_CONFIDENCE` | 隐式抽取最低置信度门槛（对齐审慎版规范） | `0.85`（低于阈值在抽取器直接丢弃） | `apps/agent` 启动读取 |
| `COMPASS_MEMORY_EXTRACT_MAX_ITEMS` | 单次 Run 隐式抽取硬上限 | `2`（其中 `decision_trace` 至多 1 条） | `apps/agent` 启动读取 |

### 2.3 分模块详细设计

#### 2.3.1 `apps/memory`（四步 Write Pipeline、版本演化与设置存储）

- 新增 `apps/memory/src/compass_memory/pipeline.py`：承载 `content_hash()`、`normalize_relative_valid_to()`、`normalize_tags()`、`decide_conflict()`（**不包含内容级红线正则拦截**）。
  - **相对时间归一化**：锚定 `reference_time`（默认 `now(UTC)`），解析高频时间表达（“年底前 / 今年底” → 当年 12-31 23:59:59Z；“本月底 / 月底前” → 当月末；“Q1–Q4” → 对应季度末；“未来 N 天” → 精确偏移）；中期类型无显式时间时维持 60 天兜底。
  - **冲突裁决与权威保护**：查询同用户、同 `memory_type` 且存在 `entity_tags` 交集或关键词重叠 ≥ 2 的有效记忆（最多 3 条）：
    - 规范化正文 `content_hash` 一致 → `NOOP`；
    - 既有记录为高权威（`explicit / manual_ui`）且新写入为低权威（`implicit_run / implicit_goal`）→ 保护既有记录返回 `NOOP`（`rejected_reason="authority_protected"`）；
    - 同主题冲突 → 单事务 `SUPERSEDE`（生成 `v+1`，旧版置 `superseded` 并写 `superseded_by`）。
- 调整 `apps/memory/src/compass_memory/database.py`：将 `REVISION` 升级为 `"0002_write_pipeline_evolution"`，使 `/readyz` 自动校验新版本。
- 调整 `apps/memory/src/compass_memory/items.py` 与 `main.py`：接入 `pipeline.py`，实现 `list_items()`（支持 `active/expired` 分组与多维过滤）、`update_item()`（含编辑升格 `manual_ui` 与过期续期）、增强 `delete_items()`（含撤销自动恢复 `v1`），新增 `get_settings()` / `upsert_settings()` 与对应路由。

#### 2.3.2 `apps/agent`（极克制终态抽取、消费防污染铁律与分析首页 Showcase）

- **极克制异步抽取器**：新增 `apps/agent/src/compass_agent/memory/extractor.py`：
  - 在 `runtime/durable_service.py`（Run 达到 `completed`）及 L25 Goal 终态处以非阻塞后台任务触发（受 `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED` 与用户 `auto_extract_enabled` 双开关控制）。
  - **意图门禁**：直接读取本轮路由产出 `response_mode`、`deliverable`、`difficulty`（见 [intent.py](../../../apps/agent/src/compass_agent/routing/intent.py)）：`refuse / handoff / clarify` 与 `L1 business_qa` 直接返回；仅对 `data_analysis`、`business_report`、`dashboard` 与多轮 `existing` 放行。
  - **双职责抽取与后过滤**：Prompt 显式注入 [MEMORY_TAXONOMY.md §4.2](../spec/MEMORY_TAXONOMY.md#42-四类不建议沉淀的内容prompt-软约束l33-写前不做硬拦截) 软约束；代码侧强制过滤：仅放行 `user_preference / entity_alias`（明确普适语气兜底，≤ 1 条）与 `decision_trace`（仅 `data_analysis / business_report` 且有工具查证证据，≤ 1 条），**彻底丢弃隐式产出的 `action_tracking / analytical_heuristic / business_exception`**，丢弃 `confidence < 0.85` 候选，生成确定性 `idempotency_key = sha256(f"{tenant_id}:{run_id}:{content_hash}")[:32]` 后调用 `MemoryServiceClient` 写入，失败最多重试 3 次。
- **显式工具与消费防污染铁律**：
  - 调整 `apps/agent/src/compass_agent/memory/client.py` 与 `tools/builtin/memory_save/__init__.py`：透传 `operation`、`version`、`superseded_id` 与 `reference_time`，支撑 Chat 轻提示条展示。
  - 调整 [apps/agent/src/compass_agent/prompts/shared/fragments/memory-policy.md](../../../apps/agent/src/compass_agent/prompts/shared/fragments/memory-policy.md)：补强 **BR-06 三条防负向污染消费铁律**（本轮显式指令 > 默认全量口径 > 个人偏好 > 近期关注；`business_exception` 仅作对照假设禁止跳过查数；`decision_trace` 仅作历史参考不替代当期查数）。
- **分析首页 Showcase 接入（遵循 `examples/showcases/README.md`）**：
  - 复用 L32 既有首页案例机制，在 [apps/agent/src/compass_agent/promptops/analysis_showcases.json](../../../apps/agent/src/compass_agent/promptops/analysis_showcases.json) 追加分组 **「第 33 课 · 分层记忆抽取与存储架构」**，并在 `apps/agent/src/compass_agent/prompts/support/starters/analysis/` 新增 4 个纯普通问题 Starter 文件（零专用工具、零代码分支）：
    1. `lesson33-save-v1.md`：**「记住初始偏好与年底前例外」** — 演示显式写入 + 相对时间“年底前”自动归一化为年末 `valid_to` + Chat 轻提示条。
    2. `lesson33-supersede-v2.md`：**「变更偏好触发自动 SUPERSEDE 与撤销」** — 演示从“看全国大盘”改为“只管华东区先给动作清单”自动生成 `v2` 顶替 `v1`，并可一键撤销恢复 `v1`。
    3. `lesson33-async-extract.md`：**「深度归因终态极克制异步抽取」** — 演示完成一次毛利归因（对话中夹带未确认口头讨论“要不 11 月试试收紧满减”），后台仅沉淀带时间锚点的有证 `decision_trace`、不误抽口头想法。
    4. `lesson33-priority-guard.md`：**「防负向污染：显式查大盘不被偏好锁死」** — 演示已记住“默认看华东”的前提下，本轮显式提问全国大盘时严格服从本轮指令。

#### 2.3.3 `apps/web`（个人「我的记忆」页面、BFF 与 Chat 轻反馈条）

- 新增 BFF 路由：`apps/web/src/app/api/memory/items/route.ts`、`apps/web/src/app/api/memory/items/[id]/route.ts`、`apps/web/src/app/api/memory/settings/route.ts`（服务端会话鉴权，固定个人作用域，严禁信任前端身份头）。
- 新增个人记忆管理组件 `apps/web/src/features/memory/memory-list-page.tsx`，接入 `settings/memory` 路由（替换 `apps/web/src/components/product-content.tsx` 中 `settings/memory` 占位）：
  - 顶部栏：关键词搜索、6 类类型下拉、来源筛选（`我主动交代 / 对话自动提炼 / 手动添加`）、`#标签` 过滤胶囊、`生效中 / 已过期` Tab、**「自动提炼记忆」总开关**与「新增记忆」按钮。
  - 列表行/卡片：正文、来源徽章、类型与 `#标签`、有效窗、版本号、来源会话链接，以及「编辑」「续期（仅已过期）」「删除」操作。
- 调整 `apps/web/src/components/analysis-run-turn.tsx`：识别 `memory_save` 工具成功回执中的 `memory_id / operation / version`，在助手气泡底部渲染紧凑「已记住（v2 替代 v1）· 撤销」轻提示条，点击「撤销」调 `DELETE /api/memory/items/{id}` 并提示已恢复旧版（若有 `restored_id`）。

#### 2.3.4 提示词约束、上下文组装样例与记忆工具变更核查

##### A. 提示词约束变更（1 处增强 + 1 处新增）

1. **消费侧约束增强**
   - **资产文件**：`apps/agent/src/compass_agent/prompts/shared/fragments/memory-policy.md`（变更：增强）
   - **组装角色**：主对话 `system` 消息（`messages[0]`）
   - **具体位置**：静态系统提示词末尾（`context_runtime/pipeline.py` 在 `profile.paths + support_paths + usage + context-results.md` 之后追加 `shared/fragments/memory-policy.md`，保持静态前缀可 100% 命中 Prefix Cache）

```markdown
<memory_policy>

**使用跨会话记忆**

- 优先级铁律：本轮用户显式指令 > 默认全量口径 > 个人偏好 > 近期关注；当用户本轮明确要求看全国大盘或其他区域/渠道时，严禁因个人偏好或近期关注擅自缩窄查询范围。
- 在不违背本轮指令与权限的前提下，按用户偏好组织表达结构与已审批口径。
- 有效期内的业务例外（business_exception）仅作为异常排查的对照假设之一，严禁拿它当借口跳过当期实时数据查证。
- 历史归因摘要（decision_trace）仅作跨期背景参考，严禁替代当期重新查数或直接照搬旧归因结论。
- 近期关注（recent_user_focus）仅作指代消解与回答末尾延展参考；保存与遗忘操作需要当前用户明确提出。

</memory_policy>
```

2. **异步抽取侧 Prompt 新增**
   - **资产文件**：`apps/agent/src/compass_agent/prompts/support/memory/extract-run.md`（变更：新增）
   - **组装角色**：后台独立抽取请求的 `system` 消息（`messages[0]`，不进入主对话消息流）
   - **具体位置**：Run/Goal 终态后由 `MemoryExtractor` 异步发起独立 LLM 调用时作为 `messages[0]`（`role="system"`）；`messages[1]`（`role="user"`）传入本轮 `run_id`、会话基准时间与已验证对话/结论摘要

```markdown
你是 Compass 经营分析系统的记忆抽取器。仅从已验证完成的分析对话中提炼高把握个人记忆，坚持「宁可漏抽，绝不错抽」，没有把握时返回空数组 []。

允许抽取的 2 类职责（总计至多 2 条，置信度必须 >= 0.85）：
1. 兜底补录（至多 1 条，type 仅限 user_preference / entity_alias）：
   - 仅当用户在对话中用明确普适语气（如“以后默认…”“每次都要…”“内部说的 XX 指 SKU_xxx”）表达偏好或口语别名，且本轮未调用 memory_save 时才抽取；
   - 严禁从一次性查询条件（如“这次只看近 7 天抖音”）猜测长期偏好。
2. 有证历史归因（至多 1 条，type 仅限 decision_trace，仅限深度分析或经营报告）：
   - 仅当本轮有真实工具查证数据支撑且得出明确归因结论时抽取，正文须带发生时间锚点（如“[2026-10 历史归因] …”）。

禁止抽取（软约束）：
- 禁止抽取 action_tracking（口头讨论的想法不能当已落地动作）、analytical_heuristic、business_exception；
- 禁止抽取静态实时数值快照（如“10 月 GMV 为 1200 万”）、未审批指标公式修改、敏感凭据/越权豁免、未查证猜测。

严格输出 JSON 数组，每项含：memory_type、content（<=500字）、entity_tags（<=8个 prefix:value）、evidence_snippet（<=300字原文依据）、confidence（0~1）。
```

##### B. 上下文组装样例

- **渲染资产文件**：`apps/agent/src/compass_agent/context_runtime/memory_provider.py`（结构不变，可选在 `_record()` 追加版本号如 `v2`；`/preload` 严禁返回 `decision_trace`）
- **组装角色**：主对话独立 `user` 消息（`ChatMessage(role="user", content=memory_context)`）
- **具体位置**：紧插在**本轮用户原始提问 `user` 消息之前**（`context_runtime/pipeline.py` `messages.insert(memory_position, ...)`；既避免动态记忆击穿 `system` 前缀缓存，又紧贴本轮问题防止中段遗忘）

```xml
<memory_context>
<user_preferences>
- [id:8f2a... | user | user_preference | v2] 默认视角为华东区；默认选用已审批的扣除退款后净毛利口径；汇报开头先给 3 条可执行动作清单。
</user_preferences>
<active_business_context>
- [id:3c91... | user | business_exception | valid:2026-10-15..2026-12-31] 2026 年 Q4 华南仓搬迁，期间华南区发货时效与退货率异常需优先把搬仓因素单列对照。
</active_business_context>
<recent_user_focus>
- [2026-11-02] 对比一下华东美妆类目 10 月满减补贴占比
- [2026-11-02] 拉一下上周华东退货率最高的 10 个 SKU
</recent_user_focus>
<recalled_memories>
- [id:7d40... | user | entity_alias] 内部简称“小金瓶”对应标准商品 SKU_1024（玻尿酸精华 50ml）。
- [id:9e12... | user | decision_trace] [2026-10 历史归因] 华东美妆净毛利下滑 3.8pp，当期查证主因为店铺券与平台满减叠加穿透（占比 72%）。
</recalled_memories>
</memory_context>
```

##### C. 记忆工具变更核查（3 个既有工具逐一确认）

| 工具名 | 是否有变更 | 模型可见入参 Schema | 描述 / 实现与回执变更 |
| --- | --- | --- | --- |
| **`memory_save`** | **有小变更** | **无变更**（保持 `content / memory_type / scope_level / valid_days / entity_tags`，遵循 ACI 原则将 `reference_time`、`source_type="explicit"` 下沉到代码自动填充） | ① 更新 `prompts/tools/memory_save.json` 描述，收敛为个人 `user` 级写入（不再引导模型选 `workspace` 触发团队共享卡）；② `tools/builtin/memory_save/__init__.py` 透传 `operation`（`ADD/SUPERSEDE/NOOP`）、`version`、`superseded_id` 供 Chat 渲染轻提示条。 |
| **`memory_forget`** | **有微调** | **无变更**（保持 `memory_id / query`） | `tools/builtin/memory_forget/__init__.py` 透传后端新增的 `restored_id`；若刚删除的记忆曾通过 `SUPERSEDE` 替代旧版 `v1`，回执明确告知已恢复旧版。 |
| **`memory_search`** | **无变更** | **无变更** | L33 不改动，向量混合检索留待第 34 课。 |

### 2.4 供评审的代码设计（for review check）

以下为**设计示意代码**（未写入生产源码，未运行测试），重点供评审核对意图分流过滤、相对时间归一化、权威保护、单事务 `SUPERSEDE` 与撤销回滚旧版不变量：

```python
# 拟新增: apps/memory/src/compass_memory/pipeline.py（设计示意）
import calendar
import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

AUTHORITY_RANK = {"manual_ui": 3, "explicit": 3, "implicit_goal": 2, "implicit_run": 1}


def content_hash(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text).strip().casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def normalize_relative_valid_to(content: str, ref: datetime) -> datetime | None:
    """按会话基准时间将高频相对时间归一化为 UTC 截止时间（不做内容拦截）。"""
    if "年底前" in content or "今年底" in content:
        return datetime(ref.year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    if m := re.search(r"Q([1-4])", content, re.I):
        q_month = int(m.group(1)) * 3
        last_day = calendar.monthrange(ref.year, q_month)[1]
        return datetime(ref.year, q_month, last_day, 23, 59, 59, tzinfo=timezone.utc)
    if "本月底" in content or "月底前" in content:
        last_day = calendar.monthrange(ref.year, ref.month)[1]
        return datetime(ref.year, ref.month, last_day, 23, 59, 59, tzinfo=timezone.utc)
    if m := re.search(r"(\d{1,3})\s*天内", content):
        return ref + timedelta(days=int(m.group(1)))
    return None


def decide_conflict(
    existing_rows: list[dict],
    new_hash: str,
    new_source_type: str,
) -> tuple[Literal["ADD", "SUPERSEDE", "NOOP"], dict | None, str]:
    """在同用户 + 同类型候选冲突集中裁决动作，执行权威保护不变量。"""
    for row in existing_rows:
        if row["content_hash"] == new_hash:
            return "NOOP", row, "duplicate_content"
    if not existing_rows:
        return "ADD", None, ""

    target = existing_rows[0]  # 已按标签重叠度 DESC, created_at DESC 排序
    if AUTHORITY_RANK[new_source_type] < AUTHORITY_RANK[target["source_type"]]:
        return "NOOP", target, "authority_protected"
    return "SUPERSEDE", target, ""
```

```python
# 拟调整: apps/memory/src/compass_memory/items.py — 幂等、隐式防重抽、单事务 SUPERSEDE 与撤销回滚（设计示意）
with connect() as db:
    if request.idempotency_key:
        existed = db.execute(
            "SELECT id, valid_to, version FROM memory_items WHERE tenant_id=%(tenant)s AND idempotency_key=%(ikey)s",
            {"tenant": scope.tenant_id, "ikey": request.idempotency_key},
        ).fetchone()
        if existed:
            return Saved(memory_id=existed["id"], valid_to=_iso(existed["valid_to"]),
                         version=existed["version"], operation="NOOP", default_ttl_applied=False)

    # 负反馈防重抽仅拦截 implicit_*，绝不拦截 explicit / manual_ui
    if request.source_type.startswith("implicit"):
        revoked = db.execute(
            """SELECT 1 FROM memory_items WHERE tenant_id=%(tenant)s AND workspace_id=%(workspace)s
               AND user_id=%(user)s AND status='deleted' AND content_hash=%(chash)s
               AND invalidated_at > now() - interval '90 days' LIMIT 1""",
            scope.params() | {"chash": chash},
        ).fetchone()
        if revoked:
            return Saved(saved=False, memory_id=None, valid_to="", version=0,
                         operation="NOOP", default_ttl_applied=False, rejected_reason="revoked_by_user")

    # 单事务 SUPERSEDE：先 INSERT v+1，再标旧版 superseded 并写 superseded_by
    new_version = (target["version"] + 1) if op == "SUPERSEDE" else 1
    inserted = db.execute("INSERT INTO memory_items (...) VALUES (...) RETURNING id, valid_to", ...).fetchone()
    if op == "SUPERSEDE":
        db.execute(
            "UPDATE memory_items SET status='superseded', superseded_by=%(new_id)s, invalidated_at=now(), updated_at=now() WHERE id=%(old_id)s",
            {"new_id": inserted["id"], "old_id": target["id"]},
        )

# 撤销/删除：单事务软删当前条 + 自动恢复被其替代的旧版 v1
def delete_item_with_rollback(scope: Scope, item_id: UUID):
    with connect() as db:
        deleted = db.execute(
            """UPDATE memory_items SET status='deleted', invalidated_at=now(), updated_at=now()
               WHERE id=%(id)s AND tenant_id=%(tenant)s AND workspace_id=%(workspace)s
                 AND user_id=%(user)s AND status IN ('active', 'expired') RETURNING id""",
            scope.params() | {"id": item_id},
        ).fetchone()
        restored_id = None
        if deleted:
            prev = db.execute(
                """UPDATE memory_items SET status='active', superseded_by=NULL, invalidated_at=NULL, updated_at=now()
                   WHERE superseded_by=%(id)s AND tenant_id=%(tenant)s AND user_id=%(user)s AND status='superseded'
                   RETURNING id""",
                scope.params() | {"id": item_id},
            ).fetchone()
            restored_id = prev["id"] if prev else None
    return {"deleted_count": 1 if deleted else 0, "restored_id": restored_id}
```

```python
# 拟新增: apps/agent/src/compass_agent/memory/extractor.py — 意图门禁与极克制双职责过滤（设计示意）
IMPLICIT_FALLBACK_TYPES = {"user_preference", "entity_alias"}
TRACE_DELIVERABLES = {"data_analysis", "business_report"}


def allowed_implicit_types(response_mode: str, deliverable: str, difficulty: str) -> set[str]:
    if response_mode in {"refuse", "handoff", "clarify"} or deliverable == "clarify":
        return set()
    if deliverable == "business_qa" and difficulty == "L1":
        return set()
    if deliverable in TRACE_DELIVERABLES:
        return IMPLICIT_FALLBACK_TYPES | {"decision_trace"}
    if deliverable in {"dashboard", "existing"}:
        return IMPLICIT_FALLBACK_TYPES
    return set()


def filter_candidates(candidates: list[dict], allowed: set[str], *, min_conf: float = 0.85) -> list[dict]:
    """强制执行宁可漏抽、绝不错抽：兜底 <= 1 条，有证归因 <= 1 条，总计 <= 2 条。"""
    fallbacks, traces = [], []
    for item in sorted(candidates, key=lambda x: x.get("confidence", 0.0), reverse=True):
        mtype = item.get("memory_type")
        if mtype not in allowed or item.get("confidence", 0.0) < min_conf:
            continue
        if mtype == "decision_trace" and len(traces) < 1:
            traces.append(item)
        elif mtype in IMPLICIT_FALLBACK_TYPES and len(fallbacks) < 1:
            fallbacks.append(item)
    return (fallbacks + traces)[:2]
```

---

## 3. 风险评估

| 风险与触发条件 | 影响 | 缓解措施 | 验证方式 |
| --- | --- | --- | --- |
| **写前放开内容级拦截后，用户输入异常文本被落盘** | 个人记忆列表混入非预期条目 | 显式写入带 Chat 一键「撤销」轻提示条；「我的记忆」支持随时编辑/删除；隐式抽取有 Prompt 软约束 + `confidence >= 0.85` + ≤ 2 条/Run 硬门禁 | AC-01、AC-03、AC-04 集成与 E2E 验证 |
| **迁移 `0002` 遗漏 `compass_memory_runtime` 列级 `UPDATE` 或新表权限** | `SUPERSEDE`、撤销回滚、UI 编辑或切换自动提炼开关时报 `InsufficientPrivilege` | 在 `0002` 显式追加两张表的最小列级 `GRANT`，并用 `compass_memory_runtime` 受限账号跑真实 PG 17 全链路测试 | 真实 PostgreSQL 17 集成测试（`test_foundation.py` 扩展） |
| **隐式抽取误将口头讨论写入 `action_tracking` 或拖慢主对话** | 制造虚假复盘或增加对话时延 | 代码侧白名单硬剔除 `action_tracking / analytical_heuristic / business_exception`；异步任务与主 Run 解耦、失败最多重试 3 次静默告警 | `test_memory_extractor.py` 意图门禁、白名单与超时降级单测 |
| **已保存偏好/近期关注导致显式大盘查询被缩窄范围** | 回答范围偏离用户本轮显式要求 | 更新 `memory-policy.md` 固化 BR-06 优先级铁律，并在首页新增 `lesson33-priority-guard.md` 案例回归验证 | 首页 Showcase 端到端验收 |

---

## 4. 兼容性考量

| 端与版本/协议组合 | 是否兼容及依据 | breaking change / 旧端行为 | 上线顺序 |
| --- | --- | --- | --- |
| `apps/agent` L32 `memory_save` → `apps/memory` `0002` | **完全向后兼容**：`NewItem` 新增字段均有默认值，`Saved` 保留既有字段 | 无 breaking change；旧调用默认 `source_type='explicit'`、`confidence=1.0` | 先执行 `memory/main` 迁移 `0002` 并重启 `apps/memory`，再发布 `apps/agent` 与 `apps/web` |
| `memory/main` `0001` 存量记录 → `0002` | **完全兼容**：新增列均带默认值或可空，`VISIBLE` 过滤条件保持兼容 | `downgrade()` 删除 `memory_user_settings`、新增索引与列并恢复原 `status` 约束与 `GRANT` | 标准 Alembic `upgrade head`，验证 `downgrade` 可逆 |

---

## 5. 任务分解

| 任务 | 关联模块 / 决策 | 变更文件（新增 / 修改） | 前置依赖 | 交付物与验收条件 |
| --- | --- | --- | --- | --- |
| **T1：`memory/main` 增量迁移 `0002` 与受限权限扩展** | `apps/memory/db/main/` · D1, D4, D5 | 新增 `0002_write_pipeline_evolution.py`、`sql/upgrades/0001__0002_write_pipeline_evolution.sql`；更新 `sql/bootstrap.sql`、`sql/manifest.json`、`database.py` | L32 `0001` | 真实 PG 17 空库安装、带 `0001` 旧数据升级、`bootstrap.sql` 一致性、`downgrade()` 与运行账号零 DDL 校验全绿 |
| **T2：`apps/memory` 四步 Write Pipeline、撤销回滚与设置 API** | `apps/memory` · D2, D4, D5 | 新增 `compass_memory/pipeline.py`、`tests/test_pipeline.py`；修改 `items.py`、`main.py`、`tests/test_memory_api.py` | T1 | 通过 AC-02（相对时间 + 3 次重试幂等）、AC-03（`SUPERSEDE` 原子版本链 + 权威保护 + 撤销恢复 `v1` + 隐式防重抽不拦显式）及设置开关读写 |
| **T3：`apps/agent` 极克制终态异步抽取、Prompt 约束与工具透传** | `apps/agent` · D3 | 新增 `compass_agent/memory/extractor.py`、`prompts/support/memory/extract-run.md`、`tests/test_memory_extractor.py`；修改 `memory/client.py`、`runtime/durable_service.py`、`tools/builtin/memory_save/__init__.py`、`tools/builtin/memory_forget/__init__.py`、`prompts/tools/memory_save.json`、`prompts/shared/fragments/memory-policy.md` | T2 | 通过 AC-01（意图分流跳过 `L1 qa/refuse`、单 Run ≤ 2 条、置信度 ≥ 0.85、零误抽 `action_tracking`、主对话 P95 延迟增量 0ms），工具回执正确透传 `operation/version/restored_id` |
| **T4：`apps/web` BFF、个人「我的记忆」页面与 Chat 轻反馈条** | `apps/web` · D1, D4 | 新增 `app/api/memory/items/route.ts`、`[id]/route.ts`、`settings/route.ts`、`features/memory/memory-list-page.tsx`；修改 `components/product-content.tsx`、`components/analysis-run-turn.tsx` | T2, T3 | 通过 AC-04（个人单列表 CRUD、来源徽章、编辑升格、生效中/已过期切换与续期、自动提炼开关、跨用户 403、Chat 撤销回滚轻提示条） |
| **T5：分析首页第 33 课 Showcase 案例卡片与 E2E 验证** | `apps/agent/promptops` + `apps/web/tests/e2e` · D6 | 新增 `prompts/support/starters/analysis/lesson33-{save-v1,supersede-v2,async-extract,priority-guard}.md`；更新 `promptops/analysis_showcases.json`、`promptops/catalog.py`（如适用）与 Playwright E2E 用例 | T3, T4 | 分析首页展示「第 33 课 · 分层记忆抽取与存储架构」4 张案例卡且点击可端到端跑通写入、演化撤销、异步归档与防负向污染演示 |
