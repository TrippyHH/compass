# 第 21 课学习笔记：Context Runtime 与 PromptOps

> **适用基线**：前置基线 `compass/L20-complete`（提交 `a8ae2b7`）→ 本课官方完成点 `compass/L21-complete`（提交 `e70f07e`）｜ 所属篇章：第 6 篇·Agent Context 架构选型与治理篇\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课给 Compass 装上了**“管理侧 PromptOps + 运行侧 Context Runtime”双轮引擎**——把散落在代码里的上百段系统提示词收敛为可在线维护的受管资产，靠**单文件版本 / 内部生效代次 / 整库快照**三层版本模型在任务受理时把配置钉死，每次模型调用按**租户、部门、四类任务、五阶段与当下权限**动态拼装最小充分上下文，做到**改词 60 秒热生效、在途任务不串版、数据撤权历史立即上锁**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

前 20 课把 LLM Runtime 和分布式异步 Agent Runtime 搭稳了，任务能排队、崩溃能接管、审批能暂停。但只要真正上线给企业多部门用，靠“手写拼接系统提示词”很快会在三个地方翻车：

1. **“一锅大杂烩 Prompt”既花冤枉钱又爱跑偏**：同一个“上周实付额”，运营晨会只想问个数字（经营问答），分析师要拆维度归因（数据分析），总监想挂到例会看板（看板创建），财务要出规范格式周报（经营报告）。如果把所有场景指令、全部工具说明和历史记录一股脑塞进同一坨巨型 Prompt，模型不仅每步多烧大量 Token，还经常在只问定义时乱查库，或在生成财务周报时漏掉部门要求的格式规范。
2. **改一行提示词要重新发版，甚至把在途任务“半路换剧本”**：业务要求把“未对账金额满 1 万元转经营复核”写进问答规范，或者把华东财务周报的首行改成带环比的摘要。提示词写死在代码里，改两句话就得走构建部署；可如果简单扔进数据库让程序每步都读最新版，那一个跑到一半、刚好等审批或被另一台 Worker 接管的长任务，前半步按 v1 查数、后半步突然按 v2 写报告，直接首尾矛盾，事后还查不清当时到底用了哪一版。
3. **改词改崩工具契约，撤权后历史数据还能“裸奔”**：如果后台直接放开编辑工具 JSON，有人手滑把参数类型从 `string` 改成 `number`，线上所有工具调用当场瘫痪；更危险的是，分析师昨天用有权限的账号生成了一份带“成本列”的经营报告和跨两区看板，今天调岗被撤销了“成本列”或其中一个区域的查询权限（仍保留分析 Chat 权限），结果点开历史会话、重开看板或直连旧下载链接，还是把敏感数据原封不动下走了。

### 1.2 核心术语大白话速查表

> 第一次遇到下面这些词先花 1 分钟扫一眼，后面读核心机制和代码会一路畅通。

| 术语 / 缩写                                       | 大白话解释                                                                                                                                                       | 在第 21 课里的作用                                                       |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| **Context Runtime（统一上下文运行时）**           | 每次调大模型前的“智能配餐师”，按当前身份、任务、阶段和权限实时拼出最小充分的输入包                                                                               | 取代散落的字符串拼接，确保每步只看该看、有权看、装得下的信息             |
| **PromptOps（提示词运营管理台）**                 | Web 平台管理里的“提示词代码库”，支持在线建草稿、试填变量、单文件发布、整体拍快照和一键回滚                                                                       | 改提示词不用重新发版，所有变更可预览、可并发防冲突、可审计回溯           |
| **三层版本：`vN` / `generation` / `SNNN`**        | `vN` 是单个文件第几版；`generation`（简称 `G`）是每次发布生成的完整全库清单指针；`SNNN` 是面向人的整库里程碑快照编号                                             | 既支持单改一个文件立刻生效，又保证每个任务能钉死一整套一致的清单         |
| **受理时钉死（Pin Generation）**                  | 任务进门受理时，在同一数据库事务里把当时的 `generation` 和策略指纹写进 `AgentRun` 快照                                                                           | 后续新发布或回滚只影响新任务，在途、暂停恢复、跨 Worker 接管绝不串版     |
| **四类任务与五阶段状态机**                        | 四类交付：`business_qa`（问答）、`data_analysis`（分析）、`dashboard`（看板）、`business_report`（报告）；五阶段：`identify → plan → query → analyze → generate` | 同一个问题在不同执行步骤拿到不同的提示词、工具清单与输出契约             |
| **结构化资产契约（聚合 JSON + 代码只读 Schema）** | 把 40 个场景收进 `scenes.json`、每个工具做成独立 JSON，参数结构由代码 `ToolSpec` 守护只读，后台只放开描述与示例                                                  | 解决碎片文件满天飞，同时杜绝后台误改参数结构把工具打崩                   |
| **来源血缘与读时重验（`source_refs`）**           | 给每条受管消息和产物贴上“出身证明”（连了哪个库、查了哪张表哪几列、覆盖哪些区域），每次重看或下载前按当下权限再查一遍                                             | 哪怕用户还留着 Chat 权限，底层区域或列权限一撤销，历史结果与下载立刻上锁 |
| **准备帧密封（`prepared_context`）**              | 首次拼好发给模型的输入和决策收据后，随 `AgentStep` 加密落盘                                                                                                      | Worker 崩溃接管时直接复用或重放，不重复扣费，也不因外部变化报错          |

### 1.3 整课全景图（管理侧发布与运行侧装配如何衔接）

```mermaid
flowchart TB
  Admin["平台管理员：Web PromptOps 编辑草稿"] --> Validate["服务端校验：模板变量、JSON 结构与工具只读 Schema"]
  Validate --> Release{"发布动作"}
  Release -->|"单文件发布"| NewGen["单行锁 prompt_head：写入新文件版本 vN + 新全量清单代次 G"]
  Release -->|"整体发布 / 恢复快照"| NewSnap["单行锁 prompt_head：生成新代次 G + 整库快照 SNNN"]
  NewGen --> Head["PostgreSQL 活动指针 prompt_head 切换至最新 G"]
  NewSnap --> Head

  UserQ["用户发起分析 / 定时任务投递"] --> Admit["受理事务：读取并钉死当前 G 与策略指纹到 AgentRun"]
  Head -.->|"仅新受理读取最新 G"| Admit
  Admit --> Identify["identify 阶段：识别 40 业务场景 + 四类交付意图"]
  Identify --> Assemble["每步调模型前：按部门、任务、阶段、当下权限筛选片段、工具与 Skill"]
  Assemble --> LoadExact["PromptReader 按钉死的 G 精确读取正文并校验 SHA-256"]
  LoadExact --> FitBudget["fit 预算门禁：保护必填项与活跃续接前缀，超限整轮裁剪"]
  FitBudget --> Journal["ExecutionJournal 密封准备帧 -> 派发模型 -> 写 context.assemble 观测"]
  Journal --> Delivery["generate 阶段：按已确认查询回执核验数值，落盘看板 / 报告 / CSV"]
  Delivery --> ReadCheck["历史重开 / SSE 回放 / 产物下载：统一走 allows 重验当下区域与列权限"]
```

