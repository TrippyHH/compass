# 第 16 课学习笔记：受控自主执行（Plan-and-Execute）

> **适用基线**：前置基线 `compass/L15-complete`（提交 `09c7537`）→ 本课官方完成点 `compass/L16-complete`（提交 `b6421d0`，52 个文件变更，+6,788 / -232 行）｜ 同时标注当前工作区 `practice/L25` 通用化重构后的对应落点\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课在第 15 课的同一个 ReAct 循环里装上了**四道安全阀**——用 `todo_write` 把规划和执行收进同一循环、用独立 `Verifier` 对查数和结论双层对账、用 `AutonomyBudget` + `StopPolicy` + `RunControl` 管住步数/工具/Token/费用/超时与空转、用 AST 白名单管住只读 SQL 探查，让 Agent **既能自主拆步和重规划，又绝不会跑偏、瞎编或烧穿账单**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

第 15 课我们跑通了单进程 ReAct 循环和真实只读查询，简单问题能一步到位；但一旦进入**多步骤经营诊断**和**开放式查数**，裸奔的 `while` 循环马上会在三个地方翻车：

1. **多步分析走丢、跳步甚至瞎编数字**：老板问“比较两周渠道实付金额，找到变化最大的渠道，再查该渠道商品贡献并核对前三名”。纯 ReAct 靠模型边想边走，经常还没查完渠道就急着猜一个渠道名去查商品；或者数据库某一周压根缺数，模型把“缺数”当成“金额为 0 元”一本正经地写出对比结论；甚至直接拿前几行预览数据随口编一个“第一名”。
2. **模型死循环、底层重试偷偷烧穿账单**：只写一句 `max_steps = 20` 根本兜不住线上风险。如果工具连着报错，模型可能反复换着花样微调计划文案假装在推进，白烧 20 轮 Token；如果底层模型接口限流触发了自动重试，或者超时断流没返回 `usage`，只靠事后统计 `usage` 的做法就会把消耗记成 0，导致重试一路突破 Token 和费用红线；到点超时时如果没等清理回执就硬切，还可能把僵尸 SQL 或在途模型请求留在后台。
3. **放开临时 SQL 查数极易越权或拖垮数据库**：业务方常常顺嘴问“库里有哪些表”“帮我按门店汇总一下”。如果只靠正则拦一下 `DROP` / `DELETE` 就直接执行模型写的 SQL，攻击者或模型一句 `WITH d AS (DELETE FROM ... RETURNING *) SELECT * FROM d`（写 CTE）或者 `SELECT ... INTO` 就能绕过检查；就算真是只读查询，漏写 `LIMIT` 把几十万行一口气拉进 Agent 内存，进程当场 OOM（内存溢出）。

### 1.2 核心术语大白话速查表

> 下面这些词在技术方案和源码里会反复出现，先花 1 分钟看懂大白话意思，后面读机制和代码就毫不费力。

| 术语 / 缩写                           | 大白话解释                                                                                                                  | 在第 16 课里的作用                                                    |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| **Todo 驱动 Plan-and-Execute**        | 不把“规划师”拆成死板的独立阶段，而是给同一个 ReAct 模型发一个 `todo_write` 工具，让它自己决定直接查、先列清单还是中途补清单 | 简单题零额外开销，复杂题可追踪、可修订、可核对依赖                    |
| **乐观锁版本号 (`baseVersion`)**      | 每次改计划必须报出“我以为现在是第几版”，对不上号就拒收                                                                      | 防止模型拿着过期记忆覆盖最新计划，写坏已有进度                        |
| **独立核验器 (`Verifier`)**           | 站在模型外面的“冷面审计员”，不听模型嘴上怎么说，只拿原始查询结果和提交的结论逐字对账                                        | 拦住缺数、算错差额、乱排前三名以及编造来源的结论                      |
| **自主性预算账本 (`AutonomyBudget`)** | 挂在一次 Run 身上的“预付费钱包”，管步数、工具次数、Token 和微美元费用                                                       | 每次模型 Attempt 出站前先按最坏情况冻结额度，结束后按实际回执多退少补 |
| **Attempt 级预留与保守结算**          | 一次逻辑模型调用如果底层触发重试，会发出多次物理请求（Attempt）；每次 Attempt 单独占额，遇到未知回执按最坏上界扣费          | 杜绝底层重试和超时断流悄悄绕过预算上限                                |
| **确定性停止策略 (`StopPolicy`)**     | 不靠模型自觉“该停了”，而是用写死的代码红线抓重复查询、连续失败和连续无进展                                                  | 防止模型反复改 Todo 文案空转烧钱                                      |
| **双期限运行控制 (`RunControl`)**     | 同时盯紧“整次 Run 的总时限”和“当前这一步的阶段时限”，谁先到就按谁取消，并核对资源清理回执                                   | 既保证 5 秒超时能准时刹车，又保证取消后不留僵尸请求                   |
| **AST 只读 SQL 安检 (`pglast`)**      | 不靠正则猜 SQL，而是用 PostgreSQL 官方解析器把 SQL 拆成抽象语法树（AST），只放行白名单里的纯查询结构、函数和授权表          | 从语法根部杜绝多语句、写 CTE、越权查表和超大结果集                    |

### 1.3 整课全景图（一次受控 Run 到底怎么跑）

```mermaid
flowchart TB
  Req["用户发来问题与本次约束（先列计划、最多轮次、时限）"] --> Setup["Run API 创建 RunControl 与 ControlledRun 账本"]
  Setup --> StepGate{"每轮开工前安检：未超时、未取消、步数未超？"}
  StepGate -->|"不通过"| Stop["确定性停止：清理在途资源并裁决终态"]
  StepGate -->|"通过"| Reserve{"Attempt 预留：档案匹配且 Token 与费用够用？"}
  Reserve -->|"不够或档案缺失"| Stop
  Reserve -->|"通过"| Model["主模型决策（受单阶段 25 秒超时与总期限约束）"]
  Model --> Settle["按真实回执或保守上界结算本次 Attempt 消耗"]
  Settle --> Choice{"模型本轮返回什么？"}
  Choice -->|"todo_write 计划操作"| TodoCheck["校验 baseVersion、无环依赖、状态迁移并推前端浮条"]
  Choice -->|"retail_sales 或 database_query"| ToolGate["校验计划依赖、重复查询、工具额度与 AST 白名单"]
  Choice -->|"submit_analysis 提交结论"| FinalVerify["Verifier 核对来源查询、排名与整数分金额"]
  Choice -->|"纯文本普通回答"| PlainGate["校验是否允许普通回复（防止绕过结论核验）"]
  TodoCheck --> LoopBack["回填观察并记录是否实质推进（StopPolicy）"]
  ToolGate --> QueryExec["只读查库（8 秒阶段限额）并执行步骤级 Verifier"]
  QueryExec --> LoopBack
  LoopBack -->|"未触发连续失败或无进展"| StepGate
  LoopBack -->|"触发熔断或证据冲突"| Stop
  FinalVerify -->|"核验通过"| Commit["RunControl.commit 裁决成功终态并输出已验正文"]
  FinalVerify -->|"核验不通过且可重试"| LoopBack
  PlainGate -->|"符合安全条件"| Commit
  PlainGate -->|"企图直接报未经核验数字"| Stop
  Stop --> Partial["附带已核验部分摘要 partial 与清晰停止原因"]
```

