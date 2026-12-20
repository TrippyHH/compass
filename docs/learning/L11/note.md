# 第 11 课学习笔记：统一模型调用与 LLM Runtime

> **适用基线**：前置基线 `v0.0.1`（提交 `999ca01`）｜ 官方完成点 `compass/L11-complete`（提交 `aa64368`）\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课给 Compass 建起了一层**“嵌入 Agent 进程内的统一模型执行底座（LLM Runtime）”**——对外把模型管理、能力测试和 Chat 选模全链路打通，对内用**自有契约 + 能力矩阵 + 双协议适配器（LiteLLM Core 接各类生成模型、System One 接决策模型）+ 单次出站与流完整性守卫**隔离各家 SDK 的坑，做到**配置能管、能力透明、断流不造假、凭据和私有思维链零泄露**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

做个人 Demo 时，在业务代码里直接 `import openai` 调一下模型两分钟就能跑通；但一旦进入多租户企业级 DataAgent，到处直连模型 SDK 或直接照搬开源网关，很快会在三个地方彻底翻车：

1. **业务代码四处直连 SDK，换模型、控费用、查故障全失控**：分析对话、报告生成、路由分类各自散落着不同的 API Key、超时和流式解析逻辑。一旦模型升级或切供应商，全仓到处改代码；更致命的是，许多 SDK 默认开启隐式重试和静默丢参数（`drop_params=True`），用户只点了一次“发送”，底层却悄悄扣了两三次费，连谁调的、用了哪个配置版本、有没有把 `reasoning_effort` 悄悄丢掉都无从查证。
2. **“直接上个开源模型网关（如 One API / LiteLLM Proxy）不就行了？”——碰到异构协议与企业边界立刻撞墙**：普通代理网关的强项是“把 OpenAI 格式统一转发出去”，但企业级 Agent 很快就会面对不长成聊天气泡的模型——比如阿里云 `decision-model-preview` 和 TypeSafe/JEV 的 System One 决策模型（喂的是 `state + questions`，吐的是带概率分布的 `choice / noul / score`）；还有 DeepSeek Thinking 模式下必须往返加密保护的私有思维链、本地 JSON Schema 严格校验、以及租户权限与调用记录解耦。硬塞进独立网关，不仅多一跳网络延迟和运维成本，还会把关键的能力语义抹平。
3. **把“没抛异常”当成“调用成功”，半截回答直接喂给下游**：流式消费 SSE 时，如果上游网络中途断开没发结束帧、输出撞到 `max_tokens` 被硬截断、工具调用 JSON 只吐了一半，甚至模型正文里恰好说了 `[DONE]` 被旧版 SDK 误认成流结束标记，朴素写法照样返回成功，把半截结果和残缺工具参数送进经营分析流程，静默污染决策结论。

### 1.2 核心术语大白话速查表

> 课程里反复强调先划清“五个角色”的职责边界，再加上本课落地的核心工程对象，先花 1 分钟看懂这张表，后面读代码就完全不费劲。

| 术语 / 缩写                             | 大白话解释                                                                                                                                                               | 在第 11 课里的作用                                                                 |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------- |
| **五个上下游角色边界**                  | **Agent Harness** 管整个多步任务循环；**LLM Runtime** 只管“一次逻辑模型调用”；**SDK** 翻译协议；**Model Gateway** 管独立网络代理入口；**推理引擎**（如 vLLM）管 GPU 算力 | 避免把业务循环、代理部署和单次模型调用揉成一团，确立本课只守住“一次模型调用”边界   |
| **LLM Runtime（模型执行层）**           | 嵌入 `apps/agent` 进程内的薄执行内核，只负责能力校验、超时、取消、协议适配、流式归一和资源收尾，**不查数据库、不管租户权限、不执行业务工具**                             | 所有测试和 Chat 调用的唯一模型执行入口，也是后续第 12～14 课扩展路由与可靠性的地基 |
| **Provider 配置快照 (`ModelSpec`)**     | 管理员在后台配好的一条模型接入记录；每次调用前先锁行读出一份不可变快照，同时区分管理版本 `version` 和绑定版本 `binding_version`                                          | 在途请求不受管理员中途改名/换密钥影响；改绑定会自动让旧工具续接令牌失效            |
| **System One 决策协议**                 | 阿里云 `decision-model-preview` 与 TypeSafe/JEV 共用的结构化决策接口（`/systemone`），输入 `state + questions`，输出多选/是非/评分及概率分布                             | 证明 LLM Runtime 不止能包 OpenAI 对话模型，也能用统一生命周期容纳完全不同的协议    |
| **单次出站 (`SingleAttemptTransport`)** | 在 HTTP 传输层加的一把“只准发一次”的锁，同时关闭 SDK 重试、自动降级与重定向，并记录 `upstream_outcome_unknown`（上游结果是否未知）                                       | 第 11 课故意锁死最多出站 1 次，防止隐藏计费；发包后超时/断流诚实告知“上游结果未知” |
| **加密续接令牌 (`continuation_token`)** | 把 Thinking 私有推理字段或原厂工具 ID 用 Fernet 加密成 15 分钟有效的密文，绑定操作人、作用域、模型绑定版本与可见历史摘要                                                 | 解决工具调用续接必须回传私有状态的协议要求，同时做到浏览器、日志、数据库零明文泄露 |

### 1.3 整课全景图（一次模型调用到底经过了哪几步）

