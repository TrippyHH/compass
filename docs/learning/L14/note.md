# 第 14 课学习笔记：模型调用可观测与运营治理

> **适用基线**：前置基线 `compass/L13-complete`（提交 `27b0e61`）→ 官方完成点 `compass/L14-complete`（提交 `78bdd98`，学习资料修订点 `compass/L14-complete-r2` 提交 `ce2e4bc`）；当前工作区 `practice/L24` 持续复用该观测底座\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课按**“B 类生产运营型”**选型基线，给 Compass 的 LLM Runtime 装上了一套**进程内独立 OpenTelemetry + 显式观测树 + 逐请求安全回执 + 本机 Docker Langfuse 六服务栈**——既能把一轮多阶段模型调用的慢点、重试、Token 与费用看清，又死守**“监控挂了业务绝不抖、客户正文与密钥绝不乱漏、未知用量绝不造假填 0”**三条红线。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

前 3 课（第 11～13 课）已经让 Compass 能统一接入多模型、按意图路由、遇到 429 自动重试与防打爆，但真要放上生产跑运营，没有可观测与治理体系会在三个地方立刻翻车：

1. **用户投诉“今天回答怎么这么慢”，开发对着零散日志两眼一抹黑**：一轮 Chat 背后经历了 JEV 分类 → Flash 兜底分类 → 路由选模 → 并发闸门排队 → 第 1 次调上游吃 429 退避 → 第 2 次流式吐字 → 数据库收尾。没有统一的调用链（Trace），根本分不清慢在“分类兜底”、“并发排队”、“重试退避”还是“模型吐第一个字（TTFT）太慢”，更没法把用户的报错编号和后端链路串起来。
2. **模型对比与成本账单“算假账”**：如果直接把底层每次 HTTP 请求（Attempt）混在一起算成功率，一次“第 1 次 429、第 2 次重试成功”的业务调用会被算成 50% 成功率，而准备阶段或过载被拒的“零尝试失败”反而漏出分母；如果父子两层都填 Token，用量直接翻倍；更坑的是，上游没返回价格或断流导致用量不全时，很多监控工具会默认填 `0` 或按过时价目表乱补价，把“不知道花了多少钱”伪装成“0 元免费”。
3. **装个监控反把主业务拖垮，或把客户机密送上第三方后台**：如果每次模型调用完都同步等网络上报，观测后台一卡顿整个 Chat 就跟着超时甚至引发重试风暴；如果贪图省事直接打开 SDK 的自动全量埋点，客户的 SQL、表结构（Schema）、查询结果、API Key 甚至思考过程原文都会原样飞进监控平台和异常日志里。

### 1.2 核心术语大白话速查表

> 这些词贯穿了第 14 课的选型方法论和源码实现，花 1 分钟看懂大白话意思，后面读起来就非常顺滑。

| 术语 / 缩写                                           | 大白话解释                                                                                                                                              | 在第 14 课里的作用                                                                                                |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| **四层可观测边界**                                    | 从上到下：Agent Harness（任务级）→ **LLM Runtime（本课重点）** → LiteLLM SDK（协议级）→ 推理引擎（GPU/KV Cache）                                        | 明确本课只管好模型调用生命周期、TTFT、路由、重试与用量，不越界去搞 GPU 监控或自建业务评测平台                     |
| **五层开源基建与 A/B/C/D 选型**                       | 运行对象 → 标准传输（OTel）→ LLM 埋点（LiteLLM）→ 评测质量 → 可视化分析（Langfuse）；按需求分 A 轻量诊断 / B 生产运营 / C 规模治理 / D 合规隔离（叠加） | Compass 定位 **B 类生产运营型**：采用轻量 OTel + LiteLLM 回调 + 本机 Docker Langfuse，预留向 C 类演进的跨实例能力 |
| **Trace 与 Span**                                     | Trace 是一整轮请求的“总病历号”（32 位 hex `trace_id`），Span 是里面每一个具体环节的“分项检查单”（带父子 `parent_span_id`）                              | 把分类、路由、排队、每次尝试、退避、落库收尾串成一棵父子清晰的调用树                                              |
| **Logical Call vs Attempt**                           | `compass.logical` 是一次业务阶段（如意图分类或主模型推理），`compass.attempt` 是真正发给上游供应商的一次物理请求                                        | 一次主推理重试 2 次 = 1 个 Logical Call + 2 个 Attempt；成功率按 Logical 算，Token/费用只在 Attempt 算一次        |
| **TTFT（首字时间 / `first_visible_ms`）**             | 从开始等待到模型吐出**第一个用户可见正文或工具片段**的毫秒数                                                                                            | 精准衡量流式体感；明确排除思考元信息（`ReasoningMetaEvent`）和心跳，非流式调用该字段留空                          |
| **W3C Trace Context（`traceparent` / `tracestate`）** | 跨服务传递链路关系的国际标准请求头                                                                                                                      | 让多个 Agent 实例（及未来 Worker）能把同一笔请求拼在同一棵 Trace 树里，并继承上游采样决定                         |
| **BSP（`BatchSpanProcessor`）**                       | OpenTelemetry 自带的后台批量打包发货员                                                                                                                  | 把 Span 放进有界内存队列（上限 512）后台异步打包导出，绝不卡住主业务线程                                          |
| **白名单与受控正文采集**                              | 默认只放行登记过的安全标量字段；正文采集由环境开关控制，开启时也强制做密钥脱敏和字节截断                                                                | 非 `local` 环境默认不采正文；本地开发开启时也防 API Key 泄露与超大载荷撑爆 OTLP                                   |

### 1.3 整课全景图（一轮模型调用的观测数据怎么走）

```mermaid
flowchart TB
  UI["浏览器 Chat 或平台管理页"] --> BFF["Web BFF：原鉴权 + 丢弃浏览器追踪头"]
  BFF --> API["Agent 入口：鉴权后建根 compass.request"]
  API -->|"响应头早于流结束回传"| UIHeader["浏览器立刻拿到 X-Compass-Trace-Id 与采样标志"]
  API --> Route["RoutingService：分类 intent_jev / intent_flash 与选模 compass.route"]
  Route --> Logical["ModelService：主推理 compass.logical 与落库 compass.finalize"]
  Logical --> Exec["ReliableExecutor：排队 compass.wait / 尝试 compass.attempt / 退避 compass.backoff"]
  Exec --> Adapter["LiteLLM 逐请求闭包回调 + 本地安全估价"]

  API -.->|"显式句柄 + 白名单元信息"| Guard["GuardedExporter 出口安检与剥离 tracestate"]
  Route -.-> Guard
  Logical -.-> Guard
  Exec -.-> Guard
  Adapter -.->|"仅 Attempt 记 generation 用量与成本"| Guard

  Guard --> BSP["独立 TracerProvider + 有界 BSP（队列 512 / 批 64 / 1秒）"]
  BSP -->|"OTLP HTTP/protobuf（2秒超时）"| Langfuse["本机 Docker Langfuse 六服务栈（UI 127.0.0.1:8104）"]
  BSP -.->|"队列满或后端挂了只记丢弃/失败，绝不阻塞主链路"| Diag["本实例自诊断状态 + 平台固定两模型对比表"]
```

