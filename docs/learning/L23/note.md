# 第 23 课学习笔记：Agentic Search 与企业知识库

> **适用基线**：前置基线 `compass/L22-complete`（`b3b6c67`）→ 本课官方完成点 `compass/L23-complete`（`044653c`，对应检查点 `lesson-23-checkpoint-20261122`）\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课给 Compass 装了一套**“权限与时效前置的企业知识库 + 先搜后读的多源 Agentic Search + 证据签收与防伪引用”**完整闭环——把“一问一搜 Top-K 硬塞 Prompt”的玩具 RAG，升级为能跨正式指标、零售明细、企业制度、历史周报、外部报价五类来源自主多轮补查，且每条结论都能点开角标回溯原文与实时鉴权的企业级循证分析引擎。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

学完第 22 课后，Compass 已经能按正式指标口径查数了；但真放到经营决策会上——比如 2025 年 10 月 9 日华东渠道经理问：**“华东小程序那笔 2 万元的跑鞋引流款，今天该选哪档、留多少钱、最晚几点回媒介、谁来复核？”**——光靠查数或传统一次 Top-K RAG，会在三个地方立刻翻车：

1. **一锤子买卖的 Top-K，漏掉跨源因果链**：传统 RAG 习惯在提问前搜一次 Top-5 文档就让模型答题。结果搜“货到了”时，只看到 9 月 14 日临时调拨了 80 件，却漏了《履约异常复盘手册》写明的“恢复验收窗必须从原采购实际收货日（9 月 16 日）起算”；或者没先翻上次周会纪要找到具体 SKU 435 和负责仓，直接拿全渠道 GMV 去解释单品断货，结论全跑偏。
2. **纯向量搜不准单号、纯词法懂不了口语，还怕越权“泄底”**：业务同事常问“这笔压着的钱能动几成？”“媒介最小一档多少钱？”，原文写的却是“比例/额度”“档位”，纯关键词根本搜不到；反过来查精确文号 `K-17` 或采购单 `DOC13392` 时，纯向量又容易飘到别的类似制度。更要命的是，如果“先全库召回 Top-20，再在代码里过滤权限和生效日期”，不仅可能把合法文档挤出前 20，还会把未审批的下月制度、过期旧版或别人租户的商业报价带进上下文。
3. **模型自己编数字、编 `[1]`，撤权后历史记录还在泄密**：如果让模型自由输出带 `[1]` 的 Markdown 报告，它很容易看串表格行列、把内部额度上限（`20,000 × 40% = 8,000` 元）直接当成可采购档位（媒介只卖 6,000 / 15,000 整档），甚至随便给没查过的推测贴个角标；而且一旦事后撤掉某成员的商业报价权限，如果旧聊天记录里的引用详情不做实时复核，敏感报价原件依然会被翻出来。

### 1.2 核心术语大白话速查表

> 下面这些词在技术方案和代码里会反复出现，先花 1 分钟看懂它们的大白话含义，后面读起来就毫不费力。

| 术语 / 缩写                                               | 大白话解释                                                                                                                                           | 在第 23 课里的作用                                                                             |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| **Agentic Search（自主多轮检索）**                        | 不写死“先查啥、查几次”，让模型每看完一轮返回结果，自己发现还缺什么线索、再决定下一步去哪查或什么时候停                                               | 串起正式指标、业务 SQL、企业制度、历史周报、外部资料五类来源的跨源调查                         |
| **`pgvector` 与混合检索（`hybrid` / `lexical`）**         | PostgreSQL 里的向量插件；把“关键词精确打分（BM25）”和“语义相似度打分（向量余弦）”拼在一起查                                                          | 既能用精确文号秒定位条款，又能听懂业务口语；没配向量模型时自动退回 `lexical` 词法检索          |
| **RRF（倒数排名融合）**                                   | 两张排行榜合并的简单公平算法：某段落排第 `r` 名就给 `1 / (60 + r)` 分，把词法和向量两边的分数相加再重排                                              | 不用费劲对齐 BM25 分数和余弦距离的量纲，两边都靠前的段落自然排最前                             |
| **两步检索（`search_documents` + `read_document`）**      | 先用“目录检索”拿最多 3 条 ≤ 180 字短摘要和临时取件号 `ref`，看中了再按 `ref` 翻开原文和相邻段（`offset = -1/0/1`）                                   | 防止一次塞进十几段长文撑爆上下文，又能精准回看表头、单位和附批例外                             |
| **封版时点 `knownAt` 与业务适用日 `businessDate`**        | `knownAt`（K 时点）决定“开会这一刻哪些事已经发生、哪些制度已经审批发布”；`businessDate` 决定“办哪天/哪个月的业务，该套用哪版规则”                    | 挡住未来未发布的制度和未来交易数据；同时允许查历史日期时找回当时生效的旧版制度（如 `K-17` v1） |
| **资料快照固定（`Pin` / `collectionDigest`）**            | 一次 Run 启动时把当前可读文档包版本钉死成一份只读快照（带 SHA-256 指纹）                                                                             | 保证同一次分析里前后多轮检索看到的文档版本一致，不会前半轮看 v1、后半轮突然变 v2               |
| **证据签收与封闭算子（`verify_batch` / `verify_draft`）** | 工具结果返回先由服务端验真存成私有证据；模型交稿时不许自己瞎算，只能提交“引用哪个单元格/哪句原文 + 用什么加减乘除算子”的结构化草稿，由服务端重算核验 | 把“模型擅长找线索与推理”和“程序擅长精准取值与算账”彻底拆开，消灭编数和编角标                   |
| **防伪引用清单（`RunCitations` + `textDigest`）**         | 服务端统一插 `[1][2]` 后，对整篇正文算 SHA-256 指纹并记录每个角标的字符起止位置，前端核对无误才变可点击按钮                                          | 防止模型伪造 `[1]`、防止消息版本和引用目录串台，点开时实时复核权限                             |

### 1.3 整课全景图（从知识入库到可点击溯源角标）

