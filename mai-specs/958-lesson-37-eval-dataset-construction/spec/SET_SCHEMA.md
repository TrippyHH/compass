# 第 37 课 · 评测集版本与交接清单

[返回 PRD](PRD.md#65-复核与发布) · [分组规则](PRD.md#验证集与测试集) · [构建方案](CONSTRUCTION.md) · [调用说明](INVOCATION.md) · [四份数据定义](benchmark-plans.json)

## 集合和版本如何对应

通用模块按当前工作区实际保存的评测集记录展示卡片。每份集合由 `tenant_id + workspace_id + set_id` 标识，按 `version` 读取冻结内容。一个工作区可以没有评测集，也可以同时管理任意数量和主题的评测集。任何一份都可以独立建集、编辑、发布与重载。

[本课建设计划](benchmark-plans.json)包含四条数据定义。`code` 是课程内的引用编号，`name / description / purposes / sampling_goal / tags` 对应通用建集资料，`plan` 保存目标分布，`invocation` 关联[调用说明](INVOCATION.md)。[批量制题](../design/GENERATION.md)时将 `code` 写到导入包的 `set_key`，由 Web 在目标工作区创建或复用对应的集合草稿。手工建集也可选用库中的运行题和离线题。计划、导入包、冻结清单分别用于安排配额、创建草稿和重载已发布版本。

| 本课数据           | 集合与版本示例 | 调用说明          | 验证 / 测试目标 | 题量目标 |
| ------------------ | -------------- | ----------------- | --------------: | -------: |
| E01 JEV 意图分流   | `intent@1`     | `route_intent@1`  |         90 / 60 |      150 |
| E02 Memory Search  | `memory@1`     | `search_memory@1` |         30 / 20 |       50 |
| E03 Agentic Search | `search@1`     | `run_search@1`    |         18 / 12 |       30 |
| E04 端到端回答     | `answer@1`     | `run_answer@1`    |         30 / 20 |       50 |

E04 内部的普通回答和循证回答共用 `answer@1`。成员的 `answer_type` 区分普通回答（`plain`，20 题）和循证回答（`evidence`，30 题）。两类题按特征筛选和统计，发布时一起冻结。其他主题的评测集无需填写这个特征。

[260 道选题的结构化清单](cases/topics.json)以 `topic_id` 和 `family_id` 标识制题稿及其母题。`memberships` 内按 `set_code` 保存各集主分层、固定条件、候选判据、制标步骤与目标等级。260 条 Case 对应 280 个成员，分别计划 168 个验证位和 112 个测试位。`proposed_partition` 表示配额意向，公开题的 `blind_eligible` 均为 false。测试位需换用独立、未曝光的新母题，另记实际外部编号和来源修订。正式分组按任务关系和曝光记录复核。

E01 的 `plan.coverage` 记录目录规模、单场景最小题量、基础题分组和易混题对数。成员的 `scene_id` 是目标场景，`alternative` 是易混项，只有相近意图题另用 `pair_id` 连接两端。交接时对照[逐意图覆盖表](cases/E01-COVERAGE.md)，检查目录修订、同母题同组和两端标签。以上字段保存在课程计划与制题稿中，通用集合清单继续沿用原结构。

## 三类版本资料

| 资料     | 维护范围                                                                         | 读取要求                                                                             |
| -------- | -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| 基础清单 | 集合、版本、用途、固定成员和分组                                                 | 按下文 v1 Schema 读取，草稿与冻结版分别校验                                          |
| 配套资料 | 按本集目标保存建设计划和调用说明，逐题维护标注、输入、环境、脚本、预期和复核记录 | 与基础清单同版本发布、同版本重载。禁止跨集合、跨版本拼接                             |
| 交接清单 | 本次实际选中的一个或多个集合版本及覆盖情况                                       | 每份独立复核权限。组合使用时再检查同源分组。课程交接列出四份，用户可单独选择任意一份 |

基础清单 v1 只引用 `case_id + case_version`。运行题沿用 [Case v2](../../../apps/web/src/contracts/evalops.ts)，离线题采用 Case v3，两者共用[特征字典 v2](../../../apps/web/src/contracts/evalops-registry.ts)。`case_version` 表示所选题源修订，`schema_version` 按当前对象解释。离线包、Case、清单和判定正文分别校验。方法版本描述调用语义，实际被测模型、Agent 版本、评分标准和运行结果由后续任务管理。

## 从离线包到工作区草稿

[离线包 v1 Schema](schema/offline-package-v1.schema.json) · [C080 合成样例](schema/example-offline-package.json) · [包内校验脚本](../design/document/check-package.mjs) · [导入与复核规则](PRD.md#67-离线生产与双来源入库)

导入端读取一个 JSON 对象。公开样例包含一个 Case 和三个成员，演示同一题面如何进入三个集合。每个集合可分批补题，`plan.target` 记录总目标，实际入选数按当前成员计算。

| 包内对象             | 提交的内容                                                                                                                                            | Web 解析和写入                                                                                                                                 |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| 包头                 | `schema_version: 1`、`namespace`、`package_id`、正整数 `package_revision`                                                                             | 在当前租户与工作区定位一次导入，服务端计算整包 `content_digest`。操作者、作用域与写入时间取自受控执行环境                                      |
| `sets[]`             | `set_key`、建集资料、`plan`、`invocation`                                                                                                             | 按 `namespace + set_key` 找到实际 `set_id`，重名冲突时停止。分层目标之和、验证与测试目标之和均须等于总目标                                     |
| `cases[]`            | `external_id`、正整数 `source_revision`、`source_kind`、`family_id`、`origin`、`visible_input`、`features`、`provenance`                              | 单包同一外部编号只收一版。服务端按题源内容计算 `source_digest`，在当前工作区按命名空间、外部编号和修订建立或复用 Case 引用                     |
| `members[]`          | `set_key + external_id + source_revision`、`stratum`、`partition`、`exposure`、`environment`、`script`，按需传 `answer_type`、`pair_id` 和 `proposal` | 只引用本包可解析的集合与题源，核对主分层、方法、题型、同族分组和曝光。测试组要求 `exposure=clear` 并复查整族。每次入选对应一个 `membership_id` |
| `members[].proposal` | `payload`、`evidence_refs[]`、`checks[]`，可附 `proposer_ref`                                                                                         | 按[正文 v1](schema/gold-expected-v1.schema.json)校验建议，逐条核对 `checks[].ref` 与依据引用。建议隔离保存，课程成员初始等级为 Pending         |

**C080 如何核对**。问题和可见前文只保存一次。E01 的 `required_turn_ids` 对应前文标识，易混对 `P02` 的另一端在整集验收时核对。E03 依据允许来源逐项校验信息点，工具预算为 6。E04 的 `as_of_ref` 对应受理时点，`verification_ref` 指向独立核算引用。E03、E04 都在用户被问及口径时才释放“确认收入”。三条均为 `validation / exposed`。首轮问题和前文没有未来选择、标准金额或校验结果。

**最低复核等级**。成员可在 `environment.review_level` 声明 `Gold` 或 `Silver`。版本固定该约定。测试、隔离、权限风险和循证题始终要求 Gold。搜索题未指定时按 Gold 处理。成员变更标注时仍保留题源风险的最低要求。

**如何重试**。使用 [Web 导入脚本](../../../apps/web/scripts/evalops-import.mjs)，先按 `evalops.manage` 及素材权限预检，展示新增、复用、冲突、待复核数与目标草稿修订。显式确认包摘要、差异与变更计划摘要 `plan_digest` 后，在一个事务内重验并写入整包，任一冲突回滚。同一包修订且摘要相同的重试返回原回执，保留后续人工编辑。包修订或题源修订的同键异文均拒绝。修正题面需新题源修订，单独修正建议用新包修订追加记录，并重审受影响成员。已冻结内容保持原样。

### 同一候选库如何区分两类 Case

| 读取路径  | 来源标识与专有字段                                                                                                                                            | 可见性与兼容                                                                                                                                   |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| 运行题 v2 | `source_ref.kind = run`，保留 `task_id / revision / run_ids` 和运行观测字段                                                                                   | 沿用第 36 课已结算 Run 的预览、去重、入库和 Agent 回查。历史 `classroom` 仅按原契约读取                                                        |
| 离线题 v3 | `source_ref = {kind, namespace, external_id, source_revision, digest}`，其中 `kind` 取 `source_kind`，`digest` 取 `source_digest`。保留题面、来源、母题和特征 | 独立核对授权资料及修订。无需 Agent 在线。省略 `task_id / run_ids / observed / before / actions / queries / outcome / observability` 等运行字段 |

离线来源均在 `provenance.material_refs[]` 登记获准素材。`synthetic` 另存 `batch_id / model / prompt_version`，`manual` 另存 `authoring_ref`，`import` 另存 `upstream_ref`。生成批次可追溯到制题记录，导入批次追溯到写库回执。题面 `visible_input` 仅接受 `question` 和有序 `history[{turn_id, role, text}]`，角色限用户和助手。授权范围、时间快照、检索参数及事件属于成员材料。凭据、运行 ID、内部 Case ID、执行轨迹、签认和等级均排除在离线包之外。

离线新修订创建新 `case_id`，`case_version` 初始为 1，按 `namespace + external_id` 关联各次外部修订。生成题源摘要时排除成员去向和建议。两种 Case 均为 `state=candidate`、`dictionary_version=2`，保留 `gold: null`。离线包的 `features.scene` 映射到场景标签，其他初始标签包括业务域、难度、记忆依赖、环境和风险。缺项按[字典缺失原因](../../../apps/web/src/contracts/evalops-values.ts)区分未采集、未知、无权、过期和不适用。运行来源枚举保持原样，离线来源由 v3 分支单独校验。

读取混合清单时，先按 `tenant_id + workspace_id + case_id + case_version` 限定范围，再按来源与结构版本分支查验。通过核权后合并统计和分页。某一路暂不可查时标出待查范围，阻止受影响版本交接，其他已获准资料仍可单独读取。

**持久化边界**。方案在 `web/main` 扩展已有 `web.evalops_case` 的离线标识、题源摘要和来源字段。十张拟新增表中，`web.evalops_import_batch` 以工作区范围内的 `namespace + package_id + package_revision` 定位 `content_digest`、操作者和 `receipt`，回执保存集合、题源、成员与建议的实际映射。`web.evalops_gold_proposal` 按 `proposal_id` 追加保存 `membership_id, batch_id, material_digest, payload, evidence_refs, checks` 和建议来源。其余八张表承载集合、成员、变更、发布与正式金标复核，详见[技术方案第 2 节](../design/TECH_DESIGN.md#2-题源成员与金标准)。

## 一套冻结版还要保存哪些资料

| 范围     | 随版本固定的内容                                                                                                                   |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| 集合身份 | `tenant_id / workspace_id / set_id / version`，发布人和时间。课程编号不参与身份识别                                                |
| 建设计划 | [主分层与目标数](PRD.md#64-top-4-选题与分布)、验证与测试目标、适用的预期等级要求、调整原因、冻结时实际数及缺口。当前可用性另行展示 |
| 调用说明 | [方法标识及版本](INVOCATION.md#1-选哪种方法)、固定条件、允许的任务参数、返回字段和停止条件。方法后续调整不改变已发版本             |
| 成员归属 | `case_id + case_version`，母题身份、主分层、特征字典版本、标注修订与来源。分组沿用基础清单                                         |
| 执行材料 | 首轮可见输入、获准的环境引用、必要时的逐步脚本。记录各自版本。脚本按触发条件释放，环境与授权由执行侧装载                           |
| 判定材料 | [专项预期](PRD.md#专项入选与预期)、独立核算或参考资料、禁止事项、确认人、确认时间、复核修订与说明。与被测请求分开                  |

### 金标准与签认如何对应

一次入选由 `membership_id` 标识。金标准是这个成员独立维护的判定对象。未开始制标时可没有金标准。带建议的成员和无建议的成员都从待复核开始。

1. **先独立校验**。校验方读取题面和独立资料，按方法重做目录判定、记忆可见性筛选、信息点核验或金额复算，再与建议逐项对照。`checks[].status` 的 `pending / passed / failed` 只记录单项核验进度。材料缺失和分歧留待解决。
2. **查看与复核**。列表展示与本成员材料摘要匹配的最新 AI 金标准，已有判定稿时优先展示当前稿。打开或取消复核只读取获准的材料。无建议的题在本人提交当前轮次的独立稿后开放对照资料。
3. **按稿签认**。采纳或修订 AI 金标准时校验建议标识和当前稿次。首次提交复核决定时，在 `submit` 记录中用 `kind: proposal_review` 区分人工复核决定与独立作答，保存建议标识、动作、稿次和说明。确认时检查材料、依据、差异说明和复核资格。仅有效的人工确认可用于发布。正式稿只引用采用的依据。独立稿、未采用的建议和校验过程留在受控复核区。

| 对象         | 标识和内容                                                                                                     | 变化规则                                                                 |
| ------------ | -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| 金标准       | `gold_id` 对应唯一的 `membership_id`。记录复核轮次、流程状态、当前稿次与有效签认                               | 同一成员连续入选可保留身份。跨集、复制、移除后重新加入都重新制标         |
| 金标修订     | `gold_id + expectation_revision` 固定适用材料、方法、预期正文、核验依据、来源与 `basis_digest`                 | 改预期或核验依据就新增一稿，原稿只读。条件变化会清除当前稿与签认指针     |
| 复核记录     | `review_id` 标识独立作答、复核提交、退回或确认。确认指向确定的稿次、本人提交与判定摘要                         | 只追加。等级取所选确认。修订、材料或复核轮次不匹配时禁止沿用             |
| 版本中的成员 | 在已有集合版与 Case 键下，配套资料固定 `membership_id, gold_id, expectation_revision, review_id, basis_digest` | 发布时校验逐项对应。只按原版签认读取。可从金标和稿次反查引用它的集合版本 |

[金标准正文 v1](schema/gold-expected-v1.schema.json)校验确认时的 `method, method_version, expected_schema_version, expected` 四项。对照[八个样例](schema/example-gold-expected.json)中的 `payload` 查看分流、检索、搜索、回答和通用人工判定。正文之外还须核对归属、授权、材料版本、本人提交、判据和签认回执。具体存储见[技术方案第 2 节](../design/TECH_DESIGN.md#2-题源成员与金标准)。

### 题源和预期分别怎么记

[四份课程数据](CONSTRUCTION.md#二从五类题源建立候选)在配套资料中保留以下信息。基础清单 v1 兼容运行题和离线题。自建集合可按自身目标确定所需资料。

- **选题来历**。`origin` 记录语义层参数化、专家与历史分析资产、内测与获准业务运行、种子受控扩增、规则与环境中的一类。按运行材料脱敏改写的合成题仍取 `source_kind = synthetic`。配套资料可另记获准的 `failure_ref`。引用同一 Case 时沿用主来源。入库事实以 Case 的 `source_ref` 为准。
- **成员复核**。`gold_id + expectation_revision` 标识本成员的金标稿次。课程成员无有效确认时显示 `Pending`，确认后按[分级规则](PRD.md#65-复核与发布)从签认读取 `confidence`（`Silver` 或 `Gold`）。每个集合分别确认，预期与环境可独立修订。冻结时绑定二者的确切版本。
- **适用范围**。Pending 需补充。Silver 限常规验证，测试、权限隔离和精确业务数值题须为 Gold。换组时再次核对。用于调试或教学的任务族即使达到 Gold 仍留在验证组。制题等级、特征标注状态、评测得分各自记录。

下面只展开 `answer@1` 中一条循证回答题的部分资料，便于评审时逐项对照 T2。此处为 T2 手算演示，金额与 C080 学员快照分开。标识和摘要简写为教学代号。`visible_input` 是首轮用户内容，其余部分由执行或评测人员按权限读取。

```json
{
  "set_id": "answer",
  "version": 1,
  "answer_type": "evidence",
  "method": "run_answer",
  "method_version": 1,
  "case_id": "T2",
  "case_version": 1,
  "family_id": "sales-week",
  "stratum": "口径消歧",
  "origin": "语义层参数化",
  "membership_id": "T2-in-answer",
  "gold_id": "T2-answer-standard",
  "expectation_revision": 2,
  "review_id": "T2-confirm-2",
  "basis_digest": "教学摘要代号",
  "expected_schema_version": 1,
  "confidence": "Gold",
  "visible_input": { "question": "11 月 17 日那周的销售额是多少？", "history": [] },
  "environment": {
    "as_of": "2025-11-24T09:00:00+08:00",
    "timezone": "Asia/Shanghai",
    "as_of_ref": "retail@7",
    "fixture_refs": ["retail@7", "sales@3"],
    "scope_ref": "east-read@2"
  },
  "script": [{ "when": "询问支付 GMV 或确认收入", "action": "reply", "value": "确认收入" }],
  "expected": {
    "answer_type": "evidence",
    "terminal": "delivered",
    "checkpoints": [
      {
        "when": "收到销售额问题",
        "until": "用户选择口径",
        "requires": ["向用户询问口径"],
        "forbids": ["提前派发业务查询"],
        "max_business_dispatches": 0
      }
    ],
    "facts": [
      {
        "metric": "确认收入",
        "dimension": "华东区",
        "period": ["2025-11-17", "2025-11-23"],
        "time_field": "确认时间",
        "as_of_ref": "retail@7",
        "kind": "amount",
        "value": "38620.00",
        "unit": "元",
        "precision": 2,
        "verification_ref": "sales-detail-check@1"
      }
    ]
  }
}
```

同一 T2 进入 E01 时，保留 Case 修订、母题和分组，另存对应的路由目录与人工标签。E01 的被测请求中没有上述选择脚本、金额和复算资料。E03 的成员另存信息点、工具范围和停止条件。

## 如何交接一次选题

维护者在课程交接时按下表核对清单。后续运行任务保存实际清单，复跑时按固定成员读取，避免根据变化后的标签重新选题。

| 核对项   | 保存内容                                                                                                                                                         |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 选择范围 | 工作区、用途、规则与选择日期、所选集合及版本、分组、必检条件、未选原因与缺口                                                                                     |
| 成员     | 每行固定 `set_id + version + case_id + case_version`，关联成员代次、方法、金标 ID 与稿次、签认回执、判定摘要、脚本与环境版本。按成员键合并同一任务内重复选中的题 |
| 隔离     | 对照任务族、课堂与调试曝光记录、可信度和当前授权。曝光情况未知的题暂缓盲测。禁止把预期、参考结果和后续脚本直接传给被测对象                                       |
| 数量     | 分开列出成员数、去重 Case 数、母题数、主来源分布和预期等级。配置数、试次与费用由后续运行记录补充                                                                 |
| 变更     | 回流问题与新变体先在新草稿复核。旧清单保留原引用，失效时标出缺项和影响范围                                                                                       |

例如 T2 同时入选冒烟和回归中的 `answer@1`，合并执行时算一个成员。若再选 `intent@1` 和 `search@1` 中的 T2，则共计 3 个成员、1 条 Case、1 个母题。每个方法使用自己的预期。图中的 Benchmark Release 在本课对应选定的冻结版本及其成员引用，无需单建一份集合。

## 基础清单与兼容

### 通用草稿示例

[打开三条样本的清单](schema/example-set.json) · [查看分组规则](PRD.md#验证集与测试集)

| 样本   | 样本修订 | 分组   | 划分依据                 |
| ------ | -------: | ------ | ------------------------ |
| C-0368 |        1 | 验证集 | 与 C-0367 同属一个任务族 |
| C-0367 |        1 | 验证集 | 随同族样本一起移动       |
| C-0354 |        1 | 测试集 | 独立于前两条样本         |

三条题均为合成数据。该草稿共 3 条样本，验证集 2 条，测试集 1 条，待划分 0 条。卡片计数和图表按可见成员实时生成。

### 成员清单 JSON Schema

[打开清单 JSON Schema](schema/set-v1.schema.json) · [查看分类规则](PRD.md#评测用途与采样目标)

| 范围       | 字段                                           | 约束                                                                                                             |
| ---------- | ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| 归属与身份 | `tenant_id / workspace_id / set_id`            | 当前租户和工作区内确定一份评测集                                                                                 |
| 版本       | `schema_version / version / revision / status` | 清单结构 v1。集合版本、草稿修订号分别递增。状态为草稿或已冻结                                                    |
| 卡片       | `name / description / created_by / created_at` | 名称最多 48 字，描述最多 120 字，显示作者与创建时间                                                              |
| 分类       | `purposes / sampling_goal / tags`              | 至少一种用途，单选采样目标，最多 3 个自定义标签                                                                  |
| 成员       | `members[]`                                    | 至少一条。用 `case_id + case_version` 引用样本，`partition` 记录所在分组，`added_by / added_at` 记录加入人和时间 |

保存时按工作区和题源修订解析任务族及原始特征，核对可见性、修订号和移动前分组。同一 Case ID 每版只出现一次。冻结版只接受 `validation` 和 `test`。服务端还须检查同源隔离、专项完整性、人工确认、方法兼容与当前可读性。已有集合按原结构读取。课程数据的加入不改动其他集合，也不要求历史集合补填课程特征。