顺着这张全景图，四步读懂整课主线：

1. **管理侧改词不碰代码，三层版本原子落库**：管理员在 Web PromptOps 里改草稿、试填变量、预览影响范围，发布时锁住唯一的 `prompt_head` 行，把不可变正文版本和完整清单代次 `G` 一次性提交进 PostgreSQL。
2. **任务进门领“版本号牌”，新旧任务天然隔离**：无论是实时聊天还是定时调度，都在受理事务里把当时的 `G` 和代码策略指纹钉死在 `AgentRun` 里；1 秒后再发布新版，老任务照旧跑完，新任务立刻生效。
3. **每步调模型像“按单配餐”，权限与预算双重把关**：`Context Runtime` 按当前部门、任务、阶段和实时权限求交集，只装该步需要的提示词、工具和 Skill，经 `PromptReader` 按钉死的 `G` 验哈希取正文，再过预算门禁与 `ExecutionJournal` 密封派发。
4. **交付物锚定真实回执，历史读取随时查门禁**：最终的看板、报告和 CSV 必须从已确认的查询回执生成并带上来源血缘 `source_refs`；事后无论重开会话、回放事件还是点下载链接，都要拿当下权限复验一遍。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：PromptOps 三层版本与原子发布引擎（在线管好每一句提示词）

1. **没它会怎样**：
   提示词散落在十几个 Python 和前端文件里，业务想调一句周报格式都要等研发发版；多人同时改同一个提示词会静默互相覆盖；整体发布一批草稿时如果第 5 个文件写错了占位符，前 4 个已经生效、第 5 个报错，线上直接裂成“半新半旧”。
2. **核心思路（大白话）**：
   把提示词当成**不可变的版本化资产库**，建在 Agent 自己的 PostgreSQL 主库（`agent/main` 的 `0016` 迁移新增 5 张 `prompt_` 表），让“管理发布”和“任务受理”共用单库事务：
   - **三层版本各司其职**：
     - `vN`（`prompt_version`）：单个文件的不可变正文版本，只插不改，回滚旧版也是新建 `v3`（正文同 `v1`），绝不覆写历史。
     - `generation`（`prompt_generation`）：每次单文件发布、整体发布或恢复快照，都会生成一个不可变的**全量路径清单**（`manifest`，记录此刻每个文件指向哪一版）与清单摘要 `manifest_digest`，供 Run 精确绑定。
     - `SNNN`（`snapshot_no`）：只在“整体发布”或“恢复整库”时颁发的里程碑快照号；单文件发布时 `snapshot_no` 为空，避免每小改一个文件就污染整库快照列表。
   - **单行锁 + 乐观锁 + 幂等回执**：所有写操作（保存草稿、导入、发布、恢复）都先走 `mutate()`，锁住只有一行的 `prompt_head(id=1)`，先查 `(actor_id, request_id)` 幂等回执（超时重试直接返回原结果，同 ID 换参数立刻拦 `409`）；文件编辑同时校验 `edit_rev` 和 `active_epoch` 双乐观锁，防止覆盖别人改动或把旧快照时代的草稿直接盖到回滚后的线上基线上。
   - **资产粒度收敛（129 份碎片 → 39 份结构化资产）**：课程在 11 月 20 日做了一次非常漂亮的收敛——把零散的 129 份 Markdown 整理为 39 份清晰资产：14 份完整工具 JSON（`tools/<tool_name>.json`）、1 份 40 场景总目录（`support/routing/scenes.json`）、6 份前端预填题集、4 份按职责归组的指令 JSON，外加 14 份核心 Markdown（四类任务系统提示词与场景模板等）。其中工具的**名称和参数 Schema 由代码 `ToolSpec` 只读守护**，后台只开放描述、参数注释与调用示例，既好找又改不坏。
   - **随包三向核对导入**：应用升级带来新版随包提示词时，以 `B`（上次导入基线 `last_import_body`）、`L`（安装包本地正文）、`O`（线上草稿或现行正文）做三向比对：只有本地改了自动建草稿，只有线上改了保留线上版，两边都改了弹出冲突让管理员选“留线上 / 用本地 / 手动合并”，**本地目录漏文件绝不删除线上资产**。
3. **拿一个真实例子走一遍（单改一个文件 + 整库快照 + 一键恢复）**：
   - 首次部署，平台管理员进「平台管理 → PromptOps」，点击「预览并导入随包文件」→「整体发布」，生成首个生效代次 `G1` 与整库快照 **`S001`**（此时 `tasks/business_report/scenes/weekly/finance.md` 与 `report.md` 均为 `v1`）。
   - 接着管理员同时编辑了 `finance.md` 和 `report.md` 各自保存草稿，但只对 `finance.md` 点了「发布此文件」：系统生成 `finance.md@v2` 与新代次 **`G2`**（`snapshot_no=None`），此时 `report.md` 仍生效 `v1`，其草稿安然保留。新受理的华东财务周报 60 秒内切到 `v2`，运营部通用周报纹丝不动。
   - 随后管理员确认 `report.md` 草稿无误，执行「整体发布」，生成 `report.md@v2`、代次 **`G3`** 与整库快照 **`S002`**。
   - 万一发现改坏了，点击恢复 **`S001`**：系统用 `S001` 的历史清单新建代次 **`G4`** 与快照 **`S003`**，正文原样读回 `v1`，既保留 `S001/S002` 全部审计记录，又让新任务秒级回滚。
4. **关键参数与出事兜底**：

| 关注点             | 当前实现规则                                                                                                                                                        | 为什么要这样兜底                                                                    |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 正文与模板变量限制 | 单文件及渲染后正文上限 `256 KiB`（超限返回 `413`）；仅支持单次字面替换 `{{name}}`，变量值须为 `1～256` 个可打印字符，不二次解析替换结果中的 `{{}}`                  | 杜绝模板注入与复杂脚本逻辑污染系统提示词；未声明变量发布前直接拦截                  |
| 工具结构只读守护   | `structured.validate_tool()` 用 `schema_structure()` 剔除参数注释后与代码 `ToolSpec` 逐字段比对；描述+示例总长 `≤ 2000` 字符，示例最多 `10` 条                      | 后台可以随时优化工具说明与示例，但绝不可能改坏参数类型、必填项或工具名              |
| 并发编辑与过期预览 | 保存草稿校验 `expected_edit_rev` + `base_epoch`；发布前预览生成 `confirmation_hash`，提交时重算比对，不一致返 `409` 并保留用户输入                                  | 防止两人覆盖彼此草稿，也防止“预览时看的是 A，点确认时线上已被别人改成 B”            |
| 整批原子性与未首发 | 整体发布里只要有任意 1 份草稿语法错、缺必填文件或校验失败，整个事务回滚返 `422`；首发前 `prompt_head.generation` 为空，拒绝单发与受管受理（`503`）                  | 绝不上线半成品清单；线上启用后拒绝静默降级读本地磁盘文件，防止配置漂移              |
| 权限与旧布局兼容   | 仅 `actor.isPlatformAdmin` 且携带 `purpose="promptops_manage"` 的 BFF 可信头放行；普通用户预填卡片走独立白名单端点 `/v1/prompt-starters`；保留 `legacy_layout.json` | 租户管理员和普通成员拿不到提示词正文或草稿；旧版 129 文件快照恢复时自动映射到新布局 |