```mermaid
flowchart TB
  Upload["管理员在 Web 上传文档（MD/TXT/PDF）"] --> Parse["解析规范化与按标题分段（≤256段）"]
  Parse --> EmbedAPI["调 Agent 受信向量接口（text-embedding-3-small 1024维）"]
  EmbedAPI --> SaveDB["原子写入 Web PostgreSQL + pgvector"]

  Ask["用户在 Chat 提出复杂经营问题"] --> PinRun["固定本次 Run 的语义清单与资料快照 Pin"]
  PinRun --> Loop["主 Agent 自主多轮补查（按信息缺口选源）"]
  Loop --> MultiSrc["五类授权来源：正式指标 / 零售明细SQL / 制度 / 周报 / 外部资料"]
  MultiSrc --> Hybrid["文档检索：先过滤权限与时效 → BM25 + pgvector RRF 融合"]
  Hybrid --> ReadDoc["先返3段短摘要与ref → 按需 read_document 回读原文与邻段"]
  ReadDoc --> Control["SearchDispatch 去重缓存/熔断 + SearchProgress 无进展与预算止损"]
  Control --> BatchVerify["verify_batch：核验哈希与查询指纹，签收私有不可变证据"]
  BatchVerify -->|"尚有关键缺口且有预算"| Loop
  BatchVerify -->|"证据已齐或触及止损"| Draft["模型提交结构化草稿（SearchDraft / ComparisonBrief）"]
  Draft --> DraftVerify["verify_draft：服务端重取原值、执行封闭算子校验"]
  DraftVerify -->|"发现可补缺口或校验不通过"| Loop
  DraftVerify -->|"通过或降级安全部分交付"| Publish["服务端统一编角标并计算正文 textDigest 发布"]
  Publish --> Frontend["前端 CitedAnswer 核对 SHA-256 渲染角标，点击实时鉴权看原文"]
```

顺着图读完本课的四段主线：

1. **先把企业资料管起来（离线入库线）**：Web 负责知识库/文件/分段管理与 pgvector 存储，但绝不碰 OpenAI 密钥；需要向量化时调 Agent 内部受信接口，全部向量就绪后再同事务提交。
2. **让模型自己按缺口多轮查（Agentic Search 线）**：模型围绕经营问题跨五类来源动态补查；文档检索遵循“先过滤权限与时效 → 双路混合召回 → 先拿短摘要再按 `ref` 读原文”，中间全程由 `SearchDispatch` 和 `SearchProgress` 管去重、熔断、防原地打转和留出交付预算。
3. **工具结果先签收、草稿由程序重算（循证核验线）**：每批工具结果返回先过 `verify_batch` 锁进私有证据库；模型交稿只能引用已签收证据并交给 `verify_draft` 复算核验，缺关键事实就打回继续查，实在修不好或预算用完就自动降级成诚实的“部分交付”。
4. **角标统一编号、点击实时鉴权（前端防伪线）**：正文里的 `[1][2]` 全由服务端生成并附带正文 SHA-256 指纹；前端校验通过才渲染成可点按钮，用户每次点开角标，服务端都要再查一遍当前权限和分段状态，撤权或改段立刻拦住。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：Web 知识库与 `pgvector` 混合检索（权限与时效永远排第一）

1. **没它会怎样**：企业制度、周会纪要、外部报价散落在本地文件里，模型只能查数据库数字却不懂业务规矩；如果硬塞一个只做向量检索的裸库，查文号不准、听口语漏召回，还会把无权查看或尚未审批生效的文件泄给模型。
2. **核心思路（大白话）**：**Web 管数据与权限，Agent 管模型与密钥；每次检索先画“合法圈子”，再在圈内做“词法 + 向量”双路融合。**
   - **入库三层表（`web/main` 迁移 `0009 → 0010`）**：`web.knowledge_base`（知识库）→ `web.knowledge_file`（保留原文件 `bytea`、处理状态 `processing/ready/failed` 与 `attempt` 租约）→ `web.knowledge_chunk`（每段正文、`section_hash`、启停开关 `enabled` 与 `public.vector(1024)` 向量同表存储）；同时保留 `web.document_vectors` 承接离线发布包向量。
   - **安全过滤永远先于打分**：收到查询后，Web 先用 `visibleDocuments()` 按 6 道硬条件筛出当前可读文档——① 租户与工作区归属 + `module.analysis` 权限；② 当前工作区资料策略启用；③ 显式受众成员组（`audienceWorkspaceId`，连平台管理员也要看显式成员关系）；④ 发布时间 `publishedAt <= knownAt`；⑤ 需要审批的制度必须 `approvedAt <= knownAt`；⑥ 业务日期落入有效期 `validFrom <= businessDate < validTo`。
   - **双路召回 + RRF 融合 + 保留冲突版**：只在合法文档集合里，一路跑分字段 BM25（中文按相邻双字 bigram 切分 + 业务词表扩展，文号 / 标题章节 / 别名 / 正文权重 `6 / 3 / 2 / 1`，命中精确文号直加 1000 分）取 Top 10；另一路在 PostgreSQL 里通过 `JOIN eligible` 约束范围，用 pgvector `<=>` 余弦距离取 Top 10；然后按 RRF 公式 `1 / (61 + i)`（`i` 从 0 开始，等价于 `k=60`、排名从 1 起）融合排序，精确文号继续置顶。最巧妙的是**冲突保护**：如果两版生效条款对同一章节有分歧，系统会把另一版紧挨着放进前 3 条里，防止被低分段落挤掉。
3. **拿一个真实例子走一遍**：
   - 2025 年 10 月 9 日，模型搜索“这笔钱能动几成”（`businessDate` 默认取 `knownAt` 对应的 `2025-10-09`）。
   - 过滤阶段：`K-17` 第 1 版已过期、下月未审批制度被直接排除，只有生效中的 `K-17` 第 2 版进入候选；词法路经词表扩展把“几成”映射到“比例/额度”，向量路用 `text-embedding-3-small` 1024 维向量算余弦距离，RRF 融合后精准命中 `K-17` 第 2 版第 1～2 节，返回 ≤ 180 字短摘要和 `ref`。
   - 如果用户明确要查历史（`businessDate="2025-07-15", historical=true`），过滤窗口自动切到 7 月 15 日，又能把当时生效的 `K-17` 第 1 版找回来；如果本机没配通 OpenAI Embedding，Agent 捕获 `EmbeddingUnavailable` 后省略 `queryVector`，Web 自动平滑退回 `retrievalMode: "lexical"` 词法检索，业务不断。
4. **关键参数与出事兜底**：

| 关注点                     | 当前实现规则                                                                                                                                                                                                                   | 为什么要这样兜底                                                                           |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------ |
| 上传与切片上限             | 支持 `md / txt / pdf`，单文件 ≤ `5 MiB`，PDF ≤ `300 页`，正文 ≤ `150,000` 字符；Markdown 保留 1～6 级标题，自然段合并目标约 `600` 字、超长段每 `900` 字切开，单文件 ≤ `256` 段、单段 `1～8192` 字；工作区最多 `512` 份检索文档 | 防止恶意大文件或异常 PDF 撑爆内存；保留章节标题让每段都带完整语境                          |
| 向量生成与超时             | 固定 `text-embedding-3-small`（`dimensions=1024`），每批 ≤ `32` 条；Agent 调 OpenAI 超时 `25s`，Web 等 Agent 超时 `35s`；严格校验返回模型名、条数、1024 维、有限值和非零向量                                                   | 密钥只留在 Agent 的 `SecretStore`，Web 和浏览器永不接触；严检返回值防止写入 NaN 或错维向量 |
| 并发索引与一致性           | 索引前领取 `attempt` UUID，耗时解析和向量化放在**数据库事务之外**，最后短事务核对 `attempt` + `pg_advisory_xact_lock` 写表；处理超 `6 分钟`可由新尝试接管；编辑分段走 `revision` 乐观锁                                        | 几十秒的模型网络请求绝不霸占数据库连接池；并发点击重试不会互相覆盖出脏分段                 |
| Embedding 不可用或分段停用 | Agent 检索捕获 `EmbeddingUnavailable` 自动降级 `lexical`；管理页检索测试返回可重试错误；编辑/停用分段后，`authorizedSnapshot()` 按 `(sectionId, sectionHash)` 实时剔除旧快照中的失效段落                                       | 向量服务抖动不影响核心经营分析；管理员一旦改文或停用，旧引用立刻失效不再外泄               |