顺着图把一次受控执行的四步主线走一遍：

1. **起步先立规矩**：请求一进来，就把用户本次设的“先列计划 / 最多轮次 / 时限”和系统默认额度合并成一份 `RunControl` + `ControlledRun`（含计划本、核验器、预算账本和停止策略）。
2. **每次出站前先过账**：每一轮开始前检查总时限和步数；每次真正发往模型的物理请求（Attempt）出站前，必须由 `AutonomyBudget` 核对模型档案并预留最坏消耗，回来后再按真实回执结算。
3. **同一循环里干四类活**：模型既可以直接查库，也可以调 `todo_write` 登记/选中/完成/跳过事项，还可以走 `database_query` 临时探表查数；每条工具调用先过依赖、重复查询、工具次数和 SQL 安全安检，返回结果再过步骤级核验。
4. **发布与停止都由 Runtime 拍板**：关键经营结论必须走 `submit_analysis` 经 `Verifier` 逐项对账才放行；只要触发预算耗尽、超时、重复查、连续失败、无进展或数据打架，Runtime 立刻停发新调用，清理在途请求后由 `RunControl.commit()` 统一裁决终态，并保留已经核验过的部分成果。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：同一 ReAct 循环里的 Todo 驱动 Plan-and-Execute（带锁的作战清单）

1. **没它会怎样**：
   - 如果完全不做计划：多步诊断时模型容易忘掉前面定好的分析维度，或还没拿到前置步骤结果就瞎猜参数往后查。
   - 如果照传统教科书拆成“先调独立 Planner 生成死板计划 → 再交给 Executor 机械执行”：一方面简单问题也要多等一轮规划耗时；另一方面查到一半发现缺数需要改道时，上下文割裂、很难平滑重规划。
2. **核心思路（大白话）**：**把计划本做成一把叫 `todo_write` 的工具，放在同一个 ReAct 循环里，让“谁提方案”和“谁管账本”彻底分权**。
   - **模型负责提议**：模型自主决定要不要列计划（用户勾选「先列计划」或输入“请先列计划……”时，则强制首个业务查询前必须先建计划），并在运行中通过 `replace`（新建/修订）、`select`（选中下一项）、`complete`（申请完成）、`skip`（申请跳过）四种动作推进。
   - **Runtime 负责管账与把关**：`ExecutionPlan` 单独保存版本 `version`、每个事项的真实状态（`pending` / `failed` / `verified` / `skipped`）和已退役 ID（`retired`）。逻辑计划与实际执行记录分离——模型嘴上说“我完成了”不算数，必须交出对应查询的 `queryId` 给 Runtime 对上号，状态才会变成 `verified`。
3. **拿一个真实例子走一遍**：
   - 用户选择预置题「先列计划 · 渠道与商品诊断」：比较 `2025-11-17`～`11-23` 和 `11-24`～`11-30` 两周渠道实付金额，找变化最大渠道并看前三商品。
   - 第 1 步：模型调用 `todo_write(op="replace", baseVersion=0, selectTodoId="t1", items=[t1渠道汇总, t2商品拆解(dependsOn=["t1"], channelFrom="t1")])`。Runtime 校验两项无环、日期合法，版本号升为 `1`，当前选中 `t1`，同步推送 `compass.autonomy.action` 事件点亮前端输入框上方的 Todo 浮条。
   - 第 2 步：假如模型犯糊涂，没完成 `t1` 就想先选 `t2` 或直接查商品，`ExecutionPlan.ready("t2")` 查出前置依赖 `t1` 尚未进入 `verified`，直接拒绝（`dependency_unmet` / `todo_query_mismatch`），业务查库次数保持为 0。
   - 第 3 步：模型按规矩查完 `t1` 渠道，拿到带 `queryId` 的核验回执后，调 `todo_write(op="complete", baseVersion=1, todoId="t1", queryId="...", selectTodoId="t2")`——一步完成 `t1` 并顺手选中 `t2`。如果接下来查 `t2` 发现某时段缺数，模型还能再调 `replace`（带上 `baseVersion=1`）只修订未完成的 `t2`，Runtime 会强硬守住“已核验的 `t1` 不可篡改”，之前查好的渠道证据原封不动复用。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则（`compass/L16-complete`）                                                                                                               | 为什么要这样兜底                                                       |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| 清单规模与版本锁 | 单计划 `1～6` 个事项，每项最多 `5` 个 `dependsOn`；每次操作必须传当前 `baseVersion`                                                                  | 防止计划过度膨胀；版本不匹配直接报 `stale_plan_version`，拒绝过期覆盖  |
| 依赖与无环校验   | `replace` 阶段用拓扑剥离检查 DAG 无环；不能依赖已跳过事项；`channelFrom` 必须指向同时间窗的 `channel_summary`                                        | 把循环依赖和逻辑自相矛盾拦在计划生效之前，拒收时自动保留上一版有效计划 |
| 不可逆与跳过边界 | 已 `verified` / `skipped` 事项在 `replace` 时严禁修改或删除；被删掉的 ID 记入 `retired` 不可复用；只有 `optional=true` 且无人依赖的事项才允许 `skip` | 防止模型“篡改历史战绩”或偷偷跳过必做任务敷衍交卷                       |
| 同批次联锁拦截   | 一轮模型若同时吐出多个工具调用（如先 `todo_write` 再 `retail_sales`），前面一旦失败，同一批后面的调用直接短路报 `blocked_by_prior_action`            | 防止计划刚被拒收，同批次里的 SQL 就已经发到数据库执行了                |

