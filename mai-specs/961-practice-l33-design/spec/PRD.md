# PRD：第 33 课｜可信记忆写入与演化

> 状态：draft（v3 审慎收敛版） | 负责人：andy | 更新：2026-12-06
>
> 配套规格：[返回需求简报](../BRIEF.md) · [Compass 分层记忆体系与抽取规范（独立规格）](MEMORY_TAXONOMY.md) · [静态交互原型](prototype/index.html)

## 1. 背景与目标（Why）

- **背景/痛点**：第 32 课（964）已完成独立 `apps/memory` 服务的极简 1 表 Walking Skeleton 骨架（`memory_items`）、显式 `memory_save` 工具与短期近期提问 Redis 旁路缓存，但当时未定义清楚“到底抽什么记忆、按什么意图与节奏抽”，也未实现 Run/Goal 终态异步自动提炼、相对时间归一化、写入幂等与新旧偏好冲突版本演化，且 Web 端「个人设置 → 我的记忆」仍为空页。
- **产品边界收敛**：① 当前 Compass Chat 为 1v1 个人分析场景，本课聚焦**个人级（`user`）**闭环，保留 `scope_level` 与 `workspace_id` 扩展字段；② 坚持**“宁可漏抽，绝不错抽（Precision 远高于 Recall）”**——显式 `memory_save` 承担绝大部分高可靠记忆写入，后台隐式抽取极度克制，仅做“漏调偏好/别名兜底补录 + 深度归因/报告有证归档”，彻底关闭易引发幻觉复盘或错误先验的隐式猜测（`action_tracking`、`analytical_heuristic`、`business_exception` 均不靠后台猜测）；③ **写前不做内容级红线拦截**（仅保留基础字段非空、长度上限、枚举与身份隔离校验），避免过早正则或规则误伤正常记忆写入，红队与强治理规则留待第 35 课。
- **目标**：以 [MEMORY_TAXONOMY.md](MEMORY_TAXONOMY.md) 为抽取基准，在 L32 骨架之上打通企业级可信记忆写入全链路（双轨触发、意图分流抽取、四步 Write Pipeline、相对时间归一化、写入幂等、`ADD / UPDATE / SUPERSEDE / NOOP` 版本演化与撤销回滚），并点亮 Web「个人设置 → 我的记忆 (`settings/memory`)」与 Chat 端轻量写入反馈条。
- **成功指标**：
  - `refuse / handoff / clarify` 与 `L1 business_qa` 零无效异步抽取调用；单次高价值 Run 隐式抽取严格 ≤ 2 条（其中有证历史归因 `decision_trace` ≤ 1 条且置信度 ≥ 0.85），`action_tracking / analytical_heuristic / business_exception` 零隐式猜测写入；
  - 同一 Run 完成事件重复投递 3 次时零重复入库（幂等率 100%）；
  - 新旧冲突偏好自动 `SUPERSEDE` 生成新版本，旧版退出默认召回且版本血缘可追溯；点击「撤销」自动回滚旧版且防止后台重复抽取，同时不拦截用户主动重记；
  - 用户可在「我的记忆」完整完成查看（含生效中/已过期）、按类型/来源/`#标签`筛选、手动新增、编辑、续期、删除及控制“自动提炼记忆”开关。

## 2. 用户与场景（Who / When）

| 用户故事 ID | 目标用户 | 触发场景 | 用户故事：作为…我希望…以便… | 关联需求 |
| --- | --- | --- | --- | --- |
| US-01 | 业务用户（如华东区负责人） | 对话中显式交代偏好/别名/例外，或深度归因/报告 Run 结束 | 作为业务用户，我希望系统即时记住我明确交代的偏好并在回复旁提示可撤销，同时在深度分析或报告完成后自动帮我提炼高价值决策与动作追踪，而不会把普通查数问答洗成垃圾记忆。 | FR-01, FR-02, FR-05 |
| US-02 | 业务用户 | 岗位或偏好发生变化（如从看全国大盘改看华东） | 作为业务用户，我希望新偏好自动替代旧偏好并保留版本记录；若刚触发替代的写入我不满意，点「撤销」能直接恢复旧偏好，且后台不会反复把删掉的记忆再抽回来。 | FR-03, FR-04, FR-05 |
| US-03 | 业务用户 | 打开「我的记忆」检查、修正或管理过期记忆 | 作为业务用户，我希望清楚看到每条记忆是“我主动交代”还是“对话自动提炼”，能按类型与 `#标签` 筛选、手动编辑（且编辑后不再被后台覆盖）、查看或续期已过期的中期记忆，并能按需开关自动提炼。 | FR-04, FR-05, FR-06 |