---

### 2.2 轮子二：“先搜后读”的文档工具与五源自主补查（让观察驱动下一问）

1. **没它会怎样**：如果 `search_documents` 每次都把 10 篇制度全文倒进上下文，三轮下来模型窗口就满了；如果靠人工在代码里写死查询顺序（“先查周报 → 再查采购 → 再查制度”），换个业务问题（比如财务对账或门店返补）流程就全废了。
2. **核心思路（大白话）**：**把“查目录卡片”和“翻书读正文”分开，让模型拿着新发现的线索自主决定下一跳。**
   - **`search_documents`（查目录）**：参数为 `query`（必填，≤ 256 字）+ 可选 `kind`（`knowledge / history / external`）、`entity`、`businessDate`、`historical`。最多返回 3 条 ≤ 180 字短摘要、元信息（版本、发布方、有效期）和一个本 Run 专用的 UUID `ref`。
   - **`read_document`（翻正文）**：凭本 Run 已签发过的 `ref` 读取完整原段，还支持 `offset = -1 / 0 / 1` 顺手翻看上一节（例如表格表头或适用前提）或下一节（例如附批例外条款）。
   - **五类来源统一编排**：加上第 22 课沉淀的正式语义工具（`search_semantics`、`get_metric_definition`、`resolve_semantics`、`query_metric`，本课新增可复用指标 `fulfillment.allocation_insufficient_rate` 锁库缺货率）和 K 时点只读副本 `database_query`，模型可以像真实分析师一样，从一条线索顺藤摸瓜查到另一条。
3. **拿一个真实例子走一遍（华东跑鞋引流款：一条实收记录如何改变结论）**：
   - **起点**：用户只问“节后第一场会，华东小程序那笔跑鞋引流款怎么批？”，没给 SKU、采购单号或文号。
   - **第 1 跳（正式指标 + 周会待办）**：调 `query_metric` 查华东小程序 7/8/9 月支付 GMV（`352,968.20 / 73,684.75 / 204,550.95` 元）与净 GMV（`293,736.05 / 19,810.70 / 180,840.20` 元），证伪“一直在掉”，确认 9 月已反弹；同时搜历史产物命中 `H-0912` 周会待办 3，锁定具体对象是 **SKU 435（逐风·晨跑 R100 黑 EU 42）**、**苏州华东配送中心（地点 7）**、故障窗 9 月 7–11 日和挂账余额 **20,000 元**。
   - **第 2 跳（制度改变取数窗口）**：搜并读《履约异常复盘手册》`K-08`，发现硬规定——“恢复验收窗从**原采购实际收货日**起算 5 个自然日，临时调拨不算”。
   - **第 3 跳（明细补查翻盘）**：带着 SKU 435 查 `database_query`，查到采购单 `DOC13392` 原计划 9 月 6 日到 400 件、9 月 4 日改期到 9 月 16 日、9 月 14 日临时调拨 80 件、**9 月 16 日原采购实际收货 400 件**。于是模型动态把恢复窗定在 **9 月 16–20 日**，查得锁库短缺从 `68/68` 降到 `0/57`、支付 `52` 单（实付 `18,673.20` 元），但带活动标记的浏览会话为 `0`（尚缺付费归因样本），10 月 8 日日结可用 `406` 件。
   - **第 4 跳（制度额度 + 外部整档 + 调休日历收口）**：读《复投办法》`K-17` 第 2 版，确认满足试投条件、不满足全量放量条件，按 40% 得内部上限 **8,000 元**；读《媒介排期函》`E-1009`，对方只卖 `6,000 / 15,000` 整档且今日 `15:00` 截止，于是建议签 **6,000 元体验档、保留 14,000 元**；再读 `E-CAL-2025` 确认 10 月 11 日（周六）是调休工作日，把复核日精准定在 **10 月 11 日 10:00**。
4. **关键参数与出事兜底**：

| 关注点                 | 当前实现规则                                                                                                                                                                            | 为什么要这样兜底                                                                         |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `ref` 防伪与作用域绑定 | `reference_id(run_id, source) = uuid5(run_id, "document:" + digest(source))`，回读前必须在当前 Run 的 `assistant_message.source_refs` 里查到原记录                                      | 防止模型自己瞎编 UUID 或拿上一轮/别的会话的 `ref` 跨会话套取文件                         |
| 响应完整性与哈希核验   | `DocumentTools.checked_rows` 强校验 `collectionDigest`、`knownAt`、租户/工作区/RunId 一致；`read_document` 额外要求 `sha256(text) == sectionHash`                                       | 保证网络返回没有被串包或篡改；原段文本与签名摘要一丝不差                                 |
| 邻段读取边界           | `offset` 仅允许 `-1 / 0 / 1`；越界或当前无权直接返回空并抛 `ToolRejected("document_unavailable")`                                                                                       | 既方便补看表格表头和附批，又不让模型无限拉通整份机密文件                                 |
| 异常状态语义分离       | 空命中返 `status: "empty"`；429 映射 `rate_limited`（保留 `retryAfterSeconds`、可重试）；503 映射 `document_service_unavailable`（可重试）；403 映射 `document_unavailable`（不可重试） | 让模型清楚区分“真的没搜到”“暂时故障可等会再试”“没权限别白费劲”，且不泄露无权文档是否存在 |

---

### 2.3 轮子三：搜索控流与预算止损（`SearchDispatch` + `SearchProgress`）