---

### 2.2 轮子二：独立 Verifier 双层核验机制（查数验真 + 结论对账）

1. **没它会怎样**：大模型最擅长“看着真实数据算出假结论”——比如把两周的差额正负号写反、漏看被折叠的第 6 行导致 Top 3 排错、或者数据表里比较期压根没数据（`0` 行）却把变化说成“暴跌 100%”。如果只让模型自由写一段 Markdown 回答，这些问题在系统层面完全发现不了。
2. **核心思路（大白话）**：**查回来先验货（步骤级），交卷前再对账（Run 级），而且最终给用户看的数字直接按核验过的账本渲染**。
   - **步骤级验货（`Verifier.observe`）**：每次只读查询一回来，先核对三条防线——规则层（`rule`：返回参数是否和发起的查询口径一致）、结构层（`schema`：行数 ≤ 200、编码不重复、金额必须是合法整数分且严格满足 `delta_cent == compare_paid_cent - paid_cent`）、结果层（`tool_result`：非空且基准期 `base_covered`、比较期 `comparison_covered` 都有真实覆盖，把“真为 0 元”和“整个比较期没数”彻底区分开）。过关后才签发当前 Run 专属的 `queryId`。
   - **Run 级交卷对账（`Verifier.submit`）**：关键经营结论必须走 `submit_analysis` 工具提交结构化声明（渠道和前三商品的代码 + 整数分金额 + 来源 `queryId`）。`Verifier` 只认当前 Run 自己签发过的 `by_id` 记录，按完整结果集重算变化绝对值排名，逐项比对一致才准发布，并由服务端 `render_answer()` 把整数分格式化成规范 Markdown 正文。
   - **堵死绕道后门（`ordinary_answer`）**：受控模式下，只要建了计划就不允许用纯文本直接交卷；没建计划时，也只放行四个明确标记（`OUT_OF_SCOPE`、`RETAIL_UNAVAILABLE`、`NEED_PERIOD`、`NO_DATA`）且前提条件必须匹配，彻底堵住模型“不走 `submit_analysis`、直接嘴上编数字”的漏洞。
3. **拿一个真实例子走一遍**：
   - 模型查完渠道，拿到 `queryId = "q-ch-1"`，其中 `ONLINE` 变化 `-120,000` 分排第一；接着查 `ONLINE` 商品，拿到 `queryId = "q-pd-1"`。
   - 假如模型在 `submit_analysis` 里把第一名商品的 `deltaCent` 算错了一分钱，或者把前 3 名排反了：`Verifier.submit()` 立刻抛出 `VerificationFailure(level="run", layer="tool_result", code="product_claim_mismatch")`。
   - 此时如果预算还够，这条带具体错误码的观察会原路按 `tool_call_id` 回传给模型，模型在同一 Run 里修正后重新提交就能过关；如果预算耗尽或反复失败，Runtime 就会停手，并把 `verifier.partial()` 里已经核验通过的渠道汇总作为“可用部分结果”返回，不浪费前期成果。
4. **关键参数与出事兜底**：

| 关注点                 | 当前实现规则（`compass/L16-complete`）                                                                                                         | 为什么要这样兜底                                                                                                          |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| 三层核验分类           | 显式区分 `rule`（来源/口径）、`schema`（字段/整数分算术）、`tool_result`（缺数/金额排名不符）                                                  | 前端、日志和模型都能一眼看清“是参数传错了、数据缺了，还是自己算错了”                                                      |
| 时段覆盖标记           | `retail_sql.py` 返回 `base_covered` 与 `comparison_covered` 布尔事实标记                                                                       | 彻底解决“真实成交 0 元”与“整周数据未导入”在聚合结果里长得一模一样的经典坑                                                 |
| 证据冲突移交人工       | 同一 Run 内对相同口径（`QueryKey`）重复查询，如果前后数字不一致或从有数变成缺数，立刻删除冲突缓存并触发 `AutonomyStopped("evidence_conflict")` | 底层数据在分析中途发生了矛盾变化，不能靠模型猜哪份对，直接转 `human_required` 交回人工，且冲突数据绝不出现在 `partial` 里 |
| 演进解耦（当前工作区） | 当前工作区已将其抽象为通用可插拔钩子 `harness/verification.py`（`verify_result` 传入 `deepcopy` 隔离快照，拒绝时抛 `VerificationRejected`）    | 让通用执行内核不再绑死零售字段，不同业务场景可按需挂载自己的核验规则                                                      |

---

### 2.3 轮子三：AutonomyBudget + StopPolicy + RunControl（预算账本与确定性刹车）

1. **没它会怎样**：只给 ReAct 加一个外层步数计数，在生产环境会漏成筛子——比如一次模型调用内部重试了 2 次（花 3 倍钱却只算 1 步）；或者流式请求中途断线导致 `usage` 缺失，账本记成 0 继续狂发请求；或者单次模型调用卡死 3 分钟，直到整条 Run 超时才发现。
2. **核心思路（大白话）**：**三道闸门各管一摊，全部在“动作真正发出去之前”就落闸**。
   - **闸门 A·`AutonomyBudget`（钱、Token、步数、工具四维预付费钱包）**：
     - 深入到第 4 篇的 `ReliableExecutor` 内部，在**每一次物理模型请求（Attempt）出站前**调用 `reserve()`：先核验该模型是否在部署方登记的 `COMPASS_AUTONOMY_MODEL_PROFILES` 费率档案里（`provider_id`、`binding_version`、`sdk_model`、`api_base` 四元组精确唯一匹配，且禁止 `connection_params` 临时覆写），再按最坏可能消耗（`profile.input_tokens + max_tokens`）检查余额是否足够，不够当场拒发！
     - 请求回来后调用 `settle()`：如果还没发到上游且确认已清理（`not upstream_sent and cleanup_confirmed`），一分不扣；如果拿到真实 `usage`，按实际 Token（并兼容 `reasoning_tokens` 推理消耗）结算；如果上游结果未知、清理未确认或 `usage` 字段缺失，**按预留的最坏上界保守扣费**，并计入 `unknown_attempts`；一旦发现实际回执反超了档案声明上界，直接标记 `usage_bound_violation`（需人工介入），禁止再发下一枪！
     - 同一次主生成内部的重试共用同一个 `call_id`，通过 `counted_generation` 保证**重试不重复扣步数，但每一次重试都实打实扣 Token 和费用**。
   - **闸门 B·`StopPolicy`（防死循环与防“伪进展”）**：
     - 同一查询口径（`QueryKey`）最多查 2 次，第 3 次派发前直接熔断（`repeated_query`）；
     - 连续 3 个动作失败（`consecutive_failures`）直接熔断；
     - 连续 5 个动作没有任何实质进展（`no_progress`）直接熔断——注意只有**验证通过的新查询**或**成功完成 Todo** 才算 `progress=True`，反复调 `todo_write replace/select` 改文案属于 `progress=False`，想靠刷计划拖延时间直接出局！
   - **闸门 C·`RunControl`（全局期限 + 阶段时限 + 清理回执）**：
     - `RunControl.perform(op, timeout_s=...)` 取 `min(整次 Run 剩余期限, 本阶段限时)`：受控模型单阶段限 `25 秒`，零售/数据库查询单阶段限 `8 秒`。
     - 无论是用户点停止、5 秒总时限到期还是 8 秒查询超时，都会取消当前任务并等待清理回执（`cleanup_confirmed`）；如果清理没拿到确认，提升为 `ResourceUnconfirmed` 标记 `cleanup_unconfirmed`，绝不悄悄继续派发新任务。
