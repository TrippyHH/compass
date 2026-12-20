# 第 15 课学习笔记：搭建 Agent 执行内核

> **适用基线**：前置基线 `compass/L14-complete` → 官方完成点 `compass/L15-complete`（提交 `09c7537`，核心实现 `9560f9e` / `9b62205`；文中亦标注当前工作区 `practice/L25` 的演进落点，方便对照阅读）\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课把 Compass 分析 Chat 从“发一次问一次的 LLM 壳子”升级成了第一代**进程内单 Agent 执行内核**——用显式异步 ReAct 循环串联多轮受限只读查数与回答生成，配齐**单写者生命周期裁决（`RunControl`）**、**真·全链路取消与 SQL 清理确认（`cancel_safe` + `cleanup_unconfirmed`）**以及**两段强校验 `compass.run` v1 SSE 协议**，做到**能查真数、能看过程、能随时刹停、绝不脏提交**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

前四篇（第 11～14 课）我们已经建好了企业级 LLM Runtime，模型能选路、能重试、能记账也能看 Trace。但一旦让它做真实的“零售经营诊断”，只靠单次模型调用立刻会在三个地方翻车：

1. **一问一答查不了真数，随便给 SQL 又会越权撞库**：老板问“对比两周各渠道实付金额，变化最大的渠道主要是哪些商品贡献的？”——不查库，模型只能凭空编数字；一次查全表塞进提示词，上下文直接撑爆；如果写个简单 `while True` 让模型自由拼 SQL 跑在应用数据库上，模型不仅可能写错关联口径，甚至漏写租户过滤就能查出别家公司的数据。
2. **点了“停止任务”只是前端假装断开，后台还在狂花钱、锁数据库**：Demo 里的“停止”往往只是浏览器 `abort()` 掉 HTTP 请求。结果服务端的大模型还在继续吐 Token 烧钱，PostgreSQL 里的慢查询还在继续扫表占连接；更要命的是，如果“用户点停止”和“模型刚好生成完”在同一毫秒撞车，前端可能先显示“已终止”，下一秒又被迟到的回答盖掉，状态直接精神分裂。
3. **流式透传不设防，半截断流也能污染整段对话**：如果 Web 后端（BFF）只是把 Agent 的流原封不动透传给浏览器，一旦网络在中途断掉、模型吐出残缺工具调用、或者过程文本里恰巧带了“最终回答”四个字，前端可能提前把半截残话塞进对话历史，把未完成的残缺 CSV 放给用户下载，害得后续每一轮追问都带着脏数据越跑越偏。

### 1.2 核心术语大白话速查表

> 下面这些词在《企业级Agent工程架构实战营》第五篇方案和代码里会反复出现，先花 1 分钟看懂它们的大白话含义，后面读起来就毫无障碍。

| 术语 / 缩写                                | 大白话解释                                                                                                                 | 在第 15 课里的作用                                                                                          |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| **LLM Runtime vs Agent Runtime**           | LLM Runtime（第四篇）是“接通单次模型电话的接线员”；Agent Runtime（本课起）是“带着任务目标多轮查数干活的项目经理”           | 复用第四篇的模型路由、重试与观测，向上长出 Run/Step 编排、工具循环与停机收尾                                |
| **`Run` 与 `Step`**                        | 用户在 Chat 点一次发送就是一个 `Run`（最多 6 步、总限 180 秒）；每调一次主模型并执行它吐出的工具（最多 4 个）是一个 `Step` | 把混乱的聊天往返收口成可追踪、可限量、可关联 `modelCallId` / `toolCallId` 的执行单元                        |
| **显式同步 ReAct 循环**                    | 在一次 HTTP 请求生命周期内，用 Python `for` 循环推进“问模型 → 调工具 → 回填观察 → 再问模型”                                | M1 单 Agent 单工具场景下零黑盒框架开销，取消信号和资源归属一清二楚                                          |
| **`RunRegistry` 与 `RunControl`**          | 进程里的“任务花名册”和“单任务总闸”                                                                                         | `RunRegistry` 管最多 8 个活动 Run 和 128 条短期终态摘要；`RunControl` 在单事件循环内无 `await` 裁决唯一终态 |
| **`agent_dispatch` 模式**                  | 本课给第四篇 LLM 适配器开的“内部放行模式”                                                                                  | 适配器只拦协议残缺（断流、空/重 ID），把未知工具和非法参数交给执行器转成错误观察，让模型自己改错            |
| **`compass.run` v1 SSE 与 EOF 提交**       | Agent → BFF 和 BFF → Chat 共用的带编号事件信封；EOF 指 HTTP 响应流干净正常关闭                                             | 首包必先发 `run.started` 给足取消抓手；必须看到唯一 `run.finished` 且流干净 EOF 才提交回答和 CSV            |
| **`cancel_safe` 与 `cleanup_unconfirmed`** | PostgreSQL 驱动 `psycopg`（要求 `libpq >= 17`）带超时的数据库取消指令，以及“清理结果无法证实”的诚实终态                    | 点停止后真把数据库查询停掉并回滚；若清理超时或异常，宁可报 `cleanup_unconfirmed` 并销毁连接，绝不装没事     |

### 1.3 整课全景图（一次分析请求与在途停止的全链路）

```mermaid
flowchart TB
  UserSend["分析 Chat 发送问题与可见历史"] --> BffAuth["Web BFF 校验会话、工作区与 models.invoke 权限"]
  BffAuth -->|"授权事务结束后携可信头请求"| RunStart["Agent Run API 注册 Run 并先发首包 run.started"]
  RunStart --> Route["首轮路由选模并匹配工作区 Retail 只读绑定"]
  Route --> LoopCheck{"派发前检查：未停止且未超 180 秒？"}
  LoopCheck -->|"否"| CommitGate["RunControl.commit 无 await 裁决唯一终态"]
  LoopCheck -->|"是"| ModelStep["调用第四篇 LLM Runtime（agent_dispatch 模式）"]
  ModelStep --> ModelOut{"模型返回工具调用？"}
  ModelOut -->|"是（最多 4 个）"| ParamCheck{"工具名与参数白名单合法？"}
  ParamCheck -->|"否（0 次连库）"| ErrObs["按原 toolCallId 回填安全错误观察"]
  ParamCheck -->|"是"| RetailDB["独占连接只读事务 + 四重身份与 RLS 自检 + 参数化 SQL"]
  RetailDB --> OkObs["按原 toolCallId 回填有界观察并更新 CSV 候选"]
  ErrObs --> LoopCheck
  OkObs --> LoopCheck
  ModelOut -->|"否（有效最终回答）"| BuildCsv["从最近成功商品查询生成有界 CSV（最多 200 行/128 KiB）"]
  BuildCsv --> CommitGate

  UserStop["用户点击停止任务或浏览器断流"] --> CancelApi["独立 POST cancel 校验 OwnerKey 并调用 request_stop"]
  CancelApi -->|"取消在途模型流或发 cancel_safe 停 SQL"| Settle["等待退出 + 回滚关闭独占连接 + 收集清理回执"]
  Settle --> CommitGate

  CommitGate --> SseEnd["原 SSE 发唯一 run.finished 并干净关闭（EOF）"]
  SseEnd --> BffVerify["BFF 严校验 Schema、重编 seq、确认上游 EOF 后转发"]
  BffVerify --> ChatCommit["Chat 确认下游 EOF：自动折叠过程、渲染回答、挂出 CSV Blob"]
```