```mermaid
flowchart TB
  Browser["浏览器：模型管理 / 能力测试 / 分析 Chat"] --> WebBFF["Web BFF：短事务查身份、权限与有效空间"]
  WebBFF --> BffCommit["提交 Web 事务后，带服务令牌与可信上下文调 Agent"]
  BffCommit --> AgentApi["Agent Model API：校验服务身份、2MiB 限流与 16 项 SSE 队列"]
  AgentApi --> ServicePrep["ModelService 准备：短事务锁配置快照 + call_id 占位 running 后提交"]
  ServicePrep --> Decrypt["仅在请求内存解密 API Key 与连接参数"]
  Decrypt --> RuntimeCore["LLM Runtime 内核：能力校验 + 180 秒单调时钟期限 + 取消控制"]
  RuntimeCore --> AdapterBranch{"按保存的适配器标识分发"}
  AdapterBranch -->|"生成模型（litellm_chat）"| LiteAdapter["LiteLLMChatAdapter：复用 LiteLLM Core 协议 + 禁重试 + 工具与 Schema 校验"]
  AdapterBranch -->|"决策模型（systemone_decision）"| DecisionAdapter["SystemOneDecisionAdapter：单次 POST /systemone + 概率分布严格校验"]
  LiteAdapter --> FinalGate["Runtime 终态门禁：核验正常结束标记 + 有界关闭资源（<=2 秒）"]
  DecisionAdapter --> FinalGate
  FinalGate --> FinishDb["ModelService 收尾：独立短事务条件写唯一终态（<=2 秒保护）"]
  FinishDb --> ClientOut["返回完整 JSON 或唯一 SSE final 事件"]
```

顺着图读完一次请求的四步主线：

1. **权限和业务归 Web，绝不把大模型等待塞进数据库事务**：浏览器发请求到 Web BFF，BFF 在短只读事务里校验登录态、空间归属和权限（Chat 需同时具备 `module.analysis` 和 `models.invoke`），**事务提交后**才带着专用服务令牌和 `TrustedContext` 转发给 Agent。
2. **先拿不可变快照和 `call_id` 占位，再出站调模型**：Agent 的 `ModelService` 在一笔短事务里锁定配置行、取出不可变 `ModelSpec`、插入一条 `status='running'` 的调用元记录并立刻提交，防止同一 `call_id` 重复出站，也不在等模型响应时占着数据库连接。
3. **进入纯净的 LLM Runtime 执行内核**：`Runtime.invoke()` 在调用前先做能力与预算检查、扣上 180 秒单调时钟总期限，再按绑定好的适配器分别走 `LiteLLMChatAdapter` 或 `SystemOneDecisionAdapter`；出站最多 1 次，流结束必须核验完整终止标记与内容校验。
4. **先有界清理资源、再落库确认终态、最后吐唯一 `final`**：无论正常完成、断流、超时还是用户点击“停止”，Runtime 都在最多 2 秒内关闭底层连接，应用层再用独立短事务把 `running` 条件更新为 `completed / failed / canceled / incomplete`，确认写库成功后才向前端发唯一的 `final` 事件。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：同进程薄 Runtime 与单向依赖分层（划清“管任务”和“管调用”）

1. **没它会怎样**：如果把数据库读写、租户权限判断、HTTP 响应拼装、SDK 协议转换全混在一个函数里，未来第 12 课加多模型路由、第 13 课加重试降级、第 16 课接入 Agent Loop 时，每改一个点都会牵动整套 Web 和数据库代码；测试时也必须启动整套数据库和浏览器才能测一次超时或取消。
2. **核心思路（大白话）**：把系统切成职责干净的三段管道，且依赖严格单向流动——**`model_api.py`（HTTP 门卫）→ `models/service.py`（档案与账本管家）→ `llm/runtime.py`（只管打一通电话的执行内核）**。
   - `llm/` 内核被硬性规定**绝对不能导入 `models`、SQLAlchemy 或 FastAPI**（项目里专门写了一条 AST 静态检查单测做架构守卫，谁违规导入 CI 直接红）。
   - 为什么做成“进程内薄层”而不是独立微服务？因为当前只有 `apps/agent` 一个真实消费者，进程内直接用 Python 类型交互零序列化损耗、零额外运维跳转；等以后真有多个独立应用要复用时，再顺着清晰接口抽出共享包或网关。
3. **拿一个真实例子走一遍**：
   - 租户分析师在 Chat 选中“经营分析（`deepseek-v4-pro`）”发起流式提问。
   - Web BFF 先查 `Web/main` 确认用户对该工作区拥有 `module.analysis` + `models.invoke`，提交事务后把 `TrustedContext` 和 `call_id` 发给 Agent。
   - `ModelService.prepare()` 在 `Agent/main` 短事务中以 `FOR SHARE` 锁住 Provider 配置、复核启用且允许 Chat 展示、插入 `model_call(status='running', deadline_at=...)` 并提交；接着只在请求内存里解密 API Key，构造不可变 `ExecutionRequest` 交给 `Runtime.invoke()`。
   - 如果分析到第 3 秒用户点击“停止”，取消信号沿 `HTTP 断开 → ModelService 取消子任务 → Runtime 关闭 HTTP 客户端（≤2 秒）→ 抛出携带已发标志的 RuntimeCancelled → ModelService 短事务落库 canceled（≤2 秒）` 一路收干净，不留僵尸连接。
4. **关键参数与出事兜底**：

| 关注点             | 当前实现规则                                                                                                                                       | 为什么要这样兜底                                                               |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| 全链路预算与时钟   | 准备 + 模型执行 + 流回压共用 `180 秒` 事件循环单调时钟（`started_monotonic`），建连上限 `10 秒`；外围 BFF `190 秒`、浏览器 `200 秒`                | 单调时钟不怕服务器校时跳变；外围超时永远比内核略宽，确保内核先收尾再由外围兜底 |
| 资源与写库收尾上限 | `finally` 关闭 HTTP/流连接最多等 `2 秒`（单客户端 `1 秒`）；`ModelService._finish` 写终态最多屏蔽取消 `2 秒`                                       | 避免上游连接假死卡住整个协程，也不因客户端突然断开而漏写调用终态记录           |
| 写终态失败怎么办   | `repository.finish` 返回非 `True` 或超时 → 公开结果改写为 `status="failed"`、`error_code="record_write_failed"`，并带出 `upstream_outcome_unknown` | 诚实告诉调用方“写账本没确认，上游可能已执行”，禁止靠重发模型请求来补写记录     |
| 进程崩溃遗留记录   | 终态只能从 `WHERE status='running'` 条件更新一次；若进程意外退出留下 `running`，查询超过 `deadline_at` 自动派生为 `incomplete` 且结果未知          | 保证账本状态诚实，不引入无依据的后台自动重发                                   |

---

