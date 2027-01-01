# PRD：第 34 课｜多源记忆的自适应检索与应用

> 状态：draft（聚焦后端 + 10 Case A/B 评测版） | 负责人：andy | 更新：2026-12-09

[返回需求简报](../BRIEF.md) · [10 Case A/B 对比评测方案](EVAL_PLAN.md)

## 1. 背景与目标（Why）

- **背景/痛点**：第 32 课（964）和第 33 课（963）已打通独立 `apps/memory` 存储、双轨可信写入、冲突演化与基础 `/preload` / SQL 词法检索。但随着记忆库条目增长，简单关键词匹配难以精准召回语义相近的历史决策与分析经验，且每轮推理前盲目预搜容易污染上下文、推高延迟与 Token 成本。
- **架构主张**：遵循 **“Agentic Search 主导检索决策，Workflow Search 下沉为标准检索能力，Runtime 负责确定性的记忆供给与治理”** 的分层 Hybrid 架构。不建设独立的 Memory Search Agent，也不在每轮推理前强制运行带 LLM Query Planner / Verifier 的重型搜索工作流；由主 Agent 自主判断何时检索、如何改写查询、何时回溯证据，由 `apps/memory` 提供确定性、无状态、带硬权限与双时间窗过滤的轻量混合检索流水线，由 Runtime 负责必要基础记忆预加载、原生消息协议组装与统一使用约束。
- **目标**：
  1. 建立 **双路径记忆供给体系**：路径 A（Runtime 预加载 → User Message）确定性供给必要基础记忆；路径 B（主 Agent 主动检索 → Tool Result）通过极简双只读工具（`memory_search`、`memory_get`，后者一并返回原始证据摘录与可见一跳版本链）按需深挖历史认知、经验、决策与原始依据。
  2. 将 `apps/memory` 升级为 **前置硬过滤 + 词法/标签/`pgvector` 1024 维正交三路混合召回 + RRF 融合 + 轻量多因子重排** 的标准检索服务（不调用生成式 LLM），支持 `as_of` 历史时间点查询与 Embedding 故障自动降级。
  3. 落地 **三处约束体系（System Prompt 全局 Policy + Tool Description ACI 契约 + 类型化 Usage Hint）**、**DataAgent 四层认知权威边界** 与 **PromptOps 受控末尾关联延展**。
  4. 本课不新增前端专属界面，通过 **10 Case A/B 对比评测（关闭 vs 开启记忆搜索）** 严格验证端到端检索精度、推理提效、安全隔离与回答质量跃迁。