顺着图读完一次请求的四步主线：

1. **先发身份证再干活**：BFF 在数据库鉴权事务结束后携可信上下文调用 Agent；Agent 一注册好 `RunControl`，**在任何路由、模型或 SQL 动作之前先把 `seq=1` 的 `run.started`（带 `runId`）发回浏览器**，确保用户第 0 秒就有取消抓手。
2. **显式 ReAct 推进多轮查数**：首轮路由锁定主模型和配置版本（`binding_version`），后续每一步都在 `RunControl.perform()` 保护下调模型、校验工具参数、用独占只读连接查 Retail 数据库，并按原 `toolCallId` 写回观察结果；模型继续查下一轮，直到输出 `finalAnswer` 或撞上 6 步 / 180 秒红线。
3. **停止走独立控制面，终态由原流唯一裁决**：用户点“停止任务”发独立 `POST /cancel`，浏览器断流由 ASGI 独立监听捕获，两者都汇聚到 `RunControl.request_stop()` 取消当前活动阶段并做有界清理，最后统一由 `RunControl.commit()` 在无 `await` 区间里裁决唯一终态（`completed` / `failed` / `canceled` / `cleanup_unconfirmed`）。
4. **两段严校验 + 干净 EOF 才落袋**：Agent → BFF 与 BFF → Chat 共用 `compass.run` v1 协议；BFF 等上游干净 EOF 才放行下游终态，Chat 等下游干净 EOF 才折叠分析过程、渲染 Markdown 回答、把完整问答写入当前页追问历史，并把 Base64 CSV 解码为短寿命 Blob 下载项。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：显式异步 ReAct 执行内核与 `agent_dispatch` 接缝（让模型自己多轮查数）

1. **没它会怎样**：没有执行循环，模型只能盲答一次就收工；而如果直接把模型连到第四篇原有的 `strict` 适配器上，模型只要稍微手滑传错一个日期格式或编出一个不存在的工具名，适配器就会直接把整次请求判死刑，模型连自我纠正的机会都没有。
2. **核心思路（大白话）**：用一个“透明、可控、绝不自作主张”的原生异步 `for` 循环，把第四篇的能力接成多轮闭环。
   - **克制选型（见 ADR 0002）**：本课只有单 Agent、单工具和顺序调用，因此故意不引入 LangGraph 或第三方 Agent SDK，避免塞进第二套状态机、重试机制和取消所有权，全部直接复用第四篇 `RoutingService`、`ModelService`、`ReliableExecutor` 和 Trace。
   - **首轮定路 + 每步验版本**：Run 开头调用一次 `RoutingService.select_route()` 确定主模型、场景指令和是否开放工具（闲聊或模型不支持 `tools` 能力时自动走零工具纯回答）；之后每个 Step 调 `ModelService.prepare()` 都会重新核对 `expected_binding_version`，防止管理员在 Run 跑一半时下架或改配模型导致脏续接。
   - **新增 `agent_dispatch` 校验缝隙**：在 `llm/litellm_chat.py` 的 `complete_output()` 里区分两类错误——**协议硬错误**（断流、空 ID、重复 ID、没给工具列表却吐工具调用、`finish_reason` 与内容矛盾）照旧直接终止；**工具语义软错误**（未知工具名、参数 Schema 不匹配）在 `agent_dispatch` 模式下放行给 `AgentExecutor`，由工具分发层前置拦截（0 次查库），按原 `toolCallId` 打包成安全错误 JSON 回填给模型，下一 Step 模型就能自己修正参数或如实告知缺口。
   - **同轮多调用严格配对与续接**：如果模型在一个 Step 里一次吐出多条 `ToolCall`（最多 4 条），执行器先把整条含 `tool_calls` 的 `assistant` 消息记进 `AgentState.messages`，保存本轮密封的 `continuation_token`，再按顺序逐条执行并逐条追加带对应 `tool_call_id` 的 `role="tool"` 观察消息，完整满足供应商跨轮工具续接校验。
3. **拿一个真实例子走一遍**：
   - **输入**：用户在分析 Chat 发送“比较 2025-11-17 至 11-23 和 11-24 至 11-30 两周，哪个渠道的实付金额变化最大？变化主要来自哪些商品？”
   - **系统推进**：
     - 路由选出支持 Tools 的主模型并匹配工作区的 Retail 绑定，发出 `run.routed`；
     - **Step 1**：系统拼装代码内 `SYSTEM_PROMPT` + 可见历史 + 问题 + `retail_sales` Schema → 模型返回 `finish_reason="tool_calls"`，调用 `retail_sales(dimension="channel", period=[2025-11-17, 2025-11-24), compareTo=[2025-11-24, 2025-12-01))` → 查询返回全渠道实付对比（以 `compass/L15-complete` 方案中 `retail-dev-20261022b` 离线对照数据为例：POS 基准 `1,410,889` 分、比较 `543,596` 分、变化 `-867,293` 分；实际以当前本地发布库对照 SQL 为准）→ 写回观察；
     - **Step 2**：模型读完首轮观察，锁定变化绝对值最大的 `POS` 渠道，再调 `retail_sales(dimension="product", channelCode="POS", ...)` → 查询返回商品明细（如 SPU3 / SPU1 / SPU2 贡献拆分），同时 `AgentState.export_candidate` 记住这次商品结果；
     - **Step 3**：模型不再调工具（`finish_reason="stop"`），输出换算成元、写明时段与排序的最终 Markdown 回答 → 服务端根据 `export_candidate` 生成 CSV → 进入终态提交。
4. **关键参数与出事兜底**：