---

### 2.2 轮子二：受理时钉死代次 + 规则驱动的多维动态装配（Context Runtime）

1. **没它会怎样**：
   任务在排队、执行、人工审批暂停或被另一台 Worker 接管期间，如果线上发布了新提示词，中途读取新版会导致同一 Run 前后规则打架；如果不同任务阶段不裁剪工具与片段，模型在“识别意图”或“最终排版”阶段还背着一堆数据库工具，容易乱调工具或超长报错。
2. **核心思路（大白话）**：
   拆成**“进门发号牌”**和**“按步配餐具”**两步：
   - **进门发号牌（`pipeline.pin`）**：在 `RuntimeStore.submit_in_transaction` 里（紧跟幂等检查与容量校验之后、写 Run 之前），即时请求和定时调度共用同一事务调 `PromptReader.pin_current(tx)` 和 `describe(tx, generation)`，把 `generation`、`policyVersion`（`context-v1`）、`policyDigest`、`manifestDigest`、`dictionaryDigest` 和 `scopeProfile` 一起写死进 `AgentRun.config_snapshot["contextRuntime"]`。**子 Agent 直接继承父 Run 的号牌和权限上界**。
   - **按步配餐具（`resolve_profile` + `prepare_input`）**：
     - **四类任务 × 五阶段状态机**：先在 `identify` 阶段把用户问题同时判出**业务场景（40 场景如 `SC-01`/`SC-29`）**和**最终交付意图（四类之一，或 `existing`/`clarify`）**；随后 `RuntimeTurn` 仅在完整工具回合结束后按已确认状态推进阶段（`plan → query → analyze → generate`）。
     - **规则与预览完全同源**：`profiles.py` 里的 `resolve_profile()` 决定运行期装什么，`enumerate_usages()` 生成 PromptOps 页面上“此文件被谁使用”的只读引用列表，两者读同一份 `assembly.json` 和代码规则，永不脱节。
     - **权限交集收窄工具与 Skill**：每步对可用工具做三道闸门过滤——① 当前授权（`analysis`、`model`、`plugins` 与真实数据连接绑定）；② 部门工具天花板（如 `assembly.json` 里财务部 `finance` 默认只开放 `todo_write` 与 `database_query`）；③ 阶段工具闸门（`identify`/`generate` 为空集，`plan` 仅开放 `todo_write`，`query`/`analyze` 放行授权工具）。接着检查 Skill 依赖：例如 `metric-check` 声明依赖 `database_query` 且需 `plugins` 权限，只要 `database_query` 被拦，Skill 自动退出并在收据中记明原因（`dependency` 或 `permission`）。
     - **精确取文 + 指标词典 + 预算门禁**：用 `PromptReader.load_exact(tx, G, paths)` 一次查出该代次对应的不可变正文并逐条验 SHA-256；按租户+工作空间从只读版本化指标词典（`COMPASS_METRIC_DICTIONARY_PATH`）匹配口径（歧义则澄清，派生指标须分子分母数据源全获授权）；最后经 `fit()` 按 UTF-8 字节上界计量，超限时从最早的可选历史整轮移除，但**只要存在活跃 `continuation_token`，立即锁死前缀绝不裁剪**。
3. **拿一个真实例子走一遍（同一份周报需求，财务部 vs 运营部）**：
   - 假设 `COMPASS_CONTEXT_SCOPE_PROFILES` 把“华东财务工作区”映射到 `finance`，把“华东运营工作区”映射到 `operations`。
   - 华东财务部发问：“把上周各渠道实付额整理成周报”。
     - **受理**：钉死当前 `G2` 与 `scopeProfile="finance"`。
     - **`identify` 阶段**：工具集为空，模型读 `support/routing/scenes.json` 判出场景 `SC-29` + 交付 `business_report`。
     - **`query` 阶段**：`resolve_profile` 装入 `base.md` → `tasks/business_report/system.md` → `tasks/business_report/scenes/weekly/finance.md`（因 `scope=finance` 精准命中财务专属槽位，而非通用 `report.md`）→ `shared/stages/query.md` → `shared/skills/metric-check.md`；工具被财务天花板收窄为 `todo_write`、`database_query`。
     - **`generate` 阶段**：工具集清空（不再查数），自动换上 `shared/stages/generate.md` 和 `shared/skills/report-outline.md`，并挂上 `DeliveryDraft` JSON Schema 输出协议，渲染变量 `period` 与 `unit` 后生成周报。
   - 同一时间运营部问完全一样的话：命中 `tasks/business_report/scenes/weekly/report.md`，不受财务工具天花板限制，可以按授权调用 `python_analysis` 做深度计算。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                           | 为什么要这样兜底                                                                  |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| 单次输入预算与帧上限 | `FRAME_BYTE_LIMIT = 192 KiB`；模型预算 `input_budget = min(max_input_tokens, context_window - max_output) - 32`；按 UTF-8 字节保守计量 | 兼容不同厂商 Tokenizer 差异，算上工具参数、结构化 Schema 与续接开销，防止超窗拒单 |
| 策略版本指纹校验     | `POLICY_DIGEST` 对规则代码、资产布局与场景固定路由属性做 SHA-256 哈希；多副本滚动升级须先部署兼容镜像，不匹配报 `503`                  | 防止旧代码副本误跑新策略快照，或新副本静默套用默认规则导致行为偏移                |
| 活跃续接前缀锁定     | `draft.continuation_token` 存在时，沿用上一步收据的 `files`/`tools` 且 `fit()` 遇到即 `break` 不裁剪；仅完整工具回合后才切阶段         | 供应商原生续接（含推理续接）严格绑定原可见前缀，半路改词或删消息会直接报错        |
| 指标歧义与派生依赖   | 词典按租户+工作空间+有效期+数据源授权先过滤，多候选有实质差异返 `ambiguous` 澄清；派生指标缺任一分子/分母授权则不采纳                  | 宁可先追问一句，绝不拿“猜出来的口径”或无权数据源算出错误经营数字                  |
| 必填项超限与缺预算   | 必填系统指令、指标数据或当前问题本身超限时抛 `ContextLimit`；模型缺少上下限配置时抛 `503 model_budget_unavailable`                     | 明确拒绝并保留会话，绝不静默删掉系统规则或当前用户问题去“凑长度”                  |