### 2.2 轮子二：统一契约 + 能力矩阵 + 双协议适配器（复用 LiteLLM 又不被对话格式绑死）

1. **没它会怎样**：如果为了图省事把所有模型都硬套进 OpenAI 的 `messages` 对话接口，阿里云 / JEV 的决策模型根本表达不出 `choice / noul / score` 和概率分布；反过来，如果不复用 LiteLLM Core，每接一家 OpenAI / Anthropic / Gemini / Azure / Bedrock / Vertex 都要自己重写认证、参数映射和流式解析；如果前后端各自维护一份“哪个模型支持什么能力”的判断表，UI 让用户点了不支持的参数，请求发到上游才报错白花钱。
2. **核心思路（大白话）**：**目录离线读、能力后端唯一算、协议按大类分两条腿走路**。
   - **离线目录 + 无白名单开放 (`catalog.py`)**：启动前固定 `LITELLM_LOCAL_MODEL_COST_MAP=True`，直接读取锁定版本 `litellm-core==1.106.6` 自带的本地元数据（含 3,173 个目录项）加上 4 个项目预设（`deepseek/deepseek-v4-pro`、`deepseek/deepseek-flash`、`aliyun/decision-model-preview`、`typesafe/jev-latest`），完全不联网拉目录；同时取消型号白名单，允许管理员手动输入任意 `provider/model` 或 `aliyun/`、`typesafe/`、`systemone/` 前缀接入新版本模型。
   - **单一能力真相源 (`capabilities.py`)**：由 Agent 统一计算每个模型的 6 项能力（同步、流式、工具、Thinking、JSON 输出、Schema 输出），每项明确标为 `supported / unsupported / unknown` 并附原因，API 下发给前端直接渲染按钮。普通调用（`verified` 模式）对 `unsupported` 和 `unknown` 一律出站前拒绝；管理员测试页（`diagnostic` 模式）允许对 `unknown` 做显式诊断。`chat_supported` 统一把决策模型拦在分析 Chat 门外（数据库还有 `CHECK(kind = 'llm' OR chat_visible = false)` 双保险）。
   - **双适配器共用一个接口 (`ProviderAdapter.invoke`)**：
     - `LiteLLMChatAdapter`：接管所有生成模型，复用 LiteLLM Core 的原生协议、认证与平台加密保存的 `connection_params`（如 Azure `api_version`、Bedrock 区域、Vertex 项目），同时显式传 `num_retries=0`、`max_retries=0`、`drop_params=False`、`caching=False`，对 DeepSeek 补齐 `extra_body.thinking` 与 `reasoning_effort` 映射，并用 `jsonschema` Draft 2020-12 做本地结构校验（禁止外部联网 `$ref`）。
     - `SystemOneDecisionAdapter`：不硬套 LiteLLM，直接用不到 140 行的 `httpx` 显式适配器向 `<base_url>/systemone` 发单次 Bearer POST，支持 `choice`（1～255 选项）、`noul`（是否概率）、`score`（2～255 级评分），逐题校验概率范围与归一化之和（误差 ≤ 0.001），绝不伪造不存在的 `output_tokens`。
3. **拿一个真实例子走一遍**：
   - **路径 A（生成模型）**：用户在 Chat 选 `deepseek-v4-pro`，开启 `thinking=True, reasoning_effort="high"`，要求按 JSON Schema 输出。`validate_input` 先确认模型支持 Thinking 且 `high` 在允许档位 `["low", "high", "max"]` 内、Schema 合法且无远程 `$ref`；`LiteLLMChatAdapter` 组装系统提示词与 `response_format={"type": "json_object"}` 发给上游；返回后做 JSON 解析与本地 `Draft202012Validator` 校验，不合格时把具体错误路径（如 `/items/0/amount`）放进 `validation.paths` 并返回 `schema_validation_failed`，绝不自动重发偷偷修复。
   - **路径 B（决策模型）**：管理员在测试页加载“工单综合决策”示例，调 `typesafe/jev-latest`，提交一段工单 JSON 作为 `state` 和 3 道题（意图分类 `choice`、是否升级 `noul`、严重度 `score`）。`SystemOneDecisionAdapter` 请求 `https://api.typesafe.ai/v1/systemone`，校验返回的 `answers` 键集合与题目完全一致、概率全为有限数且和为 1、`score` 的 `legend` 与提交的评分档位一致，原样保留供应商 `raw_response` 供测试页“原始响应”标签检查（只驻留页面内存，不落库）。
4. **关键参数与出事兜底**：

| 关注点             | 当前实现规则                                                                                                                                  | 为什么要这样兜底                                                                    |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 请求与输入体积上限 | 仅调用接口放宽 Envelope 到 `2 MiB`（CRUD 保持 `64 KiB`）；可见输入 `64 KiB`、单 Schema `16 KiB`、最多 `64` 条消息、`16` 个工具、`16` 道决策题 | 在进入 FastAPI 解析和模型计费前拦截超大载荷，防内存被打爆                           |
| 输出与续接上限     | 默认 `max_tokens=8192`（上限 `32768`）；可见输出 `1 MiB`、私有推理 `1 MiB`、续接密文 `1 MiB`、HTTP/SSE 单帧 `2 MiB`                           | 流式边收边计字节，超限立即终止并报 `response_too_large`，不静默截断骗过业务         |
| 能力冲突与未知参数 | 关闭 Thinking 时传 `reasoning_effort` 直接 422；强制 `drop_params=False`；禁止 `connection_params` 覆盖消息/模型/重试/客户端                  | 宁可提前明确报错，绝不让 SDK 悄悄吞掉关键参数造成“以为开启了其实没生效”             |
| 决策进 Chat 防护   | 接口 DTO（`ChatCallInput` 只认 `GenerateInput`）+ `capabilities.chat_supported` + 数据库 `CHECK` 约束三道拦网                                 | 就算有人绕过前端界面直接伪造 API 请求把决策 Provider ID 传给 Chat，也会在出站前拦截 |

---

### 2.3 轮子三：单次出站传输与流完整性守卫（防偷偷重发、防 `[DONE]` 误判、防半截当成功）