顺着图读完一次请求的五步主线：

1. **边界先消毒**：浏览器发来的任何伪造追踪头都在 Web BFF 直接丢弃；只有经过服务鉴权和动作授权的内部可信请求，才允许在 Agent 入口创建根观测 `compass.request`（或继承可信上游的 `traceparent`）。
2. **关联号提前回传**：Agent 通过 HTTP 响应头把 `X-Compass-Trace-Id` 和 `X-Compass-Trace-Sampled` 发给 BFF 并正则校验后透传给浏览器——就算流式输出刚吐一半被用户点“停止”或中途断流，页面依然保留着可复制的 `call_id` 和 `trace_id`。
3. **显式句柄串起全链路**：不再依赖全局线程/协程变量，而是把 `Observation` 句柄一层层显式传给路由、模型服务、可靠执行器和适配器，按父子关系精准记下分类、选模、排队、每一次真实尝试、退避和数据库收尾。
4. **双层安检再异步出站**：所有字段先过入口白名单，进 OTLP 出口前再过 `GuardedExporter` 复查一遍并清空 `tracestate` 里的 vendor 文本，然后交给后台有界 `BatchSpanProcessor`（512 队列、每批 64、HTTP 2 秒超时）发给本机 Docker Langfuse。
5. **复盘与对比各司其职**：看单条调用树和趋势直接跳去 Langfuse（`http://127.0.0.1:8104`），而 Compass 平台管理页只放一个轻量自诊断面板和一个**固定只读的两模型对比表**（服务端调 Langfuse Metrics v2 公开聚合 API，不自建统计库）。

> **本课架构减法（明确不做什么）**：基于《企业级Agent工程架构实战营》第 14 课的“按阶段建设、避免过早平台化”原则，Compass **不部署独立 LLM Gateway / Proxy、不自建 Trace 存储与通用报表后台、不引入 Collector / Kafka、不改业务数据库表结构（Agent 保持 `0004` 零迁移），也绝不把采样 Trace 当成正式计费账本或强审计真源**。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：三层显式观测树与分布式链路关联（给每次调用建完整档案袋）

1. **没它会怎样**：一轮 Chat 的分类、选模、重试、落库全都散在孤立的日志里；异步取消或后台清理任务一旦切换协程，靠隐式 `ContextVar` 记录的 Span 很容易串到别的请求头上；最致命的是，如果底层 Attempt 成功了，但最后把记录写进数据库时失败（`record_write_failed`），外层紧接着又触发取消，没有终态优先级保护就会把一次严重落库失败洗白成“用户取消”。
2. **核心思路（大白话）**：**为每轮请求建一个独立的“三层树形档案袋”，谁干活就把句柄显式递给谁，绝不靠全局暗箱状态猜当前是谁。**
   - **三层父子结构**：根是 `compass.request`（一次已鉴权请求）→ 第二层是 `compass.logical`（`intent_jev` / `intent_flash` / `inference` / `test` 逻辑阶段）和 `compass.route`（选模决策）→ 第三层挂在逻辑阶段下面，分别是 `compass.wait`（并发闸门排队）、`compass.attempt`（真正发起上游调用）、`compass.backoff`（重试退避）和 `compass.finalize`（数据库元记录收尾）。
   - **提前绑定模型快照**：`compass.logical` 在 `ModelService.prepare` **之前**就建立并先记下 `provider_id`，`prepare` 成功后再补 `model`、`config_version`、`binding_version`；如果准备阶段就失败或过载零尝试，依然有完整的逻辑 Span 记账，不漏分母。
   - **权威终态防覆盖**：`ModelService._finish` 在最后落库收尾时用 `authoritative=True` 锁死最终状态；特别是 `record_write_failed` 会自动提升并锁死整个请求根 `root.complete("failed", "record_write_failed", authoritative=True)`，外层后续再收到取消信号只能“补缺”，绝不能覆盖权威失败。
   - **分布式跨实例关联**：每个 Agent 进程启动自带唯一的 `service.instance.id`；可信内部调用通过 `scope.carrier()` 注入 W3C `traceparent` / `tracestate`，下游通过 `ParentBased` 采样器**无条件继承上游采样决定**（哪怕上游采了、下游本地 `ratio=0` 也要跟着采，避免链路半截断掉）；浏览器传来的追踪头一律在 BFF 丢弃，发往上游模型厂商的 HTTP 请求绝不注入内部链路头。
3. **拿一个真实例子走一遍（Chat 首次 429 后重试成功）**：
   - 浏览器发起 Chat → BFF 鉴权后调用 Agent → Agent 建根 `compass.request`，立刻在响应头带上 `X-Compass-Trace-Id: 4bf9...` 和 `X-Compass-Trace-Sampled: 1`。
   - `RoutingService` 跑分类产生 `compass.logical (stage=intent_jev)` + 选模 `compass.route`（记下 `category_id`、`scene_id`、`difficulty`、`dictionary_version`、`routing_version`）。
   - 主推理建立 `compass.logical (stage=inference)` → 闸门排队 `compass.wait` → 第 1 次 `compass.attempt` 遭遇上游 429 失败（标 `ERROR`）→ 退避 `compass.backoff` → 第 2 次 `compass.attempt` 流式收到首段 `text_delta` 时记录 `first_visible_ms` 与 `completion_start_time`，顺利完成（标 `DEFAULT`）→ `compass.finalize` 落库成功 → 逻辑阶段与请求根双双标为 `completed`。
   - 浏览器展开“调用信息”即可一键复制 `call_id` 或 `trace_id`，管理员去 Langfuse 一搜，整棵调用树一览无余。
4. **关键参数与出事兜底**：