---

### 2.3 轮子三：逻辑 Step 密封恢复 + 读时来源重验（接管不重跑、撤权即锁死）

1. **没它会怎样**：
   如果 Context Runtime 在 `ExecutionJournal` 外面另起炉灶，Worker 崩溃接管后重新拼装一次输入，可能因为外界数据变了触发 `workflow_replay_mismatch` 卡死，或者把已经算完的步骤再调一次大模型白花钱；而如果只在进门查一次权限，员工数据权限被撤后，旧会话、SSE 缓存和下载 URL 就会变成数据泄露后门。
2. **核心思路（大白话）**：
   坚持两条硬规矩——**“过程封进黑匣子，每次开门查当下门禁”**：
   - **统一汇入 `ExecutionJournal` 密封恢复**：主模型调用不走旁路，统一从 `AgentExecutor._invoke_model` 进入 `model_step.call_model`，把 `build`、`receive`、`revalidate` 三个回调交给 `ExecutionJournal.call`。
     - 首次准备该逻辑 Step（`{path}/model:{step.id}`）时，在准备事务里跑 `build()`，将装配好的 `input`、续接信息和 `receipt` 密封存入 `agent_step.prepared_context`（`BYTEA`）。
     - 跨副本接管或恢复时，若该 Step 已有已接受的结果，直接重放回执（**外部模型调用次数增量为 0**）；若已准备尚未派发，打开密封帧继续派发；**两种情况在放行前都强制先跑 `revalidate()`**，实时重查当下功能权限、个人 MCP / 工作流绑定版本和数据连接版本。
   - **服务端投影取血缘 + 全读路径统一 `allows()`**：
     - 零售受控数据库查询经由 `data_connections/retail_access_refs.py`，在**同一条 SQL 的同一快照**里由服务端投影算出实际碰过的基表、列和租户/区域键（绝不信任模型参数或查询自报范围），连同连接 ID 与版本一起写入 `agent_message.source_refs`（`JSONB`）及产物 `agent_artifact.scope`。
     - 通用 MCP 或无法枚举覆盖范围的任意 SQL 统一标为 `transient`（一次性来源），绑定当前执行 `epoch`，一旦执行结束或跨 `epoch` 接管即失效，**禁止导出为可长期重开的受管产物**。
     - 历史会话读取、公开进度、SSE 事件回放、看板重开、报告与 CSV 下载，全部走同一个 `source_access.allows()`：先查连接版本，再用原只读角色实时调 PostgreSQL 里的 `sec.allowed(tenant_id, region_id)` 核对每个区域键、调 `has_column_privilege(..., 'SELECT')` 核对每个基表列。**只要其中任意一项失权，整份派生结果立刻收窄受限**。
3. **拿一个真实例子走一遍（保留 Chat 权限，仅撤销成本列权限）**：
   - 受限分析账号拥有“销售列 + 成本列”查询权限，生成了一份用两列算毛利的经营报告和一张只用销售列的渠道看板，均正常展示、可下载。
   - 管理员在零售库里**只撤销该只读角色对成本列的 `SELECT` 权限**，Chat 权限、工作空间成员身份、数据连接 ID 全都不动。
   - 用户刷新历史会话或拿着旧下载 URL 直接请求报告：BFF 和 Agent 经 `allows()` 实时调 `has_column_privilege` 发现成本列失权，历史正文、SSE 重放立刻脱敏提示受限，下载接口返回 `403`；而只引用销售列的看板依然能丝滑打开。
   - 当管理员重新授予成本列 `SELECT` 权限后，用户再次点下载，同一份历史报告原样可读，文件 SHA-256 与最初一模一样。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                  | 为什么要这样兜底                                                             |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `source_refs` 容量   | 常规任务单条消息最多保留 `64` 条来源凭据，超出自动退化为 `transient`                                                          | 避免超大跨表查询把 JSONB 撑爆；宁可退化为一次性来源也不丢失安全边界          |
| `transient` 生命周期 | 绑定当前存活执行 `epoch`；同 `epoch` 内因调度让出重放可放行，一旦暂停/崩溃换新 `epoch` 或事后回看即失效                       | 既不误杀正常长任务的分片推进，又确保无法证明细粒度权限的数据不被长期留存转发 |
| 鉴权故障处理         | `_verified_read()` 遇数据库网络/超时故障重试 `1` 次（间隔 `0.15 秒`），仍失败抛 `503 source_authorization_unavailable`        | 故障时“默认关门”（fail-closed），绝不把鉴权服务超时错当成“已授权”放行数据    |
| 公开流防明文泄露     | 受管结果在 Outbox / Redis 只传安全元数据与引用，SSE 推送与快照读取实时投影复核；旧版无 `source_refs` 历史不直接当受管事实续用 | 防止已撤权数据藏在 Redis 事件队列或旧历史问答里绕过门禁重放出来              |
| 旧 Run 平滑兼容      | 通过 `config_snapshot` 是否含 `contextRuntime` 区分新旧 Run；旧 Run 走兼容重放路径，不强行伪造版本或来源                      | 保障升级过程零中断，老会话历史可追溯、在途旧任务平滑排空                     |

---

### 2.4 轮子四：事实锚定交付物 + 零正文泄露可观测（产物可复核、装配可追查）

1. **没它会怎样**：
   模型写报告时容易出现“查出来两区合 200 元，摘要张口写成 300 元”的数值幻觉，或者把数据库表名塞进图表引用导致前端看板白屏；而一旦线上出现“同一题两次回答格式不一样”，如果没有装配级 Trace，排查人员根本不知道当时用了哪版提示词、为什么某个工具没出现——可如果直接把全部 Prompt 和查询明细打进外部观测系统，又会造成严重的企业数据泄露。