1. **没它会怎样**：放开多轮自主检索后，最容易出现三大线上事故——① 模型反复发几乎一样的查数/检索请求白烧工具额度；② 下游文档服务挂了返回 503，模型换着花样问 20 次把下游打死；③ 一直搜到最后一步，把步骤、时间或 Token 全花光了，连生成最终回答的预算都没剩。
2. **核心思路（大白话）**：**给多轮搜索装上“去重缓存、故障熔断、防原地打转、留足交卷时间”四道刹车。**
   - **权限感知的去重缓存（`SearchDispatch`）**：对只读查询工具，把 `(runId, owner, pin, tool, 规范化参数)` 再拼上当前实时拿到的 `accessDigest` 做缓存键。只要条件和权限都没变，重复查直接从私有账本 `search-cache/<key>` 返回已签收结果，**不扣工具次数**；一旦权限发生变化，`accessDigest` 立刻改变，旧缓存自动失效绝不越权复用。
   - **瞬态重试与服务熔断**：遇到 `TRANSIENT` 故障（503、429、数据库/语义/文档服务暂不可用），单次调用在剩余时间内最多自动重试 1 次；如果文档服务连续 2 次已落账故障（`outage`），立刻进入至少 `30 秒`冷却熔断（抛 `source_blocked`），冷却期满只放行 1 次探针（`serviceProbe`），探针再败就彻底封住该分支。
   - **去噪指纹防原地打转（`SearchProgress`）**：模型有时换个小参数反复查，结果拿回来的事实跟之前一模一样（只是每次生成的 `resultId` 或 `elapsedMs` 不同）。`fact_value()` 会先把 `resultId / callId / elapsedMs / evidenceId / query_ref` 这些易变外壳剥掉再算指纹；一旦所有必查目标分支连续 **2 批**没有新指纹入账，直接置 `stop_reason = "no_progress"` 叫停。
   - **交卷预算预留（`delivery_reserve`）**：每轮查完都会算一遍还剩多少步、多少秒、多少 Token 和费用——只要再查一轮就可能不够做最后一次生成，立刻切入交付阶段，宁可交一份清晰的阶段性答卷，也不让任务在终点线前超预算崩掉。
3. **拿一个真实例子走一遍**：
   - 假设模型规划了必需目标 `指标（source="semantic"）`，连续 3 步调 `query_metric`，每次返回的 `resultId` 分别是 `"0"、"1"、"2"`，但核心数据行都是 `[[1]]`。
   - 第 1 步：`fact_value()` 剥掉 `resultId` 后指纹首次出现 → 记为有新增事实，`stalled["指标"] = 0`。
   - 第 2 步：指纹已在 `seen` 集合中 → 无增益，`stalled["指标"] = 1`。
   - 第 3 步：还是老指纹 → `stalled["指标"] = 2` 达到阈值，`SearchProgress` 立刻把 `stop_reason` 标为 `"no_progress"`，不再允许模型原地空转，直接催促它进入交付。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则                                                                                                                               | 为什么要这样兜底                                                      |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| 缓存键与权限联动 | `search_documents / search_semantics` 的 `query` 会先折叠多余空白；SQL 严格保留大小写与字面量；所有只读缓存键强制拼入实时 `accessDigest`   | 防止多敲个空格就击穿缓存，同时绝不破坏 SQL 语义，更防撤权后命中旧缓存 |
| 重试与熔断阈值   | 瞬态错误单次调用最多 1 次重试（遵循 `retryAfterSeconds`）；文档服务连续 `2` 次 outage 触发 `max(30s, retryAfterSeconds)` 退避熔断          | 扛住偶发网络抖动，同时防止下游宕机时 Agent 疯狂重试引发雪崩           |
| 无进展停机阈值   | 必查分支连续 `2` 批无新事实指纹 → `no_progress`；无工具调用的纯重复规划连续 `2` 次 → `no_progress`；必需目标全部不在允许来源内 → `blocked` | 及时打断模型“复读机式规划”或“反复查不出新东西的死循环”                |
| 交卷预留公式     | 触发条件：`steps + 1 >= limits.steps`，或剩余时间 `<= 25 秒`，或剩余 Token/费用不足“整窗输入 + 框架上限 + 2 倍输出上限（单次上限 `8192`）” | 保证最后一轮总有足够时间和配额把已经查到的事实整理交付出去            |

---

### 2.4 轮子四：证据签收、封闭验算与防伪引用（`verify_batch` + `verify_draft` + `CitedAnswer`）

1. **没它会怎样**：就算前面把五类资料都找齐了，如果直接让模型自由生成最终回答，还是会遇到四大经典幻觉——把搜索摘要当全文乱解读、把 18,673.20 元抄错或单位换错、自己编个 `[3]` 却根本没对应来源，或者事后撤权时旧页面依然能点开原文。
2. **核心思路（大白话）**：**先让程序把真实证据锁进保险箱，再让模型交“带坐标的公式草稿”，最后由服务端统一算账、编角标并打上防伪封条。**
   - **第一关·工具批次签收（`verify_batch`）**：工具刚返回、还没喂给模型前，服务端就在事务里验真——SQL/指标必须核对 `SemanticMetricOffer` 里落盘的查询指纹和连接修订号，文档必须核对 `sectionHash` 和 `collectionDigest`。验完存入私有记录 `search/evidence/<uuid>`，只给模型短键（如 `e1_1`）和列名/单位元信息。**特别硬核的一条规矩**：`search_documents` 返回的摘要会被标成 `kind = "candidate"`，在构造可引用清单 `permittedReferences` 时会被直接排除，**模型想引用制度条款，必须老老实实调一次 `read_document` 读原文**。
   - **第二关·封闭算子验算（`verify_draft` + `search_claims.py`）**：模型交稿时提交结构化 JSON（`SearchDraft`，或面向对比拆解的 `ComparisonBrief`），里面每条断言 `Proposal` 必须指明 `evidenceId` + 封闭算子（基础核心算子包括 `cell` 取单元格、`quote` 原文精确摘录、`measure` 提取带单位数值、`as_yuan` 分转元、`multiply / subtract / sum / compare / test_hypothesis / series / gap`，`retail` 场景包另挂 `event_window / next_workday / whole_tier`）。服务端不信模型口述的数字，而是亲自去私有证据里按行号列名取原值、按 `Decimal` 精确算结果；如果发现引用悬空、算术/单位对不上，或有可补事实缺口（`SearchGap`），直接把精确报错打回循环让模型补查或修订。
   - **第三关·兜底安全部分交付（`partial_delivery`）**：万一模型改了多次草稿还是格式坏了或过不了校验（格式已修复 1 次再坏，或非补查修订累计达 4 次），或者预算耗尽，系统绝不把未经核验的草稿糊弄发给用户，而是由 `partial_delivery` 直接从本 Run 已签收的私有证据里挑出经过核验的事实，再附上未完成的目标缺口列表，组装出一份诚实、可溯源的部分回答。
   - **第四关·服务端编角标 + 前端 SHA-256 防伪（`publish_citations` + `CitedAnswer`）**：草稿全部验过之后，服务端按正文出现顺序插入 `[1]`、`[2]`，把整篇正文的 UTF-8 字节算成 `textDigest`（SHA-256），记录每个角标的 Unicode 码点起止区间 `[start, end)`，连同详情一起存进 `search/answer/<revision>`。前端 `CitedAnswer` 收到正文和引用目录后，必须用浏览器 `crypto.subtle.digest("SHA-256")` 和 `Array.from(source)` 逐项验证匹配，才把 `[n]` 渲染成可点击按钮；用户点开按钮时，服务端 `read_citations` 再次实时调用 `allows()` 复核当前权限和正文摘要。