| 关注点                  | 当前实现规则                                                                                                              | 为什么要这样兜底                                                                                        |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| 首字时间（TTFT）口径    | 仅流式下收到首个可见 `text_delta` / `tool_delta` 时触发 `first_visible()`；同时记 Attempt 和 Root 两级毫秒数              | 排除 `ReasoningMetaEvent`（思考元信息）和心跳干扰；非流式不写 `completion_start_time`，绝不伪造首字时间 |
| 准备期/校验期失败       | 进 Adapter 前校验就挂掉的 Span，自动改名为 `compass.validation`，不标 `generation` 也不计费                               | 防止把本地参数校验失败算成一次上游模型调用                                                              |
| 非法 W3C 头与 `baggage` | `remote_context()` 只提取 `traceparent` / `tracestate`（长度上限 512 字节），完全忽略 `baggage`；格式非法时自动新建本地根 | 不因上游传错头拒绝业务请求，也绝不把非法头原文写进日志或 Span                                           |
| 响应头与旧端兼容        | BFF 仅用正则 `/^[0-9a-f]{32}$/` 和 `/^(0\|1)$/` 透传；错误响应也通过 `WeakMap` 保留已取得的关联头                         | 即使流式断流、404 准备失败或旧版 Agent 没发头，前端协议不破、已有编号不丢                               |

---

### 2.2 轮子二：双层防泄露与受控正文采集（绝不把客户 SQL 和密钥送上后台）

1. **没它会怎样**：零售分析 Agent 的输入里全是企业的库表结构、SQL、经营明细和模型 API Key。只要有一处用 `record_exception` 打异常栈、或者让 `litellm`/`httpx` 把出错时的原始请求打进日志、或者有人在 `tracestate` 里塞了一段敏感字符串，客户机密就会顺着监控管道泄露出去。
2. **核心思路（大白话）**：**绝不相信“开发记得少打日志”，而是在入口、依赖日志、正文编码、OTLP 出口四道关卡全部上死锁。**
   - **第一道锁·入口白名单（`privacy.py`）**：只接收登记在 `FIELDS` 里的安全字段名（如 `call_id`、`stage`、`provider_id`、`model`、`status`、`error_code`、`first_visible_ms` 等），且值必须过 `scalar()` 检查——字符串超过 256 字符、负数或 `NaN`/`Inf` 统统静默丢弃；错误码只允许 `MESSAGES` 里登记的固定枚举，未知异常统一压成 `internal_error`，绝不调用 `record_exception`，绝不传 `str(exc)`。
   - **第二道锁·依赖日志脱敏（`DependencyFilter`）**：启动时自动给 `litellm`、`LiteLLM`、`openai`、`opentelemetry`、`httpx`、`httpcore` 六组第三方 Logger 以及根 Handler 挂载过滤器，把它们的原始消息、参数、异常堆栈全部抹平成固定占位串 `telemetry_dependency_event`；同时在适配器内强制开启 `litellm.turn_off_message_logging = True` 与 `suppress_debug_info = True`。
   - **第三道锁·按环境受控的正文采集（`content.py`）**：业务正文采集由 `COMPASS_OBSERVABILITY_CAPTURE_CONTENT` 控制——**非 `local` 环境（如 `staging`/`production`）未显式配置时默认关闭**；`local` 本地调试环境默认开启（方便学员在 Langfuse 直接看输入输出），但仅允许写在已采样的 `generation` 上，且强制经过 `ContentPolicy.encode()`：对 `PRIVATE_KEYS`（`api_key`、`authorization`、`password`、`continuation_token`、`reasoning_content`、`signature` 等）及正则匹配到的 `sk-`/`pk-lf-`/`AIza`/`Bearer`/`Basic` 密钥打码为 `[REDACTED]`，再按 UTF-8 字节做**二分截断**（默认每侧上限 `16384` 字节即 16 KiB），保证截断后依然是合法 JSON 且不劈裂多字节中文字符。
   - **第四道锁·出口安检闸门（`GuardedExporter`）**：哪怕有人绕过封装直接调底层 OTel `span.set_attribute()` 塞进未登记属性或未经脱敏的正文，出口安检也会逐条复查：① `instrumentation_scope.name` 必须等于 `compass.observability`；② 属性键必须在允许集合内；③ 如果带了 `input`/`output`，必须通过 `ContentPolicy.accepts()` 幂等反校验且 Span 类型必须是 `generation`；④ 用 `export_context()` 重建干净的 `SpanContext`，**彻底剥离 `tracestate` 里的 vendor 文本**（只留 ID 和采样标志发给 Langfuse）。任何违规 Span 整条拒发并计入 `dropped`。
3. **拿一个真实例子走一遍（哨兵防泄露测试）**：
   - 测试中在输入里故意埋入 `tracestate: "vendor=SENTINEL"`、`baggage: "password=sentinel"`，并试图调用 `root.set(password="sentinel", model="x"*257)`，再直接调底层 `root.span.set_attribute("unregistered.secret", "SENTINEL")`。
   - 经过四道锁后：非白名单字段 `password` 和超长 `model` 在入口就被滤掉；`baggage` 被直接无视；`tracestate` 在内部传播时原样留给下游服务，但在进 OTLP 序列化前被 `export_context()` 剥空；而私塞了 `unregistered.secret` 的整条 Span 被 `GuardedExporter` 拦截丢弃（`dropped + 1`），最终打进 OTLP Protobuf 字节流的哨兵出现次数严格为 **0**。
4. **关键参数与出事兜底**：

| 关注点                      | 当前实现规则                                                                                                                                                   | 为什么要这样兜底                                                                                                      |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Span 硬限额（`SpanLimits`） | `max_attributes=64`、`max_events=16`、`max_links=0`；关正文时单属性上限 `256` 字符，开正文时放宽到 `content_max_bytes`（默认 `16384`，可配范围 `1024～65536`） | 防止异常大字段把内存队列和 OTLP 包撑爆                                                                                |
| Resource 防隐式探测         | 手工构造 `Resource`（仅 5 项：`service.name`/`namespace`/`instance.id`/`version` 与 `deployment.environment.name`），不启用自动探测                            | 防止 OTel 自动探测把宿主机名、进程环境变量等敏感信息扫上去                                                            |
| 顶层可筛选字段映射          | 内部属性统一映射为 `langfuse.observation.metadata.<字段>`，根另补 `langfuse.trace.metadata.call_id`                                                            | 避开 Langfuse OTel 映射把普通属性塞进不可直接筛选的 `metadata.attributes` 深层对象里（方案评审 `DR-990-01` 真实排雷） |
| 出口拒发后的主链路影响      | 违规 Span 仅被丢弃并累加 `rejected`（算入 `dropped`），不抛异常给业务调用                                                                                      | 即使埋点代码本身出 Bug，也绝不连累用户正在进行的模型回答                                                              |

---

### 2.3 轮子三：不重算、不造假的 Token/费用回执与固定对比报表（让模型 PK 敢看敢用）