| 关注点               | L15 真实实现规则                                                                                                                                    | 为什么要这样兜底                                                              |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| 步数与工具批量上限   | 每次 Run 最多 `6` 个 Step（`RUN_STREAM_LIMITS["steps"]`）；每 Step 最多 `4` 条 `ToolCall`（`toolsPerStep`）；第 6 步还要求调工具直接报 `step_limit` | 防止模型陷入查数死循环烧光预算                                                |
| 上下文大小门禁       | 首轮可见历史（最多 12 对）+ 问题 UTF-8 `<= 32 KiB`；每轮模型输入 `<= 64` 条消息且序列化 JSON `<= 64 KiB`；最终回答 `answerBytes <= 32 KiB`          | 在发出外部模型请求前先拦截超限，避免白花 Token 与协议爆帧                     |
| 重试与阶段观测复位   | 单步模型调用 `LogicalPolicy(max_attempts=2)`；进入生成前显式重置 `self.models.stage = "inference"`（路由阶段会把它留在分类阶段）                    | 复用第四篇已出内容不重试约束，且确保 Langfuse / `model_call` 观测阶段准确归类 |
| 模型失败 vs 工具错误 | 模型失败、协议残缺、空回答、运行中配置版本变化 → 立即收口 Run 为 `failed`；未知工具或非法参数 → 回填 `error` 观察继续跑下一 Step                    | 区分“系统/协议坏了必须停”和“模型填错参数可以自己改”                           |

---

### 2.2 轮子二：单写者生命周期控制与真·全链路取消清理（`RunRegistry` + `RunControl`）

1. **没它会怎样**：如果没有统一的控制器，用户点击停止、浏览器突然关标签页、180 秒总倒计时到期、后端服务重启关闭、模型刚好吐完最后一个字——这五件事任何两件同时撞上，就会出现“重复释放连接”“两条终态同时发给前端”“已经点停了却又启动下一个 Step”“后台任务彻底变孤儿”等灾难级并发 Bug。
2. **核心思路（大白话）**：把一个 Run 的全部生死决定权收进同一个 asyncio 事件循环里的唯一“总闸” `RunControl`，并设立**派发前**、**提交前**两道关卡：
   - **进程花名册（`RunRegistry`）**：单进程最多放行 `8` 个活动 Run（满了在开流前直接拒 `429`）；每个 Run 绑定 `OwnerKey(actor_user_id, tenant_id, workspace_id)`；Run 一旦终结，立刻从活动表移出，只留一条轻量终态摘要（`run_id + owner + status`，最多 `128` 条、`300` 秒过期），既省内存又能让迟到的停止请求拿到幂等回执。
   - **独立控制面时序**：原请求 SSE 只负责往外推进度和唯一终态；点击停止走独立的 `POST /runs/{runId}/cancel`（同事件循环执行，不抢原流的写通道）：

```mermaid
sequenceDiagram
  participant C as 分析 Chat
  participant B as Web BFF
  participant A as Agent RunControl
  participant X as 在途模型流或 Retail SQL
  A-->>C: 原 SSE 首包 run.started（先拿 runId）
  A->>X: 派发当前阶段（登记为 self.phase）
  C->>B: 独立 POST cancel
  B->>A: 重验会话与权限并传可信主体
  A-->>B: 202 accepted 或 200 already_terminal
  B-->>C: 更新为正在终止，继续保留原 SSE
  A->>X: 取消 self.phase（关模型流或发 cancel_safe）
  X-->>A: 返回退出结果与清理回执 cleanup_confirmed
  A-->>B: commit 裁决唯一终态经原 SSE 发出并 EOF
  B-->>C: 校验终态与 EOF 后显示已终止或清理未确认
```

- **两道铁闸（派发前 + 提交前）**：
  - **派发前（`RunControl.perform`）**：任何外部阶段（路由分类、模型推理、SQL 查询）都要包在 `control.perform()` 里执行；登记 `self.phase` 前查一次 `require_running()`，子任务真正启动前再查一次，彻底封死并发缝隙；同时用 `asyncio.wait(..., timeout=self.remaining)` 钉死 180 秒总倒计时。
  - **提交前（`RunControl.commit`）**：全程无 `await`，同一事件循环里一锤定音。优先级铁律是：**① 只要 `cleanup_confirmed == False`，一律判 `cleanup_unconfirmed`（最高优先级，绝不掩盖资源泄漏） → ② 清理已确认且首因是 `deadline`，判 `failed / run_timeout` → ③ 清理已确认且首因是 `user / disconnected / shutdown`，判 `canceled` → ④ 都没触发才提交候选的 `completed` 或业务失败**。
- **断流不卡死（`RunStreamResponse`）**：即使客户端停止读取导致 `send()` 阻塞在 TCP 缓冲区，自定义 `RunStreamResponse` 仍并行挂着独立的 `listen_for_disconnect(receive)` 监听任务；只要下游一断，立刻取消发送流并沿同一条 `request_stop("disconnected")` 路径完成服务端清理。

3. **拿一个真实例子走一遍**：
   - **场景**：用户在 `run.started` 首包刚到、第 2 轮查询慢 SQL 正在执行时，连点两次“停止任务”。
   - **过程**：第 1 次 `POST cancel` 经 BFF 重验权限到达 Agent → 核对 `OwnerKey` 匹配（若别人拿这个 `runId` 来停，直接返回 `404` 不暴露任务是否存在）→ `request_stop("user")` 锁定首因 `"user"` 并调用 `self.phase.cancel()`，立刻回 `202 accepted`（页面切“正在终止”）；第 2 次 `POST cancel` 发现 `stop_reason` 已设，直接复用同一次清理过程不再重复发取消，同样回 `202 accepted`；若在途清理完成后再来第 3 次，则从终态摘要里返回 `200 already_terminal`。
   - **如果点得比 `run.started` 还快**：前端先在当前轮记下本地“待停止”标记，等首包送来 `runId` 的瞬间只补发一次 cancel 请求；原 SSE 依然是唯一终态来源，迟到的停止回执绝不覆盖已经落定的终态。
4. **关键参数与出事兜底**：

| 关注点           | L15 真实实现规则                                                                                                                                | 为什么要这样兜底                                                                                  |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| 并发与摘要容量   | 单进程最多 `8` 活动 Run（超限返回 `429`）；终态摘要最多 `128` 条、`300` 秒 TTL                                                                  | 防止单进程内存被无限撑大，又保证 5 分钟内重复 cancel 有准确幂等回执                               |
| 全链路超时梯度   | Agent Run 总期限 `180s` ＜ BFF 流等待 `195s` ＜ 浏览器等待 `200s`；取消 POST 限时 `5s`；进程关闭/清理上限 `8s`                                  | 外层等待略宽于内层，确保正常超时由 Agent 优雅产出 `run_timeout` 终态而不是被外层硬掐断            |
| 取消透传模型层   | 模型层不再只抛裸 `asyncio.CancelledError`，而是把第四篇 `ModelInvocationCanceled(cleanup_confirmed=...)` 转成 `PhaseCanceled` 传回 `RunControl` | 如果模型连接释放失败，底层 `ExecutionGate` 会隔离槽位，上层也能准确感知并判 `cleanup_unconfirmed` |
| 启动前连接就崩了 | `RunStreamResponse` 带 `on_unstarted_close` 回调：若在首包还没迭代前 ASGI 发送就失败，自动执行 `finish_without_runner()` 释放并发名额           | 防止“幽灵 Run”永久占死 8 个并发槽位                                                               |