3. **拿一个真实例子走一遍（未知回执拦住第 2 次重试）**：
   - 假设某 Run 的 Token 上限只剩 `150`，当前模型档案声明最大输入 `100`、本次 `max_tokens = 10`（最坏占额 `110`）。
   - 第 1 次 Attempt 预留通过（`0 + 110 ≤ 150`），发往上游后触发限流报错，且厂商没返回 `usage`（空回执）。
   - `settle()` 判定属于未知用量，立刻按上界保守记账 `110` Token（`unknown_attempts = 1`）。
   - `ReliableExecutor` 原本配置了 `max_attempts = 2`，准备发第 2 次重试；重试前再次调用 `reserve()`，算出 `110 + 110 = 220 > 150`，当场拒绝（`autonomy_admission_denied`），`budget.reason = "token_budget"`，整次逻辑调用干净收口，**实际只发出去 1 次上游请求**！
4. **关键参数与出事兜底**：

| 关注点                  | `L16-complete` 课堂默认档                    | 当前工作区（`practice/L25`）默认档                         | 触发后的兜底与终态映射                                                                                                      |
| ----------------------- | -------------------------------------------- | ---------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| 最大模型轮次 `maxSteps` | 默认 `20`（请求可设 `1～20`）                | 默认 `100`（请求可设 `1～100`）                            | 最后一轮允许收尾交卷（`CompleteTodo` + 提交或直接正文），若仍企图派发新查库则在执行前以 `step_limit` / `max_steps` 停止     |
| 最大工具派发 `tools`    | 默认 `40` 次                                 | 默认 `400` 次（`steps × toolsPerStep`）                    | 每次工具执行前扣除；耗尽立刻报 `max_tool_calls` → `budget_exhausted`                                                        |
| Token / 费用硬预算      | `160,000` Token / `500,000` 微美元（\$0.50） | `10,000,000` Token / `10,000,000` 微美元（\$10）           | 默认由 `COMPASS_CONTROLLED_AUTONOMY_ENABLED` 开关控制；开启后若档案缺失/版本漂移，在首次出站前报 `model_budget_unavailable` |
| 时限与单阶段超时        | 请求总时限 `1～180s`；模型 `25s`、查库 `8s`  | 请求总时限 `1～600s`；保留 `RunControl.perform` 双期限     | 总时限到期记 `deadline`，单阶段超时记 `execution_timeout` / `run_timeout`，取消在途请求并核对 `cleanup_confirmed`           |
| 熔断与人工移交红线      | 同查 `≥2`、连败 `≥3`、无进展 `≥5`            | 同上（通用路径侧重预算/时限/权限，核心 `StopPolicy` 保留） | `evidence_conflict` / `usage_bound_violation` → 终态 `human_required` 交回人工（持久化审批挂起留到第 19 课）                |

---

### 2.4 轮子四：AST 级受控只读 SQL（`database_query`）与前端计划浮条

1. **没它会怎样**：
   - 后端侧：只靠固定零售工具答不了“库里有哪些表”“帮我按字段临时筛一下”这类探索性问题；但直接把 PostgreSQL 暴露给模型，又会面临写操作注入、系统表探测和超大结果集 OOM 三重灾难。
   - 前端侧：如果把每一次 `todo_write` 更新都当成一条普通对话气泡塞进聊天记录，一次分析改三次计划、完成两步就会在消息区刷出五六条计划卡片，把真正的分析结论顶到屏幕外面；任务取消或切走工作区后，旧计划还会阴魂不散地挂在界面上。
2. **核心思路（大白话）**：
   - **`database_query` 的三层铁闸**：
     1. **语法树安检（`pglast` AST）**：把模型写的 SQL 真正解析成 PostgreSQL 抽象语法树，只允许**恰好 1 条 `SelectStmt`**；遍历整棵树禁用 `SELECT INTO`、`FOR UPDATE` 等锁子句、非 `SELECT` 的写 CTE、`TABLESAMPLE`；所有函数名和类型名必须落在白名单内（`_FUNCTIONS`、`_TYPES`），并强制重写为 `pg_catalog.<名称>`，彻底封死 `search_path` 劫持。
     2. **运行时权限安检**：执行前切 `SET LOCAL search_path = pg_catalog, core`，把 SQL 引用的全部表名（`referenced_relations`）拿到系统表里实时核验当前只读登录账号是否具备 `USAGE` 和 `SELECT` 权限，越权直接 `SqlRejected`；再加上数据库层 RLS（行级安全策略）兜底。
     3. **源头截断防 OOM**：不是把结果全拉进 Python 再切片，而是直接把 SQL 包进一层外包装查询——`SELECT pg_catalog.left(pg_catalog.row_to_json(result)::text, 4097) FROM (<原SQL>) AS result LIMIT 51`，让 PostgreSQL 在库内就把超长单行和超出行数切掉，回传给模型最多 **50 行、4 KiB**。
   - **前端输入框上方的独立 Todo 浮条（`AnalysisTodoPanel`）**：
     - 不污染聊天消息流！计划快照通过 SSE 扩展事件 `compass.autonomy.action` 单独驱动输入框正上方的一条纤细浮条，默认折叠成单行展示：**SVG 环形进度 +「第 N / M 步」+ 当前任务名**。
     - 鼠标悬停进入预览态（`preview`）、点击或键盘聚焦进入固定态（`pinned`），展开浮层看全部一级事项和状态（进行中带微光高亮，开启“减少动态效果”时退化为静态高亮），**展开时聊天区和输入框纹丝不动**；计划全部完成后展示约 1.1 秒完成态自动收起，失败、取消、断流或切换会话时立即撤除。