1. **没它会怎样**：常见三大“统计陷阱”——① 把所有 Span 都设成 `generation`，父级和子级一起统计 Token，账单直接翻倍；② 模型没有单价或缓存 Token 缺字段，监控默认填 `0` 或把模型名直接交给 Langfuse 让它按内置旧价表胡乱算钱；③ 直接在页面上暴露一个万能查询器让前端传任意 Langfuse 查询 JSON，既容易把后台查挂，又因为同一个 Provider 历史换过模型而把两代模型的数据混在一起算。
2. **核心思路（大白话）**：**入账只记在最底层真实发出去的那一枪，不知道就老实写“未知”，平台对比表只走服务端锁死的固定查询。**
   - **单一入账点（仅 Attempt 标 `generation`）**：只有真正进入适配器执行（`adapter_started=True`）的 `compass.attempt` 才标 `langfuse.observation.type=generation` 并写入原生 `usage_details`（仅填已知 `input`/`output`）与 `cost_details`。`reasoning_tokens` 是输出的组成部分，只在 metadata 里单独记，绝不再往总用量里重复加一遍。
   - **逐请求闭包回调 + 本地 SDK 兜底（`litellm_receipt.py`）**：调用 `litellm.acompletion()` 时动态传入绑定当前 `observation` 的局部 `success_callback`/`failure_callback` 函数闭包（绝不修改 LiteLLM 全局回调列表，避免内存泄漏与并发串线）。优先取回调里的有限非负 `response_cost`；若回调尚未返回，适配器在本地用锁定版 `litellm-core==1.106.6` 的 `completion_cost()` 计算一次（不联网，且异常完全隔离，绝不改变推理结果）。句柄一 `end()`，任何迟到回调自动忽略。
   - **“未知”绝不伪装成 0**：`complete_usage()` 严格检查 `prompt_tokens`、`completion_tokens` 必须为非负整数，且一旦出现缓存明细键（含 `cache`）却为 `None` 或非法值，整次判定用量不完整。只要用量不全、结果未知（`upstream_outcome_unknown`）或拿不到有限价格，就标 `cost_state="unknown"`，**并且刻意省略原生的 `langfuse.observation.model.name` 与 `cost_details`**（只在 `metadata.model` 留模型名供分组），彻底堵死 Langfuse 后端按另一套价目表自动补价或补 `0` 的路子；反之，如果确定单价就是 0（如本地免费模型），`cost=0.0` 依然被合法识别为已知 0 元。
   - **固定只读的两模型对比表（`summary.py`）**：管理员在平台管理页只能选**两个不同的已配置 Provider** 和 **3 个固定时间窗（`1h` / `24h` / `7d`）**，不能传任意查询条件。Agent 服务端用项目 Key 调用 Langfuse `GET /api/public/v2/metrics`（`observations` 视图），**同时按 `provider_id` 和当前 `api_model` 双条件过滤**（防止该 Provider 历史上换过模型把旧账混进来），且只筛 `stage=inference`（把意图分类和主推理彻底拆开）。
3. **拿一个真实例子走一遍（Flash vs Pro 对比报表）**：
   - 管理员在平台模型管理页选定 Flash 和 Pro，点“最近 24 小时 → 查询”。
   - `summary.py` 为每个模型发 7 条固定聚合查询（4 条按 `compass.logical` 的 `completed`/`failed`/`canceled`/`incomplete` 分别查次数与逻辑耗时总和；1 条按 `compass.attempt` 查尝试次数、已知 input/output Token 和已知总费用；2 条分别查 `usage_complete=false` 和 `cost_state=unknown` 的尝试数），两个模型合计正好 **14 条查询**。
   - 假设某模型逻辑调用 6 次（完成 3、失败 1、取消 1、未完成 1），底层 Attempt 共 8 次（因为有重试），其中 1 次缺定价、其余 7 次共花 0.1 美元：报表会清清楚楚展示**逻辑调用/尝试 = `6 / 8`**、**逻辑成功率 = `50.0%`**（3/6，而不是按 8 次 Attempt 瞎算）、**估算费用 = `0.1（已知部分，1 次未知）`**，并且页面明确提示“跨实例聚合，观测数据可能缺失”。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                        | 为什么要这样兜底                                                        |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| 聚合查询防打爆限额   | 两模型固定 14 条查询；并发信号量上限 `4`；单次 HTTP 超时 `2 秒`、禁止重定向；总预算 `8 秒`；单响应体上限 `256 KiB`、`row_limit=100` | 防止观测查询拖慢 Agent，也不允许全量分页扫描或无界 group-by             |
| 零分母与部分失败     | 逻辑调用总数为 0 时 `success_rate=None`（页面显示“未提供”）；7 条里任意 1 条查询失败，整行标 `data_state="unavailable"`             | 宁可整行报错提示重试，也绝不拿缺了某个状态的数据算一个假的 100% 成功率  |
| 刷新失败与防过期误导 | 刷新对比表失败时保留上次结果，但显示“查询未完成，当前结果可能非最新”；切账号/清空会话时用 `lifecycle` 递增作废在途请求              | 避免管理员把旧窗口数据误当新数据，也防登出后旧异步响应写回界面          |
| 权限隔离             | Agent 与 BFF 双侧强制平台管理员 `manage` 鉴权；响应头统一 `Cache-Control: private, no-store`                                        | 普通租户无法调用自诊断和对比接口，也拿不到 Langfuse 项目 Key 和内部地址 |

---

### 2.4 轮子四：有界异步导出与本机 Langfuse 六服务栈（监控挂了，业务绝不抖）