2. **核心思路（大白话）**：
   **“模型只出结构与引用，宿主拿真回执落盘；观测只记决策账本，业务正文绝不裸奔”**：
   - **事实锚定四类交付（`delivery.py`）**：
     - `business_qa` 直接交付文字；`data_analysis`、`dashboard`、`business_report` 在 `generate` 阶段统一传入 `DeliveryDraft` JSON Schema 契约（含 `title`、`summary`、`body`、`scope`、`views`），同时强制 `thinking=False`——课程真实联调发现，如果不关推理模式，模型可能把 `2048` 输出 Token 全烧在思考链上导致 JSON 正文为空！
     - 模型只能从宿主提供的 `accepted_views(state)` 里挑选真实的查询 `factRef`（`resultId`）和无歧义列名。宿主 `complete_delivery()` 亲自去已接受的查询回执里取行数据、核对摘要中的数字是否能被回执支撑，再产出对应产物：CSV（做公式注入转义）、`DashboardDocumentV1`（白名单 `metric`/`table`/`bar`/`line` 组件，禁脚本与任意 HTML）、`text/markdown` 报告（摘要与正文同源、下载与预览共用同一 SHA-256）。
     - 产物 ID 按 `uuid5(run, node_key + delivery_slot)` 确定性生成，和终态答复、Outbox 在**同一个完成事务**里落库；如果模型提交的 JSON 没过校验，宿主返回结构化错误位置允许在预算内修正一次。
   - **安全装配观测（`model_step.observe`）**：
     - 复用第 14/19 课搭好的 OTel → Langfuse 管道，在每次模型步骤下挂一个 `context.assemble` Span，记录 `generation`、`policyVersion`、`task`/`stage`/`scene_id`、`prompts_used`（去重后的 `path@vN`）、`skills_selected`、`tools_selected`、`capabilities_excluded`（含原因码）及预算压缩前后字节。
     - 单 Span 超过 16 条明细事件时，自动拆出子 Span `context.decisions` 分批挂接，避免被 OTLP 事件上限截断。
     - 严格遵守隐私白名单，**不导出提示词正文、SQL、业务行值、模板变量值和模型问答正文**；且 OTLP 断网或 Langfuse 挂掉时仅丢弃遥测，绝不影响用户正常拿到答案。
3. **拿一个真实例子走一遍（POS 首报周报生成 + Langfuse 追查）**：
   - 用户在分析页点击“生成 POS 首报经营报告”，`query` 阶段调用 `database_query` 查出 7 天 19 条记录、合计 `14,108.89` 元（回执 ID 为 `resultId`）。
   - 进入 `generate` 阶段，模型按 `DeliveryDraft` 输出结构化草稿引用该 `resultId`；若模型手滑把合计写成 `15,000` 元，宿主数值核对立刻抛 `ValueError("measurement")` 拦截并触发一次格式修正；校验通过后，终态事务一次性保存 `report.md` 产物和会话摘要。
   - 运维打开 Langfuse 查该 Trace，点开 `context.assemble → Metadata`，立刻看到查询阶段装了哪些 `@v1` 提示词与 `metric-check`、生成阶段换成了 `report-outline`，所有业务正文与金额字段在遥测里全部为空。
4. **关键参数与出事兜底**：

| 关注点             | 当前实现规则                                                                                                                                  | 为什么要这样兜底                                                             |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| 产物类型与大小上限 | `agent_artifact` 白名单扩至 `image/png`、`text/csv`、`application/json`、`text/markdown`；单份新增文档/CSV 上限 `512 KiB`（Run 合计 `2 MiB`） | 前后端 BFF 与 Agent 上限严格对齐；超限提示用户缩范围，**严禁截断后谎称完整** |
| 产物原子提交与幂等 | 确定性 `uuid5` 产物 ID，与终态消息、Outbox 同事务提交；写产物前崩溃可从已密封模型结果直接补写，同 ID 同摘要复用、异摘要报错                   | 彻底杜绝“任务已显示完成但下载链接 404”或崩溃重试生成两份重复报告             |
| 结构化交付容错     | `generate` 阶段强制关闭 `thinking`；Schema 或数值/列引用校验失败，返回精简错误字段允许重试修正一次；最终仍失败保留安全说明与重试入口          | 避免推理耗光输出预算，也不让模型编造的数字溜进正式周报和看板                 |
| 观测降级与事件分批 | 超过 `16` 条装配事件自动拆 `context.decisions` 子 Span；OTel 导出异常静默降级                                                                 | 既完整保留每条选材/排除原因，又确保观测平台抖动绝不拖垮主分析链路            |

---

## 3. 代码导览（不用啃全仓，只看这 6 组文件）

从 `compass/L20-complete`（`a8ae2b7`）到 `compass/L21-complete`（`e70f07e`），仓库一共变动了 **487 个文件**（含派生升级 SQL、OpenAPI 契约、前端 PromptOps 页面、39 份随包提示词资产及大量单测），但**真正扛起第 21 课架构骨架的只有下面 6 组核心文件**：

### 3.1 核心文件地图

| 对应概念             | 文件路径                                                                                                                                                                                                                                                 | 核心类 / 函数                                                                     | 一句话说清它干嘛                                                              |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| 数据模型与 0016 迁移 | [0016_prompt_context.py](../../../apps/agent/migrations/versions/0016_prompt_context.py)、[entities.py](../../../apps/agent/src/compass_agent/promptops/entities.py)                                                                                     | 5 张 `prompt_*` 表、`prepared_context`、`source_refs`                             | 落库提示词文件、不可变版本、清单代次、单行活动指针、命令回执及运行侧增量列    |
| 管理侧原子发布引擎   | [service.py](../../../apps/agent/src/compass_agent/promptops/service.py)、[template.py](../../../apps/agent/src/compass_agent/promptops/template.py)                                                                                                     | `mutate`、`save_draft`、`import_rows`、`release_plan`、`commit_release`、`render` | 单行锁串行提交、双乐观锁防覆盖、三向合并导入、单发/整库/恢复事务与模板渲染    |
| 不可变读取与工具守护 | [reader.py](../../../apps/agent/src/compass_agent/promptops/reader.py)、[structured.py](../../../apps/agent/src/compass_agent/promptops/structured.py)                                                                                                   | `PromptReader.pin_current/describe/load_exact`、`validate_tool`                   | 按钉死的 `G` 精确读取正文并验 SHA-256、兼容旧布局，锁死工具代码 Schema 契约   |
| 规则引擎与装配流水线 | [profiles.py](../../../apps/agent/src/compass_agent/context_runtime/profiles.py)、[pipeline.py](../../../apps/agent/src/compass_agent/context_runtime/pipeline.py)、[assembly.json](../../../apps/agent/src/compass_agent/context_runtime/assembly.json) | `resolve_profile`、`enumerate_usages`、`pin`、`prepare_input`、`fit`              | 静态引用与运行装配同源、按范围/任务/场景/阶段/权限求交集、预算裁剪与续接锁定  |
| 逻辑 Step 密封与观测 | [model_step.py](../../../apps/agent/src/compass_agent/context_runtime/model_step.py)                                                                                                                                                                     | `call_model`、`observe`、`model_limits`                                           | 把主模型调用统一接入 `ExecutionJournal` 密封恢复，派发/回放双查权限并写 Trace |
| 来源重验与事实交付   | [source_access.py](../../../apps/agent/src/compass_agent/context_runtime/source_access.py)、[delivery.py](../../../apps/agent/src/compass_agent/context_runtime/delivery.py)                                                                             | `allows`、`record_sources_locked`、`complete_delivery`、`accepted_views`          | 读时实时核验区域与列权限、拦截 `transient` 越界、按真实查询回执生成交付产物   |

> 前端管理台与 BFF 入口集中在 [apps/web/src/features/promptops/](../../../apps/web/src/features/promptops/page.tsx) 与 `apps/web/src/server/http/promptops-handler.ts`，职责很纯粹：平台管理员鉴权 + 同源/CSRF 校验 + 转发 Agent `/v1/promptops/*` 并做契约校验。