## 3. 总体业务流程

### BF-01：双轨触发、意图分流与四步可信写入流水线

**参与者与起止**：
- **热路径（显式轨道）**：用户在对话中显式交代时，Agent 调 `memory_save` 即时写入。
- **冷路径（极克制事件驱动异步轨道）**：仅当符合意图门槛的 Run / Goal 达到 `Completed & Verified` 终态且用户开启自动提炼时，由后台异步执行两项高把握职责——① 兜底补录热路径漏调的明确偏好/别名（≤ 1 条），② 归档深度归因/报告的有证历史结论（`decision_trace` ≤ 1 条，单 Run 总计 ≤ 2 条，置信度 ≥ `0.85`）。
- **定时批处理边界**：每日低峰期的跨会话高频隐性模式聚合与碎片整理留归第 35 课（Offline Consolidation），本课不引入定时扫描。

```mermaid
flowchart LR
    A1["对话显式调用 memory_save\n(热路径 · 即时)"] --> P1["1. Extract / 基础 Schema 校验\n(6类白名单 · user 级 · 不做内容拦截)"]
    A2["Run / Goal 终态事件\n(冷路径 · 按 response_mode + deliverable 分流)"] --> G0{"意图门禁 & 自动提炼开关"}
    G0 -->|跳过: refuse/handoff/clarify/L1 qa 或开关关闭| S0["直接跳过 (零成本)"]
    G0 -->|命中: data_analysis/dashboard/business_report| P1
    P1 --> P2["2. Normalize\n相对时间转 valid_from/to + prefix:value 标签规范化"]
    P2 --> P3["3. 幂等键检查 + 隐式负反馈防重抽"]
    P3 -->|重复或命中已删指纹| N["跳过 (NOOP)"]
    P3 -->|通过| P4["4. 冲突裁决 ADD / UPDATE / SUPERSEDE / NOOP"]
    P4 --> C1["active 生效 (保留版本链)\n显式写入展示 Chat '已记住 · 撤销' 轻提示"]
```

**流程说明**：同步热路径仅承载显式 `memory_save` 与 UI 手动管理；隐式抽取全部在后台异步冷路径执行，零阻塞主对话（NFR-01）。

## 4. 功能需求（What）