1. **没它会怎样**：如果用全局默认 OTel 配置或同步刷盘，只要 Langfuse 容器停机、返回 401/503 或响应卡顿，Agent 的模型接口就会跟着卡住甚至内存暴涨 OOM；另外如果把 Langfuse 的表混进 Compass 业务库，或者让 Agent 的 `/readyz` 检查依赖 Langfuse，观测栈一维护整个业务应用全变“不可用”。
2. **核心思路（大白话）**：**观测通道走“独立小水管 + 溢流阀”，业务主水管永远畅通；本机观测平台作为独立六服务容器栈随启随停，不碰业务库一分一毫。**
   - **独立实例、有界异步**：Agent 在 FastAPI `lifespan` 启动时创建局部的 `TracerProvider`（绝不调全局 `set_tracer_provider`）并挂在 `app.state.observation` 上；禁用或未配置时退化为 NoOp，零网络开销。`BatchSpanProcessor` 配死 `max_queue_size=512`、`max_export_batch_size=64`、`schedule_delay_millis=1000`；最关键的一笔——实读 `opentelemetry-sdk==1.45.2` 源码发现 BSP 的 `export_timeout_millis` 并没有传给 HTTP exporter，因此**必须在 `OTLPSpanExporter` 上显式设 `timeout=2` 秒**，再附带 Basic 鉴权和 `x-langfuse-ingestion-version: 4` 请求头。
   - **无需读取私有属性的自诊断**：开启 `OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED=true`，把 SDK 内部指标接到局部 `InMemoryMetricReader`（只读进本进程内存，不往外发），精准统计公开指标 `otel.sdk.processor.span.queue.size`（当前积压）和 `otel.sdk.processor.span.processed` 中 `error.type` 为 `queue_full` / `already_shutdown` 的丢弃数，再加上 `GuardedExporter` 的拒绝数与批次失败数，通过 `/v1/models/observability` 展示给平台管理员；导出失败日志按 30 秒节流输出安全 JSON。
   - **健康检查解耦与优雅关机**：`/healthz` 和 `/readyz` 完全不查 Langfuse；应用关闭时，先按原生命周期把正在跑的模型根任务收束完（`await app.state.model_tasks.close()`），再通过 `await asyncio.to_thread(app.state.observation.shutdown)` 在后台线程有界收尾（验收上限 33 秒，容器宽限 45 秒），超时允许丢弃，绝不死等。
   - **本机 Docker Langfuse 六服务栈**：通过 `deploy/compose/observability.yaml`（全部放在可选 `observability` profile，所有镜像锁定到具体 `sha256` digest）一键拉起 `langfuse-web` + `langfuse-worker`（v4.75.0）以及独立的 PostgreSQL 17.6、ClickHouse 26.3.62.3、Redis 7.4.5（开 AOF 认证）、MinIO（Chainguard 发行版）共 6 个服务。只暴露宿主 `127.0.0.1:8104`（UI），内部 5 个依赖服务不映射任何宿主端口。`pnpm observability init` 用加密随机字节生成权限 `0600` 的三份私有文件（`work/observability/stack.env`、`agent.env`、`web.env`），且已有任一文件时拒绝覆盖；`down` 只停容器，绝不删数据卷。
3. **拿一个真实例子走一遍（Langfuse 整栈停机演练）**：
   - 运行 `pnpm observability down` 把 Langfuse 6 个服务全停掉。
   - 紧接着照常在 Compass 发起一轮模型调用：模型主链路照常在几十毫秒内返回 `completed`，前端流式吐字与停止按钮丝毫不受影响（官方文档记录的受控停机验收耗时约 21 ms）。
   - 与此同时，Agent 后台导出线程 2 秒超时后记一笔 `export_failures + 1`、`last_export = "failure"`，管理员在平台管理页点“刷新状态”能立刻看到“观测导出异常，模型调用继续运行；部分观测数据可能缺失”。等再次执行 `pnpm observability up` 后，原有数据卷完整保留，新调用自动恢复入库。
4. **关键参数与出事兜底**：

| 关注点                          | 当前实现规则                                                                                                                                                                               | 为什么要这样兜底                                                              |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| 配置合法性门禁（`settings.py`） | `COMPASS_LANGFUSE_BASE_URL` 禁止含用户名密码、query、fragment 或子路径；仅允许 `localhost`/`127.0.0.1`/`langfuse-web` 走 HTTP，其他必须 HTTPS；`sample_ratio` 必须合法 `[0, 1]` 且非 `NaN` | 防止 SSRF 风险、密钥漏进 URL 或错误采样率静默生效                             |
| 队列满与失败计数                | 内存队列满 512 时按 OTel SDK 语义淘汰最旧条目并累加 `dropped`；计数为当前进程级，重启清零                                                                                                  | 保证内存占用严格有界；UI 明确标出“当前实例”，不把单进程计数伪装成全局审计账本 |
| 私有配置防覆盖与隔离            | `stack.env` / `agent.env` / `web.env` 权限 `0600`、`wx` 独占创建；Web 只拿公开项目主页 URL，绝不接触 Langfuse 密钥或数据库密码                                                             | 最小权限原则，防止重新初始化误删旧密码导致卷内数据无法解密                    |
| Docker 数据流向                 | Agent → `langfuse-web`（OTLP HTTP）→ Redis 队列 + MinIO 事件对象 → `langfuse-worker` → ClickHouse；账号/项目存独立 PG                                                                      | 彻底与 Compass 业务的 PostgreSQL 隔离，无跨库直连、无共享账号、零业务库迁移   |

---

## 3. 代码导览（不用啃全仓，只看这 6 组文件）

### 3.1 核心文件地图

按 `compass/L13-complete` 到 `compass/L14-complete` 的真实 Git 增量统计，本课共改动 **83 个文件（+5,266 / -117 行）**，涵盖了 Agent 观测内核、Web BFF/前端面板、契约生成、测试夹具和 Docker 部署脚手架。但**真正扛起核心架构的只有下面这 6 组文件**（其中 L14 时的 `model_api.py` 在后续课次已迁入 `api/models.py`，下面均指向当前仓库可直接打开的路径）：

| 对应概念               | 文件路径                                                                                                                                                                                                                                                                                                                                                          | 核心类 / 函数                                                        | 一句话说清它干嘛                                                                       |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| 显式观测树与采样       | [observer.py](../../../apps/agent/src/compass_agent/observability/observer.py)                                                                                                                                                                                                                                                                                    | `Observation`、`Observer`、`remote_context`                          | 管理独立 `TracerProvider`、父子 Span、W3C 传播、权威终态、首字时间和 `finish_attempt`  |
| 入口白名单与日志脱敏   | [privacy.py](../../../apps/agent/src/compass_agent/observability/privacy.py)                                                                                                                                                                                                                                                                                      | `FIELDS`、`scalar`、`fields`、`DependencyFilter`                     | 过滤非白名单元信息与超长值，抹平六组第三方依赖的敏感日志，输出安全 JSON 自诊断         |
| 受控正文采集与脱敏     | [content.py](../../../apps/agent/src/compass_agent/observability/content.py)                                                                                                                                                                                                                                                                                      | `ContentPolicy`、`redact`、`input_snapshot`                          | 按环境开关采集受限模型 I/O，强制密钥打码与 UTF-8 安全二分截断（默认 16 KiB）           |
| 出口安检与有界导出     | [export.py](../../../apps/agent/src/compass_agent/observability/export.py)                                                                                                                                                                                                                                                                                        | `GuardedExporter`、`Pipeline`、`export_context`                      | 二次审核 Span 属性与正文、剥离 `tracestate`、配置 512/64/1s/2s 异步导出与本地指标读取  |
| 费用回执与固定对比     | [litellm_receipt.py](../../../apps/agent/src/compass_agent/observability/litellm_receipt.py)、[summary.py](../../../apps/agent/src/compass_agent/observability/summary.py)                                                                                                                                                                                        | `callbacks`、`estimate`、`model_comparison`                          | 逐请求 LiteLLM 动态回调与本地保守估价；服务端固定 14 条 Langfuse Metrics v2 聚合查询   |
| 入口接入、前端与运维栈 | [api/models.py](../../../apps/agent/src/compass_agent/api/models.py)、[observability-panel.tsx](../../../apps/web/src/features/models/observability-panel.tsx)、[call-trace.tsx](../../../apps/web/src/features/models/call-trace.tsx)、[observability.yaml](../../../deploy/compose/observability.yaml)、[observability.mjs](../../../scripts/observability.mjs) | `start_observation`、`ObservabilityPanel`、`CallTrace`、`initialize` | 鉴权后建根与响应头透传、普通用户编号复制、管理员自诊断/对比表，以及六服务 Compose 启停 |

