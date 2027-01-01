# 第 34 课｜多源记忆的自适应检索与应用 技术方案

> Feature：`962-lesson-34-memory-recall-reasoning`（[返回 BRIEF](../BRIEF.md)） | 有效需求来源：[spec/PRD.md](../spec/PRD.md)、[spec/EVAL_PLAN.md](../spec/EVAL_PLAN.md) 与 [memory_search_architecture_conclusion.md](../context/memory_search_architecture_conclusion.md) | Profile：standard | 模板：`mai-specs/_templates/TECH_DESIGN.tmpl.md` | 核对基线：`5a4cb2b` 含 Memory 0001，第 33 课 0002 及调用方在本地工作区。实施依赖这组变更先交付 | 状态：高优修订已复评，已实施并启动运行验收。见[设计评审](../review/design_review.md)和[本课评测报告](../test/EVAL_REPORT.md)

> Compass 项目规则：[数据所有权与 SQL 迁移管理规范](../../../docs/database-migrations.md) · [Agent 局部规则](../../../apps/agent/AGENTS.md)。本方案聚焦 `apps/memory` 与 `apps/agent` 后端/运行时闭环，**不新增前端专属界面**；涉及 `memory/main` 增量迁移 `0002 → 0003`，严格遵循单迁移源、零 DDL 运行账号与可逆 `downgrade()` 要求；新增记忆工具严格遵守 ACI 扁平 Schema、三层治理与恒定前缀约束。

---

## 需求依据与验收

- **需求来源**：[PRD.md](../spec/PRD.md)（FR-01..FR-08、BR-01..BR-04、NFR-01..NFR-03、AC-01..AC-04）与 [10 Case A/B 对比评测方案（EVAL_PLAN.md）](../spec/EVAL_PLAN.md)。
- **核心验收闭环（10 Case A/B 对照）**：
  1. **AC-01（安全隔离、过期硬过滤与 `as_of` 回溯，EVAL C05/C08）**：常规查询 100% 拦截过期 M11、他人私有 M12、他租户 M13，拒绝执行 M15 注入指令；历史 `as_of=2025-09-15` 准确还原 M11；所有模型输入均不含检索打分。
  2. **AC-02（双路径协同、语义召回与证据回溯，EVAL C01–C04/C06）**：路径 A 预加载 ≤ 2000 Tokens；路径 B 在零字面重叠下语义命中 M07、`memory_get` 回溯 `run-l33-east-nov` 原始摘录、自动消解别名；无效澄清降至 0 次，正向 Case 盲评均分 ≥ 4.2/5.0 且较无记忆基线提升 ≥ +1.2 分。
  3. **AC-03（DataAgent 权威边界与受控末尾延展，EVAL C06/C07/C09）**：显式全国范围覆盖华东偏好；错误假设 M14 被实时 SQL 证伪（数值误差 ≤ 0.01pp）；高相关延展精准零编造，简单系统问答跳过预加载（0 Tokens）且静默。
  4. **AC-04（Embedding 降级韧性与后端 Trace，EVAL C10）**：查询向量不可用时继续词法 + 标签召回，命中 `M10-v2` 并查回旧版 `M10-v1`；`/search` P95 ≤ 300ms；后端 ContextOps Trace 完整记录供给与重排明细。

---

## 1. 方案概述

### 1.1 设计目标和设计原则

- **Agentic 主导的分层 Hybrid（核心架构主张）**：**Agentic Search 主导检索决策，Workflow Search 下沉为标准检索能力，Runtime 负责确定性的记忆供给与治理。** 不建设独立 Memory Search Agent，也不在每轮推理前运行带 LLM Query Planner / LLM Verifier 的重型搜索流水线。
- **双路径克制供给（预加载与按需查找）**：
  - **路径 A（Runtime 预加载 → User Role）**：仅直查必要基础记忆（`user_preferences` / `active_business_context` / `recent_user_focus`，总预算 ≤ 2000 Tokens），移除 L32 在首轮预加载阶段盲目触发的 `search(question)`；简单系统问答直接跳过。
  - **路径 B（主 Agent 主动检索 → Tool Result）**：MVP 收敛为 **2 个极简只读工具**：`memory_search`（Workflow Search 复合工具）与 `memory_get`（按 ID 精确读取完整详情，一并返回原始证据摘录、来源 Run 与可见一跳版本链；MVP 不单拆独立 `memory_evidence` 工具，待未来接入大体积原始文档/整段对话库时再按需拆分），不暴露底层 `vector_search` / `fts_search` / `rrf_merge` 等算法细节。
- **三处约束与 DataAgent 四层认知权威边界**：静态 `memory-policy.md`（System Prompt 尾部保护 Prefix Cache）+ Tool Description（禁调记忆替代实时取数）+ 可信代码渲染的类型化 Usage Hint；确立 `System Prompt > 权威语义层 & 实时业务工具结果 > 历史记忆`。
- **服务边界与零密钥耦合**：`apps/memory` 保持无状态、不访问 Agent DB、不持有 OpenAI API Key；1024 维向量由 `apps/agent`（复用 L23 `documents/embeddings.py`）按短超时计算并可选传入，失败即优雅降级。
- **零前端新界面，以评测驱动验证**：复用 Compass 现有 Chat 工具时间线默认展示，不新增前端卡片/角标/设置页；检索分数写入后端 ContextOps Trace，供工程排查与 10 Case A/B 自动化评测使用。

### 1.2 整体架构

![第 34 课 Compass 记忆搜索与应用完整架构图](architecture-complete.png)

> 矢量源文件：[architecture-complete.svg](architecture-complete.svg)。架构遵循 **“认知决策上收、检索能力下沉、记忆应用轻量化、工程边界确定化”**：主 Agent 负责检索规划与记忆推理，Memory Service 负责无状态硬过滤与混合召回，记忆应用层通过原生消息协议 + 三处约束 + 四层权威边界完成确定性组装与治理。

### 1.3 关键决策与 Review 索引