3. **拿一个真实例子走一遍**：
   - 用户在 Chat 问：“当前有哪些可查的数据表？看看 `core.spu` 的字段，顺便查前 10 条”。
   - 第 1 步：模型调 `database_query(op="list_tables")`，按当前只读账号权限返回授权表清单（支持 `offset` 分页）。
   - 第 2 步：模型调 `database_query(op="describe_table", schema="core", table="spu")`，拿到当前账号有 `SELECT` 权限的字段名与类型。
   - 第 3 步：模型发来 `database_query(op="query", sql="SELECT spu_code, spu_name FROM core.spu ORDER BY spu_code LIMIT 10")`，过完 `pglast` AST 安检、权限表校验和 50 行 / 4 KiB 源头截断后返回结构化结果。如果此时有人故意发一条 `DELETE FROM core.spu` 或 `WITH x AS (DELETE FROM core.spu RETURNING *) SELECT * FROM x`，在 `parse_read_sql` 第一关就被秒拒，连数据库查询语句都不会发出去。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则                                                                                                           | 为什么要这样兜底                                                                                                 |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| 探查与查询动作   | `list_tables`、`describe_table`、`query`（当前工作区还扩展了多连接 `list_connections` 与表/字段注释读取）              | 先摸清结构再写 SQL，大幅降低模型盲猜表名字段名导致的报错                                                         |
| 结果集与超时边界 | 每次最多 `50` 行、`4 KiB`（`MAX_ROWS = 50`、`MAX_RESULT_BYTES = 4096`）；查询超时 `8` 秒                               | 单次查询既不会把 Agent 进程内存打爆，也不会一轮撑爆模型上下文（到了第 24 课再进一步演进出大结果外置 Spool 机制） |
| 失败安全降级     | AST/权限/参数报错统一折叠成 `invalid_parameters`，身份不匹配报 `retail_unavailable`，超时取消报 `retail_query_timeout` | 对外不泄露底层数据库内部报错、表路径或凭据细节                                                                   |
| 前端计划浮条收口 | 计划全部 `verified`/`skipped` 后延迟 `1100ms` 自动隐藏并将焦点还给输入框；非运行中/非刚完成态直接不挂载                | 保证键盘无障碍可用，绝不把上一轮失败或取消的脏计划残留在屏幕上                                                   |

---

## 3. 代码导览（不用啃全仓，只看这 6 个核心模块）

### 3.1 核心文件地图

第 16 课官方完成点（`compass/L16-complete`）一共改动了 52 个文件（含契约生成、前端样式与单测），但**真正撑起整套受控自主执行架构的核心逻辑集中在下面这 6 组文件**。因为后续课程（第 17～24 课）做了一次通用化目录重构，下表同时标出了 **`L16-complete` 原始路径** 与 **当前工作区 `practice/L25` 对应路径**：

| 对应概念               | `compass/L16-complete` 路径                                                | 当前工作区对应文件                                                                                                                                                   | 核心类 / 函数                                                        | 一句话说清它干嘛                                                                |
| ---------------------- | -------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| 预算账本与停止策略     | `apps/agent/src/compass_agent/runtime/autonomy.py`                         | [autonomy.py](../../../apps/agent/src/compass_agent/harness/autonomy.py)                                                                                             | `AutonomyBudget.reserve`、`settle`、`StopPolicy`                     | 管步数、工具、Token、费用预留与保守结算，以及重复/连败/无进展熔断               |
| Todo 计划状态机        | `apps/agent/src/compass_agent/runtime/plan.py`                             | [plan.py](../../../apps/agent/src/compass_agent/tools/builtin/todo_write/plan.py)                                                                                    | `ExecutionPlan.replace`、`ready`、`skip`                             | 管计划版本号、DAG 无环校验、前置依赖检查和已核验项防篡改                        |
| 独立核验器             | `apps/agent/src/compass_agent/runtime/verifier.py`                         | [verification.py](../../../apps/agent/src/compass_agent/harness/verification.py)                                                                                     | `Verifier.observe`、`submit`、`render_answer` / `verify_result`      | L16 负责零售步骤与结论双层对账及证据冲突检测；后续抽成通用隔离核验钩子          |
| 受控主循环与动作编排   | `apps/agent/src/compass_agent/runtime/executor.py`、`controlled_run.py`    | `apps/agent/src/compass_agent/harness/executor.py`、`runtime/service.py`                                                                                             | `AgentExecutor.run`、`_controlled_actions`、`ControlledRun`          | 在同一 ReAct 循环里串起轮次门禁、最后一步限制、同批短路、工具派发与终态扩展事件 |
| AST 受控只读 SQL       | `apps/agent/src/compass_agent/runtime/database_query.py`                   | [database_query](../../../apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py)                                                                     | `ReadOnlySql`、`parse_read_sql`、`query_database`、`_bounded_result` | 用 `pglast` 做只读语法树白名单、账号权限核验与库内 50 行 / 4 KiB 源头截断       |
| 前端计划浮条与约束面板 | `apps/web/src/components/analysis-todo-panel.tsx`、`analysis-composer.tsx` | [analysis-todo-panel.tsx](../../../apps/web/src/components/analysis-todo-panel.tsx)、[analysis-composer.tsx](../../../apps/web/src/components/analysis-composer.tsx) | `AnalysisTodoPanel`、`planResolved`、`AnalysisComposer`              | 输入框上方环形进度浮条、展开/收起交互与单次运行约束编辑表单                     |

### 3.2 最值得看懂的两段核心代码

**片段 1：Attempt 级“先按最坏情况预留，未知回执按上界保守结算”（`autonomy.py` 核心逻辑精简）**