### 3.2 最值得看懂的两段核心逻辑

**片段 1：为什么管理写操作不怕并发冲突与超时重试？（`promptops/service.py` 第 223～244 行原文）**

```python
def mutate(tx: Session, actor: UUID, name: str, data, apply: Callable):
    pointer = head(tx, lock=True)
    value = catalog.canonical_hash([name, data.model_dump(mode="json")])
    old = tx.get(PromptCommand, (actor, data.request_id))
    if old:
        if old.input_hash != value:
            raise conflict("该请求标识已用于其他操作。")
        return old.receipt
    result = dto.PromptReceipt.model_validate(apply(tx, pointer, actor, data)).model_dump(
        mode="json"
    )
    tx.add(
        PromptCommand(
            actor_id=actor,
            request_id=data.request_id,
            action=name,
            input_hash=value,
            receipt=result,
        )
    )
    tx.flush()
    return result
```

大白话拆解这 22 行代码的精髓：

- **第 224 行 `head(tx, lock=True)`**：给全局只有一行的 `prompt_head(id=1)` 加上 `SELECT ... FOR UPDATE` 行锁，把“低频的管理提交”在提交瞬间串行化，彻底消灭“刚预览完整体发布，别人插空新建了草稿”的幻读问题；而预览、差异计算、网络等待全在锁外，完全不卡日常编辑。
- **第 225～230 行幂等防重放**：拿 `(actor_id, request_id)` 查历史命令回执——如果管理员点发布后遇到网络超时重试，且参数哈希完全一致，直接把上次成功回执吐回去，不会发布两遍；如果有人复用同一个 `request_id` 却偷偷换了发布说明或目标路径，立刻返 `409` 拒绝。
- **第 234～243 行同事务写回执**：真正改动（保存草稿/发布/恢复）和命令回执在同一事务提交，要么全成功留证，要么全回滚不留脏记录。

**片段 2：工具与 Skill 怎样做到“多层收窄、依赖联动”？（`compass/L21-complete` `context_runtime/profiles.py` 第 179～209 行精简展示）**

```python
def resolve_profile(scope, task, scene, phase, *, available, plugins, enabled=True, ...):
    stage_tools = {
        "identify": frozenset(),
        "plan": frozenset({"todo_write"}),
        "query": None,
        "analyze": None,
        "generate": frozenset(),
    }[phase]
    ceiling = ASSEMBLY["scopeProfiles"][scope].get("toolCeiling")
    scope_tools = set(ceiling["base"]) if ceiling else set()
    allowed, excluded = [], []
    for name in available:
        if not enabled or (name.startswith("mcp_") and not plugins):
            excluded.append((name, "permission"))
        elif ceiling and name not in scope_tools:
            excluded.append((name, "scope"))
        elif stage_tools is not None and name not in stage_tools:
            excluded.append((name, "stage"))
        else:
            allowed.append(name)
    paths = [BASE]
    if phase != "identify":
        paths.append(f"tasks/{task}/system.md")
        scene_path = SCOPED_SCENE_FILES.get((task, scene, scope), SCENE_FILES.get((task, scene)))
        if scene_path:
            paths.append(scene_path)
    paths.append(f"shared/stages/{phase}.md")
    skills = []
    for skill in SKILLS:
        if phase not in skill.phases or task not in skill.tasks:
            continue
        if not plugins or not skill.tools.issubset(allowed):
            excluded.append((skill.key, "dependency" if plugins else "permission"))
            continue
        paths.append(skill.path)
        skills.append(skill.key)
    return Profile(tuple(paths), tuple(allowed), tuple(skills), tuple(excluded))
```

看懂这段就抓住了 Context Runtime 的灵魂：

- **三道闸门层层收窄**：每个工具依次过“权限闸门 → 部门天花板闸门 → 阶段闸门”，被踢掉的工具不是默默消失，而是带着明确原因码（`permission`/`scope`/`stage`）进 `excluded`，直接透给 Langfuse 方便排查。
- **专属槽位精准覆盖**：`SCOPED_SCENE_FILES.get((task, scene, scope), SCENE_FILES.get((task, scene)))` 一行实现“财务部走专属 `finance.md`，其他部门自然回落通用 `report.md`”，无需写一堆 `if/else`。
- **Skill 严格跟随依赖联动**：`skill.tools.issubset(allowed)` 保证只要 `database_query` 因没权限或当前阶段被关掉，依赖它的 `metric-check` Skill 会同步退场，绝不会出现“提示词还在教模型查数，手里却没有查询工具”的精分现场。

---

## 4. 朴素做法 vs 本课企业级设计（最值得学的 4 个硬核取舍）

> 本课已完整合入当前工作区基线（`compass/L21-complete` 已作为后续第 22～25 课的共同底座）。对照设计评审记录（`design_review.md`）与资产粒度修订（`ASSET_MODEL_UPDATE.md`），下面这 **4 个工程取舍** 是区分“Demo 级 Prompt 管理”与“企业级 Context Runtime”的分水岭：

### 取舍 1（版本一致性）：运行中读“当前最新版” vs 受理时钉死不可变代次 `G`

- **朴素做法**：把提示词存在数据库或配置中心，每次调模型时 `SELECT body FROM prompts WHERE active = true`，或者直接读内存缓存里的最新正文。
- **Compass 企业级设计**：拆分 `vN`（单文件不可变正文）、`generation`（全库不可变清单）、`SNNN`（整库快照）三层概念；Run 受理事务内单次调用 `pin()` 把 `generation` 和 `policyDigest` 写死在 `AgentRun.config_snapshot`，消费者、子 Agent、暂停恢复与跨副本接管永远只按那个 `G` 去读正文；新发布或回滚只切换 `prompt_head`，让新受理的即时和定时任务在 60 秒内命中新版。
- **什么场景会踩坑**：一个分析任务刚做完 `query`、正在等人工审批或刚好触发 Worker 崩溃接管，此时管理员发布了新版格式规则——朴素做法会让前半段和后半段用两套剧本，甚至回滚后复盘都查不出当年线上跑的是哪一版正文。

### 取舍 2（资产边界）：129 份零散 Markdown 全放开 vs 39 份结构化聚合资产 + 工具 Schema 代码只读守护

- **朴素做法**：把每个场景、每个工具描述和每条示例都拆成零散文件，文件树动辄上百个节点；或者干脆把工具完整 JSON 扔进后台随便改，认为“都是提示词，让运营自己调”。
- **Compass 企业级设计**：在 11 月 20 日资产粒度修订中，果断将 129 份碎片收敛为 39 份清晰资产（40 个场景聚合成 1 份 `scenes.json`，14 个工具各自成为完整 `tools/<name>.json`）；更重要的是划清**代码契约 vs 可运营文案**的红线——工具名、参数名、类型、必填项、结构约束由代码 `ToolSpec` 绝对守护，`structured.validate_tool()` 在保存和发布前剥离注释做全量结构比对（还专门测试了“业务参数本身就叫 `description`”的边界，绝不误删真实字段），后台只开放描述、参数说明和受 Schema 校验的调用示例。同时保留 `legacy_layout.json` 桥接旧清单，老快照照样可恢复、老 Run 照样可重读。
- **什么场景会踩坑**：文件碎成一地时，管理员改个场景识别示例要翻半天目录；而一旦允许后台随意改工具参数 Schema，一个拼写错误就会让线上所有模型发出的工具调用全部触发参数校验失败，直接引发 P0 事故。