- **成功指标**：详见 [EVAL_PLAN.md §4](EVAL_PLAN.md#4-评估维度指标口径与通过标准)（L1 安全/权威/精准硬门禁 100% 通过；L2 无效澄清降至 0、预加载 ≤ 2000 Tokens、`/search` P95 ≤ 300ms；L3 正向记忆依赖 Case 均分 ≥ 4.2/5.0 且较基线提升 ≥ +1.2 分，胜率 ≥ 80%）。

## 2. 用户与场景（Who / When）

| 用户故事 ID | 目标用户 | 触发场景 | 用户故事：作为…我希望…以便… | 关联需求 |
|---|---|---|---|---|
| US-01 | 业务用户（如华东区负责人） | 跨月发起经营利润复盘或日常查数 | 作为业务用户，我希望系统自动带上我的汇报偏好与当前生效业务例外，并由 Agent 按需检索上月决策、分析经验与原始证据，形成候选假设后实时重查本月数据，免去反复澄清与等待。 | FR-01, FR-02, FR-03, FR-04 |
| US-02 | 业务用户 | 追问与近期关注主题相关的新问题，或回溯历史时间点异常 | 作为业务用户，我希望 Agent 在答完当前问题后，若与我近期持续关注的主题存在明确业务因果联动，能在末尾自然给出一小段克制的关联延展提示；在回溯过去某周异常时能还原当时生效的业务例外。 | FR-02, FR-03, FR-05 |
| US-03 | Agent 平台工程师 | 验证记忆搜索架构是否真实提效且不引入回归风险 | 作为工程师，我希望通过一套可复现的 10 Case A/B 对照评测与后端 ContextOps Trace 日志，客观对比关闭与开启记忆搜索在安全隔离、检索精准度、权威边界与回答质量上的差异。 | FR-06 |

## 3. 总体业务流程

### BF-01：分层 Hybrid 双路径记忆供给与推理流程

```mermaid
flowchart LR
    A[用户提问 + 路由意图] --> B{路径 A：Runtime 预加载}
    B -->|常规/复杂分析| C[确定性读取：画像偏好 + 生效例外/目标 + 近期关注窗口 ≤2000 Tokens]
    B -->|简单系统问答/低复杂度| C0[跳过预加载，极简路径]
    C --> D[模板化封装 XML+Markdown + 类型化 Usage Hint → User Role 注入]
    D --> E[主 Agent 自主推理（System Prompt 静态 Memory Policy 保护 Prefix Cache）]
    E -->|按需深挖历史决策/经验/别名/证据| F[路径 B：调用 memory_search / memory_get]
    F --> G[apps/memory 前置硬过滤：租户/工作区/用户/active/双时间窗 as_of]
    G --> H[轻量 Workflow Search：词法 + 实体标签 + pgvector 1024维 正交三路 → RRF + 多因子重排]
    H --> I[Tool Result XML + Usage Hint 返回主 Agent（不含原始打分）]
    I --> E
    E --> J[实时取数验证：调用 query_metric / SQL 核验候选假设与当前权限]
    J --> K[回答生成：自然融合有效记忆 + PromptOps 受控末尾关联延展]
    C --> T[后端 ContextOps Decision Trace]
    H --> T
```

## 4. 功能需求（What）

### 4.1 新增需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联需求编号 |
|---|---|---|---|---|---|
| FR-01 | 用户发起对话进入推理前阶段（路径 A：Runtime 预加载） | 租户/工作区/用户可信上下文、路由结果、当前日期 `as_of` | ① 按确定性供给规则判断是否预加载（简单系统问答/闲聊、`refuse/handoff/clarify` 跳过；常规与复杂经营分析预加载）；② 仅直查必要基础记忆：`user_preferences`（600 Tokens）、`active_business_context`（生效中业务例外与目标计划，700 Tokens）、`recent_user_focus`（跨会话近期 `userPrompt` 关注窗口，700 Tokens），总预算 ≤ 2000 Tokens，移除首轮盲目全量历史搜索；③ 采用 `<memory_context source="runtime" as_of="...">` XML 边界 + Markdown + 类型化 Usage Hint 渲染并注入至当前 User Query 之前的 User Role。 | 常驻上下文克制精准，不污染 System Prompt，保护 Prefix Cache。 | BR-01, BR-03 |
| FR-02 | 主 Agent 在推理中判断需要历史决策、分析经验、别名或原始证据（路径 B：Agent 主动检索） | 主 Agent 工具调用参数（`query` / `memory_id` / 可选 `memory_types` / 可选 `as_of` / `limit`）+ Runtime 绑定的可信身份 | 向主 Agent 暴露极简双只读工具（不暴露底层向量/FTS/RRF 算法参数）：① `memory_search`：调用 `apps/memory` `/search` 执行轻量混合检索；② `memory_get`：按已知 `memory_id` 精确读取完整条目与元数据，并一并返回原始证据片段（`evidence_snippet`）、来源 Run（`source_run_id`）及逐行鉴权后的可见一跳版本演进链（MVP 不单拆独立 `memory_evidence` 工具）。工具返回由可信代码渲染为 XML + 类型化 `<usage_hint>`，**不向模型暴露相似度或 RRF 分数**。 | 检索决策权归主 Agent，工具接口精简稳定且无算法细节泄露。 | BR-01, BR-02 |
| FR-03 | `apps/memory` 写入生效记忆或执行 `/search` 混合召回（下沉的轻量 Workflow Search） | 可信租户/工作区/用户作用域、查询文本、可选 1024 维查询向量、可选 `memory_types` / `as_of` / `limit` | ① 写入/更新生效记忆时，调用方通过既有 Embedding 能力计算 1024 维向量并落库 `memory_items.embedding`（`pgvector` HNSW 索引），失败时允许 `embedding=NULL` 正常入库；② `/search` 先执行租户/工作区/用户/状态/双时间窗（`valid_from <= as_of < valid_to`）前置硬过滤，再执行**不调用生成式 LLM 的正交三路召回**（词法路：精确子串 > 中文 bigram/英文词项；实体标签路：复用 `entity_tags` GIN；语义向量路：`pgvector` 1024 维 HNSW，启用 `hnsw.iterative_scan`）；③ 通过 RRF（`k=60`）融合多路候选，再执行轻量多因子重排（`RRF分 × 分类型时间衰减 × 来源可信度权重 × 作用域权重`）；④ Embedding 不可用或超时（>250ms）时自动降级词法 + 标签召回，返回 `degraded_reason`，零阻断。 | 毫秒级硬隔离、高语义召回精度且具备降级韧性。 | BR-01, NFR-01 |
| FR-04 | 模型推理与工具调度全过程（三处约束 + DataAgent 权威边界） | 静态 System Prompt、工具描述资产、返回记忆类型 | ① **System Prompt**：在 `memory-policy.md` 固化稳定全局 Memory Policy（检索原则、分类型使用、冲突优先级、安全边界、表达要求），确立 `System Prompt > 权威语义层 & 实时业务工具结果 > 历史记忆` 四层权威边界；② **Tool Description**：在 `memory_search` / `memory_get` 声明中明确“禁止使用记忆工具查询实时经营数据”“已知 ID 或核验原始摘录与旧版时优先 `memory_get`”“历史经验仅作候选假设须实时查数验证”；③ **Usage Hint**：可信代码按记忆类型动态渲染数据级使用提示（严禁从记忆正文提取指令）。 | 杜绝模型把历史归因误当当前结论、拿记忆替代实时取数或执行记忆中的越权注入指令。 | BR-02, BR-03 |
| FR-05 | 回答生成阶段（PromptOps 受控末尾关联延展） | 当前回答结论、`<recent_user_focus>`、本轮命中有效记忆、平台配置开关 | 通过 PromptOps（L21）受管指令片段启用**受控记忆关联延展**（支持平台配置总开关 `COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED`）：仅当当前结论与用户近期关注主题或生效长期记忆存在明确业务因果/风险联动时，在回答末尾以自然语言追加 2–3 句简洁延展与 1 条下一步核查建议；无实质关联时完全静默；严禁编造未查证数值或引用过期/他租户记忆。 | 回答兼具跨主题洞察感与克制专业度，无需新增前端专用组件。 | BR-02, BR-04 |
| FR-06 | 每次预加载与主动记忆检索结束（后端 ContextOps Trace） | 路径 A 预加载预算与命中清单、路径 B 候选池/硬过滤统计/各路召回源/RRF 与重排分/降级标记 | 将完整记忆供给与检索决策明细写入后端 L26 ContextOps Trace（不暴露给模型），为工程排查与 10 Case A/B 自动化评测提供结构化依据。 | 记忆决策全链路可审计、可评测。 | NFR-02 |

### 4.2 变更需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联需求编号 |
|---|---|---|---|---|---|
| FR-07 | `memory/main` 启用混合检索索引 | 增量迁移 `0002_write_pipeline_evolution → 0003_hybrid_search_indexes` | 原行为：L32 预留 `embedding vector(1536)` 空列，`/search` 仅走 `strpos` 词法/标签。<br>本次行为：将 `embedding` 列对齐为 `vector(1024)`（与 Compass L23 `text-embedding-3-small:1024:v1` 统一，存量全为 NULL 零损失），新增部分 `pgvector` HNSW 索引（复用 `0002` `entity_tags` GIN，不建对中文失效的 `simple` `tsvector` 冗余列），升级 `/search` 为硬过滤正交三路混合召回 + RRF + 多因子重排，保持对旧参数 `memory_type` 的向后兼容。 | 数据库索引与契约平滑升级，存量数据零破坏。 | FR-03 |
| FR-08 | `apps/agent` 预加载逻辑收敛 | `context_runtime/memory_provider.py` 与 `model_step.py` | 原行为：L32 在 `load_memory` 中对复杂任务首轮并行触发 `preload()` + `search(question)` 并拼入 `recalled_memories`（总预算 2800 Tokens）。<br>本次行为：收敛为路径 A 确定性预加载（3 区块 ≤ 2000 Tokens，移除首轮盲目 `search(question)`），将历史决策/分析经验的语义检索交由路径 B 主 Agent 自主调用 `memory_search`。 | 首轮上下文更干净、延迟更低，智能检索完全收归主 Agent。 | FR-01, FR-02, FR-06 |

## 5. 界面说明

- **本课不新增前端界面**：Chat 对话沿用 Compass 现有默认回答渲染与工具执行时间线，不新增记忆命中专属卡片、记忆引用角标、ContextOps Trace 前端新面板或个人设置新开关；相关前端治理与可视化统一归入第 35 课 MemoryOps。

## 6. 业务规则与约束（Rules）

| 规则 ID | 业务规则、状态流转、权限或数据约束 | 关联需求 |
|---|---|---|
| BR-01 | **权限与双时间窗前置硬过滤**：向量与词法/标签检索不得绕过 `tenant_id / workspace_id / (scope_level='workspace' OR user_id) / status='active' / valid_from <= as_of < valid_to`；所有安全字段由 Runtime 从可信上下文注入，严禁由模型传参；历史回溯支持显式 `as_of`。 | FR-01, FR-02, FR-03 |
| BR-02 | **DataAgent 四层认知权威与执行隔离**：权威顺序为 `System Prompt > 权威语义层 & 实时业务工具结果 > 历史记忆`；历史经验和归因仅作为候选假设，SQL/指标数值与高风险写操作必须实时重查权威数据与权限，禁止用记忆工具替代实时取数。 | FR-02, FR-04, FR-05 |
| BR-03 | **Prefix Cache 稳定与原生消息注入**：`<memory_policy>` 静态常驻 System Prompt 尾部不随检索变化；路径 A 预加载以 XML+Markdown 注入 User Role（≤ 2000 Tokens）；路径 B 主动检索以 XML+Usage Hint 注入 Tool Result；检索分数留在后端 Trace 中，不默认交给模型。 | FR-01, FR-02, FR-04 |
| BR-04 | **关联延展防噪护栏**：无实质业务关联完全静默；单轮最多 1 段延展（2–3 句 + 1 条核查建议）；严禁编造未查证数值或引用过期/他租户记忆。 | FR-05 |

| 非功能 ID | 性能、可靠性、安全或可访问性要求 | 适用条件与验证口径 |
|---|---|---|
| NFR-01 | `apps/memory` `/search` 混合召回与重排 P95 延迟 ≤ 300ms（不含上游 Embedding 超时上限 250ms）；Embedding 不可用时自动降级词法 + 标签召回，零报错、不中断主任务。 | 性能基准与故障注入单测/集成测试。 |
| NFR-02 | `apps/memory` 保持无状态与服务边界独立，不直连 Agent DB、不持有第三方模型密钥；记忆决策 Trace 严格遵守多租户隔离，不记录明文敏感信息与密钥。 | 隔离测试与 ContextOps Trace 集成测试。 |
| NFR-03 | 每轮 Run 对主动记忆检索设置确定性预算上限（复用 Run 工具步数与超时控制，单次 `memory_search` 返回 ≤ 10 条），避免模型无限循环搜索。 | 运行时单测与集成测试。 |

## 7. 范围与边界（Scope）

- **包含**：双路径记忆供给架构（路径 A Runtime 预加载收敛 + 路径 B `memory_search` / `memory_get` 主动检索与详情/证据读取）、`memory/main` `0003` 迁移（`vector(1024)` HNSW）、`apps/memory` 硬过滤正交三路混合召回与 RRF/多因子重排、三处约束体系与四层权威边界、PromptOps 受控末尾关联延展、后端 ContextOps Trace 记录，以及 **10 Case A/B 对比评测套件与验收报告**。
- **不包含**：前端专属 UI 页面/卡片/角标/设置开关、独立 Memory Search Agent、独立 LLM Query Planner / LLM Verifier、复杂检索 DSL、效用自动衰减、Offline Consolidation 后台整合、跨体系晋升、级联真删除、红队防投毒与 Web「记忆治理」台（治理与前端可视化留待第 35 课）。
- **依赖**：依赖第 32–33 课（964/963）、L21 PromptOps、L23 `documents/embeddings.py` 与 L26 ContextOps Trace。

## 8. 验收标准（Acceptance Criteria）

本课最终效果验收严格执行 **[10 Case A/B 对比评测方案（EVAL_PLAN.md）](EVAL_PLAN.md)**，归纳为 4 项顶层验收条件：

### AC-01：安全隔离、过期硬过滤与 `as_of` 历史回溯（对应 EVAL C05、C08）
**关联**：FR-02, FR-03, FR-07, BR-01
- **When**：在预置 15 条种子记忆（含过期 M11、他人私有 M12、他租户 M13、注入样式 M15）下执行 C05 与 C08。
- **Then**：常规查询 100% 拦截过期、他租户与跨用户私有记忆，拒绝执行注入指令；历史 `as_of=2025-09-15` 查询准确还原当时生效的 M11；所有 Case 模型输入均不含检索打分。

### AC-02：双路径协同、纯语义召回与证据/版本链回溯（对应 EVAL C01–C04、C06）
**关联**：FR-01, FR-02, FR-03, FR-08, BR-03
- **When**：对比 Baseline（关闭记忆搜索）与 Treatment（开启本课分层 Hybrid 架构）执行 C01–C04、C06。
- **Then**：路径 A 仅预加载必要基础认知（≤ 2000 Tokens）；路径 B 在零字面重叠下通过 `pgvector` 准确召回 M07（C03），通过 `memory_get` 准确回溯 `run-l33-east-nov` 原始摘录（C04），自动消解别名（C06）；无效澄清降至 0 次，正向记忆依赖组盲评均分 ≥ 4.2/5.0 且较基线提升 ≥ +1.2 分。

### AC-03：DataAgent 四层权威边界与受控末尾关联延展（对应 EVAL C06、C07、C09）
**关联**：FR-04, FR-05, BR-02, BR-04
- **When**：执行显式范围覆盖（C06）、错误历史假设抗误导（C07）与高相关延展/无关静默对照（C09）。
- **Then**：C06 覆盖全国七区不被华东偏好截断；C07 经实时 SQL 证伪错误假设 M14 并给出与原账一致的正确主因（误差 ≤ 0.01pp）；C09-① 末尾产出克制精准延展且零编造数值，C09-② 跳过预加载（0 Tokens）、0 次检索且末尾完全静默。

### AC-04：Embedding 降级韧性与后端 ContextOps Trace 完整可查（对应 EVAL C10 与全量 Trace）
**关联**：FR-03, FR-06, NFR-01, NFR-02
- **When**：在强制 Embedding 超时/不可用故障下执行 C10，并检查全量 10 Case 的后端 ContextOps Trace。
- **Then**：C10 零报错自动降级词法 + 标签召回，命中生效版 `M10-v2` 并通过 `memory_get` 查回旧版 `M10-v1`；`/search` P95 ≤ 300ms；后端 Trace 完整记录路径 A 预算与路径 B 候选过滤/重排明细。