```python
# 1. 出站前预留（ReliableExecutor 每次物理 Attempt 前都会调这里）
first_step = self.generation == request.context.call_id != self.counted_generation
if first_step and self.steps >= self.limits.steps:
    self.reason = "max_steps"
elif self.tokens + profile.input_tokens + output_limit > self.limits.tokens:
    self.reason = "token_budget"
elif (
    self.cost_microusd + reservation.cost(profile.input_tokens, output_limit)
    > self.limits.cost_microusd
):
    self.reason = "cost_budget"
if self.reason:
    return False  # 拒绝出站，不发真实网络请求
if first_step:
    self.steps += 1
    self.counted_generation = self.generation  # 同一次逻辑调用的重试共享 1 个步数

# 2. 完成后结算（正常返回、取消或异常都会进这里）
if result is not None and not result.upstream_sent and result.cleanup_confirmed:
    return  # 请求根本没发出去且清理已确认 -> 零扣费
uncertain = result is None or result.upstream_outcome_unknown or not result.cleanup_confirmed
measured_input = (
    max(input_tokens or 0, reserved.profile.input_tokens)
    if uncertain or input_tokens is None
    else input_tokens
)
measured_output = (
    max(output_tokens or 0, reserved.output_limit)
    if uncertain or output_tokens is None
    else output_tokens
)
self.tokens += measured_input + measured_output
self.cost_microusd += reserved.cost(measured_input, measured_output)
if measured_input > reserved.profile.input_tokens or measured_output > reserved.output_limit:
    self.reason = "usage_bound_violation"  # 实际账单击穿了声明上界 -> 拦停并移交人工
```

看懂这 20 来行就抓住了企业级预算控制的精髓：

- **步数和钱分开算账**：同一主生成（`call_id` 相同）底层重试时，不重复扣 `steps`，但每一次物理重试都要重新过一遍 `tokens` 和 `cost_microusd` 预留。
- **宁可多记、绝不漏记**：上游超时断流或没回 `usage` 时，不是装没事记成 0，而是按最坏上界 `profile.input_tokens + output_limit` 实打实扣账；如果厂商实际扣的量竟然突破了部署档案里写的上界，立刻拉响 `usage_bound_violation` 熔断，防止费率档案过期造成更大损失。

**片段 2：最后一轮门禁 + 同批次失败短路（`compass/L16-complete` `runtime/executor.py` 第 454～490 行精简）**

```python
# 1. 最后一轮门禁：只允许收尾完成事项并提交结论，禁止再发起新的查库调用
final_step = step.index == run.budget.limits.steps
if final_step:
    if calls[-1].function.name not in SUBMISSIONS:
        raise AutonomyStopped("max_steps")
    for call in calls[:-1]:
        if not (call.function.name == "todo_write" and isinstance(run.parse(call), CompleteTodo)):
            raise AutonomyStopped("max_steps")

# 2. 同批次执行：前面某个动作失败，同批后续工具调用直接短路，绝不碰数据库
blocked = False
for index, call in enumerate(calls, 1):
    control.require_running()
    run.budget.require_continue()
    if blocked:
        outcome = ActionOutcome("unknown", "blocked_by_prior_action")
    ...
    if not blocked:
        run.stop.record(ok=outcome.ok, progress=outcome.progress)
    blocked = not outcome.ok
```

这段代码的两个设计细节非常老辣：

- **最后一轮不浪费、也不放纵**：当 `maxSteps = 2` 时，第 2 轮不是一上来就一刀切报错，而是允许模型基于前面拿到的结果直接完成收尾并交卷；但只要它还想在第 2 轮再去查库，立刻在执行 SQL 前以 `max_steps` 截停。
- **批次内强因果保护**：如果模型在一轮里并行发了 `[todo_write(replace), retail_sales(...)]`，一旦 `todo_write` 没过校验，后面的 `retail_sales` 会立刻被 `blocked` 短路掉，既不打数据库，也通过原 `tool_call_id` 把清晰的拒绝原因还给模型，保持消息配对契约完整。

---

## 4. 朴素做法 vs 本课企业级设计（最值得学的 4 个工程取舍）

> 这一节不抠命名细节，专门拆出第 16 课最影响**可靠性、安全、成本与长期演进**的 4 个硬核设计取舍（第 4 条同时结合了 `compass/L16-complete` 到当前工作区 `practice/L25` 的真实演进对照）。

### 取舍 1（架构与体验）：把 Planner 拆成独立阶段 vs 放进同一 ReAct 循环用 `todo_write` 驱动

- **朴素做法**：写两套链——先调一次独立 Planner 模型生成固定步骤 JSON，再把每一步喂给 Executor 顺序执行；计划更新直接作为对话消息塞进聊天记录。
- **Compass 第 16 课设计**：直接查数、先列计划、运行中临时建计划、失败后改计划，全部走同一套 `AgentExecutor` 循环，把 `todo_write` 做成受版本和依赖约束的普通工具；前端用输入框上方的 `AnalysisTodoPanel` 浮条单独消费 `compass.autonomy.action` 投影，聊天区只留业务查询和最终结论。
- **为什么这样更好**：
  1. 简单问题省掉一轮无效规划延迟和 Token；复杂问题哪怕做到一半才发现需要拆步骤，也能在同一个 Run 里无缝切换并保留既有证据。
  2. 正如技术评审 `review/design_review.md` 指出的：计划的生命周期和消息区不同，放进消息区会让改计划刷屏，且失败/切换后难以清理；抽到输入框上方浮条后，交互干净得多。

### 取舍 2（成本防穿仓）：每轮事后累加 `usage` vs `ReliableExecutor` 逐次 Attempt 预留与保守结算

- **朴素做法**：在 `for step in range(max_steps)` 的末尾把模型返回的 `usage.total_tokens` 累加起来，超了再 `break`；没返回 `usage` 就按 `0` 算。
- **Compass 第 16 课设计**：把 `AutonomyBudget` 直接注入第 4 篇的 `ReliableExecutor.execute(..., attempt_budget=budget)`，在每一次物理 Attempt 出站前做精确档案校验 + 最坏上界预留，出站后按真实回执或上界保守结算；且开启受控预算时禁用临时 `connection_params` 覆写和未经核验的 `thinking` 通道。
- **什么场景会踩坑**：一旦上游发生 429 限流重试、网络半途中断（未知回执）或者管理员改了模型绑定把便宜模型换成了贵十倍的推理模型，朴素做法会在你毫不知情的情况下把单次 Run 账单打爆；而 Compass 的档案四元组锁定 + 未知上界扣费能把每次出站的风险死死锁在部署方核验过的边界之内。

### 取舍 3（数据安全）：正则黑名单拦写 SQL vs `pglast` AST 白名单 + 数据库内源头截断