3. **拿一个真实例子走一遍（一次角标从出生到点开）**：
   - 模型交稿里写一条 `cell` 断言引用 `e1_1` 第 0 行 `paid_gmv` 列，一条 `quote` 断言引用 `K-17` 第 2 版的“试投额度不超过余额 40%”。
   - `verify_draft` 从私有证据取回原值并重算出内部上限，拼出最终正文并在对应位置插入 `[1]`、`[2]`，保存 `textDigest` 与 `anchors`。
   - 前端渲染时调用 `validAnchors()`：核对 `messageId`、`revision`、正文 SHA-256 一致，且 `chars.slice(start, end).join("") === "[1]"` → 渲染成蓝色可点击角标。
   - 经理点击 `[2]` → 请求 `GET /api/web/v1/analysis/runs/{runId}/citations/{citationId}` → 服务端实时核验当前用户仍有该工作区与受众组权限且分段哈希未变 → 弹窗展示核验状态（如“已核实”）、结论、计算说明、来源版本、定位与原文摘录。如果管理员随后把该员工移出报价组或停用该分段，再次点击角标立刻返回 404，前端显示“当前无法查看这条引用”。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                                                                                                                       | 为什么要这样兜底                                                                   |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| 摘要 vs 原文权限边界 | `search_documents` 签收为 `kind="candidate"`，不可作为最终断言依据；仅 `read_document` 原文进入 `permittedReferences`                                                                                                              | 防止模型看半截 180 字预览断章取义（比如漏掉后半句的例外条款）                      |
| 草稿修复与降级门槛   | 格式错误修复上限 `1` 次；同一证据集下的修订上限 `4` 次；触发 `SearchGap` 且还有预算则切回 `query` 补查，否则降级 `partial_delivery`                                                                                                | 给模型合理纠错机会，同时防止无限重试死循环，保证最坏情况也能交出已核实的事实和缺口 |
| 引用与权限分页防超限 | 每次调用 Web `verify` 接口最多 `64` 条引用且请求体控制在 `60 KiB` 内；跨页校验要求每页返回的 `accessDigest` 完全一致，任一页变了立刻 fail-closed 拒放；单 Run `source_refs` 超过 `MAX_SEARCH_REFS` 自动封锁为 `source_set_blocked` | 避免跨页检查期间权限悄悄变更造成“半放行”；防止海量引用撑爆内部 HTTP 64 KiB 限制    |
| 前端防串版校验       | `validAnchors` 强校验：`messageId`、`revision`、正文文本相等、UTF-8 `SHA-256`、`anchors` 递增不重叠、Unicode 码点切片等于 `[ordinal]`                                                                                              | 彻底杜绝流式更新、消息刷新或恶意文本里手写 `[1]` 冒充官方可点击引用                |

---

## 3. 代码导览（不用啃全仓，只看这 6 个文件）

### 3.1 核心文件地图

按 Git 增量统计，第 23 课从 `compass/L22-complete` 到 `compass/L23-complete` 一共改动了 **127 个文件（+16,185 行）**，包含 Web 数据库迁移升级脚本（`0009/0010`）、前端知识文档管理台、OpenAPI 契约派生与大量单测。但**真正扛起核心架构的只有下面这 6 组文件**（横跨 Agent 与 Web 两侧）：

| 对应概念           | 文件路径                                                                                                                                                 | 核心类 / 函数                                                                             | 一句话说清它干嘛                                                                                        |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| 向量密钥与先搜后读 | [embeddings.py](../../../apps/agent/src/compass_agent/documents/embeddings.py)、[service.py](../../../apps/agent/src/compass_agent/documents/service.py) | `embed`、`DocumentTools.run`、`checked_rows`、`verify_documents`                          | 封装 OpenAI 1024 维向量调用；实现 Run 内 `ref` 反查、Embedding 失败降级词法、回读哈希校验与分页权限重验 |
| 文件解析与快照过滤 | [indexing.ts](../../../apps/web/src/server/modules/documents/indexing.ts)、[library.ts](../../../apps/web/src/server/modules/documents/library.ts)       | `parseFile`、`vectors`、`knowledgeCatalog`、`authorizedSnapshot`                          | 解析 MD/TXT/PDF 并按标题分段；每批 32 段调 Agent 向量化；维护 512 文档上限与旧快照的实时失效过滤        |
| 权限前置混合检索   | [search.ts](../../../apps/web/src/server/modules/documents/search.ts)、[documents-handler.ts](../../../apps/web/src/server/http/documents-handler.ts)    | `readable`、`searchDocuments`、`readDocument`、`internalDocuments`                        | 先按成员/受众/封版时点/有效期过滤，再做分字段 BM25 + pgvector `<=>` + RRF 融合并保留冲突版本            |
| 搜索控流与预算止损 | [search_control.py](../../../apps/agent/src/compass_agent/context_runtime/search_control.py)                                                             | `SearchDispatch`、`SearchProgress`、`fact_value`、`delivery_reserve`、`search_messages`   | 权限感知的去重缓存、两连故障 30 秒熔断、去噪指纹判无进展、交卷预算预留与重开历史观察                    |
| 证据签收与草稿验算 | [search_verification.py](../../../apps/agent/src/compass_agent/context_runtime/search_verification.py)                                                   | `verify_batch`、`verify_draft`、`partial_delivery`、`publish_citations`、`read_citations` | 核验工具回执存入私有证据；用封闭算子复算草稿或降级部分交付；发布与实时鉴权读取引用清单                  |
| 前端防伪角标渲染   | [cited-answer.tsx](../../../apps/web/src/components/cited-answer.tsx)                                                                                    | `validAnchors`、`CitedAnswer`                                                             | 浏览器端校验正文 SHA-256 与 Unicode 码点区间，匹配后把 `[n]` 渲染成可点按钮并弹窗溯源                   |

### 3.2 最值得看懂的两段核心代码

**片段 1：RRF 混合融合 + 精确文号置顶 + 冲突版本防挤出（`apps/web/src/server/modules/documents/search.ts` 第 138～173 行原文）**