---

### 2.3 轮子三：受限只读 Retail 查询工具与服务端有界 CSV 交付（防越权、防注入、防僵尸 SQL）

1. **没它会怎样**：如果把数据库凭据交给模型选、或让模型自由写 SQL，一次提示词注入就能拖库或删表；如果用普通连接池执行查询，取消时可能留着一个没回滚的事务污染下一个租户；如果让模型自己拼 CSV 文本，不仅可能算错数，商品名称里一旦出现 `=CMD|...` 还会让运营同学用 Excel 打开时中招（公式注入）。
2. **核心思路（大白话）**：把**数据权限、SQL 模板、数据库连接、文件导出**四件事全部焊死在服务端代码里，模型只能当“填表员”。
   - **零 SQL 入参 + 前置白名单校验**：`retail_sales` 工具只接受四个结构化字段——`dimension`（只能是 `channel` 或 `product`）、`period` 和可选 `compareTo`（`YYYY-MM-DD` 左闭右开，单段 `1～31` 天，落在 `[2023-01-01, 2026-01-01)`）、以及商品维度必填 / 渠道维度禁填的 `channelCode`（正则 `^[A-Z0-9_]{1,24}$`）。多余字段、重复 JSON 键、非法日期全在连库前拦截，**数据库调用 0 次**。
   - **工作区硬绑定 + `libpq >= 17` 能力门**：Agent 只认部署配置里成对提供的 `COMPASS_RETAIL_RUN_SCOPE` 和 `COMPASS_RETAIL_RUN_READONLY_DSN`（浏览器参数和模型输出完全无权决定连哪个库），并且启动预检必须确认底层 `pq.version() >= 170000`（支持有界 `cancel_safe`）；未配置或版本不满足时，自动关闭工具、降级为纯文本 Chat，不留下不可控的取消黑洞。
   - **查询级独占连接 + 事务内四重自检**：每次查库新建一条专属异步 psycopg 连接（建连限时 `3s`，登录参数自带 `default_transaction_read_only=on`、`statement_timeout=5000ms`、`idle_in_transaction_session_timeout=8000ms`）。进入 `BEGIN READ ONLY` 事务后，先执行 `RETAIL_IDENTITY_SQL` 验明四件事——`session_user` 等于绑定角色、`current_user` 等于绑定角色、`transaction_read_only` 为 `on`、事实表 `core.channel_product_daily` 的行级安全 `row_security_active(...)` 为 `true`——全部通过才执行固定参数化 SQL（按 `DISTINCT ON (...) ORDER BY report_version DESC` 取最新上报版本，最多 `LIMIT 201` 检测超 200 行上限）。
   - **有界取消与收尾（`_settle_retail`）**：一旦收到取消信号，先对在途命令发 `connection.cancel_safe(timeout=1)`（限时 1.2s）；哪怕取消报文发送失败也不立刻放弃，仍在 5.5s 内等原命令退出（可能靠 5 秒 `statement_timeout` 自然退出），确认退出后再依次关游标（0.5s）、按 `TransactionStatus` 决定是否 `rollback()`（1s）、关闭独占连接（0.5s）。任何一步没确认，整条连接直接作废不复用，并回传 `cleanup_confirmed=False`。
   - **服务端确定性 CSV 导出**：只取本 Run 按顺序最近一次成功且非空的 `product` 查询结果，由 `runtime/artifact.py` 直接生成 UTF-8 BOM（`utf-8-sig`）+ CRLF 的标准 CSV（固定 10 列，Excel 打开中文不乱码），对所有文本列开头含 `= + - @` 的值自动加前置单引号 `'` 防公式注入，以标准 Base64 装进唯一成功终态 `run.finished.file` 发回前端，绝不从模型文字里抠数据。
3. **拿一个真实例子走一遍**：
   - **正常分支**：第 2 轮查询 `channelCode="POS"` 命中 3 个 SPU → 模型拿到的观察 JSON 被裁剪在 `<= 4096` 字节（最多前 12 行预览 + 整数分转字符串合计，防止大数精度丢失），同时完整结果暂存为 `export_candidate` → Run 成功时服务端生成 `retail-products-<runId>.csv`（`file.status="ready"`，携带来源 `stepId` + `toolCallId`），前端核对来源匹配后解码成短寿命 Blob 供下载；切账号或清空对话时立即 `revokeObjectURL` 失效。
   - **反例分支**：如果模型胡乱传了 `dimension="store"` 或跨度 45 天，前置校验直接返回 `{"status":"error","errorCode":"invalid_tool_arguments"}`，0 次建连；如果查询结果超过 200 行，返回 `result_limit` 且不交付截断残表；如果数据库真的查到 0 行，返回 `empty` 而不是混成 `error`，模型能清楚区分“真没卖出货”和“数据库挂了”。
4. **关键参数与出事兜底**：

| 关注点              | L15 真实实现规则                                                                                                                    | 为什么要这样兜底                                                                           |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| 日期与编码约束      | 日期落在 `[2023-01-01, 2026-01-01)` 左闭右开、单段 `1～31` 天；`channelCode` 匹配 `^[A-Z0-9_]{1,24}$`                               | 杜绝模型查跨年大表拖垮库，以及任何 SQL 注入面                                              |
| 超时与连接隔离      | 建连 `3s`、SQL `statement_timeout=5s`、事务空闲 `8s`、总清理 `8s`；每次查询独占连接、用完即关                                       | 用可控建连开销换取最干净的取消与租户故障隔离边界                                           |
| 观察与 CSV 体积上限 | 查询结果上限 `200` 行（取 201 行检出超限）；模型观察 `<= 4096` 字节（最多 12 行，超宽整行收缩）；CSV `<= 200` 行、`<= 128 KiB`      | 防止单次查询撑爆上下文或 SSE 帧；CSV 超限时标记 `file.status="unavailable"` 但保留有效回答 |
| 取消失败后的兜底    | `cancel_safe` 抛错仍等待原命令在 5.5s 内结算；若连建连本身都在途挂死，异步挂 `_close_late` 回收并立刻上报 `cleanup_confirmed=False` | 绝不把状态不明的数据库后端掩盖成“已正常取消”                                               |

---

### 2.4 轮子四：双段强校验 `compass.run` v1 流协议与安全 UI 提交（Agent → BFF → Chat）