- **朴素做法**：写个正则 `if re.search(r"DELETE|DROP|UPDATE|INSERT", sql)`，放行后 `cursor.execute(sql)` 再在 Python 里 `fetchall()[:50]`。
- **Compass 第 16 课设计**：用 `pglast` 解析真实 PostgreSQL 语法树（`ReadOnlySql` Visitor），强制单条 `SelectStmt`，明确禁掉 `intoClause`、`lockingClause`、写 CTE、`TABLESAMPLE`，对函数和类型做白名单并强写 `pg_catalog.` 前缀；查询前动态核对 `has_schema_privilege` / `has_any_column_privilege`；外层包一层 `pg_catalog.left(pg_catalog.row_to_json(result)::text, 4097) ... LIMIT 51` 在数据库内部截断。
- **为什么值得学**：正则挡不住注释绕过、多语句、写 CTE 或 `pg_sleep()` 拒绝服务攻击；在 Python 侧 `fetchall()[:50]` 之前，网卡和进程内存早就被百万行结果撑爆了。把安全和截断推到 AST 解析层和数据库引擎层，才是生产级 Query Gateway 的底线。

### 取舍 4（防空转与长期演进）：单靠 `maxSteps` 硬扛 vs 多维 `StopPolicy` + 从强绑定零售向通用内核演进

- **朴素做法**：只靠最大步数兜底，不管模型是不是在原地打转；或者把业务核验规则永远硬编码在执行引擎主循环里。
- **Compass 第 16 课设计 + 后续工作区真实演进**：
  - 在 `compass/L16-complete` 里，`StopPolicy` 把“动作成功（`ok`）”和“业务有进展（`progress`）”严格分开——只改写 Todo 文案不会刷新无进展计数，连续 5 次无进展或同查询重跑第 3 次就立刻熔断；同口径前后查出矛盾数字时直接停机移交人工（`evidence_conflict`），防止错误数据混入部分摘要。
  - **对比 `compass/L16-complete` 与你当前工作区（`practice/L25`）的演进取舍**：L16 刚落地时，为了演示严格防幻觉，把 `submit_analysis`、`retail_sales` 和 `ExecutionPlan` 都强绑定在了零售渠道/商品结构上（`runtime/controlled_run.py`、`runtime/verifier.py`）；到了后续课程（2026-11-14 通用化重构），团队把 `AutonomyBudget` 移入 `harness/autonomy.py`（新增了给子 Agent 切分子预算的 `child_budget` 与 `systemone_decision` 计费支持），把零售强校验解耦成通用可插拔的 `harness/verification.py` 钩子，把 `todo_write` 和 `database_query` 抽成通用内置工具（支持自然语言 Todo、多连接 `connectionId` 和表/字段注释）。**这正体现了课程一贯的架构演进原则：先在单业务链路里把契约跑实，再把稳定对象（Budget、Plan、Verifier、Tool）抽象成平台底座。**

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑一遍测试、再故意拆掉一个小保护看它怎么失守，比光看十遍文档记得更牢。

### 实验 1：一键验证受控自主执行核心护栏（约 1 分钟）

在 Compass 根目录执行（Windows PowerShell 下请务必先设置 `PYTHONUTF8`）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_run_autonomy.py -q
```

你会看到当前工作区的 **11 项测试全部通过（`11 passed`）**，覆盖了：

- 未知 `usage` 回执按上界保守结算后，拦截 `ReliableExecutor` 的第 2 次重试（分别校验 `token_budget` 与 `cost_budget`）；
- 短阶段清理期间收到用户停止指令，仍完整保留清理回执与 `user` 停止原因；
- 设定 `maxSteps` 为 1、2、3 轮时，最后一轮再想派发工具会被当场拦截并报 `step_limit`；
- `todo_write` 与 `database_query` 共用同一通用循环并产出计划快照；
- 1 秒总时限干净取消 20 秒慢查询并确认清理（`run_timeout`）；
- 可选发布核验钩子放行与拦截，以及工具次数上限（`tools=1`）在第 2 次工具派发前截停。

> **顺手补充**：如果想对照 L16 完成点当年完整的零售双层核验与 `StopPolicy` 用例（如第 20 轮收尾提交、中途建计划、缺数重规划、证据冲突转人工），可以用 `git show compass/L16-complete:apps/agent/tests/test_run_autonomy.py` 查阅；如果本地已启动 Web Chat（`pnpm dev`），也可以直接点首页三个课堂预置题卡——**「先列计划」**（观察输入框上方 Todo 环形进度浮条）、**「最多两轮」**（观察第 2 轮收口）、**「5 秒超时」**（观察超时取消）做页面验收。

### 实验 2：故障注入小实验——关掉“未知回执按上界保守结算”，看重试怎么击穿预算（约 3 分钟）

1. **改哪里**：打开 [autonomy.py](../../../apps/agent/src/compass_agent/harness/autonomy.py) 第 149～158 行，把未知回执时按上界保守扣费的两段逻辑临时改成“拿不到就当 0”：
   ```python
   # 临时故障注入（模拟朴素写法：缺失 usage 直接记 0）
   measured_input = input_tokens or 0
   measured_output = output_tokens or 0
   ```
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_run_autonomy.py -k "unknown_usage" -q
   ```
3. **观察现象**：2 个参数化用例（`token_budget` 和 `cost_budget`）会**立刻双双失败**——第 1 次模型请求触发限流且没返回 `usage` 时，因为账本记成了 `0` Token，预算以为自己一分没花，直接放行了 `ReliableExecutor` 的第 2 次物理重试（`sent` 变成 `2` 而不是 `1`，`budget.reason` 为 `None`，结算用量变成 `0` 而不是 `110`）。你会直观感受到：**只要上游允许重试，事后记账遇到空回执就等于预算形同虚设**。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/harness/autonomy.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事问你“怎么做企业级可控的 Plan-and-Execute Agent”，按这四段讲最顺：