```ts
if (semantic.length) {
  const key = (r: (typeof candidates)[number]) =>
    JSON.stringify([r.d.docId, r.d.version, r.s.sectionId, r.s.sectionHash]);
  const fused = new Map<string, number>();
  for (const list of [ranked.slice(0, 10).map(key), semantic]) {
    list.forEach((k, i) => fused.set(k, (fused.get(k) ?? 0) + 1 / (61 + i)));
  }
  ranked = candidates
    .filter((r) => fused.has(key(r)))
    .sort(
      (a, b) =>
        Number(query.includes(b.d.docId.toLowerCase())) -
          Number(query.includes(a.d.docId.toLowerCase())) ||
        fused.get(key(b))! - fused.get(key(a))! ||
        b.score - a.score ||
        key(a).localeCompare(key(b)),
    );
}
// When two effective editions disagree on the same clause, keep the counterpart
// beside the hit so that lower-ranked sections cannot crowd it out of the preview.
const selected = new Set<(typeof ranked)[number]>();
for (const hit of ranked) {
  selected.add(hit);
  if (selected.size === 3) break;
  for (const peer of ranked) {
    if (
      peer.d.docId === hit.d.docId &&
      peer.d.version !== hit.d.version &&
      peer.s.heading === hit.s.heading &&
      peer.s.sectionHash !== hit.s.sectionHash
    )
      selected.add(peer);
    if (selected.size === 3) break;
  }
  if (selected.size === 3) break;
}
```

大白话拆解这短短 30 行里藏着的四个巧思：

1. **四元组唯一身份**：用 `[docId, version, sectionId, sectionHash]` 唯一锁定一个段落，把管理表 `knowledge_chunk` 和离线发布表 `document_vectors` 的结果无缝对齐去重。
2. **极简无量纲融合**：BM25 取前 10、pgvector 取前 10，两边按位次 `i` 各加 `1 / (61 + i)`（因为 `i` 从 0 起，第 1 名就是 `1/61`），既不怕 BM25 分数飙到几千把向量盖过去，也不怕没传向量（`semantic` 为空）时出错——跳过整块直接走纯词法排序。
3. **精确文号绝对优先**：就算混合融合后，只要用户问句里直接点了文号（比如 `K-17`），命中该文号的段落依然排在最顶层。
4. **冲突条款并肩保留**：返回上限一共才 3 条，如果同一文号同一章节有两个**都在有效期内但正文不同**的版本，一旦命中其中一版，立刻把另一版拉进前 3 条紧挨着展示，绝不让冲突规则悄悄被挤出视野。

**片段 2：前端防伪角标校验（`apps/web/src/components/cited-answer.tsx` 第 14～35 行原文）**

```ts
export async function validAnchors(source: string, message: Message, index: Index) {
  if (
    !index.anchors.length ||
    (message.status !== "completed" && message.status !== "incomplete") ||
    index.messageId !== message.messageId ||
    index.revision !== message.revision ||
    message.content.text !== source
  )
    return false;
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(source));
  const digest = Array.from(new Uint8Array(bytes), (value) =>
    value.toString(16).padStart(2, "0"),
  ).join("");
  if (digest !== index.textDigest) return false;
  const chars = Array.from(source);
  let end = 0;
  return index.anchors.every((anchor) => {
    if (anchor.start < end || anchor.end > chars.length || anchor.end <= anchor.start) return false;
    end = anchor.end;
    return chars.slice(anchor.start, end).join("") === "[" + anchor.ordinal + "]";
  });
}
```

这段 22 行的前端防伪门禁把“模型瞎写 `[1]`”和“异步消息串版”彻底堵死：

1. **先对账本再验指纹**：必须同时满足消息已终态、消息 ID 和修订号一致、且整段文本的 UTF-8 SHA-256 与服务端下发的 `textDigest` 完全相等，差一个空格都不放行。
2. **中英文与 Emoji 不错位**：JavaScript 字符串默认的 `.length` 按 UTF-16 码元算（遇到部分 Emoji 会算成 2），这里专门用 `Array.from(source)` 按 Unicode 码点切分，和 Python 后端的 `body[start:end]` 严格对齐。
3. **单调不重叠 + 字面精确核对**：逐个确认每个 `anchor` 严格递增不重叠，且对应位置的原文切片正好就是 `[1]`、`[2]`，宁可退回普通纯文本，绝不把错误的点击事件绑到错的字上。

---

## 4. 朴素 RAG 写法 vs 本课企业级设计（最值得学的 4 个硬核取舍）

> 说明：当前工作区直接继承了官方 `compass/L23-complete` 基线（仅在后续第 24 课补了 20 行 `read_tool_result` 兼容），因此本节重点把“业务里最常见的朴素 RAG 做法”和“Compass 本课的企业级取舍”摆在一起对比，提炼 4 个真正决定安全、准确性与稳定性的架构差异。

### 取舍 1（安全与准确底线）：权限与时效过滤，放在检索之前还是检索之后？

- **朴素做法**：直接用用户问题去向量库查全库 Top-20，拿到结果列表后再用应用代码 `if (canRead && isEffective)` 过滤掉不该看的文档。
- **本课做法**（`documents-handler.ts:115-153`、`search.ts:14-34, 84-127`）：**硬过滤永远排在打分之前**。先通过 `visibleDocuments()` 按租户、工作区、显式受众成员组、封版时点 `knownAt`（发布且已审批）和业务日期 `businessDate` 算出可见段落清单，再以 `JOIN eligible` 约束 pgvector SQL，且 BM25 的文档频率 `df` 与平均长度也**只在可见集合内计算**。
- **为什么值得学 / 什么场景会踩坑**：搜完再滤有两个隐蔽大坑——① 万一向量 Top-20 全是别的部门或未生效版本，过滤完直接变空，合法文档被白白挤掉；② 在全库上算 BM25 词频会间接泄露无权文档的统计特征，且跨租户/未来审批文件一旦多漏过一道检查就会酿成越权事故。

### 取舍 2（省 Token 与查全率）：一次 Top-K 塞满全文，还是“两步先搜后读 + 混合降级”？

- **朴素做法**：把问题转成向量一次搜出 Top-5～10 段长文，不管用不用得上全拼进系统提示词；或者只做纯向量检索，一旦 Embedding API 报错整条链路就挂掉。
- **本课做法**（`documents/service.py:53-76`、`search.ts:138-178`）：① `search_documents` 每次最多给 3 段 ≤ 180 字短摘要，真需要核实条款、表头或附批时，再由模型调 `read_document(ref, offset=-1/0/1)` 精准回读原文和邻段；② 召回用分字段 BM25（精准文号直加 1000 分 + 业务词表扩展）与 pgvector 余弦做 RRF 融合，且 Embedding 不可用时自动平滑降级为 `lexical` 词法检索。
- **为什么值得学 / 什么场景会踩坑**：面对 12 份以上业务文档的跨源排查，一次塞全文既贵又干扰模型注意力；而纯向量遇到精确单号 `DOC13392` 或 `K-17` 经常召回飘移。两步检索 + 混合降级既省上下文、又允许模型用上一轮观察改写下一问，还能在外部向量接口波动时保住主业务不断。