1. **没它会怎样**：如果 BFF 盲目透传，前端拿到缺字段的脏 JSON 会直接白屏；如果浏览器收到半截 SSE 就把内容写进对话历史，断网后的残缺输出就会污染后续追问；如果前端靠正则匹配“最终回答”字样来折叠分析过程，模型在思考过程里顺口提一句“下面准备组织最终回答”就会把 UI 提前搞乱。
2. **核心思路（大白话）**：把 Agent → BFF → Chat 这两条流当成“带双道封条的正式快递”。
   - **一份 Schema 两端共用**：Python `schemas.py` 是唯一真相源，通过 `pnpm contracts` 自动生成 `contracts/run-stream.schema.json`、`contracts/run-stream-limits.ts` 和 `apps/web/src/generated/api.ts`，BFF 和浏览器共用同一套 AJV 校验器和状态顺序机（`apps/web/src/contracts/analysis-run.ts`）。
   - **同业务 ID、各段独立编号 + 智能攒包**：每条 SSE 帧形如 `data: <JSON>\n\n`，信封固定带 `protocol="compass.run"`、`version=1`、`requestId`、`runId`、`seq`、`event={type,payload}`。Agent 和 BFF 各自从 `seq=1` 连续编号；BFF 会把密集的中间进度按有界窗口（最多 `16` 项 / `32 KiB` / `100ms`，遇到 `tool.started` 等关键节点立刻刷出）合并为 `stream.batch` 减少前端重绘，但**首包 `run.started` 和终包 `run.finished` 永远独立发送、严禁塞进 batch**。
   - **干净 EOF 才是终审印章**：BFF 必须在数据库授权事务**彻底结束后**才向 Agent 发起 HTTP 流（绝不占着 DB 连接等慢流）；转发期间全链路强制 `Cache-Control: private, no-store` 与 `X-Accel-Buffering: no`（防止 Nginx 缓冲攒死实时流）；**BFF 等上游流干净 EOF 后才发出下游 `run.finished`，Chat 等下游流干净 EOF 后才一次性提交回答、自动折叠分析过程、挂载 CSV Blob、并把本轮问答加入追问历史**。只要终态后还有多余字节、缺终态断流、序号跳号、文件来源 `stepId/toolCallId` 对不上、或遇到未知 `required=true` 扩展，立刻按协议错误中止。
   - **严格信息分层**：结构化日志只记 `runId / stepId / modelCallId / toolCallId`、枚举状态、耗时和安全错误码，模型正文、工具原始行、数据库连接串和 `continuation_token` 绝不进日志、也绝不泄露给前端；模型过程文本只留服务端续接，前端折叠过程只认结构化终态里的 `finalAnswer` 字段（且按钮带 `aria-expanded`，支持 Enter/Space 键盘无障碍切换，折叠时自动把内部焦点移回标题按钮）。
3. **拿一个真实例子走一遍**：
   - **正常流**：浏览器发出 `POST /api/web/v1/analysis/runs` → BFF 剥离 `tenantId / workspaceId`，校验会话、`module.analysis`、`models.invoke` 后携 `Authorization` 与 `X-Compass-Context` 转发给 Agent → 浏览器先收到 `seq=1`（`run.started`）拿到 `runId` → 接着收到 `seq=2, 3`（`run.routed`、`step.started`、`tool.started`、`tool.finished`、`step.finished` 进度批次，工具卡片按序出现并就地更新状态）→ 最后收到 `seq=4`（`run.finished`，携带 `finalAnswer` 和校验通过的 `file`）及干净 EOF → 页面自动折叠分析过程一次，渲染 GFM Markdown（禁用原始 HTML）与 CSV 下载卡片。
   - **断流反例**：如果第 1 轮工具卡片已经显示出来，但第 2 轮查数时网络断了——BFF 立刻 `abort` 上游 fetch 触发 Agent 清理；浏览器收不到干净 EOF，不会提交回答和文件，但会**保留已经收到的安全工具过程**并提示失败或“终止结果待确认”，也不会把半截对话写入下次追问历史。
4. **关键参数与出事兜底**：

| 关注点           | L15 真实实现规则（`contracts/run-stream-limits.ts`）                                                                                      | 为什么要这样兜底                                                 |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| 帧与整流体量红线 | 单帧 `<= 256 KiB`（`262144`）、整流 `<= 2 MiB`（`2097152`，后续课次扩容至 4 MiB）、逻辑事件 `<= 96`（后续扩容至 1024）、JSON 深度 `<= 20` | 防止恶意或失控上游把 BFF/浏览器内存打爆                          |
| 攒包与保活心跳   | `stream.batch` 最多 `16` 项 / `32 KiB` / 等待 `100ms`（后续调优至 24ms）；空闲 `15s` 发 `: keepalive\n\n`（不占 `seq`）                   | 既避免高频细碎事件卡顿前端，又防止反向代理因长查询无输出切断连接 |
| 扩展事件兼容     | `stream.extension` 载荷 `<= 4 KiB`；未知且 `required=false` 的扩展安全跳过，未知且 `required=true` 立刻判协议失败                         | 给第 16～24 课持续加新过程事件留好前后向兼容通道                 |
| 旧推理入口收口   | 旧 `POST /api/web/v1/models/calls` 与 `POST /v1/models/calls` 下线返回 `404`；管理、诊断、调用记录与演示接口保持原契约                    | 确保所有业务推理统一走 Agent Run 治理，不留绕过入口              |

---

## 3. 代码导览（不用啃全仓，只看这 6 个文件）

### 3.1 核心文件地图

从 `compass/L14-complete` 到 `compass/L15-complete` 一共变更了 **64 个文件**（`+15,153 / -1,420` 行，包含单测、E2E、生成契约与前端组件），但真正承载第 15 课内核骨架的只有下面 **6 组核心文件**：

| 对应概念            | L15 完成点文件路径（`compass/L15-complete`）                                                                                                          | 核心类 / 函数                                                                 | 一句话说清它干嘛                                                                 |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| 生命周期与唯一终态  | [control.py](../../../apps/agent/src/compass_agent/runtime/control.py)                                                                                | `RunRegistry`、`RunControl`、`perform`、`request_stop`、`commit`              | 单事件循环内管并发额度、180s 期限、阶段取消与唯一终态裁决                        |
| 显式 ReAct 循环     | `apps/agent/src/compass_agent/runtime/executor.py`                                                                                                    | `AgentExecutor.run`、`AgentState`、`Step`、`record_tool_result`               | 串起路由、6 步模型推理、同轮多工具按 ID 回填与异常收口                           |
| 受限 Retail 查数    | `apps/agent/src/compass_agent/runtime/retail.py`（配 `retail_sql.py`）                                                                                | `prepare_retail_call`、`query_retail`、`_settle_retail`、`retail_observation` | 白名单参数校验、独占只读连接 + RLS 自检、`cancel_safe` 有界清理与 4 KiB 观察裁剪 |
| 服务端有界 CSV      | `apps/agent/src/compass_agent/runtime/artifact.py`                                                                                                    | `select_export_candidate`、`build_analysis_file`、`_safe_text`                | 取最近一次成功商品结果生成 UTF-8 BOM + 公式防注入 CSV（≤200 行/128 KiB）         |
| Run API 与 SSE 编码 | `apps/agent/src/compass_agent/run_api.py`、[stream.py](../../../apps/agent/src/compass_agent/runtime/stream.py)                                       | `start_run`、`cancel_run`、`RunStreamResponse`、`RunWriter`                   | 先发首包 `run.started`、独立断流监听、独立 cancel 入口与帧预算检查               |
| BFF 转发与双段校验  | [analysis-agent-client.ts](../../../apps/web/src/server/analysis-agent-client.ts)、[analysis-run.ts](../../../apps/web/src/contracts/analysis-run.ts) | `ownedStream`、`readRunFrames`、`projectRunBody`、`parseRunPacket`            | BFF 鉴权后拉流、AJV 校验、攒包重编号、EOF 确认与前端状态提交                     |