### 3.2 最值得看懂的两段核心代码

**片段 1：为什么只有真发出去的 Attempt 算 generation、缺价格绝不填原生模型名（`observer.py` 第 190～221 行核心摘录）**

```python
def finish_attempt(self, result):
    if not result.adapter_started:
        # 进适配器前的本地校验失败，只是执行阶段，不算一次 generation 也不计费
        if self.span:
            self.span.update_name("compass.validation")
        self.complete(result.status, result.error.code if result.error else None)
        self.end()
        return
    self.native("type", "generation")
    self.capture_output(result)
    self.set(
        sent=result.upstream_sent,
        outcome_unknown=result.upstream_outcome_unknown,
        cleanup_confirmed=result.cleanup_confirmed,
        reasoning_tokens=result.usage.reasoning_tokens,
    )
    usage = result.usage
    known = usage.input_tokens is not None and usage.output_tokens is not None
    self.set(usage_complete=known, cost_state="unknown")
    detail = {
        k: v
        for k, v in {"input": usage.input_tokens, "output": usage.output_tokens}.items()
        if v is not None
    }
    if detail:
        self.native("usage_details", json.dumps(detail))
    if known and not result.upstream_outcome_unknown and self.cost is not None:
        self.native("model.name", result.requested_model[:256])
        self.native("cost_details", json.dumps({"total": self.cost}))
        self.set(cost_state="complete_estimate", cost_source="litellm-1.106.6")
    self.complete(result.status, result.error.code if result.error else None)
    self.end()
```

这段 25 行左右的代码浓缩了本课最值钱的三个口径原则：

1. **分清校验与调用**：还没进适配器就挂掉的，直接把 Span 改名成 `compass.validation` 提前收尾，绝不污染 `generation` 统计。
2. **思考 Token 不重算**：`reasoning_tokens` 只进业务 metadata，原生 `usage_details` 只填已知的 `input`/`output`，缺失键直接省略而不是填 `0`。
3. **缺价宁可留白也不让后台猜价**：只有同时满足“用量完整 + 上游结果确定 + 拿到了有限成本”，才写入原生的 `model.name` 和 `cost_details`；缺任何一项就留在 `cost_state="unknown"`，防止 Langfuse 自己按内置价目表胡乱补价。

**片段 2：出口最后一道安检门——为什么连 `tracestate` 都要重建剥离（`export.py` 第 24～32、60～108 行精简摘录）**

```python
def export_context(context):
    if context is None:
        return None
    # 只保留链路 ID 与采样标志，剥离 trace_state 里的第三方 vendor 文本
    return SpanContext(
        trace_id=context.trace_id,
        span_id=context.span_id,
        is_remote=context.is_remote,
        trace_flags=context.trace_flags,
    )

# GuardedExporter.export() 核心拦截逻辑：
for span in spans:
    attrs = span.attributes or {}
    body = {"langfuse.observation.input", "langfuse.observation.output"}
    content_valid = all(
        self.content is not None
        and self.content.accepts(attrs[key])
        and attrs.get("langfuse.observation.type") == "generation"
        for key in body & attrs.keys()
    )
    if (
        (span.instrumentation_scope is None or span.instrumentation_scope.name != "compass.observability")
        or not set(attrs).issubset(allowed | body)
        or not content_valid
        ...
    ):
        with self.lock:
            self.rejected += 1
    else:
        valid.append(ReadableSpan(
            name=span.name,
            context=export_context(span.context),
            parent=export_context(span.parent),
            ...
        ))
```

这段出口拦截教会我们两条企业级安全铁律：

1. **纵深防御（不单靠入口自觉）**：即便业务代码绕过 `Observation.set()` 直接调用底层 OTel `span.set_attribute()`，出口的 `allowed` 集合与 `content.accepts()` 幂等校验也能把它原封不动拦在进程内并记入 `rejected`。
2. **堵死标准协议里的“隐蔽夹带通道”**：W3C `tracestate` 在内部微服务间传播时必须保留，但它允许任意 `vendor=value` 文本，如果不经 `export_context()` 剥离就直接发给 OTLP，就可能成为绕过白名单的数据外泄通道。

---

## 4. 普通写法 vs Compass 企业级设计（最值得学的 4 个硬核差异）

> 当前工作区 `practice/L24` 直接承接并保留了官方 `compass/L14-complete` 的完整模型观测底座（后续课次仅在 `privacy.py` / `export.py` / `observer.py` 上增量扩展了 `context.assemble` 与 `compass.tool.execute` 的白名单与事件校验）。因此这里重点对比**“普通团队做 LLM 监控的朴素写法”与“Compass 企业级设计”**之间最容易踩坑的 4 个本质差异：

### 差异 1（不串线、不泄漏）：显式 `Observation` 句柄 + 逐请求闭包 vs 全局 `ContextVar` + SDK 自动集成

- **普通写法**：启动时调 `trace.set_tracer_provider(...)` 改全局状态，顺手把 LiteLLM 自带的 `langfuse` / `otel` 自动集成一开，或者把回调对象直接 `append` 进全局 `litellm.callbacks`。
- **Compass 做法**（`observer.py:286`、`litellm_receipt.py:24-35`）：独立创建局部 `TracerProvider` 挂在 `app.state.observation`；父子 Span 全部显式传参；LiteLLM 回调采用每次调用临时生成的函数闭包 `{"success_callback": [success], "failure_callback": [failure]}`，不碰全局列表。
- **为什么值得学**：Python 异步世界里，一旦涉及流式取消、`asyncio.shield` 清理任务（`settle`）和并发重试，隐式 `ContextVar` 极易把 A 请求的子 Span 挂到 B 请求头上；而全局自动集成既会默认上传完整 Prompt 原文，又会因为每请求往全局列表塞对象引发内存泄漏。