1. **没它会怎样**：真实联调 DeepSeek 时，团队亲手踩中了两个隐蔽坑——第一，供应商响应带 gzip 压缩，如果先按压缩前字节数限流或直接当明文扫描会漏检；第二，锁定的 `litellm-core 1.106.6` 解析 SSE 时会在 JSON 解码前直接扫子串 `[DONE]`，只要大模型正文里恰好吐出 `[DONE]` 字样，SDK 就会误以为流结束了，直接把后面的回答全截掉！此外，如果网络半路断开，适配器退出循环时没抛异常，上层就容易误判为成功。
2. **核心思路（大白话）**：在底层 HTTP 传输和 Runtime 出口装上**四道硬核质检门**：
   - **第一道：`SingleAttemptTransport` 单次出站锁**：实例里有个 `self.used` 标志位，调用 `handle_async_request` 超过一次直接抛 `provider_protocol_error`；`follow_redirects=False` 防止跳到未授权地址；非 2xx 响应直接关闭流并映射成稳定错误码（401/403 鉴权失败、429 限流、5xx 上游不可用）。
   - **第二道：`DecodedResponseStream` 先解压再限长**：通过 `response.aiter_bytes()` 按块流式解压 gzip，避免先整包缓冲爆内存，再把解压后的真实字节送去计数（超 2 MiB 立刻切流）。
   - **第三道：`ObservedStream` 严守 SSE 帧协议**：逐行切分 SSE，只有遇到标准空行才提交一帧；只有整帧内容精确等于 `[DONE]` 才标记 `saw_done=True`；把正常 JSON 正文里的 `[DONE]` 替换成等价 JSON 转义 `\u005bDONE\u005d`，模型照常输出原词，同时彻底堵死 SDK 提前截流的 Bug。
   - **第四道：`Runtime` 终态门禁与诚实状态**：适配器退出后，Runtime 统一复核 `normal_eof=True` 且 `finish_reason in {"stop", "tool_calls"}`。但凡没收到正常结束帧、`finish_reason == "length"`（被截断）、空输出或工具参数 JSON 不完整，全部打回为 `incomplete` 或 `failed`；只要曾经向前端吐过片段（`resources.has_partial=True`）后发生异常，就老老实实标 `incomplete` 并保留已收到的部分内容。
3. **拿一个真实例子走一遍**：
   - DeepSeek 流式输出 `"步骤1已完成 [DONE]，接下来分析退款..."`，吐完前半句后上游网络突然断开（没有发送独立的 `data: [DONE]\n\n` 帧）。
   - 前半句经过 `ObservedStream` 时，正文里的 `[DONE]` 被安全转义为 `\u005bDONE\u005d`，LiteLLM 不会误截流，前端正常看到 `"步骤1已完成 [DONE]"`。
   - 随后连接中断进入 EOF，`ObservedStream` 没有见到独立 `[DONE]` 帧，`resources.saw_done` 保持 `False`，`complete_output` 与 `Runtime` 检测到异常终止；因为 `resources.has_partial=True` 且 `resources.sent=True`，最终返回 `status="incomplete"`、`error_code="stream_interrupted"`、`upstream_outcome_unknown=True`——前端明确标出“输出未完成”，绝不谎报成功。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                                | 为什么要这样兜底                                                                         |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| 重试与降级策略       | `CallPolicy` 强制 `max_attempts=1`、`allow_fallback=False`；LiteLLM 传 `num_retries=0, max_retries=0`                                       | 第 11 课先保证“点一次最多出一通上游请求”，重试编排留待第 13 课带 Attempt 账本一起做      |
| SSE 流事件契约       | 公开流仅有 `start → reasoning_meta / text_delta / tool_delta → final`，基于 `POST + fetch`，有界队列 `maxsize=16`                           | 不用浏览器 `EventSource`，杜绝断网后浏览器偷偷自动重连重复发付费请求；队列 16 项提供回压 |
| `finish_reason` 分类 | 仅 `stop` / `tool_calls` 可通过；`length` → `output_truncated`；`content_filter` / `refusal` → `model_refused`；缺失 → `stream_interrupted` | 把“没说完”“拒答”“断流”清清楚楚分开，避免业务把截断答案当完整结论                         |
| 错误脱敏             | 上游原始错误正文、HTTP 响应头和异常栈绝不返回浏览器，统一映射为固定安全错误码（如 `internal_error`、`model_authentication_failed`）         | 防止把上游内部报错、代理地址或凭据片段不小心泄露给终端用户                               |

---

### 2.4 轮子四：三表持久化、并发幂等与加密工具续接（凭据不外泄、点两次不重发）

1. **没它会怎样**：如果模型配置写在 YAML 里，管理员每改一个密钥都要发版重启；如果把配置、变更审计和调用记录塞进一张表，高频调用会不断冲刷配置行；如果没有幂等键和乐观锁，管理员弱网双击“保存”会建出两条重名配置，两人同时编辑还会后写覆盖前写；如果把 Thinking 私有思维链明文交给前端做工具续接，既泄密又能被篡改。
2. **核心思路（大白话）**：
   - **三表各司其职（全归 `Agent/main`）**：
     - `model_provider`：存可维护配置（`lower(trim(alias))` 大小写无关唯一，无硬删除入口防历史记录断链），用 `version` 管普通编辑乐观锁，用 `binding_version` 管核心绑定变化（改模型/端点/密钥才涨它）。
     - `model_change`：以浏览器生成的 `operation_id` 为主键，同事务记录变更了哪些**字段名**（不记密钥值）以及请求规范化后的 HMAC 指纹 `request_mac`——弱网重发同一 `operation_id` 且指纹一致直接回原结果，篡改内容复重发则 409 拒绝。
     - `model_call`：以客户端 `call_id` 为主键，出站前先插入 `running` 占位；并发重复提交同 `call_id` 直接在数据库主键边界报 409 `call_already_exists`，从根上杜绝重复出站。表里只存元信息（版本、请求/实际响应模型、耗时、用量、安全错误码），**绝不存 Prompt、回复正文、工具参数或原始 Thinking**。
   - **凭据加密 + 窄接口续接 (`secrets.py` + `continuation.py`)**：
     - 凭据和连接参数用 `cryptography.Fernet`（主密钥 `COMPASS_MODEL_ENCRYPTION_KEY`）按 `purpose="provider_key"` + `provider_id` 加密存库，界面读取只返回 `has_api_key: true`，编辑留空保持原密钥。
     - Runtime 和 Adapter 根本拿不到 `SecretStore`，只能拿到窄接口 `ModelContinuationCodec`，它硬编码只许加解密 `purpose="tool_continuation"`、有效期 900 秒（15 分钟）的 `continuation_token`——就算适配器被攻破也解不开数据库里的 API Key。