> **版本对照小贴士**：如果你当前位于后续课次工作区（如 `practice/L25`），`control.py`、`stream.py`、`analysis-agent-client.ts` 和 `analysis-run.ts` 仍在原位；而初版 `runtime/executor.py` 和 `run_api.py` 已被后续演进拆分为 [harness/executor.py](../../../apps/agent/src/compass_agent/harness/executor.py) 与 [api/runs.py](../../../apps/agent/src/compass_agent/api/runs.py)，固定工具 `retail_sales` 也逐步演进出了通用只读 `database_query` 并通过 `0005/0006` 迁移把数据连接持久化进 Agent 库。想看原汁原味的第 15 课初版代码，随时在终端执行 `git show compass/L15-complete:<路径>` 即可核对。

### 3.2 最值得看懂的两段核心代码

**片段 1：单写者唯一终态裁决（`apps/agent/src/compass_agent/runtime/control.py` `RunControl.commit()` 原文）**

```python
    def commit(self, candidate: RunResult) -> RunResult:
        if self.terminal is not None or self.phase is not None:
            raise RuntimeError("run terminal committed out of order")
        self._mark_deadline()
        if not self.cleanup_confirmed:
            reason = self.stop_reason or "execution_error"
            candidate = RunCleanupUnconfirmed(
                status="cleanup_unconfirmed",
                reason=reason,
                cleanup="unconfirmed",
            )
        elif self.stop_reason == "deadline":
            candidate = RunFailed(status="failed", errorCode="run_timeout")
        elif self.stop_reason is not None:
            candidate = RunCanceled(status="canceled", reason=self.stop_reason, cleanup="confirmed")
        self.terminal = candidate
        self.registry.finish(self, candidate.status)
        self.finished.set()
        return candidate
```

这 19 行代码就是整课并发安全的心脏：

1. **全程零 `await`**：在单线程 asyncio 事件循环里，一旦进入 `commit()`，就不会被打断或插队，彻底消灭“正常完成和取消同时提交”的竞态。
2. **先验不变量**：断言 `self.terminal is None` 且 `self.phase is None`，从代码结构上杜绝“重复提交终态”和“在途任务还没退出就提前交卷”。
3. **诚实优先于体面**：`if not self.cleanup_confirmed` 排在最前面——哪怕同时撞上了 `deadline` 或 `user` 取消，只要底层清理没拿到确认回执，绝不用“已取消/已超时”糊弄过去，必须如实上报 `cleanup_unconfirmed`。

**片段 2：SQL 取消与连接清理的层层兜底（`compass/L15-complete` 中 `runtime/retail.py` `_settle_retail` 精简核心）**

```python
    if interrupted and command is not None and not command.done():
        try:
            await bounded(connection.cancel_safe(timeout=1), 1.2)
        except BaseException:
            # 取消报文发失败本身不代表一定清不掉：下方仍等 statement_timeout 让原命令自然收口
            pass
    if command is not None and not command.done():
        try:
            await bounded(asyncio.shield(command), 5.5)
        except BaseException:
            if not command.done():
                confirmed = False
    if command is not None and command.done():
        _consume(command)

    if cursor is not None:
        try:
            await bounded(cursor.close(), 0.5)
        except BaseException:
            confirmed = False
    try:
        status = connection.pgconn.transaction_status
        if status not in {TransactionStatus.IDLE, TransactionStatus.UNKNOWN}:
            await bounded(connection.rollback(), 1)
            status = connection.pgconn.transaction_status
        if status != TransactionStatus.IDLE:
            confirmed = False
    except BaseException:
        confirmed = False
    try:
        await bounded(connection.close(), 0.5)
    except BaseException:
        confirmed = False
    return confirmed
```

看懂这段，你就明白什么叫“工程级取消”：

1. **发了取消包不算完**：`cancel_safe(timeout=1)` 只是往 PostgreSQL 后端递了一张取消条子；真正决定查询停没停的，是后面 `await bounded(asyncio.shield(command), 5.5)` 亲眼等到原命令退出（抛出 `QueryCanceled` 或返回）。
2. **发包失败也不轻言放弃**：万一取消包因瞬时网络抖动发失败了，数据库里还有 `statement_timeout=5s` 托底，继续等满 5.5s 依然有机会确认安全退出。
3. **一步没实锤就判 `confirmed = False`**：游标关闭、检查 `TransactionStatus.IDLE` 回滚事务、关闭连接，每一步都有独立超时上限；只要任何一步确认不了，宁可向上报 `cleanup_unconfirmed` 并彻底放弃该独占连接。

---

## 4. 普通写法 vs Compass 企业级设计（最值得学的 4 个硬核取舍）

第 15 课的核心价值不只是把 ReAct 跑通，而是确立了后面第 16～24 课都靠它吃饭的 4 条架构底线。把“一般 Demo 的顺手写法”和“Compass 企业级设计”放在一起看，差距一目了然：

### 取舍 1（内核选型）：自研显式异步循环 vs 上来就套 Agent SDK / 图框架

- **普通写法**：听说要做 Agent，先装一套重型图框架或全包 Agent SDK，把模型调用、重试、状态流转全塞进黑盒里。
- **Compass 做法**（[ADR 0002](../../../docs/adr/0002-agent-execution-kernel.md) + `runtime/executor.py`）：第 15 课只有单 Agent、单工具、顺序调用，直接用 150 行透明 Python `for` 循环驱动，100% 复用第四篇已打磨好的 `ModelService`、容量门和 Trace。
- **为什么值得学**：黑盒框架自带第二套重试与状态所有权，等你要把用户取消精确穿透到 PostgreSQL `cancel_safe` 和 `ExecutionGate` 槽位回收时，反而处处绑手绑脚。先把边界和取消语义做扎实，等后续真有分支编排、持久 Checkpoint 和 Worker 接管需求（第 17～20 课）再按需加层。

### 取舍 2（错误分层）：适配器一刀切报错 vs `agent_dispatch` 延后工具语义校验