### 差异 2（口径不造假）：Logical/Attempt 分层 + 缺价留白 vs 混算成功率 + 默认填 0

- **普通写法**：直接拿监控后台的 generation 总数算成功率、在父子层都填总 Token，遇到模型没配单价或断流缺用量时顺手填 `0` 或让监控后台自己猜价。
- **Compass 做法**（`observer.py:198-220`、`summary.py:90-158`）：只有真实进入 Adapter 的 Attempt 标 `generation` 并记原生用量；主模型成功率专门按 `compass.logical (stage=inference)` 的四种终态（`completed`/`failed`/`canceled`/`incomplete`）求和作分母；缺估价时主动不传原生 `model.name` 与 `cost_details`，前端标明“已知部分，N 次未知”。
- **为什么值得学**：这是方案评审（`DR-990-03` / `DR-990-04` / `DR-990-05`）重点拦下的真实大坑——混算会让重试拉低成功率、漏掉准备期/过载失败样本，而填 `0` 会让运营团队误以为某个昂贵新模型“零成本”。

### 差异 3（隐私真落地）：入口白名单 + 依赖日志抹平 + 出口剥离 `tracestate` vs “写代码时注意别打密码”

- **普通写法**：只约束业务代码里少打 `logger.info(prompt)`，以为开了白名单就万事大吉。
- **Compass 做法**（`privacy.py:241-265`、`content.py:22-84`、`export.py:24-108`）：不仅用 `FIELDS` + `GuardedExporter` 双层白名单，还主动给 `litellm`/`openai`/`httpx`/`opentelemetry` 等底层库装 `DependencyFilter` 抹平原始异常日志，在出口剥离 `tracestate` 里的 vendor 文本；连本地默认开启的正文采集也要经过 `PRIVATE_KEYS` 脱敏、正则去密钥和 16 KiB 安全截断。
- **为什么值得学**：线上数据泄露往往不是业务代码故意打印的，而是第三方 HTTP 客户端超时抛错把 `Authorization` 请求头打进了 traceback，或是协议头字段被夹带绕过了属性过滤。

### 差异 4（稳定性隔离）：识破 OTel 1.45.2 真超时坑 + 有界异步 vs 同步 flush / 盲信 BSP 参数

- **普通写法**：调用结束后调 `force_flush()` 确保日志不丢，或者以为在 `BatchSpanProcessor(export_timeout_millis=2000)` 写了 2 秒就能防网络卡死，甚至把 Langfuse 加进应用启动 `depends_on` 和 `/readyz`。
- **Compass 做法**（`export.py:136-158`、`main.py:156-174`）：核验 `opentelemetry-sdk==1.45.2` 源码后确认 `BSP` 的 `export_timeout_millis` 并未透传给 HTTP exporter，因此在 `OTLPSpanExporter(timeout=2)` 上显式设超时；配死 `512` 队列 / `64` 批次 / `1000ms` 调度；`/healthz` 和 `/readyz` 与 Langfuse 完全解耦，关机先收束模型任务再后台有界关闭 OTel。
- **为什么值得学**：可观测系统只是“副驾仪表盘”，绝不能反客为主抢方向盘——宁可丢几条 Span 并在自诊断里老实报 `dropped`，也绝不能拖慢或搞崩一次用户推理。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑通一遍测试，再故意拆掉出口的一道小锁看哨兵怎么漏出去，比死记十遍安全规范管用得多。

### 实验 1：一键验证可观测核心机制（约 1 分钟，已实测通过）

在 Compass 根目录执行（Windows PowerShell 务必带上 `PYTHONUTF8`）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_observability.py -q
```

你会看到 **28 项测试全部通过**（`28 passed`），覆盖了本课全部关键契约（以及后续课次复用该底座新增的 Context/Tool 观测用例）：

- **分布式与采样继承**：上游 `ratio=0/1` 而下游本地配置相反时，下游严格继承上游采样决定且拥有独立 `service.instance.id`；
- **防泄露与白名单**：非法 `traceparent`、`baggage`、超长字段、私塞未登记属性全部拦截，`tracestate` 内部传播但在 OTLP 出口被剥离；
- **执行链与口径**：429 重试生成 1 个 Logical + 2 个 Attempt、落库失败 `record_write_failed` 覆盖外层取消、排队与首字排除 Thinking 与非流式、过载零 Attempt、不完整缓存明细拒估价、14 条固定对比聚合计算；
- **故障隔离**：阻塞/失败的导出器在 800+ Span 涌入时队列严格 `<= 512` 且正常记录 `dropped` / `export_failures`，不阻塞调用且有界关机。

> **选做·本机 Docker 真实 Langfuse 联调**：如本机已启动 Docker（官方参考资源建议 4 核 16 GiB，验收机在 8 GiB Docker 内存下曾跑通），可在根目录执行 `pnpm observability init` → `pnpm observability up`，然后用 `work/observability/stack.env` 中的 `LF_ADMIN_PASSWORD` 和账号 `local.admin@compass.invalid` 登录 `http://127.0.0.1:8104` 查看真实 Trace；停止用 `pnpm observability down`（保留数据卷）。

### 实验 2：故障注入小实验——拆掉出口对 `tracestate` 的剥离会发生什么？（约 3 分钟）

1. **改哪里**：打开 [export.py](../../../apps/agent/src/compass_agent/observability/export.py) 第 96 行，把：
   ```python
   context = (export_context(span.context),)
   ```
   临时改成：
   ```python
   context = (span.context,)
   ```