3. **拿一个真实例子走一遍**：
   - 管理员在测试页开启 Thinking + 工具声明调 DeepSeek，模型返回了工具调用请求。`LiteLLMChatAdapter` 把模型内部工具 ID 哈希脱敏为公开不透明 ID（非 DeepSeek 路径生成 `call_<sha256前32位>`），同时把私有 `reasoning_content`、原生 `tool_calls`、当前 `actor/scope/provider/binding_version` 以及可见历史消息的 SHA-256 摘要打包加密成 `continuation_token` 返回。
   - 管理员在界面手工填好工具返回结果、点“继续调用”。服务端 `continuation.restore()` 依次验完 5 道锁：① 解密且未超 900 秒 TTL；② 操作人、作用域、Provider 和 `binding_version` 完全一致；③ 历史前缀消息哈希分毫不差（防篡改历史）；④ 新增消息全为 `tool` 角色且 ID 集合与允许列表精确匹配无重复；⑤ 还原私有 `reasoning_content` 与原厂工具 ID 再发给模型。任何一道不过，出站前直接报 `continuation_invalid`。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                      | 为什么要这样兜底                                                       |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| 凭据与端点安全       | `COMPASS_MODEL_ENCRYPTION_KEY` 做 Fernet 加密；`COMPASS_MODEL_ALLOWED_ORIGINS` 精确限制 HTTPS origin，禁 userinfo/query/fragment  | 即使数据库泄漏也不漏明文 Key；精确 origin 白名单防止 SSRF 打进企业内网 |
| 幂等与并发控制       | 保存带 `operation_id` + `request_mac` + `expected_version`；调用带唯一 `call_id`（重复报 409）                                    | 弱网重试不建重名配置、不重复出站扣费；多人同时编辑不互相覆盖           |
| 续接令牌有效期与绑定 | Fernet 原生签发时间校验 `ttl=900` 秒，密文上限 `1 MiB`，绑定 `actor / scope / provider / binding_version`                         | 跨人、跨租户、换模型、改密钥或超过 15 分钟的旧令牌自动失效，拒绝续接   |
| 权限隔离与清屏       | 租户侧仅展示开放生成模型摘要，隐藏 Base URL 与密钥；前端 `DocumentSession` 在切租户、撤权或离开页面时立即取消请求并清空内存上下文 | 满足 B 端企业最基本的多租户隔离与失权收口要求                          |

---

## 3. 代码导览（不用啃全仓，只看这 6 个文件）

### 3.1 核心文件地图

按 `v0.0.1 → compass/L11-complete` 的真实 Git 增量统计，本课一共改动了 **123 个文件（+25,962 / -393 行）**，横跨 Agent 数据库迁移（`0002_llm_runtime`、`0003_systemone_decision`）、Web 权限迁移（`0003_model_invocation_permission`）、跨端契约生成、前端页面与大量测试。但真正承载 **LLM Runtime 执行内核与调用生命周期** 的，只有下面这 6 组核心 Python 文件：