- **普通写法**：沿用底层模型适配器的严格参数校验，只要模型编了一个不存在的工具名、或者把日期多写了一天，模型层直接抛错把整个 Run 终止。
- **Compass 做法**（`llm/litellm_chat.py` + `runtime/executor.py`）：把错拆成两层——**协议残缺**（流中断、空/重复 `toolCallId`、没给工具却返回调用）在适配器层直接拦死；**工具语义错**（未知工具名、日期越界、缺 `channelCode`）在内部 `agent_dispatch` 模式下放行给执行器，0 次查库前置拦截，按原 `toolCallId` 回填安全错误观察给模型。
- **为什么值得学**：模型偶尔填错参数是概率系统的常态，把可恢复错误当成 Observation 喂回去，模型下一 Step 自己就能改对重查或如实说明缺口，闭环成功率大幅提升，同时原模型诊断接口继续保持 `strict` 严格模式互不干扰。

### 取舍 3（取消与隔离）：共享连接池静默取消 vs 每次查询独占连接 + `cancel_safe` + 诚实终态

- **普通写法**：从全局连接池拿连接跑查询，用户点停止时只取消 Python 协程，顺手把连接塞回池子；清理超时也一律向用户报“已取消”。
- **Compass 做法**（`runtime/retail.py` + `runtime/control.py`）：宁可多付一次本地建连开销，也要每次查询独占一条 psycopg 异步连接；登录自带只读与超时参数、事务内四重验明 `a_east` 角色与 RLS；取消时要求 `libpq >= 17` 走有界 `cancel_safe`，等待原 SQL 真正退出并回滚；任何清理未证实都绝不复用资源，直接亮红灯报 `cleanup_unconfirmed`。
- **为什么值得学**：在企业多租户数据库里，一条没停掉的慢 SQL 或没回滚干净的连接一旦回到池子里，就会连环拖死或污染下一个请求。用可控的连接成本换取绝对清晰的取消与故障隔离边界，是极老道的架构取舍。

### 取舍 4（流式交付）：无脑透传 + 文本猜结束 vs 首包先发 + 双段校验重编号 + 干净 EOF 才提交

- **普通写法**：BFF 在鉴权事务里直接把上游字节流 pipe 给浏览器；前端一边收到模型吐字就一边切展示状态，或看到“最终回答”几个字就折叠过程区。
- **Compass 做法**（`run_api.py` + [analysis-agent-client.ts](../../../apps/web/src/server/analysis-agent-client.ts) + [analysis-run.ts](../../../apps/web/src/contracts/analysis-run.ts)）：① BFF 先提交/结束数据库授权事务再拉起长流，不霸占 DB 连接；② Agent 在任何模型或查数动作前必须先发 `run.started`，保证首包即拿 `runId`；③ BFF 逐帧做 Schema 与深度校验、按窗口合批并重编 `seq`；④ 两段都死守“看到唯一 `run.finished` 且收到干净 EOF 后才提交回答、历史与 CSV”，折叠只认结构化 `finalAnswer` 字段。
- **为什么值得学**：既保住了高并发下 Web 数据库连接池不被慢 SSE 拖干，又彻底杜绝了断流、截断或过程旁白污染多轮对话历史。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑一遍单测、再故意破坏一行终态裁决代码亲眼看它报错，比背十遍状态机记得牢得多。

### 实验 1：一键验证执行内核、取消竞态与协议契约（约 1 分钟）

在 Compass 根目录执行（Windows PowerShell 务必先设 `PYTHONUTF8=1`）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_agent_run.py -q
```

- **你会看到什么**：当前工作区下 **15 项测试全部通过**（`15 passed`；如果你切到 `compass/L15-complete` 标签运行同一命令，则对应 **22 项测试全部通过**，额外涵盖初版固定 `retail_sales` 参数校验与 CSV 公式转义测试）。
- **它们分别验了什么**：
  - `test_first_packet_precedes_executor_dispatch`：验证 `run.started` 首包一定早于执行器派发；
  - `test_agent_dispatch_preserves_unknown_tool_for_safe_executor_observation`：验证 `agent_dispatch` 放行未知工具而 `strict` 拦截；
  - `test_cancel_endpoint_runs_on_owner_event_loop_and_is_idempotent`：验证 `cancel` 跑在同一事件循环、重复调用幂等，且先受理取消后迟到的 `completed` 绝不会盖过 `canceled`；
  - `test_deadline_preserves_unconfirmed_phase_cleanup_receipt` & `test_disconnect_listener_cancels_stream_while_send_is_blocked`：验证超时遇清理失败必报 `cleanup_unconfirmed`，以及发送阻塞时断流监听仍能触发取消；
  - `test_agent_run_is_the_only_product_inference_entrypoint`：验证旧单次推理 POST 已返回 `404`。

> 若要进一步验收真实 Retail PostgreSQL 查询与浏览器端到端流程，可按 [lesson-15-agent-run.md](../../../docs/lesson-15-agent-run.md) 使用 `pnpm data:seed` 发布带 `core` schema 与 `*_a_east` 角色的独立 Retail 库后，启动 `pnpm dev -F web -F agent` 或运行 `apps/agent/tests/test_agent_run_integration.py`。

### 实验 2：故障注入小实验——颠倒 `RunControl.commit()` 终态优先级会怎样？（约 3 分钟）

1. **改哪里**：打开 [control.py](../../../apps/agent/src/compass_agent/runtime/control.py)，找到 `RunControl.commit()`（当前工作区第 264～282 行，`compass/L15-complete` 为第 250～269 行），把下面两个条件分支的顺序临时对调——让 `if self.stop_reason == "deadline":` 排到 `elif not self.cleanup_confirmed:` 前面：
   ```python
   # 临时故障注入：错误地把 deadline 放在 cleanup_confirmed 之前
   if self.stop_reason == "deadline":
       candidate = RunFailed(status="failed", errorCode="run_timeout")
   elif not self.cleanup_confirmed:
       reason = self.stop_reason or "execution_error"
       candidate = RunCleanupUnconfirmed(
           status="cleanup_unconfirmed",
           reason=reason,
           cleanup="unconfirmed",
       )
   ```
2. **跑定向测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_agent_run.py -k test_deadline_preserves_unconfirmed_phase_cleanup_receipt -q
   ```
3. **观察现象**：测试立刻红灯失败，断言 `assert result.status == "cleanup_unconfirmed"` 报错（实际变成了 `"failed"`）。你会直观体会到这个保护的价值：**一旦任务既超时又没能确认释放外部数据库/模型资源，如果让普通超时覆盖了清理失败，系统就会对用户和运维隐瞒潜在的后台僵尸查询与连接泄漏！**
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/runtime/control.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事问你“你是怎么把一个 LLM 调用层升级成企业级 Agent 执行内核的”，照这四段讲最顺：

