# 第 36 课 · EvalOps 候选样本与特征字典

[需求简报](../BRIEF.md) · [有效 PRD 与验收标准](../spec/PRD.md#9-验收标准) · [标准模板](../../_templates/TECH_DESIGN.tmpl.md) · standard · 2026-12-16 · 代码基线 `8fe6bd6`

## 需求依据与验收

从 Compass Web「管理与治理」侧栏进入「EvalOps」，产品人员可挑选本工作区已结算的业务任务，核对实际回答和已公开的过程，冻结一版候选样本。保留用户原话，允许无金标和未知项。第 36 课开放候选库与字典，评测集、评估标准、任务只留导航。候选库只接收可追溯的业务运行，本次从历史任务中选取至少 50 条。

字段解释以[特征字典](../spec/FEATURES.md)、[落地清单](../spec/FIELD_REVIEW.md)、[埋点规范](../spec/INSTRUMENTATION.md)、[样本契约](../spec/CASE_SCHEMA.md)为准。受理时间、首轮决策、后续动作、入库时间各有自己的事实，历史数据缺失保留空值。

## 1. 方案概述

### 第九篇 · EvalOps 评测工厂

![第 36 至 40 课 EvalOps 评测工厂全景](EVALOPS_FACTORY.svg)

第 36 课交付业务埋点、特征字典与候选库。第 37 至 40 课为目标架构。评测集引用候选样本版本，连同金标、复现环境、评估标准及执行和判分协议组成 Benchmark。评测批次（Eval Run）固定基准和被测应用快照，按题、版本和重复序号调度试次（Trial）。评分器逐项核对轨迹，配对报告用于诊断、回归和发布决策。

[交互版总图与逐题讲解](TECH_DESIGN.html#figure-0) · [独立矢量图](EVALOPS_FACTORY.svg)

### 工作台边界

页面目录将 `evalops` 登记为独立的工作区页面，排在「运行与调度」和「安全与审计」之间。点击后进入 `/t/<租户>/w/<工作区>/admin/evalops`，默认展示候选样本库。面包屑显示「管理与治理 / EvalOps」。主内容区直接展示 EvalOps 功能导航。原质量门禁、评测集、组合发布、受控实验四个外层页面下线，评测集只保留工作台内的入口。

旧地址 `admin/quality/evalops` 沿用同一租户、工作区和权限检查，获准后跳转到新地址。仅持有历史权限 `module.admin.quality` 的成员没有访问权。

```mermaid
flowchart LR
  U[普通用户] --> C[Web 提交与鉴权]
  C -->|原请求附带可选快照| R[Agent 运行]
  R --> H[(运行记录与回执)]
  P[获授权的产品或管理员] --> E[Web 候选库与特征字典]
  E -->|预览或校验时才读| S[Agent 只读摘要]
  S --> H
  E -->|手动保存| W[(Web 候选与授权)]
```

普通提交沿用既有 Web 与 Agent 链路。只把业务事实写入已有运行记录。特征归并发生在挑选样本时，字典跟随 Web 版本。没有新的常驻进程、队列、独立登录、定时采样、线上模型调用或分布式事务。Langfuse 和技术观测只供回查。后续执行负载需要独立调度时再评估拆分。

### 关键决策

| 问题             | 取舍                                                             | 成本与边界                                                                             |
| ---------------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| 谁可见团队提问   | Web 活跃工作区，平台管理员或显式获授 `evalops.manage` 的活跃成员 | 授予仅在平台管理员操作下生效，复用成员入口、授权版本与审计。租户管理员需另行获授该权限 |
| 如何重现首轮     | 原任务初次受理时冻结来源。按事件顺序恢复业务事实                 | 版本指向根任务和有序续轮。明细单独复核，旧记录缺口留空                                 |
| 如何隔离业务执行 | 复用提交、现有工具结算和只读历史                                 | 允许丢失可选采集，保留缺失原因。执行引擎不查询候选库                                   |
| 存在哪里         | Web 两张表，v2 JSONB 快照加存储生成列                            | 无金标可选题。首期无修订入口。跨 App 只传业务 ID 与授权摘要                            |

## 2. 详细设计

### 数据结构与所有权

```mermaid
erDiagram
  TENANT_MEMBER ||--o{ WORKSPACE_MEMBER : receives
  WORKSPACE ||--o{ WORKSPACE_MEMBER : grants
  WORKSPACE ||--o{ EVALOPS_CASE : contains
  WORKSPACE_MEMBER {
    uuid id PK "工作区绑定"
    uuid tenant_id FK "租户"
    uuid workspace_id FK "工作区"
    uuid tenant_member_id FK "成员"
    text role_key "模板角色或 direct"
    text[] permission_keys "含显式授权 evalops.manage"
  }
  EVALOPS_CASE {
    uuid case_id PK "稳定样本编号"
    int case_version "样本修订"
    uuid tenant_id "租户"
    uuid workspace_id "工作区"
    text source_kind "本课入口仅 run，表兼容 classroom"
    text task_id "任务根"
    timestamptz created_at "入库时间"
    jsonb payload "冻结样本 v2"
    text domain "业务域"
    text difficulty "难度"
    text input_mode "发起模式"
    text skill_selection "技能选择"
    boolean involves_metric "涉及指标"
    boolean mentions_metric "提到指标"
    boolean specifies_definition "指定口径"
    text tool_dependency "工具依赖"
    text context_dependency "上下文依赖"
    text memory_dependency "记忆依赖"
    text skill_dependency "技能依赖"
    text scene_id "路由场景"
    text first_business_action "首个业务动作"
    text outcome_status "完成状态"
    boolean board_published "看板发布"
  }
```

[完整表结构与字段路径](TECH_DESIGN.html#figure-5)中，`web.evalops_case` 的前 8 列由 Web 写入，后 15 列由数据库从 `payload` 生成。快照内的 `question`、`created_by` 和 `dataset_id` 只在 JSONB 中保存。

`web/main` 的租户、工作区、来源类型和任务 ID 联合唯一，工作区即一个稳定候选库。模型维护在 `apps/web/src/contracts/evalops.ts`，校验规则沿用 [JSON Schema v2](../spec/schema/case-v2.schema.json)。新增样本为 `candidate`、`case_version=1`、`schema_version=dictionary_version=2`、`gold=null`。校验日期、技能来源与派生值、口径数量与存在性、动作顺序、所属 Run 和空值指针。三条样例和非法变体作为契约回归。升级字段时同步版本化需求、运行校验和字典。

`agent/main` 沿用 Run 的 `config_snapshot`、加密工具批次回执与尝试记录，无需迁移。只持久化小型标量与稳定标识。Case 不含回答全文、详细时间线、工具原始输入输出、SQL、记忆正文或权限清单。Web 只保存可追溯的引用。原服务按既有策略清理，撤权和删除立即限制后续读取，物理保留期限沿用部署方决策。

### 特征注册表与选项

产品在字典中查到“看板创建”时，能同时看到编码 `board_create`、用于选题的判断条件，以及可以筛选、统计和补充归类的范围。在候选库选择同一项，筛选匹配主场景或次场景。缺失场景允许产品在确认入库时补一个值，已知场景和已保存的候选修订始终只读。

| 维护点                                                            | 负责的规则                                                                       | 使用方                                              |
| ----------------------------------------------------------------- | -------------------------------------------------------------------------------- | --------------------------------------------------- |
| [固定值集](../../../apps/web/src/contracts/evalops-values.ts)     | 每项有稳定编码、中文名称和业务释义。布尔编码只用于显示，快照存 JSON 布尔值       | Case 类型、JSON Schema、字典、入库预览、回看及查询  |
| [字段注册表](../../../apps/web/src/contracts/evalops-registry.ts) | 以唯一键登记 87 项，附字段路径、等级、来源、采集方式、类型、规则、值集和使用能力 | 字典列表、搜索、详情、场景归类、筛选和分布          |
| [候选查询](../../../apps/web/src/contracts/evalops-query.ts)      | 从注册项派生筛选分组、允许选项和统计维度。保留现有界面键与中文筛选协议           | 浏览器和 Web 服务端共用；SQL 访问方式只在服务端维护 |
| [样本契约](../../../apps/web/src/contracts/case-v2.schema.ts)     | 值域取自同一组编码。结构、可空性、口径数量及技能来源组合约束沿用 v2              | 服务端 Ajv 校验，导出离线 JSON Schema               |
| [导出命令](../spec/sync-registry.mjs)                             | 同一版本导出离线原型数据和样本规范，`--check` 比对差异                           | 第 36 课原型和文档                                  |

注册表随 Web 发布，前端和 BFF 直接导入同一纯数据模块。固定值无需网络查询。现有 28 个筛选条件中，27 个对应字段，另一个是派生的特征完整性。17 个分布维度均可筛选。注册时明确指定实际支持的能力，未配置的能力默认关闭。P3 只留设计记录。难度虽有四档，当前没有自动写入、候选标注或筛选入口。

动态字段打开详情才请求 `GET options?kind=run`，不加载候选正文。部门名称、提交技能名称（缺名时用 ID）、路由场景按当前工作区可见样本去重排序，与候选库筛选选项共用授权集合和 SQL。未采集与空数组有独立语义。空列表正常显示，接口失败提供重试，切换字段或范围时取消旧请求。静态字典继续可用。

注册表调整无需数据库迁移。展示文案调整保留编码，历史编码仍能解读。变更字段语义或删除既有编码前须设计新的契约版本和兼容读取。若未来允许产品自行定义专项字段，再按权限和历史版本要求评估持久化方案。

### Case 的特征与查询

`web.evalops_case` 每行冻结一个样本版本。租户、工作区、来源、任务 ID、样本 ID、修订号和入库时间使用普通列，负责权限范围、去重、精确读取和排序。`payload` 是按 Case v2 校验的 JSONB 文档。一次提问可能关联多个部门、多个指标和多次工具调用，数组在快照里保留这些对应关系。样本修订固定为 1，答复全文与轨迹只在打开详情时向 Agent 复核。

| 关注点     | 实际路径                                                                                                                        | 解释                                                                    |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| 提问条件   | `features.departments[]`、`features.device_type`、`features.input_mode`、`features.skill_selection`                             | 原提交者的部门、终端、发起模式和技能选择方式                            |
| 用户诉求   | `features.scenarios[]`、`features.difficulty`、`features.metric_checks[]`                                                       | 业务用途、难度、每个指标的存在性和口径判断。`scene_id` 另存系统路由编号 |
| 首轮决策   | `before.visible_metric_count`、`before.prior_metric`、`first_business_action`                                                   | 首轮可见版本数、前文已确认指标和首次业务动作                            |
| 过程与交付 | `actions[]`、`queries[]`、`observed.activated_skills[]`、`observed.board_created`、`observed.board_published`、`outcome.status` | 实际发生的动作、工具派发、技能激活、看板和任务结果                      |
| 缺失原因   | `missing` 的 JSON Pointer 键                                                                                                    | 例如 `/features/device_type`，缺失与否、0、空数组分别处理               |

87 项是字典条目，包含分析维度、派生值、诊断信息和暂缓项。单个样本只记录能取得的事实。为保留入库时的含义，字段和字典带版本。读取旧案例时不使用当前组织、当前设备补写历史。

#### 组合存储与索引

首期 20 项 P0 中有 11 项是标量。PostgreSQL 17 使用 `GENERATED ALWAYS AS (…) STORED` 提取独立列，插入只写一份 `payload`。既有记录在迁移中计算，新记录随写入生成。缺失值保持 SQL NULL，禁止通过默认值补历史。Case v2 和字典 v2 保持兼容。

| 分组               | 同表物理列或 JSONB 路径                                                                                                                                                                                            | 查询语义                                                       |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| 11 个 P0 单值      | `domain`、`difficulty`、`input_mode`、`skill_selection`、`tool_dependency`、`context_dependency`、`memory_dependency`、`skill_dependency`，以及布尔列 `involves_metric`、`mentions_metric`、`specifies_definition` | 独立生成列，空值通过 `missing` 区分未知与不适用                |
| 4 个 P0 多值       | `features.departments`、`scenarios`、`requested_outputs`、`risk`                                                                                                                                                   | 保留数组，包含主次场景，每个桶内按样本去重                     |
| 5 个 P0 逐指标判断 | `features.metric_checks[]` 内的 `metric_exists`、`definition_exists`、`ambiguous`、`conflict`、`executable`                                                                                                        | 必须在同一项内满足组合条件，空目标、缺失原因、已知假值分别判断 |
| 4 个运行事实       | `scene_id`、`first_business_action`、`outcome_status`、`board_published`                                                                                                                                           | 额外存储生成列，支持核对提问条件与实际结果                     |

保留工作区时间索引。对来源为 `run` 的记录，按租户、工作区分别为发起模式和技能选择建立带排序键的 B-tree，JSONB 包含条件使用 `GIN (payload jsonb_path_ops)`。布尔值、尚少有记录的难度等暂不逐列加索引。优化器可对小表使用顺序扫描。关键词按字面子串匹配，查询计划与数组展开的开销应单独观察。

#### 从筛选到整批分布

1. Web 校验当前租户、工作区和 `evalops.manage`。校验页码、关键词和筛选白名单。只读取该工作区的来源编号，释放连接后每批至多 100 个向 Agent 复查。任何一批失败都不返回部分统计。
2. 将 Agent 返回的根运行与关联 ID 列表作为参数绑定到 SQL。原关联必须全部仍可见。失效记录退出分页、总数、选项和统计，按编号打开原修订时只返回编号、版本和原因。来源有新增续轮或版本变化时保留原快照，沿用变更提示。
3. 在一条 SQL 的同一快照中计算可用总数、动态部门与技能和路由备选、过滤命中数、各维度分布及当前页。过滤只接受预定义条件，值均绑定为参数。按 `created_at DESC, case_id` 排序，每页 12 条，超出末页回到最后一页，空结果页码为 1。只把当页 Case 文档送回 Web。
4. 分布分母为本次全部命中样本。每个值按 Case 去重，单题可以同时有多个部门、业务场景或指标判断，多值占比合计可超过 100%。未知、无、不适用和否分别显示。指标分布只纳入符合当前全部指标条件的目标，防止不同目标贡献互相冲突的命中数。页面展示服务端返回的数量与占比，筛选重置页码和勾选，翻页可保留两个对比编号，比较前重新取详情。

5. 聚合使用独立的只读事务，单条语句预算 3 秒。聚合期间不持有 Web 用户、会话和租户的共享行锁。返回前在短事务内复核授权版本、账号、会话与工作区，写入访问审计。撤权或复核失败时丢弃全部聚合结果，页面清空旧数据并保留可重试条件。

**接口示例** 选择“首轮动作 → 先查”和“任务状态 → 已完成”。`GET cases` 通过 `URLSearchParams` 提交 `kind=run`、`page=1`、`filters={"action":"先查","status":"已完成"}` 及当前范围。`q` 为不超过 256 字的可选搜索词。筛选字段共 28 个，未知键、非法选项、非法页码均返回 422。`available` 为整个可用库大小，`total` 为组合筛选总数。以下为本机结果节选。

```json
{
  "page": 1,
  "pageSize": 12,
  "available": 56,
  "total": 16,
  "distributions": [
    {
      "key": "status",
      "title": "任务状态",
      "buckets": [{ "label": "已完成", "count": 16, "percent": 100 }]
    }
  ]
}
```

**数据库查询** 可直接使用 PostgreSQL 的 JSONB 运算符。以下是工作区内快照的只读查询，`$1` 和 `$2` 由已授权的服务端上下文提供。面向用户返回结果仍须遵循来源复核。查询仅取样本编号和修订，避免读取无关正文。

```sql
SELECT case_id, case_version
FROM web.evalops_case
WHERE tenant_id = $1 AND workspace_id = $2 AND source_kind = 'run'
  AND first_business_action = 'query'
  AND outcome_status = 'completed'
ORDER BY created_at DESC, case_id;
```

以下条件可替换前一个查询中的动作与状态条件。查已发布看板可用 `board_published IS TRUE`。查手动 Goal 中涉及看板创建的样本可用 `input_mode = 'manual_goal' AND payload @> '{"features":{"scenarios":["board_create"]}}'::jsonb`。仅有路由编号时用 `scene_id` 查看路由分布。

按部门查询时，`features.departments` 中每项都有 `id` 和 `name`。以下查询匹配包含指定部门的样本，`$3` 为部门 ID。

```sql
SELECT case_id, case_version
FROM web.evalops_case
WHERE tenant_id = $1 AND workspace_id = $2 AND source_kind = 'run'
  AND payload @> jsonb_build_object('features', jsonb_build_object(
    'departments', jsonb_build_array(jsonb_build_object('id', $3::text))));
```

在多个指标的题目中，要求「有口径且存在歧义」必须由同一个指标满足。将条件写在同一个数组元素中可避免混用两项指标。

```sql
SELECT case_id, case_version
FROM web.evalops_case
WHERE tenant_id = $1 AND workspace_id = $2 AND source_kind = 'run'
  AND payload @> '{"features":{"metric_checks":[{"definition_exists":true,"ambiguous":true}]}}'::jsonb;
```

核对特征覆盖率时将缺值和已知值分组。下例中 `0` 表示明确记录了零个可见版本，缺失的数量单列。

```sql
SELECT payload #>> '{before,visible_metric_count}' AS visible_versions,
       payload -> 'missing' ->> '/before/visible_metric_count' AS missing_reason,
       count(*) AS cases
FROM web.evalops_case
WHERE tenant_id = $1 AND workspace_id = $2 AND source_kind = 'run'
GROUP BY 1, 2
ORDER BY 1, 2;
```

2026-12-16 在本机「远山零售 → 经营总部」的 56 条业务运行快照上复查，首个业务动作为查询且任务完成的有 16 条，有看板发布记录的有 4 条。首轮可见版本数为零的有 35 条，至少一个版本的有 3 条，未采集的有 18 条。只有 1 条记录有按指标拆分的口径检查，其余 55 条的歧义和冲突情况未知。

### 从选择到入库

```mermaid
sequenceDiagram
  participant P as 产品
  participant W as Web
  participant A as Agent
  participant D as Web库
  P->>W: 搜索并选运行
  W->>A: 检查工作区资格后读取
  A-->>W: 摘要、来源修订、分项授权明细
  W-->>P: 预览或显示不可入库原因
  P->>W: 仅提交来源编号、修订、可选场景
  W->>A: 重新按当前权限获取同一任务
  alt 来源改变或任务未完成
    W-->>P: 重新预览，无新增
  else 来源有效
    W->>D: 短事务复核权限并插入或取原记录
    W->>D: 记录审计后提交
    W-->>P: 打开固定版本
  end
```

界面先显示原问题、最终交付与可见时间线，随后可核对样本特征。重选保留检索，取消零写入。未结算、删除、范围错误、无原文、任务根不明、纯定时、孤立子任务均阻止入库。失败、取消、拒绝但已结算可保留。预览缺可选事实或明细时解释原因。服务器仅接受原场景未知时的产品归类。

### HTTP 边界

所有 Web 请求带当前 `tenantId / workspaceId`，走现有会话、同源、CSRF、错误映射、授权版本及 `no-store`。Agent 路由要求内部服务凭证、租户范围和独立 `purpose=evalops` 回调。BFF 对上游结构做运行校验，超时或非法响应返回可重试错误。

| Web 路径，前缀 `/api/web/v1/evalops` | Agent 路径，前缀 `/v1/evalops` | 返回与限制                                                                                                                                 |
| ------------------------------------ | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------ |
| GET runs                             | GET runs                       | `kind=run`，`q / cursor` 分页。返回 `items / next_cursor`，按运行倒序                                                                      |
| GET preview                          | GET runs/{run_id}              | `run / source / review / existing_id`。按编号读取，一次只读一个完整任务                                                                    |
| POST cases                           | GET runs/{run_id}              | `kind / run_id / revision / scenario?`。刷新权威快照。创建或复用后返回固定版                                                               |
| GET cases                            | POST availability              | `kind=run`、`q`、`page` 与 `filters`（JSON 对象）。返回 `items / timeZone / page / pageSize / total / available / options / distributions` |
| GET options                          | POST availability              | `kind=run`，只返回 `dept / skill / scene` 三组可见值。沿用读取与返回前双重授权、来源复核和审计。                                           |
| GET coverage                         | POST availability              | `kind=run`，按可见冻结样本返回 `total / fields`。每项含 `known / manual / notApplicable / reasons`。接口不接受自选字段、搜索或分页条件。   |
| GET cases/{id}/{version}             | GET runs/{run_id}              | `record / review / reason`。缺版 404，原文和结构化事实读指定版本                                                                           |

`EvalSource` 是 v2 的业务部分。`EvalReview` 为临时视图，回答和时间线各有状态。可见时间线包含 Run、时间、类别、标题、明细，按已公开记录展现澄清、尝试、工具、结果与终态。按原 Chat 权限返回本人的交付，跨成员只有额外的 ContextOps 权限可查看获准的信息。无权、未交付、未采集、过期、临时不可用分项显示。本人明细可能触发原 Chat 的只读来源复核。列表和确认只查运行记录。两者均不创建新任务或请求模型。

### 访问复核与来源隔离

组织设置使用工作区成员的 POST、PATCH 和权限 GET、PUT 接口。`evalops.manage` 与其他直接权限共用 `workspace_member.permission_keys`、并发检查和审计。权限目录将其限定为平台管理员专授、工作区生效。平台管理员可给租户管理员增删专授项，原角色与普通权限保持不变。租户管理员更新普通权限时保留专授项，禁止借创建、替换或删除绑定变更专授项。停用成员和归档工作区只能收回专授项。

首次仅授予专授项时，`role_key=direct` 表示没有普通角色。这类绑定只提供显式权限，排除在文档组和分析角色解析之外。既有绑定保留原角色。运行 ID 只接受 UUID，提交、预览、列表和详情均限制业务来源。来源链接由 Web 按既有路由和权限构建，浏览器无权指定跳转目的地。匿名或撤权后不返回题目。

确认时只取 `review=false` 的摘要。列表对根 ID 每批最多 100 条校验，返回存活的 `run_id / run_ids / revision`。旧关联项必须都存在，新增续轮只提示差异，禁止混入冻结明细。跨服务按授权、事务外请求、最终复核的顺序执行。对每个返回正文的接口复验当前身份和授权，拒绝跨范围、晚到和失效的正文。调用失败后允许原地重试。跨库无原子锁，提交后每次访问依然复核。

### 采集与归并

1. `analysis-composer.tsx` 保存最终发送时的入口、模式和保留的预填技能。移除后重选归手动。`durable-analysis-handler.ts` 提取不进入模型契约的可选信息。服务端按原提交者读取有效部门和工作区，终端用请求设备粗分类。只把简短受理信息经 `X-Compass-Submission` 附在现有内部提交上。Agent 写入 `config_snapshot.submission`，重试用首次值，手动 Goal 验证已知前缀后只取原话。历史缺原文的 Goal 不入库。
2. `api/evalops.py` 调用 `evalops/reader.py` 从当前工作区未删除的 Chat 中，按 `AgentCommand.kind=submit` 找用户根任务。仅归并显式同目标 `goal_submit` 续轮，到下一次独立输入为止。等待、恢复、重试保留原任务。检查所有运行终态与目标进度。修订覆盖有序运行、各版本与有效事件，避免预览过期。
3. 逐步读取已有首轮供给、等待、选择与查询凭据。候选版本数独立于业务口径数。一次识别不全或无法还原原目录时保留未知。按尝试关联真实业务派发时间，排除元信息和探查，区分拒绝、派发、结算和迟到回执。没有可靠记录时保留空值。回答或附件不代替看板创建回执。
4. `contracts/evalops-registry.ts` 维护 87 项，分级 20 / 15 / 44 / 8。P0 表示分析价值，普通运行保留未判定的难度与能力。五项常用筛选加八项指标条件，SQL 在同一指标元素上匹配全部条件，主次场景按包含判断。按 Case 分页和对比，验证未知、否、零、不适用。多标签每题只计一次。

### 七个 P0 字段的补采路径

提交链路沿用 `X-Compass-Interaction` 和 `X-Compass-Submission`。成员关系只读当前租户、当前工作区可用的组织，显式无部门保存为 `[]`。即使没有技能约束，新版交互能明确声明未指定。旧命令未保留清单和交互来源时，`skills` 与 `skill_selection` 同时为空。已知 ID 缺来源时保留 ID。按最终保留项判断来源，统一识别内置技能前缀。普通提问、手动 Goal 与其他已显式声明的模式分别保存。

[场景识别](../../../apps/agent/src/compass_agent/evalops/scenarios.py)在产品打开预览和确认时执行。提取明确的动作与对象，按原文顺序合并主次场景，忽略否定、待选择和假设表达。明确承接指标的时间追问可用 `context`。缺乏可靠线索时记 `unknown`，允许产品补一项并保存 `product`。技能预填、路由编号和看板是否实际发布分别保留。识别过程无需生成模型。

[Web 语义目录](../../../apps/web/src/server/modules/semantic/runtime.ts)从既有授权结果保留逐目标命中，包括无绑定、无取数权以及完整查无的分支。最多 8 个目标，不新增目录查询。仅在原用户有读取资格、问题未裁剪、候选完整时发送附属信息。Agent 将目标词、受限引用和问题摘要写到已有加密帧的 `metricLookup`，目标内容最多 4096 字节。该字段与模型输入、幂等凭据和公开事件分离。采集异常或超限时放弃附属信息。

[首轮归并](../../../apps/agent/src/compass_agent/evalops/decisions.py)按首个业务动作截断，仅选根任务已接纳的模型步骤。一个 SQL 按序号取首尾各 3 帧，合并重复项，解密最多 6 帧。最早可信的授权查找用于指标判断，当前决策帧独立提供当时可见的定义、时间和记忆。原生续接仅沿同一语义状态取相邻的自包含前缀。普通聊天文本和动作之后的查询结果不能作为首轮目录。此窗口取不到完整快照时保留未知。

[指标判断](../../../apps/agent/src/compass_agent/evalops/metric_checks.py)先验证原问题摘要、目录来源、目标和候选完整性。使用相同的大小写和中英文间空格规则匹配别名，再回到原文截取实际词形。明确的数值请求、引号中的指标等可单独识别。每个目标单列 `metric_exists` 和 `executable`。只有完整检查范围内明确未匹配的指标才写双否。有可用绑定的目标即使同问另一个不可用目标也能单独取数。有前文依据且本轮仅追问期间时可记 `mentions_metric=false`。离线校验和回归复用 v2，不要求旧帧包含新增信息。

### 字典覆盖查询

[可见范围](../../../apps/web/src/server/modules/evalops/visibility.ts)由列表、动态选项与覆盖率共用。按范围取得任务 ID 后释放连接，在事务外分批复核来源。在独立只读查询中执行[覆盖聚合](../../../apps/web/src/server/modules/evalops/coverage.ts)，最后在短事务中核对会话、操作者与权限版本，并写操作审计。任一来源批次失败时整组统计不可用。失败不影响字典固定内容，可单独重试。

- **读入**。一次查询只提取授权样本的 `missing`、模式、产品补选标志和列表长度，按注册表稳定键生成固定统计表达式。用户不能传入键名、JSON 路径或 SQL。冻结正文留在 PostgreSQL。
- **计数**。v2 校验保证空值有对应原因。一个字段在一条 Case 中只有一个结果。对象为空沿用父路径，列表为空时逐项判断不适用。多个目标按无权、过期、未采集、未知、已知、不适用的顺序合并。未记录金标不扣分，暂缓的 P3 记未采集。`manual` 是已知数的一部分。
- **返回**。所有 87 个键均有计数。`适用数 = total − notApplicable`，`已知数 + 四类缺失数 = 适用数`。覆盖率和每类缺失占比分别用适用数、缺失数作分母。空库、不适用、未采集、人工补充与请求失败各有独立状态。按[产品规则](../spec/FEATURES.md#字典里的实际采集情况)筛选时只改变可见字段。
- **成本与回退**。统计随字典打开或用户重试触发，受 3 秒语句超时保护，耗时随授权 Case 数、目标数增长。首期不增加缓存、跨库查询或物化表。升级先发布兼容旧数据的读取端，附属信息缺失时仍按既有帧读取。回退 Web 与 Agent 无需改表、迁移或覆盖 56 条冻存样本。

### 执行隔离

受理信息最多 4096 个 Base64URL 字符，排除长问题正文，拒收 NUL 和不合法字符。客户端只能声明入口、选取动作和模式。服务端按提交者读取租户、工作区与部门。`submission-snapshot.ts` 只借用空闲连接，已有等待者时跳过，取连接和查询合用 50 ms 预算，最多读取 64 个有效部门作为容量保护。超时释放并丢弃连接，仍发送基础快照。部门信息过长时保留基础字段。导航和评测请求复用工作区成员权限查询，只有专授项的成员也能选择获准的活动工作区。Agent 只存通过校验的附属属性，排除在幂等指纹、提示词、模型参数和公开视图之外。

`evalops/capture.py` 通过工具尝试上下文记录查询。`semantic/execution.py` 与 `database_query` 在业务 SQL 实际派发前记时。`runtime/journal.py` 将查询附着在原尝试上。`context_runtime/evidence.py` 在原加密批次回执中补充语义候选和派发信息，单批附加信息上限 16 KiB。结算复用已有持久化，当前尝试内收集，清理后不可串入重试。实际派发与停止时间比较，迟到回执只影响交付状态。授权、派发或结算缺一项时保留已知事实。记录失败不改变原工具的返回值和异常语义。

`evalops/reader.py` 在可重复读的只读事务中加载摘要，单条 SQL 超时为 3 秒。每个 Agent 进程为取样分配两个独立读取线程，名额耗尽立即返回 503，取消后等数据库操作退出才释放名额。Web 每次读取的上游预算为 12 秒。浏览器按请求代次丢弃过期结果。普通 Chat 使用原执行器。

运行列表每页 20 条。候选库由 PostgreSQL 过滤并按 12 条分页。为了让授权变化及时影响分布，工作区来源 ID 仍逐批复核。工作区变大时主要观察复核耗时、分布查询与工作区选项数量。字典统计独立于普通任务。提交沿用已有的可选组织快照，语义补采只复用当前请求已完成的目录解析。

### 供评审的代码设计

下面摘录业务场景的关键注册属性，略去面向产品的说明文字。`kind` 决定是否按多值匹配，`values` 引用编码与解释，`filter.key` 保留既有筛选参数名，`dimension` 指定分布顺序。数据类型使用稳定编码，展示名可独立调整。

```ts
const scenario = {
  key: "scenarios",
  path: "scenarios[]",
  kind: "multi_enum",
  values: "scenes",
  annotation: "missingScenario",
  filter: { key: "uses", group: "常用", dimension: 6, path: "features/scenarios" },
} as const;
```

`CaseFeatures.scenarios` 使用 `EvalCode<"scenes">[] | null`。Schema 的数组元素从 `valueSets.scenes` 取允许值。页面显示“看板创建”，入库传 `board_create`，服务端拒绝未知编码及对已有场景的覆盖。现有候选查询传 `{"uses":"看板创建"}`，服务端只在该字段值域中反查编码后绑定到 SQL。保留历史接口需要同组显示名称唯一。未采集等缺失原因和已知空集合单独处理，均不加入业务枚举。

`GET options` 和 `GET cases` 共用 `allowed` 和 `optionLists`。浏览器不能传入 SQL 路径或枚举定义。`options` 端点仅接收工作区范围和 `kind=run`，在来源复核后执行只读查询，再锁定会话和组织复核授权，写入 `evalops.options` 访问审计。停用来源、跨工作区、复核期间撤权、超时均不会返回先前选项。字典中的静态条目和固定枚举可独立查询。

[检索谓词](../../../apps/web/src/server/modules/evalops/filters.ts)同时生成用于筛选 Case 的 `where` 和用于逐指标分布的 `target`。二者引用同一组绑定参数。[分页与统计](../../../apps/web/src/server/modules/evalops/pool.ts)先计算 `allowed` 和 `matched` 两个集合，后者只投影统计、排序所需字段。`selected` 按稳定顺序取页，再按主键取快照。动态选项来自 `allowed`，图表和总数来自 `matched`。

```ts
type EvalPool = {
  page: number;
  pageSize: number;
  total: number;
  available: number;
  timeZone: string;
  items: EvalRow[];
  options: { dept: string[]; scene: string[]; skill: string[] };
  distributions: {
    key: string;
    title: string;
    buckets: { label: string; count: number; percent: number }[];
  }[];
};
```

以下为设计伪代码，省略路由参数解码与错误文案。授权、版本复验、幂等与失败路径是实施检查点。

```ts
async function confirm(input: Selection, actor: Session) {
  const access = await authorize(actor, input.scope);
  const preview = await readSource(access, input.run_id);
  if (!preview.source || preview.run.reason) throw blocked();
  if (preview.source.source_ref.revision !== input.revision) throw previewExpired();
  const item = validateCase(makeCase(preview.source, metadata(access, input)));
  return transaction(async (db) => {
    await lockAndRecheck(db, actor, access);
    return insertCase(db, item);
  });
}
```

```sql
INSERT INTO web.evalops_case
  (tenant_id, workspace_id, source_kind, task_id, case_id, case_version, created_at, payload)
VALUES ($1,$2,$3,$4,$5,1,$6,$7)
ON CONFLICT (tenant_id, workspace_id, source_kind, task_id) DO NOTHING
RETURNING payload;
```

未插入时在同一读已提交事务内重新读取原版，竞争者提交后可见，复用也写审计。审计异常回滚整笔事务。保存失败和拒绝只记录操作者、标识和原因，保留原选择供重试。聚合请求期间释放 Web 数据库连接。

### 核心反例

```python
def source_state(frozen_ids, live_ids, same_revision):
    if not live_ids or not set(frozen_ids).issubset(live_ids):
        return "hidden"
    if list(frozen_ids) != list(live_ids) or not same_revision:
        return "snapshot_only"
    return "read_with_current_permissions"
```

`hidden` 仅保留索引，可以测试删除子运行。`snapshot_only` 对应关联运行增加或来源修订变化，保留原 Case，关闭新版本明细。通过 `AbortController` 加选择代次，在重选运行、权限失效和卸载时清空请求状态。无权限时关闭敏感抽屉，字典和运行失败不相互替换。测试夹具仅在测试目录使用。

## 3. 风险与可靠性

| 故障                     | 处理                                                               | 验证                         |
| ------------------------ | ------------------------------------------------------------------ | ---------------------------- |
| 预览期间撤权或切工作区   | 保存时再验，撤销先前浏览请求，忽略晚到响应，关闭抽屉并清空敏感信息 | 两个会话撤权和跨范围请求     |
| 观测关闭、缺少历史字段   | 明细分别降级，摘要仍可用。不可访问整个来源时隐藏正文               | 关闭外部观测，缺项与删除样例 |
| 超时后重试或两人同时点击 | 唯一约束、只读已有记录和审计同事务                                 | 并发两次保存、审计失败、重试 |
| 评测不可用               | 候选操作显式报错。普通运行不依赖候选表或取样接口                   | 投影失败、正常提交和恢复回归 |

## 4. 发布与恢复

Web 团队负责 `web/main`。空库使用完整安装，旧库从 `0010_knowledge_library` 经 [0011_evalops](../../../apps/web/db/main/migrations/0011_evalops.sql) 建表，再经 [0012_evalops_search](../../../apps/web/db/main/migrations/0012_evalops_search.sql) 加入生成列，最后由 [0013_workspace_permissions](../../../apps/web/db/main/migrations/0013_workspace_permissions.sql) 合并工作区授权。在 `apps/web/scripts/db-common.mjs` 登记，`pnpm db:sql -F web` 和 `pnpm db:sql:check -F web` 生成与校验[清单与摘要](../../../apps/web/db/main/sql/manifest.json)、[完整安装](../../../apps/web/db/main/sql/bootstrap.sql)及[增量 SQL](../../../apps/web/db/main/sql/upgrades/0012_evalops_search__0013_workspace_permissions.sql)。原生迁移与独立 SQL 二选一。Agent 契约与库版本保持不变。

1. 停止旧 Web 写入，记录授权与成员角色，迁移前用 `pg_dump` 备份 Web 业务与版本 schema，核对现有 56 条样本的 ID、版本、时间、范围、来源及完整 JSONB 摘要。在隔离 PostgreSQL 演练空库、旧库、权限、重复安装和恢复。
2. `pnpm db:migrate -F web` 将旧授权按租户、工作区、成员合并，保留普通权限，补建缺失的直接授权绑定，推进版本，核对后删除旧表。仅从 0012 之前升级时需要重写候选表，选择空闲窗口，锁等待限制 2 秒。冲突时回滚重试，禁止删除、重新采样或补写缺失值。已有写入沿用显式列清单。
3. 核对权限、角色、每条摘要与生成列后启用新版 Web。普通任务没有候选表依赖。若需回退，在独立库还原备份，核对权限、版本、样本及备份后增量，再与旧 Web 一起切换。

### 注册表发布检查

单独更新注册表时，可在 `0013_workspace_permissions` 上直接发布或回退 Web。七项补采涉及 Web 和 Agent，两端通过现有接口的可选字段兼容，数据库结构保持不变。先上线 Agent 的兼容读取，再上线 Web 的提交与语义快照、统计接口和字典。回退时先回退 Web，再回退 Agent，已有快照继续按原版读取。变更固定枚举后先运行 Web 测试，再从 Compass 根目录同步离线资产。`--check` 发现原型数据或样本规范漂移时退出失败。

```sh
node mai-specs/959-lesson-36-agent-eval-design/spec/sync-registry.mjs --write
node mai-specs/959-lesson-36-agent-eval-design/spec/sync-registry.mjs --check
```

### 从一条问题走通验收

在「远山零售 → 经营总部」进入「管理与治理 → EvalOps」。在特征字典搜索 `board_create`，打开“业务场景”核对 9 个编码与释义。检查“任务难度”四档均可查、当前仅查看。打开“所属部门”对照候选库可见选项，关闭并返回候选库。在「更多筛选」中选择「已发布看板」为「是」，打开一条 Case 核对实际交付，再按另一个业务运行预览、取消、确认和重开。历史记录缺少设备、模式或部门时显示未采集。

首次普通 Chat 联调使用隔离 PostgreSQL、真实 Web 与 Agent，模型上游由本地固定响应服务提供。提交“上周销售额是多少？”后，助手请求确认支付 GMV 或确认收入，未交付销售额。系统将该运行记录为已完成，候选库保留这次交付，金标为空。另一次因路由配置缺失而失败，详情显示未交付。两张 EvalOps 表同时持有排他锁时，新提问也完成了交付。

### 七项补采的真实任务验收

使用运行中的 Agent 和已配置模型，从浏览器提交 8 条新任务。分别核对 5 条完成、2 条主动停止和 1 条执行失败的任务。其中一次手动 Goal 在确认时拒绝继续，保留原始提问和发起模式。常规 Chat 在两张 EvalOps 表被锁定期间收到回答。手选技能的纯说明任务发生完成检查重放不一致，另一条手选技能的渠道异动分析任务完成并交付。两条均保留用户的手动选择。

在隔离 Web 库加入这 8 条运行后，场景覆盖率从 0/56 变为 8/64，其中 7 条自动识别、1 条人工补充。4 条可识别指标的任务均保留提及、存在与可直接取数三项判断。逐一比对首次预览、确认和重开结果，再核对字典 87 项计数。历史快照按原值统计。正式候选库仍保留原有 56 条，验收副本已清理。

## 5. 任务与验收

| 范围             | 实施位置                                                                                                | 验收                                                                  |
| ---------------- | ------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| 团队来源与采集   | Agent `schemas.py`、`main.py`、`api/evalops.py`、业务执行边界，Web 提交端与 BFF                         | AC-03、05、07、08、13–16、36-01、36-02                                |
| 混合存储与查询   | Web `0012_evalops_search`、`filters.ts`、`pool.ts`、`distribution.tsx`                                  | AC-09、AC-36-07，逐条复核 56 个样本，跨页和来源变化检查               |
| 持久化与访问     | Web `modules/evalops`、`http/evalops-handler.ts`、成员管理、模型授权、`composition.ts`、迁移与 SQL      | AC-01、02、04、10、11                                                 |
| 候选与字典       | Web `lib/page-catalog.ts`、ProductContent、`features/evalops`，桌面键盘与状态                           | AC-06、09、12、29、36-03 至 36-06                                     |
| 七项补采与覆盖   | Web 受理和目录、Agent 私有帧和预览、字典与统计接口                                                      | AC-36-11 至 36-14，真实运行、缺失原因、异常与隔离                     |
| 注册表与动态选项 | Web `contracts/evalops-*.ts`、`dictionary.tsx`、`pool.ts`、`evalops-handler.ts`，原型与 Schema 同源导出 | AC-36-08 至 36-10，逐项核对枚举、筛选、动态选项和失权                 |
| 验收数据与端测   | `contracts/evalops.ts`、`case.ts`、运行接口、Web 浏览器测试                                             | 50 条以上真实运行，普通 Chat 现场结果单列，核查重复、隔离、回看与恢复 |

验收记录区分本机历史运行、隔离环境联调、权限矩阵、数据库演练和静态检查。业务入库按工作区显式选择，首期不自动抓取。

[实施与验收记录](../IMPLEMENTATION.md) · [设计评审](../review/design_review.md) · [Web 使用说明](../../../apps/web/README.md#第-36-课-evalops) · [Agent 取样说明](../../../apps/agent/README.md#第-36-课-evalops-运行取样)