2. **跑定向测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_observability.py -k "test_tracestate_propagates_internally_and_is_removed_from_otlp" -q
   ```
3. **观察现象与体会**：测试会立刻在 `assert b"SENTINEL" not in encode_spans(values).SerializeToString()` 处红灯失败——即使所有 Span 属性都严格通过了白名单，上游夹带在 W3C `tracestate` 里的 `vendor=SENTINEL` 依然原封不动钻进了发往 Langfuse 的 OTLP Protobuf 字节流里！亲眼见过这一幕，就能彻底记住为什么出口安检必须连 `SpanContext` 一起洗干净。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/observability/export.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事让你讲“企业级 LLM Runtime 的可观测和模型治理怎么做”，照这四步讲最稳：

1. **痛点**：模型从“能调通”走向“可运营”有三大拦路虎——多阶段链路（分类/路由/排队/重试/落库）耗时黑盒、混算 Attempt 与缺价填 0 导致成功率和成本造假、同步上报或自动全量埋点既可能拖垮主链路又容易泄露客户 SQL 和密钥。
2. **选型与方案**：先按业务阶段把可观测分成 A 轻量诊断 / B 生产运营 / C 规模治理 / D 合规隔离四类。Compass 处于 **B 类生产运营型**，果断做减法——不搞大而全的 Gateway/Collector/自研统计库，而是在进程内用**独立 OpenTelemetry SDK（1.45.2）+ 显式 `Observation` 句柄 + LiteLLM 逐请求闭包回调 + 本机 Docker Langfuse（v4.75.0 六服务）**；同时补齐 `service.instance.id` 和可信 W3C 上下文传播，为未来多实例演进留好接口。
3. **关键防坑点**：① **分层记账**：成功率按 `compass.logical` 的四终态算（含零 Attempt 过载和取消），Token/费用只在真正进入适配器的 `compass.attempt (generation)` 记一次，缺价宁可省略原生 `model.name` 和 `cost_details` 也绝不填 0 或让后台猜价；② **四道隐私锁**：BFF 丢弃浏览器追踪头、入口白名单 + 依赖日志抹平、正文按环境开关并做密钥脱敏与 16 KiB 截断、出口 `GuardedExporter` 二次校验并剥离 `tracestate`；③ **故障绝对隔离**：踩过 OTel 1.45.2 的 BSP 超时坑，显式给 HTTP exporter 设 2 秒超时 + 512 有界队列，监控停机主链路照跑。
4. **验证边界与延伸思考**：本地 28 项单元实测全通过（覆盖重试、终态优先级、哨兵防泄露、有界丢弃、14 条固定对比查询与跨实例采样）；官方验收也在本机 Docker Langfuse 六服务与受控夹具下跑通了 18 项 AC，**但需坦诚边界**：真实商业供应商的线上计费对账、长期大流量存储容量、正式计费账本与生产高可用不在本课覆盖范围内。至于课程留下的思考题——_“如果模型调用足够便宜、稳定且标准化，企业模型治理的核心会转向什么？”_——当底层调用像水电一样廉价稳定，治理重心就会从“通不通、贵不贵、慢不慢”，上移到**业务效果评测（Eval）、上下文与权限合规、工具副作用审计以及端到端任务 ROI**。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                                   | 一两句大白话答法                                                                                                                                                                                                               |
| ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **为什么不直接开 LiteLLM 自带的 Langfuse 自动集成，非要自己包一层 `Observation`？**            | 自动集成会默认把完整 Prompt、SQL 和响应发出去，而且喜欢往全局回调列表挂钩子，并发取消和重试时容易串线；自己包一层显式句柄虽然多写几百行，但换来了精确的 Logical/Attempt 层级、权威终态防覆盖和严格的出口安检。                 |
| **为什么 `compass.attempt` 缺价格时，连原生 `langfuse.observation.model.name` 都要故意省略？** | 因为只要传了原生模型名，Langfuse 可能会按自己内置的价格表自动补算一笔费用，这和我们锁定 SDK 的保守估价口径冲突；省略原生模型名和费用、只在业务 `metadata.model` 保留型号用于筛选，就能守住“未知就是未知，绝不胡乱补价”的底线。 |
| **为什么 `X-Compass-Trace-Id` 走 HTTP 响应头，而不是塞进 SSE 的 `final` 事件里？**             | 响应头在流式刚开始时就能拿到。如果模型吐到一半用户点了“停止”，或者中途网络断流根本没等到 `final` 事件，前端手里依然有 `trace_id` 可以复制给管理员排查；而且这样做完全不用修改原有的 SSE 协议状态机。                           |
| **既然采样 Trace 会丢数据、队列满也会丢 Span，那成本统计准不准？能拿来做计费吗？**             | **绝对不能拿来做正式计费或强审计。** 可观测数据的定位是“看趋势、做模型横评和排障”；所以 Compass 在前端明确提示“观测数据可能缺失”，并把未知尝试数单独标出来。真正按量收费或做租户配额扣减，必须走独立的持久化计量账本。         |
| **如果观测后台（Langfuse）挂了或者卡慢，会对正在聊天的用户造成什么影响？**                     | 几乎零影响。观测导出在后台独立线程跑，内存队列封顶 512 条、HTTP 请求 2 秒超时就放弃并记一笔 `export_failures`，绝不会卡住推理线程、绝不会触发模型重试，也不会让 Agent 的 `/healthz` 和 `/readyz` 变红。                        |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 1 分钟讲清 A/B/C/D 四类可观测需求分型，以及 Compass 选 B 类“生产运营型”并拒绝过早引入 Gateway/Collector/自建统计库的理由。
- [ ] 我能画出一轮 Chat 在 Langfuse 里的三层 Span 树（`compass.request` → `compass.logical` / `compass.route` → `compass.wait` / `compass.attempt` / `compass.backoff` / `compass.finalize`），并说清为什么成功率和用量不能混在同一层算。
- [ ] 我明白入口白名单、依赖日志 `DependencyFilter`、受控正文脱敏/16 KiB 截断、以及出口 `GuardedExporter` 剥离 `tracestate` 各自防的是哪一种泄露路径。
- [ ] 我记住 OTel Python 1.45.2 的真实踩坑点（必须在 `OTLPSpanExporter` 上显式设 `timeout=2`，不能指望 BSP 的 `export_timeout_millis`），并能解释 512 队列满时的降级策略。
- [ ] 我清楚“可观测估价”与“正式计费账本”的边界，知道缺价或缓存明细不全时为什么宁可留白标 `unknown` 也不填 `0`。

**当前已验证与待真实环境验证边界（心里有数）**：

- **本机已实测验证**：`apps/agent/tests/test_observability.py` 共 **28 项单元测试全部通过**（覆盖跨实例传播、反向采样继承、哨兵防泄露、429 重试分层、落库失败权威终态、512 有界队列丢弃、14 条固定对比聚合、缓存缺字段拒估价等）；官方 `compass/L14-complete` 实施记录已完成 Docker 六服务与 18 项 AC 的受控夹具验收。
- **待按需在真实环境补齐验证**：在当前开发机上实际执行 `pnpm observability init && pnpm observability up` 拉起本地 6 容器并验证 `http://127.0.0.1:8104` 真实 Trace 入库；以及接入真实商业模型供应商后，核对真实厂商返回的缓存 Token 细类、本地 SDK 价格目录覆盖度与真实生产并发下的队列丢弃率。