1. **痛点**：有了一个能调多模型的 LLM Runtime 之后，做经营分析还差临门一脚——业务问题需要模型先查大盘、再根据结果下钻商品明细，单次问答做不到；而顺手写个 `while` 循环又会撞上三个坑：模型自由写 SQL 不安全、点停止杀不掉后台模型流和数据库慢查询、流式半截断流会把残缺回答写进历史。
2. **四块核心方案**：我在第 15 课设计了进程内单 Agent 同步执行内核——① **显式 ReAct 循环**：复用第四篇路由、可靠执行和 Trace，按 Step 推进 `Model → Action → Observation → Model`，并在适配器加了 `agent_dispatch` 模式把可恢复的参数错转回给模型自纠；② **单写者 `RunControl`**：把 180 秒期限、活动阶段、取消和唯一终态裁决全收进同一事件循环的无 `await` 区间；③ **受限只读 Retail 工具 + 服务端 CSV**：零 SQL 入参、每次查询独占连接、事务内四重验明 `a_east` 角色和 RLS、取消走 `libpq >= 17` 的 `cancel_safe` 并在清理不明时诚实报 `cleanup_unconfirmed`，CSV 由服务端从最近成功商品结果直接导出并做公式防注入；④ **双段强校验 `compass.run` v1 SSE**：首包先发 `run.started` 给取消抓手，BFF 脱开 DB 事务后校验、攒包、重编 `seq`，两段都等到干净 EOF 才提交回答和文件。
3. **关键防坑点**：① 先用显式原生循环而不是重型图框架，避免引入第二套状态和取消所有权；② 取消优先级里 `cleanup_unconfirmed` 永远压过普通超时和取消，绝不掩盖资源泄漏；③ BFF 与前端用同一份自动导出的 Schema 校验，且过程折叠只认结构化 `finalAnswer` 字段，不靠正则猜正文。
4. **验证与边界**：本地单元与协议测试（当前工作区 `test_agent_run.py` 15 项全过，`L15-complete` 对应 22 项）已经实测验证了首包顺序、取消竞态、断流监听、清理未确认裁决与旧入口 404；**边界也很清楚**：本课明确采用进程内状态和单 Agent 副本，重启不恢复，多工具并行、持久 Checkpoint、Worker 接管与断线续流分别留给第 18～20 课演进；真实 LLM 效果与真实 Retail 发布的慢查询取消需在配置真实模型与发布库后通过集成和 E2E 补齐验收。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                               | 一两句大白话答法                                                                                                                                                                                                                                                                        |
| -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **为什么不直接上 LangGraph 或现成 Agent SDK，而要自己写循环？**            | 第 15 课是单 Agent、单工具、顺序调用，自己写 150 行显式 `for` 循环最透明，能无缝复用第四篇的可靠执行和 Trace；上重框架反而会多出一套状态与取消所有权，真要把停止信号穿透到 PostgreSQL `cancel_safe` 时更难控制。                                                                        |
| **停止任务为什么不直接断开原 SSE，还要单独做个 `POST /cancel`？**          | 原 SSE 是服务端往浏览器推数据的单向通道，可能被网络缓冲卡住，而且浏览器断网和用户主动停止需要区分确认过程；走独立 `POST /cancel` 可以立刻拿到 `202 accepted` / `200 already_terminal` 回执，同时保留原 SSE 等待服务端清理完成后的唯一终态。                                             |
| **正常完成、点停止、断网、180 秒超时撞在一起怎么保证不打架？**             | 全部收口到同一事件循环的 `RunControl`，通过无 `await` 的 `request_stop()` 和 `commit()` 做单写者裁决：谁先改写状态就锁死谁；先受理停止后，迟到的正常结果会被 `commit()` 丢弃；先提交终态后，迟到的停止请求只回 `already_terminal`。                                                     |
| **每次查 Retail 都新开一条数据库连接不浪费吗？`cancel_safe` 失败怎么办？** | 建连开销在 M1 阶段完全可控，换来的是绝对干净的取消和租户隔离边界（不怕未回滚的脏连接回到池子里坑下一个人）。如果 `cancel_safe(timeout=1)` 发送失败，系统仍会在 5.5 秒内等数据库 `statement_timeout=5s` 让查询自然退出；实在确认不了退出，就直接销毁该连接并上报 `cleanup_unconfirmed`。 |
| **为什么要在模型适配器里加一个 `agent_dispatch` 模式，不能统一严格校验？** | 统一严格校验适合模型诊断接口，但放进 Agent 循环会把“模型手滑传错日期”直接当成致命故障炸掉整个 Run；`agent_dispatch` 把协议硬错误（断流、重 ID）继续拦死，把工具名和参数语义错放给执行器回填成错误观察，让模型下一轮自己纠正。                                                           |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 30 秒说清第 15 课为什么在 M1 选择自研显式 ReAct 循环，以及它怎么复用第四篇 LLM Runtime 和 `agent_dispatch` 接缝。
- [ ] 我能画清一次 Run 的两道门禁（派发前检查 + 提交前裁决），并解释为什么 `cleanup_unconfirmed` 的优先级必须高于 `run_timeout` 和 `canceled`。
- [ ] 我明白 Retail 工具为什么要做到“零 SQL 入参 + 独占连接 + 四重身份/RLS 自检 + `libpq >= 17` 的 `cancel_safe`”，以及服务端 CSV 为什么不能从模型正文里提取。
- [ ] 我清楚 `compass.run` v1 为什么要求首包 `run.started` 先于任何派发、BFF 脱离 DB 事务再开流、以及两端必须等到干净 EOF 才提交回答和文件。
- [ ] 我能准确说清本课的演进边界（单进程内存态、单副本约束），并分清“单测已验证”与“需真实模型和发布库补齐验证”的范围。

**当前已验证与待真实环境补齐的验证项（心里有数）**：

- **本机已实测验证**：`apps/agent/tests/test_agent_run.py` 在当前工作区运行 `15 passed`（覆盖首包先发、取消幂等、同事件循环裁决、超时保留 `cleanup_unconfirmed`、断流监听、旧入口 404 等核心内核与协议契约）。
- **待真实环境按需补齐**：
  - 按 [lesson-15-agent-run.md](../../../docs/lesson-15-agent-run.md) 使用 `pnpm data:seed` 发布带 `core` schema 与 `*_a_east` 角色的独立 Retail 库，并配置 `AGENT_RETAIL_TEST_DATABASE_URL` / `AGENT_RETAIL_TEST_ADMIN_URL` 运行 `apps/agent/tests/test_agent_run_integration.py`，验证真实 PostgreSQL 慢查询在 `pg_stat_activity` 中的退出与回滚；
  - 在 Web `/platform/models` 配置真实支持 Tool Calling 的主模型，在分析 Chat 走通“两周渠道对比 → 商品下钻 → 自动折叠过程 → 下载核对 CSV → 在途点击停止任务”的完整浏览器端到端验收。