### 取舍 3（安全与权限）：只守分析 Chat 入口 vs 来源血缘继承 + 读时细粒度（行/列级）重验

- **朴素做法**：用户登录进工作空间有分析权限，就能无限查看自己历史会话里以前生成的文字、图表、看板和下载链接；最多只在取数时查一次有没有绑定数据源。
- **Compass 企业级设计**：这是设计评审时的 **P0 核心修补**——受控零售查询通过 `retail_access_refs.py` 在**同一条 SQL 的同一快照**内由服务端投影算出实际碰过的基表、列和区域键（绝不采信模型自报范围），连同连接版本记入 `source_refs` 与产物 `scope`；之后无论历史回看、SSE 回放、看板重开还是报告下载，全过同一道 `allows()`，实时拿原只读角色调数据库 `sec.allowed()` 与 `has_column_privilege()` 重验；无法核验细粒度范围的通用 MCP 标为 `transient`，跨 `epoch` 失效且禁导出长期产物。
- **什么场景会踩坑**：销售主管调离华南区、或财务实习生被收回“成本列”查询权，但账号仍在同一工作空间且保留分析 Chat 权限——朴素方案下，他翻开昨天的历史记录或转发旧下载链接，照样把已经无权查看的敏感数据全部带走。

### 取舍 4（恢复与稳定性）：装配走旁路 + 随意截断历史 vs 统一汇入 Journal 密封帧 + 锁定活跃续接前缀

- **朴素做法**：每次进模型前现场重新拼一遍 Prompt，发现超长了就顺手从头删掉几条旧消息；如果中途失败重试，重新拼一次再发。
- **Compass 企业级设计**：这也是设计评审的 **P0/P1 关键闭环**——所有受管模型步骤统一经 `model_step.call_model` 接入第 20 课建好的 `ExecutionJournal.call`，首次准备把请求帧与收据密封进 `agent_step.prepared_context`，接管重放已接受步骤时物理模型调用增量为 0；并且当模型处于原生 `continuation_token` 工具续接回合内时，严格锁定原系统提示词和可见消息前缀、禁止切阶段、禁止 `fit()` 静默删消息，等整批工具回执收齐后再切下一阶段开新帧。
- **什么场景会踩坑**：半路改系统提示词或静默砍掉前缀消息，会导致供应商原生续接校验立刻报错失败；而装配不进 Journal 密封，Worker 重启后就会重复调模型烧钱、甚至在终态提交前崩溃导致写出两份重复报告。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 光看概念容易过目即忘，亲手跑一次单测、再故意拆掉一把锁看看系统怎么暴露漏洞，印象立刻深刻十倍。

### 实验 1：一键验证 PromptOps 版本事务、工具守护与上下文装配交付（约 1 分钟）

在 Compass 根目录执行（Windows PowerShell 务必加上 `$env:PYTHONUTF8 = "1"`）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_promptops.py apps/agent/tests/test_prompt_assets.py apps/agent/tests/test_context_deliveries.py apps/agent/tests/test_context_semantics.py -q
```

你会看到 **41 项测试全部通过**（当前本机实测 `41 passed in 22.08s`），覆盖了本课四大核心机制：

- **`test_promptops.py`（4 项）**：未首发拒单发（`baseline_unavailable`）、单文件发布不抢快照号、整库发布 `S002` 与恢复 `S001 → S003`、模板 `{{period}}` 单次字面替换防二次解释、乐观锁 `409`、`request_id` 幂等重放与参数篡改拦 `409`、非法草稿整批原子回滚、权限 `403/401` 与导入三向冲突；
- **`test_prompt_assets.py`（15 项）**：工具描述与示例热生效、9 类工具 Schema 篡改全被服务端 `422` 拒绝（含名为 `description` 的真实业务字段校验）、40 场景聚合发布、旧 129 碎片布局向新 39 资产的幂等升级与旧快照恢复；
- **`test_context_deliveries.py`（19 项）**：模型报告里把 200 元编成 300 元立刻被拦截、非法列名/回执拒绝、`transient` 跨 `epoch` 失效与同 `epoch` 回放放行、失权原因脱敏投影；
- **`test_context_semantics.py`（3 项）**：指标词典按范围/单位/粒度歧义识别与派生指标授权依赖闭包、预算整轮裁剪与活跃 `continuation_token` 前缀保护。

> **如果你已经启动了完整本地环境（PostgreSQL + Redis + Web/Agent + Langfuse）**，还可以顺手做一次 3 分钟页面实操：登录 `http://127.0.0.1:8100/platform/promptops` 完成首次「预览并导入随包文件」与「整体发布」生成 `S001`，然后参照 [lesson-21-context-runtime.md](../../../docs/lesson-21-context-runtime.md) 在分析页跑通第二题（修改 `tasks/business_qa/system.md` 加上“未对账满 10,000 元转经营复核”规则并单发），再打开 Langfuse 查看 `context.assemble` Span 里 `prompts_used` 的版本号变化。

### 实验 2：故障注入小实验——拆掉草稿保存的“双乐观锁”，并发改词会怎样？（约 3 分钟）