| 对应概念                 | 文件路径                                                                                                                                                                                                           | 核心类 / 函数                                                                     | 一句话说清它干嘛                                                                |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| 执行内核大脑             | [runtime.py](../../../apps/agent/src/compass_agent/llm/runtime.py)                                                                                                                                                 | `Runtime.invoke`、`_consume_cleanup`                                              | 串联深拷贝入参、能力校验、180 秒期限、适配器执行、终态门禁与 2 秒有界资源清理   |
| 能力真相源与入参校验     | [capabilities.py](../../../apps/agent/src/compass_agent/llm/capabilities.py)                                                                                                                                       | `chat_supported`、`capabilities`、`validate_input`、`validate_schema`             | 唯一的能力矩阵与参数校验入口，区分 `verified / diagnostic` 模式，拦住非法组合   |
| 生成模型适配器           | [litellm_chat.py](../../../apps/agent/src/compass_agent/llm/litellm_chat.py)                                                                                                                                       | `LiteLLMChatAdapter.invoke`、`complete_output`、`enforce_output_budget`           | 封装 `litellm.acompletion`，管流式分片聚合、工具/Schema 校验与续接密文往返      |
| 决策模型适配器           | [systemone_decision.py](../../../apps/agent/src/compass_agent/llm/systemone_decision.py)                                                                                                                           | `SystemOneDecisionAdapter.invoke`、`validate_answers`                             | 阿里云与 JEV 共用的 `/systemone` 单次 POST 适配器，严格核对概率分布与题型语义   |
| 单次传输守卫与加密续接   | [transport.py](../../../apps/agent/src/compass_agent/llm/transport.py)、[continuation.py](../../../apps/agent/src/compass_agent/llm/continuation.py)                                                               | `SingleAttemptTransport`、`ObservedStream`、`restore`、`seal`                     | 锁死单次出站、先解压再限长、防 `[DONE]` 误截流；完成 5 重校验的私有状态续接     |
| 应用生命周期与 HTTP 边界 | [service.py](../../../apps/agent/src/compass_agent/models/service.py)、[model_api.py](https://github.com/TrippyHH/compass/blob/9b6220525f257a122c132471688c6ad112ea61d8/apps/agent/src/compass_agent/model_api.py) | `ModelService.prepare/run/_finish`、`settle`、`invoke`、`ModelBoundaryMiddleware` | 管短事务快照与占位、凭据解密、断连监听、终态落库、服务令牌认证与 16 项 SSE 队列 |

### 3.2 最值得看懂的两段核心逻辑（精简版）

**片段 1：`Runtime.invoke` 的单次调用生命周期与终态门禁（`compass/L11-complete` 版 `llm/runtime.py` 第 55～124 行精简主干）**

```python
try:
    async with asyncio.timeout_at(request.policy.deadline_monotonic):
        if loop.time() >= request.policy.deadline_monotonic:
            raise TimeoutError()
        validate_input(spec, request.input, request.context.capability_mode, request.policy.limits)
        adapter = self.adapters.get(spec.adapter)
        if adapter is None:
            raise RuntimeFailure("capability_not_supported")
        output = await adapter.invoke(request, session)
        if output.kind != request.input.kind:
            raise RuntimeFailure("provider_protocol_error")
        if not progress.normal_eof or progress.finish_reason not in {"stop", "tool_calls"}:
            raise RuntimeFailure("stream_interrupted")
        if progress.validation.status == "invalid":
            raise RuntimeFailure("schema_validation_failed")
        progress.output = output
        status = "completed"
except asyncio.CancelledError:
    canceled = True
except Exception as exc:
    # 只要已经向前端吐过部分片段，或明确是断流/截断，就诚实标为 incomplete 而非 failed
    status = (
        "incomplete"
        if resources.has_partial or code in {"stream_interrupted", "output_truncated"}
        else "failed"
    )
    unknown = resources.sent and code in {
        "model_timeout",
        "model_unavailable_upstream",
        "stream_interrupted",
        "internal_error",
    }
finally:
    # 给底层连接清理最多 2 秒窗口，用 shield 抵御重复取消；超时果断放弃防卡死
    cleanup = asyncio.create_task(resources.close())
    ...
```

看懂这段就握住了 LLM Runtime 的核心骨架：

1. **同一把时钟管全程**：`deadline_monotonic` 从 `prepare()` 开始计时，执行和流回压全共用这 180 秒，不会出现“准备卡 100 秒、执行又重新算 180 秒”的失控。
2. **出站前先拦截**：`validate_input` 把能力不支持、参数冲突、超长输入全部挡在 `adapter.invoke` 之前，做到零出站、零浪费。
3. **不轻信适配器正常返回**：就算适配器没抛异常，Runtime 依然要复核 `normal_eof`、`finish_reason` 和 `validation`；任何一项没过都不给 `completed`。
4. **收尾绝不无限挂死**：`finally` 里最多花 2 秒关掉所有 HTTP client 和流响应，就算外部连续发两次取消也不丢清理动作。

**片段 2：`ObservedStream.line` 解决 SSE 真实结束判定与 `[DONE]` 误判（`compass/L11-complete` 版 `llm/transport.py` 第 95～113 行原文）**

```python
def line(self, line):
    if line:
        if line.startswith(b"data:"):
            value = line[5:]
            self.data_lines.append(value[1:] if value.startswith(b" ") else value)
        return None
    if not self.data_lines:
        return None
    payload = b"\n".join(self.data_lines).strip()
    self.data_lines.clear()
    if payload == b"[DONE]":
        self.resources.saw_done = True
        return b"data: [DONE]\n\n"
    value = self.payload(payload)
    # LiteLLM 1.106.6 scans for a sentinel substring before parsing JSON.
    # JSON-equivalent escapes preserve model text while making only real DONE a sentinel.
    normalized = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    normalized = normalized.replace(b"[DONE]", b"\\u005bDONE\\u005d")
    return b"data: " + normalized + b"\n\n"
```

这短短 19 行非常典型地体现了企业级工程与 Demo 的差别：

1. **严格认空行分隔**：没收到空行就不产出事件，半截流直接遇到 EOF 时 `saw_done` 永远是 `False`，绝不把残缺帧当完成。
2. **只认独立 `[DONE]` 帧**：只有整帧内容精确等于 `b"[DONE]"` 才置位 `saw_done = True`，证明上游真的优雅收尾了。
3. **用 JSON 等价转义绕开 SDK 暗坑**：模型正文里正常出现的 `[DONE]` 被转成 `\u005bDONE\u005d` 交给 LiteLLM，JSON 解析后内容一字不差，但绕开了旧版 SDK 粗暴子串匹配导致提前截流的隐患。

---

## 4. 朴素做法 vs Compass 企业级设计（最值得学的 4 个工程取舍）

> **演进验证提示**：如果你打开当前工作区（已推进到第 24 课的 `practice/L24`）对比 `compass/L11-complete`，会发现后来新增的多模型可靠重试（`executor.py`）与进程并发准入（`admission.py`）都是**直接包在第 11 课 `Runtime.invoke` 外面长出来的**，第 11 课的核心内核单测 `test_runtime.py` 和 `continuation.py` 甚至一行都不用重写——这正是把第 11 课边界划干净带来的长期复利。下面提炼本课最硬核的 4 个设计取舍：

### 取舍 1（架构选型）：直接搭独立开源模型网关 vs 进程内薄 Runtime + 复用 LiteLLM Core

- **朴素做法**：一上来就部署独立的 LiteLLM Proxy / One API / New API 服务，所有业务发 HTTP 到网关，再由网关转给模型厂商。
- **Compass 企业级设计**：在 `apps/agent` 内部建一层纯 Python 薄 Runtime，复用 `litellm-core` 库做生成协议翻译，另配轻量 `SystemOneDecisionAdapter` 接决策协议；只有出现多个独立部署消费者、需要独立 SLA 时再考虑拆成网关或共享包。
- **为什么值得学**：少一次网络跳转和一套高可用基础设施运维；保留强类型契约、本地 Schema 校验、加密续接和异构决策模型能力，不会因为代理层只认 OpenAI 格式而被迫妥协业务语义。

### 取舍 2（数据库与并发）：在一个大事务里调大模型 vs 短事务占位 + 无事务出站 + 短事务写终态

- **朴素做法**：请求进来 `BEGIN`，查 Provider 配置，直接 `await` 大模型响应几十秒，拿到结果再写日志 `COMMIT`；更有甚者把外部模型调用放进带自动事务重试的通用事务回调里。
- **Compass 企业级设计**：Web BFF 短只读事务鉴权完立刻 `COMMIT` 再调 Agent；Agent `prepare()` 短事务 `FOR SHARE` 读配置 + 插入 `model_call(status='running')` 立刻 `COMMIT`；长达数十秒的模型等待**全程零数据库连接占用**；结束后再用独立短事务按 `WHERE status='running'` 条件写入终态。
- **什么场景会踩坑**：几十个用户同时流式提问时，长事务会瞬间把 PostgreSQL 连接池占光导致全站雪崩；而事务冲突自动重试会悄悄把大模型重复调用两遍，既烧钱又乱账。

### 取舍 3（可靠性顺序）：一上来就开 SDK 隐式重试 vs 第 11 课显式锁死单次出站 + 诚实汇报未知状态

- **朴素做法**：不关心 SDK 默认重试次数，或者流式出错、超时后悄悄自动再调一次，把异常全糊成一句“调用失败”。
- **Compass 企业级设计**：第 11 课刻意把 `CallPolicy` 锁死在 `max_attempts=1`、`allow_fallback=False`，LiteLLM 显式传 `num_retries=0, max_retries=0`，传输层加 `SingleAttemptTransport.used` 防重锁；一旦发包后遇到超时、断流或取消，独立设置 `upstream_outcome_unknown=True`，已输出片段则标 `incomplete`。
- **为什么值得学**：在还没建立 LogicalCall / Attempt 计量模型、预算归属和流提交边界之前，盲目打开 SDK 重试只会制造“看不见的多次扣费”和错乱的 Token 统计。先把单次执行的诚实状态打牢，第 13 课才能安全地在其外层叠加受控重试。

### 取舍 4（凭据与私有状态）：全局环境变量 Key + 明文传思维链 vs 请求级解密快照 + 窄接口加密续接

- **朴素做法**：启动时把 API Key 写进全局 `litellm.api_key` 或进程环境变量；为了做 Thinking 模式下的多轮工具测试，把 `reasoning_content` 明文返回给前端页面，下一轮再让前端原样发回来。
- **Compass 企业级设计**：密钥与连接参数按 `purpose="provider_key"` Fernet 加密存库，调用时只解密进本次请求内存的 `SecretStr`（`repr=False`），每请求传独立参数和 client；Runtime 拿不到 `SecretStore`，适配器只持有仅能加解密 `purpose="tool_continuation"`（900 秒过期、1 MiB 上限）的 `ContinuationCodec`，前端只见不透明工具 ID 和密文令牌。
- **为什么值得学**：多模型并行请求不会互相污染全局 Key；管理员改密钥时在途请求不受冲击；浏览器、控制台、数据库和日志里永远不会出现 API Key 原文和私密思维链。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑通一遍测试，再故意拆掉一道门禁看它怎么把半截答案谎报成成功，比干背概念记得牢十倍。

### 实验 1：一键验证 LLM Runtime 执行内核与任务生命周期（约 1 分钟）

在 Compass 根目录执行（无需真实供应商 API Key）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_runtime.py apps/agent/tests/test_model_lifecycle.py -q
```

你会看到 **25 项测试约 4～5 秒全部通过**，覆盖了：

- **独立执行内核（17 项，`test_runtime.py`）**：深拷贝隔离调用方入参、过期 Deadline 与能力不支持零出站、流回压共用总期限并保留部分输出、取消与重复取消关闭资源、卡死清理受 2 秒上限约束、无正常终止标记判 `incomplete`、`unknown` 能力仅允许 `diagnostic` 模式、AST 强检验 `llm/` 无 `models/sqlalchemy/fastapi` 反向依赖、`CallPolicy` 拦截非法重试/超时配置；
- **应用层生命周期（8 项，`test_model_lifecycle.py`）**：客户端断连取消任务、准备提交后取消仍落库收尾、终态防重复覆盖、写终态失败安全返回 `record_write_failed`。

> 如果想顺便验证第 11 课全部 6 组受控单元测试（含 System One 决策协议、单次出站边界、多供应商 LiteLLM 协议转换与模型管理契约），可直接执行（本地实测 **145 项全部通过**）：
>
> ```powershell
> $env:PYTHONUTF8 = "1"
> .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_runtime.py apps/agent/tests/test_model_lifecycle.py apps/agent/tests/test_systemone_decision.py apps/agent/tests/test_model_boundaries.py apps/agent/tests/test_models.py apps/agent/tests/test_sdk_protocols.py -q
> ```

### 实验 2：故障注入小实验——拆掉“流结束门禁”会发生什么？（约 3 分钟）

1. **改哪里**：打开 [runtime.py](../../../apps/agent/src/compass_agent/llm/runtime.py)（`compass/L11-complete` 第 75～76 行；当前 `practice/L24` 工作区第 83～84 行），把下面两行终态守卫临时注释掉：
   ```python
   # if not progress.normal_eof or progress.finish_reason not in {"stop", "tool_calls"}:
   #     raise RuntimeFailure("stream_interrupted")
   ```
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_runtime.py -k "terminal_protocol_metadata" -q
   ```
3. **观察现象**：`test_adapter_exit_without_terminal_protocol_metadata_is_incomplete` 会立刻报红失败——用例里的模拟适配器只返回了一小段 `"a fragment"`，压根没给出 `normal_eof=True` 和合法 `finish_reason`；拆掉门禁后，Runtime 直接把它标成了 `status="completed"`！这正是很多线上 Agent 碰到上游半路断流却静默输出半截胡话的根源。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/llm/runtime.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果同事或面试官问“为什么企业级 Agent 要建 LLM Runtime，你怎么设计并落地的”，按这四步讲最顺：

1. **痛点**：业务代码四处直连模型 SDK，换模型难、密钥分散、SDK 隐式重试和静默丢参数不可控；而直接套一个开源代理网关又接不住非对话型协议（比如阿里云 / JEV 的结构化决策模型），还容易在流中断、私有思维链续接、租户权限隔离上踩坑。
2. **架构边界与核心设计**：先划清五个角色——Harness 管多步任务，**LLM Runtime 只管一次逻辑调用**，SDK 管协议翻译，Gateway 管独立入口，推理引擎管算力。在 Compass 里我们把 Runtime 做成 `apps/agent` 进程内的薄执行内核，强制单向依赖（`model_api → models.service → llm`，`llm/` 零数据库与 HTTP 依赖）。对外用短事务拿到不可变 `ModelSpec` 快照和唯一 `call_id` 占位后释放锁；对内用统一 `ProviderAdapter` 接两条协议——生成模型复用 `litellm-core` 覆盖多供应商并取消白名单，决策模型走不到 140 行的 `SystemOneDecisionAdapter` 严格校验概率分布。
3. **关键防坑点**：① 传输层用 `SingleAttemptTransport` + `num_retries=0` 锁死单次出站，发包后异常诚实标 `upstream_outcome_unknown`；② 先流式解压再限长，并在 `ObservedStream` 转义正文里的 `[DONE]`，防止旧版 LiteLLM 误截流；③ Runtime 终态门禁强制检查 `normal_eof` 和 `finish_reason`，绝不把半截输出谎报成功；④ 凭据用 Fernet 加密且按请求解密进内存，Thinking 工具续接通过窄接口 `ContinuationCodec` 签发 15 分钟绑定令牌，全程不泄密。
4. **验证与诚实边界**：单测与受控 HTTP 回归已验证 145 项核心契约（涵盖独立内核、任务取消、单次出站、Anthropic/Gemini/Azure/Bedrock/OpenAI 协议转换与 System One 三题型）；课程基线完成了 PostgreSQL 集成、浏览器 E2E 以及两款 DeepSeek（`deepseek-v4-pro` / `deepseek-flash`）共 26 次真实联调。**边界同样清楚**：设计目标中的“50 并发持续 10 分钟、首个文本片段附加耗时 P95 ≤ 100 ms”仍属待压测指标；阿里云 `decision-model-preview` 与 TypeSafe/JEV 的真实供应商联调需在配置真实账号凭据后独立验证。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                  | 一两句大白话答法                                                                                                                                                                                                                                       |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **为什么不直接用 LiteLLM Proxy / One API，非要自己写一层 LLM Runtime？**      | 开源网关管的是“跨团队统一网络入口”，但它解决不了进程内的业务契约、异构决策协议（`state + questions`）、私有 Thinking 续接、本地 Schema 校验以及与自身权限/账本的解耦。我们直接复用 `litellm-core` 库干协议翻译的脏活累活，自己只守住薄而稳的执行边界。 |
| **Agent Harness、LLM Runtime、SDK、Gateway 和推理引擎怎么一句话区分？**       | Harness 管整个多步任务循环，Runtime 只管其中一次逻辑调用的生命周期，SDK 负责翻译各家厂商协议，Gateway 是独立部署的统一网络代理入口，推理引擎（如 vLLM）管底层 GPU 算力调度。                                                                           |
| **既然已经接入 LiteLLM，为什么决策模型要单独写 `SystemOneDecisionAdapter`？** | 因为 System One 决策模型的输入是状态加 1～16 道选择题，输出是带概率分布和期望值的结构化判断，根本不是聊天气泡。硬塞进 Chat 接口既丢失概率语义又没法校验分布归一化，独立一个不到 140 行的适配器接入同一 `ProviderAdapter` 生命周期最干净。              |
| **第 11 课为什么要刻意把重试关死（`max_attempts=1`），碰到 429 怎么办？**     | 在还没建好 Attempt 账本、总预算控制和流提交边界之前，放任 SDK 暗中重试会导致不可见扣费和用量统计失真。第 11 课先让单次调用做到“零隐藏出站、状态诚实汇报”，由用户显式重发；受控重试与降级留到第 13 课在内核外层统一编排。                               |
| **多轮工具调用时，怎么保留 DeepSeek/Gemini 私有思维链又不把它暴露给前端？**   | 把私有推理字段和原厂工具 ID 连同操作人、作用域、模型绑定版本和可见历史 SHA-256 摘要，一起用窄接口 `ContinuationCodec` 加密成 15 分钟有效的 `continuation_token`；前端只拿到不透明工具 ID 和密文，下一轮带回服务端验完 5 道锁再还原。                   |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 30 秒讲清 Agent Harness、LLM Runtime、SDK、Model Gateway 和推理引擎五个角色的边界，并说清为什么 Compass 先选“进程内薄 Runtime + 复用 LiteLLM Core”。
- [ ] 我明白一次模型调用为什么要拆成“短事务取快照占位 → 提交释放锁 → 无事务出站 → 2 秒有界清理 → 独立短事务写唯一终态”。
- [ ] 我明白 `SingleAttemptTransport`、`ObservedStream` 转义 `[DONE]` 以及 `normal_eof / finish_reason` 终态门禁分别堵住了什么线上暗坑。
- [ ] 我能说清 `model_provider` / `model_change` / `model_call` 三张表的分工，以及 `version` 与 `binding_version` 为什么分开计数。
- [ ] 我清楚本课哪些验证已经跑通、哪些属于待压测或待真实账号联调项，不会把受控 HTTP 回归当成真实线上压测结果。

**当前已验证与待真实环境补齐的验证项（心里有数）**：

- **已验证**：`apps/agent` 的 6 组核心单测共 **145 项全部通过**（含 17 项独立 Runtime 内核与 AST 依赖守卫、8 项任务与落库生命周期、System One 三题型与错误边界、多供应商 LiteLLM 协议受控 HTTP 回归）；课程交付基线 `compass/L11-complete` 已记录 Agent/Web PostgreSQL 集成测试、浏览器 E2E 及两款 DeepSeek（`deepseek-v4-pro` / `deepseek-flash`）的真实联调通过。
- **待真实环境补齐**：
  - 在 4 vCPU / 8 GiB 独立环境执行“50 并发流式持续 10 分钟、首个文本片段附加延迟 P95 ≤ 100 ms”的容量压测，确认真实资源曲线；
  - 配置阿里云工作区 `Base URL` / 账号凭据与 TypeSafe/JEV 官方凭据后，在管理端测试页完成 `decision-model-preview` 与 `jev-latest` 的真实上游联调（并将对应 origin 登记到 `COMPASS_MODEL_ALLOWED_ORIGINS`）。