### 4.1 新增需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联规则 |
| --- | --- | --- | --- | --- | --- |
| FR-01 | Run 或 L25 Goal 达到 `Completed & Verified` 终态 | `run_id`、`response_mode`、`deliverable`、`difficulty`、验证结论与轨迹摘要、用户自动提炼开关状态 | ① **意图分流门禁**：按 [MEMORY_TAXONOMY.md §5.2](MEMORY_TAXONOMY.md#52-意图驱动隐式抽取矩阵对齐线上真实路由字段) 校验，`refuse / handoff / clarify`、`L1 business_qa`、失败/取消 Run 或用户关闭自动提炼开关时直接跳过；② **极克制双职责抽取**：仅允许抽取两类高把握内容——（a）兜底补录对话中用户用明确普适语气表达但热路径漏调 `memory_save` 的 `user_preference / entity_alias`（≤ 1 条），（b）从 `data_analysis / business_report` 终态归档带时间锚点与真实查证证据的 `decision_trace`（≤ 1 条，严禁进 `/preload`）；**彻底关闭 `action_tracking`、`analytical_heuristic` 与 `business_exception` 的隐式猜测**；单次 Run 最多抽取 **2 条**，置信度门槛 ≥ `0.85`，固定 `scope_level = 'user'`。 | 高精度、低污染异步沉淀个人记忆，主对话延迟增量 0ms，低价值问答零 Token 浪费。 | BR-01, BR-05, BR-06 |
| FR-02 | 任意候选记忆进入 `apps/memory` Write Pipeline（显式/隐式/手动 UI） | 候选正文、6 类 `memory_type`、会话基准时间、`entity_tags`、`source_type`、`source_run_id` | ① **基础 Schema 校验**：校验正文非空与长度上限（≤ 500 字）、枚举白名单与身份归属，**不做内容级红线拦截**（不设正则或分类拦截器，避免误伤正常记忆）；② **Normalize**：锚定会话基准时间将“上个月 / Q4 / 年底前”归一化为精确 `valid_from / valid_to`（中期类型缺省兜底 60 天），规范化 `entity_tags`（≤ 8 个）。 | 规范化后的候选平稳进入幂等与冲突阶段，零规则误杀。 | BR-02 |
| FR-03 | 合规候选执行落盘前检查 | `(tenant_id, source_run_id, memory_hash)`、`content_hash`、来源权威度与同用户既有有效记忆 | ① **写入幂等**：通过租户内 `idempotency_key` 唯一约束抵御重试重复消费；② **隐式负反馈防重抽**：当 `source_type` 为隐式抽取时，检查近 90 天内同用户已撤销/删除的 `content_hash`，命中则 `NOOP`（**不拦截用户显式交代或 UI 手动新增**）；③ **冲突裁决与版本演化**：检索同用户、同类型高重叠既有有效记忆，执行 `ADD / UPDATE / SUPERSEDE / NOOP`；冲突时单事务创建新版本（`version + 1`）、旧版标为 `superseded` 并写入 `superseded_by`；高权威记忆（`explicit / manual_ui`）受保护，不被低权威隐式抽取自动覆盖。 | 零重复入库，新旧偏好平滑演化且版本血缘可查，用户手动修正受保护。 | BR-03, BR-04 |
| FR-04 | 用户在 Chat 点击「撤销」或在「我的记忆」编辑/删除/续期记忆 | `memory_id`、操作类型（撤销 / 编辑 / 删除 / 续期）与当前登录用户上下文 | ① **撤销回滚**：软删目标记录（`status='deleted'`）并保留 `content_hash` 供隐式防重抽；**若该记录曾通过 `SUPERSEDE` 替代旧版 `v1`，同一事务内自动将 `v1` 恢复为 `active`**（清空 `superseded_by / invalidated_at`）；② **手动编辑升格**：用户编辑任意记忆（含自动提炼条目）时生成新版本或更新内容，并将 `source_type` 升格为 `manual_ui`、`confidence = 1.0`，受权威保护；③ **过期续期**：支持对 `expired` 中期记忆延长 `valid_to` 并恢复为 `active`。 | 撤销真正可回滚、编辑后不被后台洗掉、过期中期记忆可按需复活。 | BR-03, BR-04 |
| FR-05 | 业务用户打开「个人设置 → 我的记忆 (`settings/memory`)」或在 Chat 触发记忆写入 | 用户登录态与 BFF `/api/memory/*` 请求 | ① 点亮「我的记忆」页面：采用 AI-Native 极简单列表，顶部提供**关键词搜索、6 类类型下拉、来源筛选（我主动交代 / 对话自动提炼 / 手动添加）、`#标签` 过滤胶囊、`生效中 / 已过期` 状态切换**，以及**「自动提炼记忆」总开关**（默认开启）；每条卡片展示正文、来源徽章、有效窗、来源会话跳转与版本号，支持「新增记忆」「编辑」「续期（过期项）」「删除」；② Chat 触发显式 `memory_save` 成功时在回复底部展示紧凑「已记住 · 撤销」轻提示条。 | 业务用户对个人记忆全程可见、可控、可一键回退。 | FR-03, FR-04 |

### 4.2 变更需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联规则 |
| --- | --- | --- | --- | --- | --- |
| FR-06 | L32 已建成的 `memory_items` 表增量迁移 | `memory/main` 增量迁移 `0001 → 0002` | 原行为：L32 精简三态（`active / expired / deleted`），无版本链、幂等键、来源权威度与负反馈指纹。<br>本次行为：增量扩展 `status` 支持 `superseded`，新增 `version`、`superseded_by`、`source_type`、`confidence`、`evidence_snippet`、`idempotency_key`、`content_hash`、`invalidated_at` 列及局部唯一/GIN 索引，保持 `scope_level` 与 `workspace_id` 扩展字段及 L32 既有记录完全兼容；同步按最小权限原则扩展 `compass_memory_runtime` 列级 `UPDATE` 权限。 | `memory/main` 平滑升级至 `0002_write_pipeline_evolution`。 | BR-03 |

## 5. UI 视觉与交互（AI-Native 个人记忆管理 + Chat 轻反馈）

- **设计依据与静态交互原型**：复用 Compass 原型基线（`mai-specs/_ui/PROTOTYPE_BASELINE.md`、`apps/web/src/app/ui-system.css`），参考 [第 33 课静态交互原型](prototype/index.html)。
- **AI-Native 极简原则**：本课聚焦个人记忆自治，不设重型人工候选审批台，也不开启团队记忆自动生成；写入规范化、幂等与冲突演化全部由后端 Pipeline 自动完成，界面只提供干净的个人记忆单列表管理、状态/来源筛选与轻反馈。

| 页面 / 区域 | 变更类型 | 原行为 → 本次行为 | 核心交互与状态契约 | 关联 FR |
| --- | --- | --- | --- | --- |
| 个人设置 → 我的记忆 (`settings/memory`) | 点亮（原空页） | 占位页 → 个人记忆单列表（增删改查 + 过期续期 + 过滤 + 自动提炼开关） | 顶部提供关键词搜索、6 类类型下拉、来源筛选、`#标签` 过滤胶囊、`生效中 / 已过期` Tab 与「自动提炼记忆」开关；卡片展示来源徽章、有效期与版本号；仅做字段非空/长度等基础表单校验 | FR-04, FR-05 |
| 分析空间 Chat (`analysis`) | 局部增量 | 纯文本回复 → 底部紧凑「已记住 · 撤销」轻提示条 | 不弹窗打断对话；点击「撤销」软删当前条并自动恢复被替代的旧版，按钮即时置灰防重复点击 | FR-02, FR-04, FR-05 |

- **核心文案契约**：按钮统一“动词 + 对象”（`新增记忆`、`保存记忆`、`编辑`、`续期`、`删除`、`撤销`）。

## 6. 业务规则与约束（Rules）

| 规则 ID | 业务规则、状态流转、权限或数据约束 | 关联需求 |
| --- | --- | --- |
| BR-01 | **终态、意图与精度三门禁**：隐式抽取仅消费 `Completed & Verified` 且通过意图分流门禁的 Run / Goal；失败、取消、`refuse / handoff / clarify` 与 `L1 business_qa` 一律跳过；仅执行“漏调偏好/别名兜底 + 有证归因归档”双职责，关闭 `action_tracking / analytical_heuristic / business_exception` 隐式猜测；单次 Run 最多抽取 2 条，置信度 ≥ `0.85`。 | FR-01 |
| BR-02 | **写前放开内容拦截（防误伤）**：本课 Write Pipeline 仅执行字段非空、长度上限、枚举白名单与身份隔离校验，不做任何内容级红线拦截；四类不建议沉淀的内容仅作为抽取 Prompt 软约束，强治理与红队防投毒留待第 35 课。 | FR-02 |
| BR-03 | **不可变版本链与权威优先级**：冲突优先 `SUPERSEDE` 保留 `superseded_by`；`explicit` 与 `manual_ui` 记忆受保护，不被低权威隐式抽取自动覆盖；用户编辑自动提炼项后自动升格为 `manual_ui`。 | FR-03, FR-04, FR-06 |
| BR-04 | **撤销回滚与防重抽边界**：撤销刚触发 `SUPERSEDE` 的记忆时自动恢复旧版 `v1` 为 `active`；删除/撤销记录的 `content_hash` 负反馈**仅拦截后台隐式自动重抽**，绝不拦截用户后续显式交代或 UI 手动新增。 | FR-03, FR-04 |
| BR-05 | **纯个人级边界与扩展预留**：本课写入链路固定 `scope_level = 'user'`，数据模型保留 `scope_level` 与 `workspace_id` 扩展字段，待未来引入群聊/协作场景再启用团队共享记忆。 | FR-01, FR-06 |
| BR-06 | **防负向污染消费铁律**：① 优先级恒为 `本轮显式指令 > 默认全量口径 > user_preference > recent_user_focus`，绝不因记忆擅自缩窄查询范围；② `business_exception` 仅作排查对照假设，禁止跳过当期查证；③ `decision_trace` 严禁进入 `/preload`，召回仅作历史背景参考，禁止替代当期重新查数。 | FR-01, FR-05 |

| 非功能 ID | 性能、可靠性、安全或可访问性要求 | 适用条件与验证口径 |
| --- | --- | --- |
| NFR-01 | 异步抽取完全运行在后台任务队列，对主对话响应 P95 延迟增量为 0ms；异步失败按有界重试（最多 3 次），最终失败仅记日志告警，不向用户弹窗报错。 | 异步队列联调与故障注入测试。 |
| NFR-02 | BFF `/api/memory/*` 经 Web 服务端会话鉴权提取当前 `tenant_id / workspace_id / user_id`，严禁信任前端传入的身份或租户头，跨用户读写 100% 返回 `403`。 | Web + Memory 集成测试验证。 |

## 7. 范围与边界（Scope）

- **包含**：[MEMORY_TAXONOMY.md](MEMORY_TAXONOMY.md) 审慎版分层抽取规范落地、极克制意图驱动异步抽取流水线（单 Run ≤ 2 条、置信度 ≥ 0.85）、四步 Write Pipeline（放开内容级拦截）、相对时间归一化、写入幂等、`ADD / UPDATE / SUPERSEDE / NOOP` 冲突裁决、撤销回滚旧版与隐式防重抽、Web「我的记忆」页面（含过期查看/续期与自动提炼开关）、Chat 写入轻反馈条及 `memory/main` 增量迁移 `0002`。
- **不包含**：团队/工作区共享记忆自动生成与人工审批台（保留数据库扩展字段，待群聊/协作场景启用）；写前内容级红线拦截与红队防投毒（留待第 35 课）；`pgvector` 多路混合召回与重排、Chat 思考面板「记忆命中卡片」（留待第 34 课）；每日定时批处理整理（Offline Consolidation）、独立审计台与级联真删除（留待第 35 课）。
- **依赖**：依赖第 32 课（964）独立 `apps/memory` 与 `memory/main` 底座、线上路由字段（`response_mode` / `deliverable` / `difficulty`）及第 20 课异步执行底座。

## 8. 验收标准（Acceptance Criteria）

### AC-01：双轨写入、意图分流与写前零误伤

**关联**：FR-01, FR-02, BR-01, BR-02

- **When**：① 执行一次 `L1 business_qa` 简单问答与一次 `refuse` 边界请求；② 在对话中显式保存个人偏好（如“记住我关注扣除退款后的净毛利口径”），并完成一次 `data_analysis` 华东毛利归因 Run（对话中包含一句未确认的口头讨论“要不 11 月试试收紧满减”）。
- **Then**：① `L1 business_qa` 与 `refuse` 零异步抽取调用；② 显式偏好无误伤直接落盘并展示可撤销提示条；归因 Run 仅沉淀 ≤ 2 条高置信度记忆（含最多 1 条带时间锚点的 `decision_trace` 且不进入 `/preload`），未确认的口头讨论不被误抽为 `action_tracking`。

### AC-02：相对时间归一化与写入幂等

**关联**：FR-02, FR-03

- **When**：在 2026-10-15 提交“Q4 华南仓搬迁至年底前”，并对同一 `source_run_id` 重复投递 3 次异步抽取事件。
- **Then**：`valid_to` 准确归一化为 `2026-12-31T23:59:59Z`；重复投递 3 次数据库仅存在 1 条记录。

### AC-03：偏好冲突 `SUPERSEDE`、权威保护与撤销回滚

**关联**：FR-03, FR-04, FR-06, BR-03, BR-04

- **When**：① 用户先显式保存 `v1`（“汇报先看全国大盘”），随后改为 `v2`（“我只管华东区，先给动作清单”）；② 模拟低置信度隐式抽取试图改回“看全国大盘”；③ 用户点击 `v2` 旁的「撤销」，随后后台再次尝试隐式抽取 `v2` 文本；④ 最后用户再次显式交代 `v2`。
- **Then**：① `v2` 生成且 `v1` 标为 `superseded`（`superseded_by=v2.id`），默认召回仅见 `v2`；② 低可信隐式抽取被权威保护拦截；③ 点击「撤销」后 `v2` 软删且 `v1` 自动恢复为 `active`，后台隐式重抽 `v2` 被负反馈拦截；④ 用户再次显式交代 `v2` 成功落盘，不被负反馈误拦。

### AC-04：Web「我的记忆」完整交互闭环与隔离

**关联**：FR-04, FR-05, BR-04, BR-05, NFR-02

- **When**：用户在「我的记忆」页分别执行：按类型/来源/`#标签`筛选、编辑一条“对话自动提炼”记忆、切换至“已过期”Tab 对一条过期中期记忆点击「续期」、关闭「自动提炼记忆」开关后再完成一次 `data_analysis` Run；另用另一用户尝试越权访问该记忆接口。
- **Then**：筛选准确；编辑后该条权威度升格为 `manual_ui`；续期后该中期记忆重新变为 `active` 进入召回；关闭开关后新 Run 不再触发隐式抽取；跨用户访问返回 `403`。