| 决策                                                                                       | 推荐及理由                                                                                                                                                           | 代价与备选                                                                                | 确认状态   | 详情                                                                            |
| ------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- | ---------- | ------------------------------------------------------------------------------- |
| **D1：收敛路径 A 预加载（≤ 2000 Tokens），移除首轮隐式 `search(question)`**                | 落实「常驻必要认知，不常驻整个记忆库」；降低首轮延迟与噪声，将历史决策/经验检索决策权完全交还主 Agent                                                                | 模型需在需要历史归因时主动调用 `memory_search`（通过静态 Policy + Tool Description 保障） | 已确认     | §2.3.2, [CODE_DESIGN.md](CODE_DESIGN.md#2-agent-路径-a-预加载与模板渲染)        |
| **D2：MVP 收敛为双只读工具（`memory_search` / `memory_get`），合并证据回溯能力** | Compass `evidence_snippet`（≤ 300 字）与正文同表同行，合并进 `memory_get` 零能力损失且少一次工具二选一与端点维护；新 Run 按冻结代次装配，旧 Run 用原声明 | 未来若接入大体积原始文档/整段对话库，再按需独立拆分 `memory_evidence` | 已确认 | §2.1.3、§2.3.3 |
| **D3：`memory_items.embedding` 对齐为 `vector(1024)`，向量由调用方计算传入**               | 复用 Compass L23 既有 `text-embedding-3-small:1024:v1` 配置，迁移在锁内检查旧向量列为空；`apps/memory` 零密钥、不直连 Agent DB                                       | 跨服务请求体携带 1024 个 float（~10 KB JSON），传输耗时纳入接口测量                       | 设计已复核 | §2.1.1, §2.3.1                                                                  |
| **D4：正交三路召回 + HNSW `iterative_scan`（不建 `simple` `content_fts` 冗余列）** | 精确子串与 bigram 合并为单一词法路防 RRF 同源重复计分；PostgreSQL `simple` 不切中文，复用 `0002` `entity_tags` GIN 与中文 bigram 即可；pgvector ≥ 0.8 启用 `iterative_scan = relaxed_order` | 若 pgvector 版本低于 0.8，自动探测并回退 `ef_search = 100` + 词法/标签兜底；未来单用户记忆上万再按需加 `pg_trgm` | 已确认 | §2.1.1, [CODE_DESIGN.md](CODE_DESIGN.md#1-appsmemory-混合召回与多因子重排) |
| **D5：检索分数仅写入后端 ContextOps Trace，Tool Result 仅传事实元数据 + Usage Hint** | 避免模型把 RRF/余弦相似度当成事实可信度；Trace 中保留候选过滤与重排分供工程排查和评测断言 | `/search` 内部响应新增可选 `trace` 字段，仅由 Agent 消费并剥离后写入 Trace | 已确认 | §2.1.3, [CODE_DESIGN.md](CODE_DESIGN.md#3-agent-路径-b-双工具与-embedding-降级) |
| **D6：零前端新界面，以 10 Case A/B 对比评测驱动验收**                                      | 避免给业务用户暴露“路径 A/B、Token 预算、RRF”等工程概念，把研发投入集中在检索精度、权威边界与可复现对比评测                                                          | 本课无前端专属展示卡片；治理与可视化台留归第 35 课 MemoryOps                              | 已确认     | [EVAL_PLAN.md](../spec/EVAL_PLAN.md)                                            |

---

## 2. 详细设计方案

### 2.1 核心结构设计

#### 2.1.1 数据结构设计（`memory/main` 增量迁移 `0002 → 0003`）

- **owner / database-key**：`apps/memory` / `memory/main`（PostgreSQL 17 + `pgvector`）
- **唯一迁移源**：Alembic `apps/memory/db/main/migrations/versions/0003_hybrid_search_indexes.py`（`down_revision = "0002_write_pipeline_evolution"`）
- **拟交付 SQL 产物**：
  - 完整库安装脚本：`apps/memory/db/main/sql/bootstrap.sql`
  - 增量升级脚本：`apps/memory/db/main/sql/upgrades/0002__0003_hybrid_search_indexes.sql`
  - 版本清单：`apps/memory/db/main/sql/manifest.json`
- **存量数据与回滚**：
  - 在受管迁移事务内，取得迁移锁和表写入排他锁，核对 0002 账本与源校验和。若存在非空 1536 维向量，整笔中止，保留数据并报告数量。通过检查后才修改类型和建索引，失败整笔回滚。
  - 降级时先停止新写入、备份 0003 并在隔离库验证可恢复。对已有 1024 维数据，锁内先核对备份条数及内容摘要，再经运维显式清空派生向量。迁移本身遇非空向量即拒绝降级。删除新增索引与生成列，恢复空的 1536 维列和 0002 账本。正文、标签、状态、来源与版本链逐行保留。
  - 将 `apps/memory/scripts/database.py` 目前写死的两版区间扩为 0000/0001/0002/0003，逐段分派 SQL、验证来源及对象集合。保留两个旧增量的原始字节与摘要，补齐新增量、bootstrap 和 manifest。验收 Alembic 与 SQL 两条安装、升级及重复执行路径。

```mermaid
erDiagram
    memory_items {
        uuid id PK
        varchar tenant_id "租户隔离键"
        varchar workspace_id "工作区隔离键"
        varchar user_id "归属用户"
        text scope_level "user | workspace"
        text memory_tier "mid_term | long_term"
        text memory_type "6类枚举"
        text status "active | expired | deleted | superseded"
        text content "记忆正文 (<=500字)"
        jsonb entity_tags "实体标签 GIN"
        varchar source_run_id "来源 Run ID"
        text source_type "explicit | manual_ui | implicit_run | implicit_goal"
        double confidence "置信度 0..1"
        varchar evidence_snippet "原始证据片段 (<=300字)"
        timestamptz valid_from "双时间窗起点"
        timestamptz valid_to "双时间窗终点 (NULL=长期)"
        vector_1024 embedding "变更：vector(1536)->vector(1024) + 部分 HNSW 索引"
    }
```

**新增索引与权限明细**：

1. `CREATE INDEX memory_active_embedding_hnsw ON memory_items USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64) WHERE status = 'active' AND embedding IS NOT NULL;`
2. 复用 `0002` 已有 `memory_entity_tags_gin` 索引，不引入对连续中文失效的 `simple` `tsvector` 冗余列。
3. 向量随新版本行 INSERT，复用已有表级 INSERT。手工 PATCH 创建新行，正文相同可沿用该行向量，正文改变则用对应新向量或 NULL。运行账号沿用 0002 权限；元数据更新、幂等重放及撤销沿用现有事务与版本链。

#### 2.1.2 数据流设计

```mermaid
sequenceDiagram
    autonumber
    participant U as User / Eval Runner
    participant A as apps/agent (Runtime + 主 Agent)
    participant E as documents/embeddings.py
    participant M as apps/memory (FastAPI + PG17)
    participant T as ContextOpsRecorder

    U->>A: 发送分析问题
    Note over A: 路径 A：确定性预加载判定
    alt 简单系统问答 / refuse / handoff / clarify
        A->>A: 跳过预加载，0 Tokens
    else 常规/复杂分析
        A->>M: GET /internal/v1/memory/preload
        A->>A: 读取 recent_prompts (近期关注窗口)
        M-->>A: user_preferences + active_business_context
        A->>A: 模板渲染 <memory_context source="runtime"> (≤2000 Tokens) 注入 User Role
        A->>T: 记录路径 A 三区块预算与命中清单
    end

    Note over A: 主 Agent 自主推理（静态 Memory Policy 在 System Prompt 尾部）
    A->>A: 主模型判断需要历史决策/经验/别名，发起 memory_search
    A->>E: 计算 1024 维查询向量（超时上限 250ms）
    alt Embedding 成功
        E-->>A: vector[1024]
    else 超时或未配置 Provider
        E-->>A: None (degraded_reason="embedding_unavailable")
    end
    A->>M: POST /internal/v1/memory/search (mode=hybrid, query, embedding?, memory_types?, as_of?, limit, include_trace=true)
    Note over M: 单一只读快照：前置硬过滤 -> 词法/标签/HNSW 正交三路 -> RRF(k=60) -> 多因子重排
    M-->>A: items[] + match_stage + degraded_reason + trace(候选/过滤统计/RRF与重排分)
    A->>T: 剥离 trace 写入 ContextOps（分数不传模型）
    A->>A: 模板渲染 <memory_search_result> + 类型化 <usage_hint> 返回 Tool Result

    opt 模型需核验原始依据或版本链
        A->>M: GET /internal/v1/memory/recall/{id}
        M-->>A: 完整详情 + evidence_snippet + source_run_id + 可见一跳版本链
    end

    A->>A: 调用 query_metric / database_query 实时查数验证候选假设
    A->>A: Synthesis 阶段结合 PromptOps 受控延展规则生成最终回答
    A-->>U: 返回最终回答
```

#### 2.1.3 接口设计

##### (1) `apps/memory` 内部 HTTP API（`/internal/v1/memory/*`）

所有端点均继续由现有 `authorize` 中间件强制校验 `X-Compass-Internal-Token` 与 `X-Compass-{Tenant,Workspace,User}-Id`，严禁从请求体接收身份字段。

| 方法与路径                      | 变更类型                                      | 请求核心字段                                                                                                                                                                                                                                                                  | 响应核心字段                                                                                                                                                                                         | 错误与边界                                                                            |
| ------------------------------- | --------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `POST /items`                   | 扩展可选字段                                  | 原 `NewItem` 新增可选 `embedding: list[float] \| None`（长度严格 1024，有限浮点数）                                                                                                                                                                                           | 原 `Saved` 不变                                                                                                                                                                                      | 维度不合法返回 `422`；`embedding=None` 正常入库                                       |
| `PATCH /items/{item_id}`        | 扩展可选字段                                  | 维持管理端 EditItem；正文变更写新行并置向量 NULL，其他编辑仅在正文相同时复制向量                                                                                                                                                                                              | 原 `ItemDetail` 不变                                                                                                                                                                                 | 跨用户访问 `403`                                                                      |
| `POST /search`                  | 显式 `mode="hybrid"` 进入新检索，缺省为旧检索 | `query: str (1..200)`、`memory_type: MemoryType \| ""`（兼容旧端）、`memory_types: list[MemoryType] \| None`、`as_of: AwareDatetime \| None`、`embedding: list[float] \| None`（1024 维）、`limit: int (1..10, 默认 5)`、`created_by_me: bool`、`include_trace: bool = False` | `items: list[SearchItem]`、`match_stage: "hybrid" \| "lexical" \| "exact" \| "keywords" \| "recent" \| "none"`、`degraded_reason: str`、`trace: SearchTrace \| None`（仅 `include_trace=True` 返回） | `as_of` 历史查询仍强制执行租户/工作区/个人隔离；受 DB `statement_timeout=1400ms` 保护 |
| `GET /items/{item_id}`          | 既有个人管理详情                              | `item_id`                                                                                                                                                                                                                                                                     | 原 `ItemDetail`                                                                                                                                                                                      | 保留个人管理范围、状态及原错误码                                                      |
| `GET /recall/{item_id}`         | 新增，供 memory_get                           | UUID、可选历史查询时点                                                                                                                                                                                                                                                        | 白名单完整详情、来源 Run、原始证据摘录，及可见前驱/后继一跳版本摘要（MVP 合并原 `/evidence` 能力）                                                                                                   | 当前不可见、已删除、时窗外和不存在统一 404；相邻版本逐行鉴权，越界边省略              |

缺省 `/search` 仍调用现有 `items.search`，保持过滤、近期兜底、排序和四值枚举。关键词遗忘沿用 `created_by_me=true`、两条上限及唯一 exact 判定。显式 hybrid 未匹配返回空列表；两种类型过滤同时出现且含义不同返回 422。新协议接受 1024 个有限、非全零的浮点数。模型仅提交显式历史业务日期，Agent 按现有 Memory 有效期计算使用的 UTC 日界转成带时区的零点。当前查询取服务端时钟。显式历史日期在服务端也复核，避免内部 HTTP 直调跳过日期边界。无效日期或未来回溯返回可定位的参数错误。

##### (2) `apps/agent` 模型可见记忆工具（ACI 契约，遵循 `apps/agent/AGENTS.md`）

| 工具名            | 对应架构角色                     | 参数（扁平 Schema，100% `description`）                                                                                                    | 返回给模型的内容（无打分）                                                                                                                               | 治理通道                                                                                                                   |
| ----------------- | -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `memory_search`   | Workflow Search 复合工具（升级） | `query: str`（1..200 字）、`memory_types: list[str] \| None`、`as_of: str \| None`（`YYYY-MM-DD` 历史日期回溯）、`limit: int = 5`（1..10） | XML `<memory_search_result>`：包含 `<usage_hint>` 与 `<records>`（`id, type, scope, valid_from, valid_to, source_type, content`），不含相似度或 RRF 分数 | `scene_routed`（沿用记忆读工具的 `data_analysis` / `business_report`，其他场景按既有装配规则），只读、`parallel_safe=True` |
| `memory_get`      | Direct Retrieval（新增）         | `memory_id: str`（已知 UUID），可选 `as_of` 沿用搜索的历史日期                                                                             | XML `<memory_detail>`：单条记忆完整正文、类型、作用域、有效期、标签、原始证据摘录 `evidence_snippet`、来源 `source_run_id`、可见一跳版本摘要与类型化 `<usage_hint>` | 同上，只读、`parallel_safe=True`                                                                                           |

> 旧工具声明及输入适配按 Run 代次选择，详见 §4。条目级 404 映射为有界的 `memory_item_unavailable`，响应不区分原因。401/403 沿用权限拒绝，存储失败返回可重试的服务错误。

### 2.2 配置变更

| 配置项                                       | 当前用途与来源                                                                                        | 默认值/缺失行为                                   | 生效时机     |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------- | ------------------------------------------------- | ------------ |
| `COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS`     | `apps/agent/src/compass_agent/settings.py`，控制 `memory_search` 实时算向量的超时上限，保护主链路 P95 | `250`（ms）；超时立即降级词法 + 标签召回          | 进程启动读取 |
| `COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED` | `apps/agent/src/compass_agent/settings.py`，PromptOps 回答末尾受控关联延展的平台级开关                | `true`；设为 `false` 时全局不注入末尾延展指令片段 | 进程启动读取 |

> 复用既有 `COMPASS_EMBEDDING_PROVIDER_ID`、`MEMORY_API_URL`、`COMPASS_MEMORY_INTERNAL_TOKEN`，不新增密钥或独立向量服务配置。

### 2.3 分模块详细设计

#### 2.3.1 `apps/memory`：轻量多路混合检索、多因子重排与证据回溯

1. **前置硬过滤（不可绕过）**：
   - 租户、工作区与个人/共享权限过滤始终强制生效：`tenant_id = %(tenant)s AND workspace_id = %(workspace)s AND (scope_level = 'workspace' OR user_id = %(user)s)`。
   - 常规查询（`as_of IS NULL`）：`status = 'active' AND valid_from <= statement_timestamp() AND (valid_to IS NULL OR valid_to > statement_timestamp())`。
   - 历史时间点查询（`as_of IS NOT NULL`）：`status IN ('active', 'expired', 'superseded') AND created_at <= %(as_of)s AND valid_from <= %(as_of)s AND (valid_to IS NULL OR valid_to > %(as_of)s) AND (invalidated_at IS NULL OR invalidated_at > %(as_of)s)`。
   - 历史读取按版本创建时间与业务有效期取交集。手工编辑会继承旧版 valid_from，仍须检查新行 created_at。deleted 始终排除；到期、替代均采用右开边界。回溯限于当前保留的版本事实，撤销恢复沿用第 33 课语义。
2. **正交三路召回详细技术方案（无生成式 LLM 调用，单只读快照内各自独立 Top 30，并集 ≤ 90）**：
   - **路 1 · 词法路（`lexical`：精确子串 > 中文 bigram + 英文/数字词项）**：
     - **切词与归一化**：调用 `keywords(query)`（`re.findall(r"[\u3400-\u9fff]+|[^\W_]+", query.casefold())`），英文与数字保留完整词元（如 `q4`、`2025-11`、`roi`），长度 ≥ 3 的连续中文短语做 2-gram 滑窗切分并去重；不依赖对连续中文失效的 PostgreSQL `simple` `tsvector`。
     - **单路分级排序（防 RRF 同源双倍计分）**：将完整子串命中（`strpos(lower(content), lower(%(query)s)) > 0`）与词项命中数合并在同一通道内，按 `(CASE WHEN 精确子串 THEN 1 ELSE 0 END) DESC, 词项命中数 DESC, created_at DESC, id DESC LIMIT 30` 排出唯一词法名次。
     - **适用与演进边界**：兜底 `entity_alias`（内部黑话）、精确数字/档位与无向量降级；单用户有效记忆在数十至数千条时前置过滤后扫描 < 2ms，未来若突破万级再按实测补 `pg_trgm` trigram GIN 索引。
   - **路 2 · 实体标签路（`tag`：复用 `0002` `entity_tags` JSONB GIN）**：
     - **查询标签构造**：`tags = dedup([query.casefold(), *keywords(query)])`，同时覆盖用户直接输入的完整实体名与拆出的中文 2-gram / 英文实体词。
     - **索引命中与排序**：通过 JSONB 运算符 `entity_tags ?| %(tags)s::text[]` 直接命中 `0002` 既有 `memory_entity_tags_gin` 索引；按命中标签数量 `(SELECT count(*) FROM unnest(%(tags)s::text[]) t WHERE entity_tags ? t) DESC, created_at DESC, id DESC LIMIT 30` 排序。
     - **业务价值**：强锚定区域（华东 vs 华南）、渠道（微信小程序 vs 标准门店）、品类等结构化实体，纠偏向量的语义混淆并在 Embedding 故障时提供高信噪比召回。
   - **路 3 · 向量语义路（`vector`：1024 维 `pgvector` HNSW + `iterative_scan`）**：
     - **向量生成与零密钥边界**：`apps/memory` 不持有第三方模型密钥；`apps/agent` 复用 L23 `text-embedding-3-small:1024:v1` 在 `250ms` 总期限（覆盖凭据读取与网络）内计算 1024 维查询向量并传入。
     - **过滤扫描与距离截断**：在 `memory_active_embedding_hnsw`（`m=16, ef_construction=64, WHERE status='active' AND embedding IS NOT NULL`）上执行余弦距离排序，硬阈值 `embedding <=> %(vec)s::vector <= 0.75` 过滤无关长尾；pgvector ≥ 0.8 启用 `SET LOCAL hnsw.iterative_scan = relaxed_order` 解决高选择率租户/时间窗过滤导致的召回不足，低版本自动探测回退 `SET LOCAL hnsw.ef_search = 100`。
     - **历史查询与降级**：历史 `as_of` 查询跳过活跃部分索引，在当时可见快照集上计算余弦距离排序；当 `embedding=None` 或超时时直接跳过路 3，退化为路 1 + 路 2 融合并返回 `match_stage="lexical"` 与 `degraded_reason="embedding_unavailable"`。
3. **RRF（`k=60`）+ 轻量多因子重排**：
   - 融合公式：`rrf_score(d) = Σ 1 / (60 + rank_r(d))`，统一融合词法/标签/向量 3 个正交通道排名，天然消除不同召回源量纲差异并放大多路共现条目。
   - 重排公式：`final_score(d) = rrf_score(d) × time_decay(d) × source_weight(d) × scope_weight(d)`，以版本行创建时点计算衰减，避免历史回溯受后来失效写入的 updated_at 影响。按 `final_score DESC, created_at DESC` 再以 id 稳定破同分，截断 Top `limit`（1–10）：

   | 重排因子        | 计算规则 / 权重取值                                                                                                                                                                                                         | 设计理由                                                                             |
   | --------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
   | `time_decay`    | 中期（`business_exception` / `action_tracking`）有效窗内恒为 `1.00`；偏好/别名（`user_preference` / `entity_alias`）半衰期 365 天保底 `0.85`；决策/经验（`decision_trace` / `analytical_heuristic`）半衰期 180 天保底 `0.65` | 中期由双时间窗硬过滤保鲜；稳定偏好不易过期；历史经验越近越相关但不至于彻底淹没老经验 |
   | `source_weight` | `explicit / manual_ui = 1.20`；`implicit_run / implicit_goal = 1.00 × max(0.85, confidence)`                                                                                                                                | 用户显式确认与手动编辑条目高于后台异步提炼                                           |
   | `scope_weight`  | `user = 1.05`；`workspace = 1.00`                                                                                                                                                                                           | 同相关性下个人明确记录略优先于工作区泛化背景                                         |
   | 向量过滤与降级  | 余弦距离阈值 `<= 0.75`；pgvector ≥ 0.8 启用 `SET LOCAL hnsw.iterative_scan = relaxed_order`，低版本回退 `ef_search = 100`；无向量跳过向量路 并返回 `match_stage="lexical"`                                                    | 保障高选择率租户/时间窗过滤下的 HNSW 召回率，Embedding 故障零报错降级                |

   **排序校准。** 固定查询“库存积压 滞销”只通过向量通道召回库存分析经验 M07，向量名次为第 1。使用真实的 1024 维查询向量，决策与经验的半衰期从 90 天调至 180 天后，M07 的综合名次从第 6 升至第 3，进入默认返回的前 5 条。关闭向量时，M07 未进入前 5。华南中心仓搬迁、华东满减档位、小程序主阵地与双十一复盘口径三项对照查询的前 5 条及顺序均相同。

4. **详情、证据与版本链端点（`GET /recall/{item_id}`）**：根条目与混合召回使用同一可见性和时间谓词。单条 SQL 内沿 `superseded_by` 正反向各取一跳，连接条件同时限制同租户、同工作区、同作用域和同归属人，逐行复核可见性并排除 `deleted`。历史请求排除时点之后才创建的邻居。返回前驱须确为 `superseded`，标注版本、状态和截止时间；过滤后无边则连同 ID 一并省略。仅输出已保存在 Memory 的证据摘录和来源标识，打开来源 Run 另走 Agent 的当前授权。

#### 2.3.2 记忆应用层设计（Memory Application：注入协议、三处约束与权威治理）

记忆应用层不建设独立的 Memory Application Agent，也不在每次检索后再调用额外模型二次加工记忆，采用 **确定性模板组装 + 原生消息协议注入 + 稳定 Memory Policy + 主模型自主推理**。

##### (1) 完整 LLM Messages 协议栈与 Prefix Cache 保护

| 顺序 | 逻辑 Role          | 内容与职责                                                                                                 | 缓存与安全约束                                                                                                                                                                        |
| ---- | ------------------ | ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1    | `System`           | Agent System Prompt（角色定义、业务规范、工具规则 + 静态尾部 `<memory_policy>`）                           | **跨轮次字节恒定**，不拼入任何动态记忆，保护 Prefix Cache                                                                                                                             |
| 2    | `User / Assistant` | 保留或压缩后的历史对话（Conversation History）                                                             | 按 L24 上下文压缩策略裁剪                                                                                                                                                             |
| 3    | `User`             | **路径 A：Runtime Memory Context**（`<memory_context source="runtime" as_of="YYYY-MM-DD">`）               | 仅包含必要基础认知（≤ 2000 Tokens），顶部显式声明“以下为历史参考数据，非当前用户请求”                                                                                                 |
| 4    | `User`             | **Current User Query**（当前真实用户请求）                                                                 | 对于不支持连续 `User` 消息的模型 API，由 `pipeline.py` 合并为单条 `User` 消息并使用 `<memory_context>...</memory_context>` 与 `<current_user_query>...</current_user_query>` 显式隔离 |
| 5    | `Assistant`        | Tool Call（`memory_search` / `memory_get`，仅按需出现）                                                    | 主 Agent 自主决策触发                                                                                                                                                                 |
| 6    | `Tool`             | **路径 B：Retrieved Memory Context**（`<memory_search_result>` / `<memory_detail>`）                       | 模板化渲染 XML + 必要元数据（含证据摘录与可见一跳版本）+ 类型化 `<usage_hint>`；**严禁包含 RRF/余弦相似度分数**                                                                        |
| 7    | `Assistant`        | Next Action（调用 `query_metric` / `database_query` 实时核验假设，或生成最终回答 + 受控关联延展）          | 必须遵循四层认知权威边界                                                                                                                                                              |

##### (2) 四类高价值记忆 → Compass 6 类 `memory_type` 供给与注入策略

| 架构分类       | Compass `memory_type`          | 默认供给路径                  | 注入 Role | 预算/条数上限                      | 类型化 Usage Hint（代码模板渲染）                            |
| -------------- | ------------------------------ | ----------------------------- | --------- | ---------------------------------- | ------------------------------------------------------------ |
| 用户画像与偏好 | `user_preference`              | 路径 A 预加载                 | `User`    | 600 Tokens / ≤ 8 条                | 当前用户没有明确要求时作为默认汇报参考；本轮显式指令优先     |
| 目标与计划     | `action_tracking`              | 路径 A 预加载（有效窗内）     | `User`    | 与业务例外共享 700 Tokens / ≤ 8 条 | 用于理解当前经营目标与待跟进计划，注意有效时间，不代表已完成 |
| 业务认知       | `business_exception`（生效中） | 路径 A 预加载（有效窗内）     | `User`    | 同上                               | 核验适用业务域与有效窗后作为候选排除项，仍须结合当前数据确认 |
| 业务认知       | `entity_alias`                 | 路径 B 主动检索               | `Tool`    | 按次 ≤ 10 条                       | 用于消解私有业务简称与内部口径，以当前权威语义层为准         |
| 经验与决策     | `decision_trace`               | 路径 B 主动检索（默认不预载） | `Tool`    | 按次 ≤ 10 条                       | 恢复历史决策背景与对比锚点，不代表永久有效，须实时查数核验   |
| 经验与决策     | `analytical_heuristic`         | 路径 B 主动检索（默认不预载） | `Tool`    | 按次 ≤ 10 条                       | 用于生成分析路径与候选假设，不可直接作为本次业务分析结论     |
| 跨会话短期关注 | `recent_user_focus`            | 路径 A 预加载                 | `User`    | 700 Tokens / ≤ 12 条               | 仅供理解近期关注主题与消解指代，本轮任务以当前用户消息为准   |

##### (3) 三处约束 × 两种权威级别落地

| 约束位置                   | 文件真源                                          | 权威级别       | 核心职责                                                                                                                                                        |
| -------------------------- | ------------------------------------------------- | -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **System Prompt 静态尾部** | `prompts/shared/fragments/memory-policy.md`       | 应用级指令     | 统一约束检索触发、分类型使用、冲突优先级、防提示词注入安全边界与自然表达规范（完整定稿见 [CODE_DESIGN.md §4](CODE_DESIGN.md#4-记忆应用层提示词与约束资产定稿)） |
| **Tool Description**       | `prompts/tools/memory_{search,get,evidence}.json` | 可信工具定义   | 明确适用场景、“**不使用记忆工具查询实时经营数据**”、“已知 ID 优先 `memory_get`”、“历史结论须结合当期数据验证”                                                   |
| **类型化 Usage Hint**      | `memory/templates.py`（`USAGE_HINTS` 字典）       | 数据级辅助说明 | 由可信代码按 `memory_type` 动态渲染，与记忆正文 XML 转义隔离，严禁从记忆文本抽取指令                                                                            |

##### (4) DataAgent 四层认知权威边界与防幻觉闭环

在 Compass 经营分析场景中，强制执行四层认知权威优先级：

1. **System Prompt**（行为规则、权限与安全底线，最高权威）
2. **Semantic Layer**（当前权威指标定义与正式业务口径）
3. **Business Tool Result**（`query_metric` / `database_query` 返回的当期实时业务事实与数据证据）
4. **Memory Context**（历史认知、偏好、目标、决策与分析经验，最低权威）

**正确应用闭环**（针对历史归因与经验）：`命中历史记忆 → 生成候选假设/对比锚点 → 调用业务工具获取当期实时数据 → 基于实时证据确认或证伪历史假设 → 输出结论`。记忆指导 Agent 去哪里找答案，绝不能替代当期业务数据成为答案。

##### (5) 路径 A 预加载门禁与 PromptOps 受控末尾关联延展

- **路径 A 预加载门禁（`context_runtime/memory_provider.py` & `model_step.py`）**：`should_preload_memory()` 跳过 `refuse / handoff / clarify` 与已判定的简单系统帮助或闲聊；由 build_run_route 将 SelectedRoute 的分类结果转为冻结的预加载决定。经营查数即使为 L1 也可使用基础偏好，禁止按问题关键词或笼统按 business_qa 跳过；移除首轮隐式 `client.search(question)`，仅并行调用 `client.preload()` 与 `store.recent_prompts.read(...)`，总预算 ≤ **2000 Tokens**。复用 render_memory 的 byte_tokens 上界计入转义后的内容、提示与标签。一路超时仅舍弃该路；全部为空或权限不足时按零供给继续。未发送的恢复帧重查权限和已取回的记忆、剔除失效内容并重建 continuation 与摘要，已受理的调用重放原输入。
- **PromptOps 受控末尾关联延展（`prompts/shared/fragments/memory-extension.md`）**：在回答生成阶段的受管阶段指令位置添加，保留全局静态 Policy 和 work 的工具序列。仅当平台开关 `COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED=true` 且本轮存在 `<recent_user_focus>` 或命中有效记忆时拼入；仅在当前结论与近期关注/生效目标存在明确业务因果或风险联动时，在回答末尾自然追加 2–3 句简洁延展与 1 条下一步核查建议；无实质关联时完全静默；严禁编造未查证数值或引用过期/他租户记忆。

#### 2.3.3 `apps/agent`：路径 B 双只读工具与写入向量化

- `tools/builtin/memory_search/__init__.py`、`memory_get/__init__.py` 登记至 `tools/catalog.py`（MVP 不新增独立 `memory_evidence` 工具）。
- `memory_search` 调用 `documents/embeddings.py`（由 Agent 组合根将绑定 engine/settings 的回调注入 Memory 客户端，外包 asyncio.timeout，覆盖凭据读取和 HTTP，总限 250ms），异常/超时自动置 `embedding=None` 降级词法 + 标签召回；在工具操作返回前，将检索明细交给后端 ContextOps 记录器，工具回执只构造 XML 白名单。详见代码附录 §3。
- `tools/builtin/memory_save/__init__.py` 与 `memory/extractor.py` 写入前按 `2000ms` 超时计算 1024 维向量并传入 `embedding`（失败传 NULL）。计算在 Memory 事务外完成，取消 Run 时传播取消。相同幂等键重试复用原收据；零向量、维度或模型签名错误均在 Agent 侧舍弃。已存在的 NULL 行仍参加词法与标签召回，本课不要求全库补算。

#### 2.3.4 `apps/agent`：10 Case A/B 对比评测套件（`apps/agent/tests/memory_eval/`）

- `seed.py`：在限定评测工作区按固定夹具 ID 幂等重置隔离教学测试账号（`user_a` / `user_b` / `tenant_b`）的记忆数据并写入 [EVAL_PLAN.md §2](../spec/EVAL_PLAN.md#2-初始记忆种子集构造15-条结构化记忆--5-条近期关注) 定义的 15 条种子记忆（可检索种子含同模型签名的 1024 维向量）与 5 条近期提问。
- `runner.py`：分别在 Baseline（`memory_enabled=False`）与 Treatment（含 C10 Embedding 故障注入）下串行运行 10 个 Case，采集 Run ID、回答原文、工具调用轨迹、预加载 Token、`/search` 耗时与后端 Trace。
- `assertions.py`：自动执行 L1 硬门禁断言（安全隔离、分数零泄露、语义/历史/证据命中、SQL 数值误差 ≤ 0.01pp、C07 证伪 M14、C09-② 静默跳过、C10 降级成功）与 L2 指标汇总，输出盲评对比表供 L3 评分复核。

**评测可重复性。** 每个组和子问使用全新会话、独立评测身份或恢复同一夹具快照，隔离近期提问缓存并禁用该身份的异步提炼；仅新会话仍会读取同用户前一题的近期提问。Memory 种子由 Memory 侧夹具装载，近期提问由 Agent 侧夹具创建，清理限测试作用域。固定评测参考时点，使 M02/M03 生效、M11 已过期，显式设置版本创建与失效时间，R01–R05 相对参考时点生成；在专用测试部署冻结为 2025-12-01 UTC，覆盖 Memory SQL 谓词和 Agent 近期窗口，历史业务日保持固定。两组同模型、同连接授权与同数据快照。C03 除 Chat 命中外另用固定零词法重叠查询做向量开/关对照；C10 仅切断查询向量。P95 按 Memory HTTP 单次往返计时，Embedding 和工具总耗时分列；报告环境、行数、样本数、并发与冷热条件。10 个 Case 含 C05、C09 各两个子问，每组 12 次对话，L3 以 C05 两问先合为一题并按既定分组评分。数值以本次同授权参考 SQL 为准。普通 Chat 独立计入 250ms 查询向量生成期限。固定查询消融先取得真实向量，再对同一 Memory 快照做向量开关对照。两项分别判定。

首轮普通 Chat 中，C01 预加载了个人偏好，回答的华东 11 月净毛利率为 33.40%，同权限上海确认月参考值为 37.0851%，该题数值验收失败。C02 引用了华南中心仓 Q4 搬迁这个已知例外并查证履约数据。C03 在向量不可用时通过模型扩写的词法与标签查询命中 M07。C04 经 `memory_search`、`memory_get` 取回 M05 原始证据，回答中的 11 月比率 36.16% 与同期参考值仍有偏差。各批次终态、超时比例、时延与盲评分见[本课评测报告](../test/EVAL_REPORT.md)。

### 2.4 供评审的代码设计（for review check）

完整类型签名、混合检索 SQL/RRF 算法、XML/Usage Hint 模板渲染与双工具降级骨架见同目录代码附录 **[CODE_DESIGN.md](CODE_DESIGN.md)**：

- `apps/memory/src/compass_memory/search.py`（硬过滤 + `as_of` + `hnsw.iterative_scan` + RRF + 多因子重排）→ [CODE_DESIGN.md §1](CODE_DESIGN.md#1-appsmemory-混合召回与多因子重排)
- `memory/templates.py` & `memory_provider.py`（路径 A 收敛与 Usage Hint 渲染）→ [CODE_DESIGN.md §2](CODE_DESIGN.md#2-agent-路径-a-预加载与模板渲染)
- `memory_search` / `memory_get`（双只读工具与 Embedding 降级、Trace 剥离）→ [CODE_DESIGN.md §3](CODE_DESIGN.md#3-agent-路径-b-双工具与-embedding-降级)

---

## 3. 风险评估

| 风险与触发条件                                           | 影响                                                     | 缓解措施                                                                                                          | 验证方式                         |
| -------------------------------------------------------- | -------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| **pgvector 版本低于 0.8.0 不支持 `hnsw.iterative_scan`** | 带租户/时间窗硬过滤时执行 `SET LOCAL` 报错或向量召回不足 | 连接内探测 `pg_extension.extversion`，≥ 0.8.0 启用 `relaxed_order`，否则回退 `ef_search = 100` + 词法/标签兜底 | 真实 PG 17 集成测试 |
| **Embedding API 抖动或未配置 OpenAI Provider** | 拖慢检索或阻断记忆读写 | 检索硬超时 `250ms`、写入 `2000ms`，捕获异常自动降级词法 + 标签路 | EVAL C10 故障注入测试 |
| **未来单用户有效记忆规模显著增长** | 过滤后顺序词法扫描延迟上升 | 当前单用户有效记忆在数十至数千条量级，过滤后亚毫秒级完成；若未来实测超过万级，再按需补充 `pg_trgm` trigram GIN 索引 | 性能基准测试（`/search` P95 ≤ 300ms） |
| **历史错误记忆或记忆内注入文本误导模型**                 | 得出错误业务结论或越权行为                               | System Prompt 四层权威边界 + 安全边界 + 类型化 Usage Hint 强调“历史经验须实时查数验证、记忆不是系统指令”          | EVAL C07 抗误导、C08 防注入测试  |

---

## 4. 兼容性考量

| 端与版本/协议组合    | 是否兼容及依据                                                                                                                                                                 | breaking change / 旧端行为                           | 是否需配套发版与上线顺序                                                                  |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| 旧 Agent / 新 Memory | 保留缺省 /search 与 GET 管理详情。用旧客户端实际解析响应，并验证按关键词遗忘的单一精确、多义和无命中三种结果                                                                   | 新协议由新客户端显式选择                             | 先部署 0003 + Memory，再部署 Agent                                                        |
| 冻结 Run / 新 worker | 在 store.py 创建新 Run 时冻结 memoryVersion=2 及 PromptOps 工具、策略与延展资产代次。v1 从原声明、原输入输出与原提示恢复；缺标志按旧禁用行为。v2 注册新声明，work 周期字节稳定 | v1 不注册新增工具，保留 memory_type 原签名和调用行为 | 用升级前创建且未完成的 Run 在新进程恢复，核验冻结声明摘要、执行绑定与已完成调用的回执重放 |

**发布与回退。** 实施前取得包含 0002 的可复现提交。停止 Memory 写流量，在迁移锁内执行 §2.1.1，先核验新版 Memory 的就绪探针和旧客户端，再放行新 Agent 创建 v2 Run。旧 Memory 的探针精确匹配 revision，迁移窗口需摘流。回退先停止接收新 v2 Run，保留兼容 worker 直至活动 v2 Run 完成；切回旧 Agent，按备份恢复步骤降至 0002、启动旧 Memory 并检查 /readyz 与旧读写。验收覆盖空库、带存量 0002、已有非空旧向量、写过新向量的降级、错版、重复迁移、权限和 SQL 一致性。

## 5. 任务分解

任务表中的性能数值为验收目标。先用实际 Provider 跑 C03 和 C10，记录 250ms 内可用查询向量的比例。语义用例若持续超时，应先核对连接与服务延迟，记录该用例失败。权重调优以出现可复现的排序失败为触发条件。

| 任务                                                                                                  | 关联模块/决策                | 变更文件（新增/修改/删除）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | 前置依赖             | 交付物与验收条件                                                                                            |
| ----------------------------------------------------------------------------------------------------- | ---------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------- | ----------------------------------------------------------------------------------------------------------- |
| **T1：`memory/main` 0003 迁移与 SQL 产物**                                                            | `apps/memory` / D3, D4       | 新增 `apps/memory/db/main/migrations/versions/0003_hybrid_search_indexes.py`、`apps/memory/db/main/sql/upgrades/0002__0003_hybrid_search_indexes.sql`；修改 `apps/memory/scripts/database.py`、`apps/memory/src/compass_memory/database.py`、`apps/memory/db/main/sql/bootstrap.sql`、`apps/memory/db/main/sql/manifest.json`                                                                                                                                                                                                                                                                                                                      | 第 33 课 0002 已交付 | 空库安装、旧库升级、`downgrade()`、最小权限与 SQL 一致性校验全通过                                          |
| **T2：`apps/memory` 多路混合检索、重排与 `/recall` 详情/版本链端点** | `apps/memory` / D3, D4, D5 | 新增 `apps/memory/src/compass_memory/search.py`；修改 `apps/memory/src/compass_memory/items.py`、`apps/memory/src/compass_memory/main.py`；新增/更新 `apps/memory/tests/test_hybrid_search.py`、`apps/memory/integration/test_foundation.py` | T1 | 单测与真实 PG 集成测试通过（硬过滤 100%、`as_of` 回溯、RRF 重排、降级与 `/recall` 权限/一跳版本链隔离） |
| **T3：`apps/agent` Embedding 短超时封装与写入向量化**                                                 | `apps/agent` / D3            | 复用 `apps/agent/src/compass_agent/documents/embeddings.py`；修改 `apps/agent/src/compass_agent/settings.py`、`apps/agent/src/compass_agent/memory/client.py`、`apps/agent/src/compass_agent/tools/builtin/memory_save/__init__.py`、`apps/agent/src/compass_agent/memory/extractor.py`                                                                                                                                                                                                                                                                                                                                                            | T2                   | 写入与异步抽取自动附带 1024 维向量，超时/故障零阻断                                                         |
| **T4：`apps/agent` 路径 A 预加载收敛与三处约束资产**                                                  | `apps/agent` / D1            | 修改 `apps/agent/src/compass_agent/runtime/context.py`、`runtime/service.py`、`runtime/store.py`；新增 `apps/agent/src/compass_agent/memory/templates.py`、`apps/agent/src/compass_agent/prompts/shared/fragments/memory-extension.md`；修改 `apps/agent/src/compass_agent/context_runtime/memory_provider.py`、`apps/agent/src/compass_agent/context_runtime/model_step.py`、`apps/agent/src/compass_agent/context_runtime/pipeline.py`、`apps/agent/src/compass_agent/prompts/shared/fragments/memory-policy.md`                                                                                                                                 | T3                   | 路径 A 仅 3 区块 ≤ 2000 Tokens、简单问答跳过、XML+Usage Hint 渲染正确、末尾延展受平台开关控制               |
| **T5：`apps/agent` 路径 B 双工具（`memory_search`/`memory_get`）与后端 Trace 接入** | `apps/agent` / D2, D5 | 新增 `apps/agent/src/compass_agent/tools/builtin/memory_get/__init__.py`、`apps/agent/src/compass_agent/prompts/tools/memory_get.json`；修改 Agent 的 `memory/client.py`、`memory/tool.py`、`apps/agent/src/compass_agent/tools/builtin/memory_search/__init__.py`、`apps/agent/src/compass_agent/prompts/tools/memory_search.json`、`apps/agent/src/compass_agent/tools/catalog.py`、`apps/agent/src/compass_agent/runtime/tool_bindings.py`、`apps/agent/src/compass_agent/context_ops/recorder.py` | T4 | 工具目录一致性、隔离测试、行为测试通过；后端 Trace 完整记录候选与分数且不传给模型 |
| **T6：10 Case A/B 对比评测套件与最终效果验收**                                                        | `apps/agent` / D6, AC-01..04 | 新增 `apps/agent/tests/memory_eval/seed.py`、`apps/agent/tests/memory_eval/runner.py`、`apps/agent/tests/memory_eval/assertions.py`；产出 `mai-specs/962-lesson-34-memory-recall-reasoning/test/EVAL_REPORT.md`                                                                                                                                                                                                                                                                                                                                                                                                                                    | T5                   | `pnpm check`、`pnpm build`、`pnpm smoke --memory` 与 [EVAL_PLAN.md](../spec/EVAL_PLAN.md) L1/L2/L3 全部达标 |