### 取舍 3（防幻觉与防事后泄密）：让模型自由写数字与 `[1]`，还是“签收证据 + 封闭验算 + 双端防伪”？

- **朴素做法**：把查出来的表格和段落塞进对话，靠 Prompt 叮嘱模型“请准确引用并在句尾标注 `[1]`”，前端用正则把 `[1]` 变成弹窗。
- **本课做法**（`search_verification.py:292-415, 745-789`、`cited-answer.tsx:14-35`）：① 工具返回先经 `verify_batch` 核验指纹后锁入私有证据，且 `search_documents` 摘要只算 `candidate` 禁止直接当论据；② 模型提交结构化草稿，由服务端用 `Decimal` 封闭算子重取原值、重算金额，并由服务端插角标与计算 `textDigest`；③ 前端 `validAnchors` 验完 SHA-256 才渲染可点击按钮，点开时服务端再实时 `allows()` 复核当前权限。
- **为什么值得学 / 什么场景会踩坑**：经营批复里算错一位小数、把内部上限 8,000 当成采购档位，或员工撤权后还能点开旧记录里的合作报价原文，在企业里都是不可接受的硬伤。把“推理组织”留给模型、把“取值算账和权限门禁”交给确定性代码，才是企业级循证的正确边界。

### 取舍 4（跨服务安全与高并发）：Web 直接调 OpenAI 长事务写库，还是“密钥收敛 + 事务外网络调用 + `attempt` 租约”？

- **朴素做法**：Web 服务和 Agent 各配一套模型密钥；上传 PDF 后开一个大事务，在事务里解析、调 OpenAI 向量化再插表。
- **本课做法**（`embeddings.py:25-45`、`knowledge-handler.ts:34-89`）：① OpenAI 密钥只留在 Agent 的 `SecretStore`，Web 通过受信内部接口 `POST /v1/models/knowledge-embeddings` 借用向量能力；② `indexFile` 用短事务先领取 `attempt` UUID，**退出事务后再做文件解析和每批 32 段的外部向量调用**，全部拿到后再开第二个短事务核对 `attempt`、加工作区事务级咨询锁 `pg_advisory_xact_lock`、校验 512 文档容量并一次性写入全部 `knowledge_chunk`。
- **为什么值得学 / 什么场景会踩坑**：几十秒的外部模型请求一旦包在数据库事务里，高并发上传几份 PDF 就会瞬间耗尽连接池、拖垮整个 Web 平台；拆成“领取租约 → 事务外网络调用 → 核对租约原子提交”，外加 6 分钟超时可接管，既防并发写脏数据，又保证数据库连接秒级释放。

> [!NOTE]
> **补充视角（读方案文档不迷路：本课代码基线 vs 2026-11-22 方案演进）**\
> 如果你对照阅读 `compass-ref/mai-specs/973-lesson-23-agentic-search/design/TECH_DESIGN.md`，会发现老师在 2026-11-22 复盘后进一步提出了一套更通用的演进设计：移除 `COMPASS_SEARCH_WORKSPACES` 搜索开关、把文档 `pin` 延后到首次调用工具时执行、用通用内置工具 `final_answer(mode="plain" | "evidence")` 取代专用 `SearchDraft` 分支，并引入同主模型语义审阅。**需要心里有数：当前 `compass/L23-complete` 落盘源码仍是带 `SearchSnapshot` 与 `verify_batch / verify_draft` 的完整实现**；先用强约束把循证能力跑通、再向通用 Loop 抽象收敛，正是企业级架构典型的演进节奏。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑一遍单测，再故意破坏一个防原地打转的小细节看它怎么失效，比纯看文档记得牢十倍。

### 实验 1：一键验证 Agent 检索控流与 Web 混合召回单测（约 1 分钟）

在 Compass 仓库根目录分别运行 Agent 与 Web 两侧核心单测：

```powershell
# 1. Agent 侧：Embedding 鉴权、文档工具故障分类与分页重验、搜索控流与预算、证据签收与引用核验
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_document_tools.py apps/agent/tests/test_knowledge_embeddings.py apps/agent/tests/test_search_control.py apps/agent/tests/test_search_verification.py -q

# 2. Web 侧：权限/审批/版本前置过滤、冲突版本并列保留、Markdown 分段与旧快照改段失效
# （Windows PowerShell 下建议用 pnpm.cmd，避免脚本执行策略拦截 pnpm.ps1）
pnpm.cmd --dir apps/web exec vitest run tests/documents.test.ts tests/knowledge-library.test.ts
```

你会看到 **Agent 侧 36 项测试全绿 + Web 侧 3 项测试全绿**（均已在当前工作区实测通过），直接覆盖了：

- Embedding 管理接口对租户 `knowledge_manage` / 平台 `manage` 权限拦截；
- 文档工具对 429（保留 `retryAfterSeconds`）、503、403 的回执分级，以及取消请求时主动释放底层 HTTP Socket；
- 超过 64 条引用时的分页重验与 `accessDigest` 变化即时 fail-closed；
- 重复查询去噪指纹判 `no_progress`、交付预算预留 `delivery_reserve`、证据签收与引用核验；
- 未发布/未审批/被撤受众组文档在打分前被彻底过滤、有效冲突版本并列返回、修改/停用分段后旧快照失效。

### 实验 2：故障注入小实验——不剥离 `resultId`，无进展刹车会怎么失灵？（约 3 分钟）