1. **痛点**：纯 ReAct 做多步分析容易跳步、把缺数当 0 元、甚至看着数据编结论；只靠外层 `max_steps` 又挡不住底层重试、未知 `usage` 烧钱和模型改 Todo 文案空转；直接放开 SQL 查数则有写 CTE 越权和无 `LIMIT` OOM 风险。
2. **方案**：我们在 Compass 里没把 Planner 拆成死板阶段，而是在**同一个 ReAct 循环**里做了四层治理——① **Todo 驱动规划**：通过带 `baseVersion` 乐观锁和 DAG 无环校验的 `todo_write` 工具把计划和执行记录分离，前端用输入框上方浮条投影进度；② **独立双层 Verifier**：步骤级验数（防空数、缺时段、算术错），Run 级验结论与来源 `queryId`，并保留已核验部分结果；③ **硬预算与确定性停止**：把 `AutonomyBudget` 埋进 `ReliableExecutor` 每次 Attempt 出站前做最坏预留、回执缺失按上界保守结算，配合 `StopPolicy` 抓重复查/连败/无进展，再用 `RunControl` 管双期限与清理回执；④ **AST 只读 SQL**：用 `pglast` 语法树白名单 + 账号权限核对 + 数据库侧 50 行 / 4 KiB 源头截断。
3. **关键防坑点**：① 同一次模型逻辑调用的重试共享步数，但每次 Attempt 独立扣 Token 和费用；② 改 Todo 文案不算“实质进展”，防止模型刷计划绕过 `no_progress` 熔断；③ 同一批次里前面动作失败，后面的查库必须立刻短路；④ 同一口径重查出现前后数字打架，不能让模型猜，要删除冲突缓存并触发 `evidence_conflict` 移交人工。
4. **验证与演进边界**：单测（当前工作区 `test_run_autonomy.py` 11 项已实跑通过，L16 完成点另有完整零售核验与熔断单测）验证了预留/保守结算、最后一轮拦截、超时清理与计划循环；而且这套机制后续从 L16 的零售强校验平滑演进到了通用 `harness/` + `tools/builtin/` 底座。**边界也很明确**：涉及真实付费模型的费率档案校验、真实 PostgreSQL 集成测试和浏览器端到端验收，需要按部署环境配置 `.env` 档案和专用测试库后再做实测，不能拿单测里的 Mock 费率替代生产费率核验。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                   | 一两句大白话答法                                                                                                                                                                                                                                                                                         |
| ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **为什么不把 Planner 和 Executor 拆成两个独立 Agent / 阶段？**                 | 拆成两段会让简单问题白多一次规划延迟，而且查到一半发现缺数需要改计划时，上下游状态容易割裂。放进同一 ReAct 循环用 `todo_write` 驱动，简单题可以直接查，复杂题可随时建计划、改计划，同时靠 Runtime 校验版本号和依赖把规矩守死。                                                                           |
| **模型底层重试或者接口超时没返回 `usage`，预算怎么保证不被击穿？**             | 预算不是每轮结束后再算，而是插在 `ReliableExecutor` 每次物理 Attempt 出站前，先拿部署核验过的费率档案按最坏输入+输出上界预留额度；回来后如果回执缺失或清理未确认，直接按上界保守扣账，不给重试留空子；一旦实际回执反超声明上界，立刻停机移交人工。                                                       |
| **怎么防止模型反复修改 Todo 文案，让系统以为它一直在“努力干活”？**             | `StopPolicy` 把“调用没报错（`ok`）”和“真正推进了业务（`progress`）”拆开了。只有核验通过的新查询或成功完成 Todo 才算有进展，反复 `replace` / `select` Todo 都是 `progress=False`，连着 5 次没有实质进展就触发 `no_progress` 直接熔断。                                                                    |
| **放开临时 SQL 查询，为什么正则禁掉 `DELETE`/`DROP` 不够安全？**               | 正则挡不住多语句、注释绕过、带删除动作的写 CTE（`WITH ... DELETE ... SELECT`）和危险内置函数，也管不住无 `LIMIT` 把内存撑爆。我们直接用 `pglast` 解析 PostgreSQL 抽象语法树做纯 `SELECT` 与函数白名单，再结合账号权限/RLS，并在 SQL 外层套 `row_to_json` + `LIMIT 51` 在数据库源头就把行大小和行数截住。 |
| **预算耗尽或遇到冲突停下来后，前面查好的数据怎么办？人工审批也在这一课做吗？** | 停机时会把 `Verifier` 里已经核验通过的阶段性摘要放进 `partial` 随结果返回，绝不把未验或发生冲突的数据混进去；第 16 课的人工介入只做到“清晰返回 `human_required` 原因并把控制权交回调用方”，真正的持久化等待、人工审批与断点恢复留到第 19 课（Durable Workflow）承接。                                    |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 1 分钟说清为什么第 16 课选择“同一 ReAct 循环内 Todo 驱动 Plan-and-Execute”，而不是拆成死板的独立 Planner 阶段。
- [ ] 我能讲清 `ExecutionPlan` 如何靠 `baseVersion` 乐观锁、DAG 无环校验、前置依赖和已核验项防篡改守住计划秩序。
- [ ] 我明白 `AutonomyBudget` 为什么要插在 `ReliableExecutor` 的 Attempt 层做“先预留、未知回执按上界保守结算”，以及步数和费用在重试时为什么分开算。
- [ ] 我明白 `StopPolicy` 区分 `ok` 与 `progress` 的意义，以及为什么 `database_query` 必须做 `pglast` AST 白名单 + 数据库内源头截断。
- [ ] 我清楚 `compass/L16-complete` 零售强校验版与当前工作区通用化 `harness/` + `tools/builtin/` 架构之间的演进关系，并分得清哪些靠单测验证过、哪些必须到真实环境再验。

**当前已验证与待真实环境补齐的验证项（心里有数）**：

- **已在本地验证**：当前工作区 `apps/agent/tests/test_run_autonomy.py` 11 项单测全部实跑通过（验证了未知回执保守结算拦截重试、短阶段停止保留清理回执、1～3 轮上限拦截、Todo 与查询共循环、1 秒超时取消清理、可选 Verifier 钩子与工具次数上限）；并已逐文件核对 `compass/L16-complete` 全部核心源码。
- **待在真实环境补齐**：
  - 在 `.env` 按实际使用的 Flash 与主生成模型填好 `COMPASS_AUTONOMY_MODEL_PROFILES`，开启 `COMPASS_CONTROLLED_AUTONOMY_ENABLED=true` 后，用真实付费模型验证绑定版本校验与真实 `usage` 结算；
  - 配置专用测试库环境变量（`AGENT_TEST_ADMIN_URL` / `AGENT_TEST_DATABASE_URL` / `AGENT_TEST_MIGRATION_DATABASE_URL`）运行 PostgreSQL 集成测试，并在 `pnpm dev` 启动 Web Chat 后逐一实测「先列计划」「最多两轮」「5 秒超时」三个前端预置路径及 `analysis-composer.spec.ts` 端到端用例。