1. **改哪里**：打开 [service.py](../../../apps/agent/src/compass_agent/promptops/service.py) 第 276～279 行（`save_draft` 函数里），把检查 `expected_edit_rev` 和 `base_epoch` 的 4 行保护临时注释掉：
   ```python
   # if (row.edit_rev if row else 0) != data.expected_edit_rev or (
   #     row.active_epoch if row else 0
   # ) != data.base_epoch:
   #     raise conflict("文件已变化，请重新打开并核对草稿与生效版本。")
   ```
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_promptops.py -q
   ```
3. **观察现象**：`test_optimistic_save_isolated_file_publication_and_atomic_invalid_draft` 立刻报错失败——测试里模拟了另一位管理员拿着过期的 `expected_edit_rev` 保存草稿，本来服务端必须返回 `409` 让其核对差异，拆掉锁后竟然返回 `200` 把前一位管理员刚刚写好的财务周报草稿静默覆盖掉了！你还能顺带体会为什么必须同时校验 `base_epoch`：如果线上刚从 `S002` 回滚回 `S001`，版本号回到了 `v1`，单看版本号会误以为“基线没变”，必须靠递增的 `active_epoch` 才能抓出过期草稿。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/promptops/service.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

面试官或同事问你“企业级 Agent 怎么做提示词治理和动态上下文装配”，照着这四步讲最稳：

1. **痛点**：企业分析 Agent 上线后很快会撞上三堵墙——一是所有场景共用一坨大 Prompt 既贵又容易跑偏；二是改词需要发版，而简单放数据库实时读又会让在途长任务半路串版；三是后台随意改工具声明容易改坏参数契约，且底层数据撤权后历史报告和看板容易泄密。
2. **双轮架构方案**：我在 Compass 里做了 **PromptOps + Context Runtime** 两套协同体系——① **PromptOps** 把散落的提示词收敛为 39 份结构化受管资产放进 Agent 主库，用 `vN`（单文件不可变版本）、`generation`（全库不可变清单）、`SNNN`（整库里程碑快照）三层版本模型，靠单行锁、双乐观锁和幂等命令表实现安全热发布与一键回滚；② **Context Runtime** 在 Run 受理事务里钉死当时的 `generation` 与代码策略指纹，每次模型调用按**部门范围 × 四类任务 × 业务场景 × 五阶段 × 实时权限**求交集装配提示词、工具和 Skill，再过 UTF-8 预算门禁和 `ExecutionJournal` 密封派发，最终由宿主按已确认查询回执锚定生成看板、报告或 CSV，并在 OTel/Langfuse 里记录不含业务正文的 `context.assemble` 决策账本。
3. **四个关键防坑点**：① 活跃工具续接回合内锁死前缀和工具列表，绝不半路切阶段或裁剪前缀；② 后台改工具 JSON 只开放描述、参数注释和调用示例，代码 `ToolSpec` 强校验守住参数 Schema 红线；③ 受控查询在同快照内提取服务端真实覆盖的表、列和区域键写入 `source_refs`，历史、SSE 和产物下载统一走 `allows()` 实时重验行/列权限，无法核验的外部结果标为 `transient` 跨 `epoch` 失效；④ `generate` 阶段做结构化交付时关闭推理模式并核验摘要数字，防思考链吃光输出预算和数值幻觉。
4. **验证与边界**：本课的 41 项核心单元测试（含 PromptOps 并发/幂等/原子发布、9 类工具篡改拦截、指标歧义与预算裁剪、事实锚定与 `transient` 撤权）已在当前本机全部实跑通过；课程验收文档还记录了 PG17 并发/迁移 33/33、80/80 上下文组合矩阵、20/20 业务回归与真实 DeepSeek Flash + Langfuse 端到端联验。**边界同样明确**：本地单元测试使用的是 SQLite 内存库与可控模型夹具，真实多副本热更新延迟、PostgreSQL 零售库 RLS 撤权及 Langfuse 真实 Trace 展示，仍需在拉起完整本地集群后亲手走一遍验收。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                   | 一两句大白话答法                                                                                                                                                                                                                   |
| ------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **为什么要分 `vN`、`generation`、`SNNN` 三套版本，直接一套版本号不行吗？**     | 它们服务三个不同角色：`vN` 让管理员看单个文件改过几次；`generation` 让每个 Run 受理时钉死此刻全库几十个文件的精确组合；`SNNN` 是给人的整库里程碑，平时单发一个文件不刷快照号，整库上线或回滚时一目了然。                           |
| **管理员发布新版提示词后，正在跑的长任务和定时任务到底用哪版？**               | 以“受理事务读到 `prompt_head` 的那一刻”为界：已经受理排队、运行中、暂停审批或被别的 Worker 接管的任务永远用它进门时钉死的旧 `generation`；发布提交后新受理的即时提问和定时触发，60 秒内直接用新版。                                |
| **为什么不让管理员在 PromptOps 里直接改工具的参数 Schema？**                   | 因为参数名、类型、必填项是后端执行器和权限校验的代码契约，改错一个字段线上工具调用就全挂了。我们把“怎么向模型解释（描述、参数注释、示例）”开放给运营热调，把“参数长什么样”锁死在代码 `ToolSpec` 里做强校验。                       |
| **用户还留着分析 Chat 权限，只被撤了某张表的某列权限，旧报告和看板会泄密吗？** | 不会。受控查询时服务端把真实碰过的表、列和区域键写进消息 `source_refs` 和产物 `scope`，之后看历史、回放 SSE、重开看板、直连下载链接全走 `allows()` 实时重查数据库 `sec.allowed()` 与 `has_column_privilege()`，失权立刻 403 拦截。 |
| **模板里为什么只支持 `{{name}}` 简单替换，不直接上 Jinja2 写 `if/for`？**      | 系统提示词是最高信任边界，允许写脚本表达式极易引发模板注入或不可预测的分支爆炸。后端只做单次字面替换、不二次解析变量里的花括号，条件分支和组合逻辑统一由版本化的 Python 代码策略（`profiles.py`）管理并做发布前校验。              |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 30 秒说清 PromptOps 的三层版本（`vN` / `generation` / `SNNN`），以及为什么 Run 受理时必须钉死 `generation` 而不是运行中实时读最新指针。
- [ ] 我明白 Context Runtime 是怎么按“部门范围 × 四类任务 × 业务场景 × 五阶段 × 实时权限”动态组装提示词、工具和 Skill，以及为什么工具一被关、依赖它的 Skill 必须同步退场。
- [ ] 我明白为什么工具资产要做成“描述和示例可在线热改、参数 Schema 由代码只读守护”，以及为什么单行锁 + 双乐观锁（`edit_rev` + `active_epoch`）+ `request_id` 幂等回执缺一不可。
- [ ] 我能讲清来源血缘 `source_refs` 与读时重验 `allows()` 是怎么挡住“保留 Chat 权限但撤销区域/列权限后偷看旧产物”的，以及为什么无法核验的外部返回要标为 `transient`。
- [ ] 我明白为什么主模型装配必须汇入 `ExecutionJournal` 密封恢复，且活跃 `continuation_token` 期间绝不能切换系统提示词或静默裁剪前缀。

**当前已验证与待在真实环境亲手补齐的体验（心里有数）**：

- **已在本机实跑验证**：`test_promptops.py`、`test_prompt_assets.py`、`test_context_deliveries.py`、`test_context_semantics.py` 共 **41 项**单元测试全部通过（SQLite 内存库与可控夹具环境）。
- **课程参考验收记录已覆盖（待你自己拉起完整环境亲手体验）**：在启动 PostgreSQL 17 + Redis + Web/Agent + Langfuse 后，亲手在 `http://127.0.0.1:8100/platform/promptops` 完成首次随包导入与 `S001` 整体发布，按 [docs/lesson-21-context-runtime.md](../../../docs/lesson-21-context-runtime.md) 跑通两张课堂卡片（换部门查“销售额”与单发改词触发“14,108.89 元转经营复核处置单”），并在 Langfuse 的 `context.assemble` Span 中亲眼核对 `prompts_used` 版本号变化与正文脱敏效果。