1. **改哪里**：打开 [search_control.py](../../../apps/agent/src/compass_agent/context_runtime/search_control.py) 第 402～418 行的 `fact_value` 函数，把第 412 行的 `"resultId",` 临时注释或删掉。
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_search_control.py -q
   ```
3. **观察现象**：`test_replayed_batch_is_idempotent_and_new_result_id_does_not_reset_progress` 会立刻报红失败。原因是每次重复查询数据库或指标都会生成一个新 `resultId`，一旦指纹函数没把它剥离，系统就会误以为“每轮都拿到了新事实”，`stalled` 计数器每次都被清零，结果本该触发的 `stop_reason == "no_progress"` 永远不会到来，线上就会放任模型反复查同一份数直到烧光预算。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/context_runtime/search_control.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果你要在面试或架构评审里讲清“怎么把普通 RAG 升级为企业级 Agentic Search 与知识库”，顺着这四步讲最有说服力：

1. **业务痛点**：真实企业经营决策（比如批一笔华东跑鞋引流预算）不能只靠查一个数或搜一次 Top-K——它需要跨正式指标、业务明细、企业制度、历史周报和外部报价五类来源，而且下一问往往依赖上一轮查出的新线索（比如先读履约手册才知道不能拿临时调拨日算恢复窗，得去查原采购实收日）。同时还要防越权、防过期制度混入、防模型算错数和编引用。
2. **整体方案**：我在 Compass 里分四层落地——① **Web 知识库与混合检索底座**：三层表 + `pgvector(1024)`，密钥留在 Agent，检索前先按租户、显式受众组、封版时点 `knownAt` 和业务日期 `businessDate` 硬过滤，再做中文 bigram 分字段 BM25 + 向量余弦 RRF 融合，向量挂了自动降级词法；② **先搜后读的多源自主循环**：`search_documents` 只返 3 段 ≤ 180 字短摘要和 Run 内 `ref`，模型按需 `read_document(offset=-1/0/1)` 翻原文和邻段；③ **搜索控流与止损**：`SearchDispatch` 做权限感知去重缓存和两连故障 30 秒熔断，`SearchProgress` 用去噪指纹防原地打转，`delivery_reserve` 预留交卷预算；④ **循证核验与防伪引用**：工具返回先由 `verify_batch` 签收成不可变私有证据，模型提交结构化草稿经 `verify_draft` 用封闭算子重算核验，服务端统一插角标算 `textDigest`，前端 `CitedAnswer` 验完 SHA-256 才渲染可点击按钮，点开时实时复核权限。
3. **最硬核的几个防坑点**：① 权限和时效过滤必须在 BM25 和向量打分之前做，不能搜完再滤；② 同一章节存在多个有效冲突版本时，强制并肩保留在前 3 条，防止关键分歧被挤掉；③ 索引文档时把几十秒的解析和 Embedding 移到数据库事务之外，靠 `attempt` 租约和乐观锁保并发一致；④ `search_documents` 摘要只标 `candidate` 不能直接当结论依据，逼模型读原文。
4. **实事求是的验证边界**：Agent 侧 36 项单测和 Web 侧 3 项单测已全部跑通，覆盖权限过滤、混合融合、熔断降级、无进展刹车与证据签收；但完整 `pgvector` 数据库集成、真实 OpenAI Embedding `hybrid` 召回、以及主案例 5/6 次端到端全通过（官方验收记录也如实注明旧协议下投放复议完整业务通过率仍需持续调优），还需要在配置真实模型与 PostgreSQL 完整环境后继续闭环评测。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                         | 一两句大白话答法                                                                                                                                                                                                                                                                            |
| ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Agentic Search 和传统 RAG 到底差在哪里？什么时候值得上？**                         | 传统 RAG 是“固定流程查一次再答”，适合单文档问答；Agentic Search 是“把检索工具交给模型，根据上一轮观察动态决定下一问查哪、何时停”。只要问题跨多数据源、且后续查询条件依赖前一步结果（比如先查制度再决定去库里查哪几天），就值得上；简单单指标问法直接一步查完，绝不强行多轮折腾。            |
| **已经上了 `pgvector` 向量检索，为什么还要手写中文 BM25 和 RRF？**                   | 向量擅长听懂业务口语（“能动几成”找“比例/额度”），但对精确编号（`DOC13392`、`K-17`）很迟钝；BM25 恰恰相反，命中精确文号能直接拉到第一。用 RRF `1/(60+rank)` 融合既不用调两套分数的量纲，还能在 Embedding 接口宕机或未配置时无缝降级成词法检索，保证系统不断。                                |
| **为什么不直接把搜到的全文塞给模型，非要拆 `search_documents` 和 `read_document`？** | 一是为了省上下文预算，目录检索每次只给 3 条 ≤ 180 字线索，避免十篇无关长文把窗口塞爆；二是 `read_document` 支持 `offset=-1/0/1` 精准补看表头、单位和附批，还能在回读时逐段校验 `sectionHash` 并把真正读过的原文签收为可引用证据（没读原文的摘要不许拿来下结论）。                           |
| **为什么不让模型自己写 `[1]` 和算术结果，非要搞封闭算子和前端 SHA-256？**            | 模型擅长理解语义和找线索，但容易抄错单元格、算错单位或瞎贴角标。让模型只交带 `evidenceId` 和算子的结构化草稿，由服务端重取原值、重算并统一插 `[n]`、下发整篇正文的 `textDigest`，前端核对 SHA-256 和 Unicode 码点一致才变可点角标，能把“编数、编引用、消息串版”三个坑一次根治。             |
| **文档被改了、某段被停用了，或者员工报价权限被撤了，历史回答会泄密吗？**             | 不会。检索和回读每次都走 Web 来源所有者实时鉴权，历史快照也会经 `authorizedSnapshot()` 按最新 `(sectionId, sectionHash)` 实时过滤掉已修改或停用的段落；用户点开旧回答里的角标时，`read_citations` 会再次调用 `allows()` 复核当前身份与所有关联来源，只要权限或原段失效就立刻返回 404 拒读。 |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 1 分钟说清为什么不能“先全库召回再过滤权限/时效”，以及 `knownAt`（封版时点）和 `businessDate`（业务适用日）各自管什么。
- [ ] 我能讲清 BM25（中文双字分词 + 权重 `6/3/2/1`）+ pgvector `<=>` + RRF 融合的基本逻辑，以及为什么 Embedding 挂了能自动降级为 `lexical`。
- [ ] 我明白 `search_documents`（先给短摘要与 `ref`，标 `candidate`）和 `read_document`（回读原文与相邻段、验 `sectionHash`）为什么要分成两步。
- [ ] 我能说清 `SearchDispatch`（权限感知去重缓存 + 两连故障熔断）和 `SearchProgress`（剥离 `resultId` 做指纹判 `no_progress` + 预留交付预算）分别拦住了什么线上事故。
- [ ] 我明白为什么最终正文里的 `[1][2]` 要由服务端验算后统一编号，且前端 `CitedAnswer` 要核对 SHA-256 和 Unicode 码点、点开时服务端还要再鉴权一次。

**已验证 vs 待真实环境补齐的验证项（心里有数）**：

- **已在当前本地环境验证**：Agent 侧 36 项单测（`test_document_tools.py`、`test_knowledge_embeddings.py`、`test_search_control.py`、`test_search_verification.py`）与 Web 侧 3 项单测（`documents.test.ts`、`knowledge-library.test.ts`）全部通过。
- **待真实环境补齐验证**：
  - 在搭载 `pgvector/pgvector:pg17` 的本地 PostgreSQL 上执行 `pnpm db:provision -F web`、`pnpm db:migrate -F web`（落库 `0009/0010`），并跑通 `apps/web/tests/integration/knowledge-retrieval.integration.ts`；
  - 配置真实 OpenAI `text-embedding-3-small` Provider 并导入课堂知识库（`examples/showcases/lesson-23-east-gmv-rag/import_library.py`），实测 `retrievalMode: "hybrid"` 与管理页检索测试抽屉；
  - 启动前后端完整链路，在普通 Chat 复验华东跨源案例（核对 G1–G7 与引用角标弹窗、撤权拦截），并执行 Playwright E2E（`knowledge-catalog.spec.ts`、`search-citations.spec.ts`）。
