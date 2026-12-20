# 第 13 课学习笔记：高并发下的可靠模型执行

> **适用基线**：前置基线 `compass/L12-complete`（提交 `a06cd98`）→ 本课官方完成点 `compass/L13-complete`（提交 `27b0e61`）｜ 当前工作区 `practice/L24` 已完整保留核心执行器与单测\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课在原本“单次调用内核”的外面，套了一层**“逻辑调用执行器 + 进程共享并发闸门 + 流式最终提交防线”**——实现**只对确知安全的临时拒绝有界重试、整轮共享 180 秒总期限、用双层名额与清理隔离扛住高并发、流式内容必须过契约且干净读完 EOF 才进入下一轮上下文**，还自带管理员后台 **11 个零密钥可复现模拟场景**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

前两课（第 11、12 课）已经把散落的模型 SDK 收敛成了统一 `Runtime`，并接上了“JEV/Flash 分类 → 自动选模 → 主模型生成”的路由链。但只要进入高并发或真实网络抖动，没有可靠执行机制的系统会立刻在三个地方翻车：

1. **盲目重试反把系统打雪崩（重试风暴 + 重复扣费 + 拼坏回答）**：厂商偶发返回 `429` 限流或 `503` 服务抖动，如果像普通接口一样粗暴地“凡报错就自动重试 3 次”，而且连**请求已发出但超时**、**已经吐出一半正文后断流**、或者 **Flash 分类**也跟着一起重试，结果就是：页面拼出两段驴唇不对马嘴的半截回答、上游其实已扣费又被重打一遍、原本 180 秒的任务被层层续命拖到十来分钟，高并发一来重试流量倍增直接拖垮全站。
2. **高并发一来进程被慢调用和坏连接拖死（长尾堆积 + 句柄泄漏）**：大模型接口动辄十几秒甚至上百秒，100 个用户同时发请求，如果没有全进程共享的并发闸门，所有请求直接冲向厂商，瞬间打穿限流并堵爆内存与事件循环；更隐蔽的是，如果某次超时或取消后底层 HTTP 流没关干净却把执行名额还回了池子，残留的僵尸连接很快就会把进程撑死。
3. **半截流式输出或畸形 JSON 悄悄污染下一轮对话（脏结果入上下文）**：流式回答为了手感好，收到文字碎片就立刻往页面上打；但如果吐到第三句网络断了，或者返回了字段类型错误的 JSON，或者后端写数据库收尾失败，前端若轻信零散片段或没等流完整结束就把结果塞进聊天历史，后面整条分析链路都会基于这半截“错答案”越跑越偏。

### 1.2 核心术语大白话速查表

> 下面这些词在本课设计方案与代码里会反复出现，花 1 分钟看懂它们的大白话含义，后面读起来就非常顺滑。

| 术语 / 缩写                                          | 大白话解释                                                                                                                                                                        | 在第 13 课里的作用                                                                |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| **逻辑调用 (`Logical Call`) 与单次尝试 (`Attempt`)** | 用户发起的一次主模型生成叫 1 次逻辑调用（对应 1 个 `call_id` 和数据库里 1 条 `model_call` 记录）；内部真正发往厂商的每次推理叫 1 次 `Attempt`（最多 2 次，各有独立 `attempt_id`） | 就像点一次外卖（逻辑调用），最多派 2 次骑手（Attempt），最终只交给你 1 份完整餐品 |
| **`LogicalPolicy` vs `CallPolicy`**                  | 前者管整次逻辑调用的预算（`max_attempts` 取 `1` 或 `2`，单次超时上限 180 秒）；后者只管单个 Attempt 的起止时间，永远锁死 `max_attempts=1`、`allow_fallback=False`                 | 让单次内核保持纯粹，所有重试与预算判断只集中在一处                                |
| **共享父期限 (`Deadline`)**                          | 一轮 Chat 从进入 `RoutingService` 那一刻定死的“总交卷时间”（默认 180 秒），分类、排队、尝试、退避、早期清理全都在同一块倒计时手表里扣                                             | 无论重试几次都**绝不重新续杯**，避免慢请求无限拖死链路                            |
| **进程共享并发闸门 (`ExecutionGate`)**               | 挂在整个 Agent 进程 `app.state` 上的“两道门禁”：外门逻辑名额 `N=32`（排队 + 退避 + 在跑总人数），内门执行槽 `K=8`（正在跑上游 + 清理的餐桌数）                                    | 满 `N=32` 立刻快拒过载，满 `K=8` 排队等桌，保护本地进程与上游                     |
| **隔离槽 (`Quarantined Slot`)**                      | 某次尝试结束时，如果底层 HTTP 流/客户端在规定时间内没确认关干净，这个执行槽**不还回池子**，记入 `quarantined` 封存                                                                | 宁可少一格容量，也绝不虚报“满血”让坏连接在后台悄悄堆积                            |
| **恢复资格 (`Recovery`)**                            | 把“给用户看的公开错误码”和“系统能不能自动重试”拆开；内部枚举只有 `not_sent_transient` / `rejected_transient` / `never`，默认永远是 `never`                                        | 严格白名单放行重试，彻底杜绝“已发送超时”或“普通 4xx”被误重试                      |
| **流式预览 (`delta`) vs 最终提交 (`final + EOF`)**   | 流式吐出来的 `text_delta` / `tool_delta` 只是草稿预览；只有契约校验通过、数据库收尾成功、发出唯一 `final` 帧且 HTTP 流干净读到结尾（EOF），才算正式提交                           | 防止半截回答、重复尾帧或校验失败内容污染下一轮上下文                              |
| **执行摘要 (`ExecutionSummary`)**                    | 存在 `model_call.execution` 可空 JSON 列里的轻量体检单（≤ 16 KiB，最多 2 条 Attempt 摘要），只记耗时、状态、错误码、排队时长和 Token 用量                                         | 一条调用元记录就能看清全过程，且**绝不持久化正文、工具参数或密钥**                |

### 1.3 整课全景图（一次高并发模型调用到底怎么走完）

```mermaid
flowchart TB
  UserQ["用户发来 Chat 问题（携带 call_id）"] --> Route["RoutingService：定死 180 秒父 Deadline 与各阶段策略"]
  Route --> Classify["JEV / Flash 分类（各最多 1 次，派生 uuid5 记录）"]
  Classify --> Prepare["ModelService.prepare：锁死配置快照并写 running 占位"]
  Prepare --> GateN{"ExecutionGate 外门：逻辑名额 N=32 满了吗？"}
  GateN -->|"是（满额）"| Overload["立刻返回 runtime_overloaded（0 次出站）"]
  GateN -->|"否（有名额）"| GateK["在父 Deadline 内等待内门执行槽 K=8"]
  GateK --> AfterAcq{"取槽后复查：父 Deadline 已到期？"}
  AfterAcq -->|"是"| TimeoutZero["释放槽并返回 model_timeout（0 出站）"]
  AfterAcq -->|"否"| Attempt["Runtime.invoke：发 1 次 Attempt + 契约校验 + 2 秒清理"]
  Attempt --> CleanCheck{"底层连接清理确认成功？"}
  CleanCheck -->|"否"| Quarantine["封存隔离槽 quarantined+1，停止并报清理失败"]
  CleanCheck -->|"是"| DoneCheck{"本次调用已完成 completed？"}
  DoneCheck -->|"是"| Commit["汇总尝试摘要与分项用量 -> 写库收尾 -> 发唯一 final + 干净 EOF"]
  DoneCheck -->|"否"| RetryCheck{"可安全重试？（无正文 429/5xx 或未发送连接失败，未吐分片，次数未满）"}
  RetryCheck -->|"是"| Backoff["归还执行槽 -> 抖动退避 0.1～0.3 秒 -> 重新取槽"]
  Backoff --> GateK
  RetryCheck -->|"否"| Commit
  Commit --> Front["浏览器暂存 final，整条流干净读完 EOF 后才提交进下一轮上下文"]
```

顺着图读完一次请求的四步主线：

1. **先定总期限和预算**：Chat 一进路由就定死 180 秒父 Deadline，并且按阶段显式发门票——JEV/Flash 分类各最多 1 次，只有选定的主模型生成最多给 2 次。
2. **双门限流再进执行**：先过外门 `N=32` 挡掉过载洪峰，再在内门 `K=8` 排队领执行槽；抢到槽后先复查时间没超才进 `Runtime.invoke`。
3. **单次结束先验清理再看重试**：底层连接没关干净就直接封槽止损；关干净了但遇到“明确未发送的连接失败”或“无正文的 429/5xx”，在未吐过正文分片、次数和剩余时间都允许时，先还槽、随机抖动睡 `0.1～0.3` 秒再试第二次。
4. **终态落库、干净 EOF 才盖章**：后端把最多 2 条 Attempt 摘要和分项用量随终态写回 `model_call`，发出唯一 `final` 帧；前端必须等整条流完整结束（干净 EOF）且状态为 `completed`，才把回答写入下一轮聊天上下文。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：Logical Call / Attempt 分层与“宁停勿错”的有界重试

1. **没它会怎样**：
   - 不做重试：厂商偶发限流（429）或秒级抖动（503），用户直接看到红框报错。
   - 乱做重试：把“已发送后超时”也重试会导致上游重复计费；把“已输出半段文字后断流”也重试会导致页面拼出两段错乱内容；把 SDK 隐藏重试或分类重试混在一起，一轮 Chat 暗地里发出去七八次请求，彻底失控。
2. **核心思路（大白话）**：
   - **对外一件事，对内最多跑两趟**：`ModelService` 和数据库依然只认一个 `call_id`、`model_call` 表只存一行记录；新增的 `ReliableExecutor` 包在原有的单次 `Runtime.invoke` 外面，只负责“决定要不要跑第二趟、两趟之间怎么等、最后怎么合并账单”。
   - **三道铁律管死重试**：
     - **按阶段显式给预算**：由服务端路由层决定次数——主模型生成 `max_attempts=2`，JEV 分类、Flash 分类、平台诊断与其他决策一律 `max_attempts=1`，整轮 Chat 最坏严格封顶 **4 次推理**（JEV 1 + Flash 1 + 主生成 2），且 `SingleAttemptTransport` 显式设置 `retries=0` 锁死底层隐藏重试。
     - **公开错误码与恢复资格分开**：`errors.py` 新增内部 `recovery` 枚举，默认永远是 `never`。只有明确未发出请求的 `ConnectError/ConnectTimeout`（`not_sent_transient`），或者未收到正文/工具分片就返回 `429 / 5xx` 的终止响应（`rejected_transient`）才允许重试；已收到 `2xx` 后再读流失败、`401/403`、普通 `4xx`、Schema 失败、超时结果未知统统立刻停止。
     - **同快照、同 Deadline、见字即封口**：重试必须复用进入执行器时 `deepcopy` 的同一份配置快照和输入快照（执行中管理员改配置也不影响当前调用，也**绝不跨 Provider 或改模型**）；共用同一把 180 秒父倒计时；只要准备向前端推第一个 `text_delta` 或 `tool_delta`，在 `await emit(event)` **之前**就立刻把 `content_exposed` 标记为 `True`，从此绝不换一份新输出重来。
3. **拿一个真实例子走一遍**：
   - 场景：用户在 Chat 提问，JEV 分类花了 1.2 秒选中主模型 Pro（父 Deadline 剩余 178.8 秒），随后进入 `ReliableExecutor`：
     - **Attempt 1**：拿到执行槽发出请求 → 厂商无正文直接返回 `429`（耗时 120ms，且没返回可信 Token 用量，记 `null`）→ 底层连接确认关闭 → 归还执行槽 → 计算剩余时间充足 → 随机抖动退避 `0.21` 秒。
     - **Attempt 2**：重新排到执行槽 → 检查父 Deadline 未超 → 用**完全一致**的配置版本、绑定版本和输入消息再发一次 → 厂商流式返回完整正文（输入 120、输出 80 Token）→ 校验通过并关闭连接。
     - **最终交付**：前端只看到 Attempt 2 的完整正文；数据库里只有 **1 条** `model_call` 记录，里面 `execution.attempts` 按序记录了 Attempt 1（`failed / model_rate_limited`）和 Attempt 2（`completed`）；总用量按“分项短板规则”聚合——因为 Attempt 1 已发送且输入/输出用量未知（`null`），最终总汇总的对应字段也保留 `null`，并在明细里保留已知值与未知标记，**绝不用 0 糊弄低估真实账单**。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则（核对源码）                                                                                                          | 为什么要这样兜底                                               |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| 各阶段尝试上限   | 主生成 `2` 次；JEV 分类、Flash 分类、平台诊断、其他决策均 `1` 次；整轮最坏 `4` 次推理                                             | 防止 Flash 分类被误重试，也防止浏览器传参抬高次数              |
| 共享绝对期限     | Chat 从 `RoutingService.run` 起算 `180s`；诊断从 `prepare` 起算 `180s`；单次上限 `min(父期限, 当前时刻 + 180s)`                   | 重试不续命，避免多次尝试叠加拖垮 BFF（190s）和浏览器（200s）   |
| 退避抖动与余量   | 两次尝试之间 `uniform(0.1, 0.3)` 秒；若 `now + delay + 0.010 >= deadline` 则放弃等待直接超时停止                                  | 均匀抖动防并发齐步重试惊群；留 10ms 余量避免白睡一觉后瞬间超时 |
| 分项用量汇总     | 无 Attempt 或明确未发送记 `0`；任一已发送 Attempt 某项为 `None`，该项汇总即为 `None`；全部已知才求和；`reasoning_tokens` 独立汇总 | 宁可诚实标“未知”，绝不把未知当 0 误导企业成本核算              |
| 进程中途崩溃重启 | 保留数据库里原 `running` 占位；原 Deadline 过后查询自动显示 `incomplete` / 结果未知；重复 `call_id` 报 `409` 拒绝出站             | 本期不自动重放，避免重启后悄悄对未知上游再扣一遍费             |

---

### 2.2 轮子二：进程共享并发闸门（ExecutionGate）与清理失败隔离

1. **没它会怎样**：
   - 原本每次 HTTP 请求都会新建一个 `ModelService`，如果把限流器挂在 Service 里，100 个并发请求就会各自拥有 100 把独立闸门，限流形同虚设。
   - 如果只限制并发执行数不限制排队长度，海量慢请求会在等待队列里越堆越高，把事件循环和内存直接撑爆。
   - 如果排队时取消或超时误释放了执行槽，就会把别人正占着的槽放出去导致并发超标；如果底层连接关闭挂死却照常归还槽位，僵尸连接就会无限泄漏。
2. **核心思路（大白话）**：
   - 把并发闸门做成**整个 Agent 进程唯一共享的一套“餐馆叫号 + 桌位管理”系统**：在 FastAPI `lifespan` 启动时创建 `app.state.execution_gate = ExecutionGate(capacity=8, max_inflight=32)`，由 `get_model_service(request)` 统一注入给每个请求。
   - **两道门分工明确**：
     - **外门逻辑名额 `N=32`（进店总人数）**：`gate.enter()` 是纯同步无 `await` 判断，`inflight >= 32` 立刻抛 `RuntimeOverloaded`，返回 `runtime_overloaded`（0 次上游出站、不建排队协程）。排队、退避、执行期间都一直占着这 1 个名额，直到整个 `execute()` 退出才在 `finally` 里 `leave()`。
     - **内门执行槽 `K=8`（真实餐桌数）**：用 `asyncio.BoundedSemaphore(capacity)` 实现，只在真正发 Attempt 前排队获取；Attempt 失败要睡退避时，**先归还已确认清理的餐桌**让别人吃，睡醒再重新领桌。
   - **两把安全锁守住槽位不乱不漏**：
     - **所有权边界**：在 `await gate.slots.acquire()` 期间如果被用户取消或等超时，代码直接跳出，根本进不到后面的 `try/finally`，所以绝不会误放他人占着的槽；并且一旦拿到槽，第一件事是先捕获 `started = loop.time()` 检查 `started >= deadline`——如果刚好卡点超时，直接退槽返回 `model_timeout`，绝不拿负时长去构造 `CallPolicy` 炸出异常。
     - **清理未确认就封桌隔离**：`CallResources.close()` 逆序关闭底层 HTTP 响应和客户端（每个限时 1 秒），`Runtime.invoke` 外层总清理限时 2 秒。只要关闭抛异常、超时或未正常完成，`cleanup_confirmed=False`，`gate.finish_attempt(cleanup_confirmed=False)` **绝不调用 `slots.release()`**，而是把 `quarantined += 1` 永久封存这格容量并报错 `resource_cleanup_failed`，同时通过 `ExecutionTasks` 统一登记所有 HTTP 根任务，在进程 `shutdown` 时拒接新任务并取消收束存量任务（有界等待 4.5 秒）。
3. **拿一个真实例子走一遍**：
   - 设 `K=2, N=5`，同时通过多个独立 `ModelService` 发起 20 个调用：
     - 瞬间前 5 个调用通过 `enter()` 拿到逻辑名额（`peak_inflight=5`），后 15 个在毫秒内直接拿到 `runtime_overloaded`（上游请求数 = 0）。
     - 前 5 个里有 2 个抢到执行槽发出请求（`peak_active=2`），另外 3 个在 `slots.acquire()` 等待。
     - 假如等待中的第 3 个调用此时被用户取消，它只执行 `gate.leave()` 把 `inflight` 减 1，绝不碰 `slots.release()`，里面 2 个正在跑的调用稳稳继续。
     - 假如第 1 个调用在收尾时底层连接模拟 `aclose()` 抛错，`quarantined` 变为 1，剩余可用槽位从 2 降到 1，后续调用只能以最大 1 并发安全运行，彻底杜绝僵尸连接雪崩。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则（核对源码）                                                                                                 | 为什么要这样兜底                                                                    |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------- |
| 执行槽上限 `K`   | `COMPASS_MODEL_MAX_CONCURRENCY`，默认 `8`（合法范围 `1～64`）                                                            | 控制单进程同时打向厂商的活跃请求与未确认清理占用                                    |
| 逻辑名额上限 `N` | `COMPASS_MODEL_MAX_INFLIGHT`，默认 `32`（合法范围 `K～256`）                                                             | 限制排队 + 退避 + 活跃总数；启动时 `Settings` 强校验 `N >= K`，非法配置直接阻断启动 |
| 清理超时保护     | 单客户端 `aclose()` 上限 `1s`；`Runtime.invoke` 总清理上限 `2s`（且屏蔽外层取消信号，确保尽力关完）                      | 既不无限卡死协程，也不让一次取消直接跳过资源清理                                    |
| 隔离槽恢复方式   | `quarantined` 在当前进程内持续占坑（最多占满 `K`），写 warning 日志并返 `resource_cleanup_failed`                        | 不后台无限重试清理、不虚报容量；由运维排查异常连接后重启进程恢复                    |
| 进程优雅退出     | `ExecutionTasks.close()` 先置 `closing=True` 拒接新根任务（返 503），再取消全部已登记路由/诊断/演示根任务，最多等 `4.5s` | 保证关机后无孤儿任务偷偷继续向外发推理请求                                          |

---

### 2.3 轮子三：输出契约校验与“流式预览 / 最终提交”双阶段防线

1. **没它会怎样**：
   - 模型有时把 JSON 写少一个括号、把整数字段写成字符串、或者吐到一半被上游截断（`length`）或直接断流；如果只看 HTTP 返回了 `200` 就当成功，下游解析器或工具调用会立刻崩溃。
   - 浏览器如果把流式收到的零散 `text_delta` 直接当成最终答案写进对话历史，或者刚收到 `final` 帧还没发现后面连接异常中断/多出尾帧就提交，失败和半截回答就会永久污染后续多轮对话。
2. **核心思路（大白话）**：
   - **服务端把好“输出安检 + 原子落库”两关**：
     - **按声明类型逐项安检**：`text` 要求正常 `EOF`（SSE 读到真正 `[DONE]` 且 `finish_reason` 为 `stop`/`tool_calls`）且非空；`json` 要求能 `json.loads`；`schema` 再过本地 `Draft202012Validator`（用 `itertools.islice(..., 20)` 惰性最多采集 20 个错误路径，避免超大错误集拖卡事件循环）；带 `tools` 时校验工具名、参数 JSON 与参数 Schema；决策请求走 `SystemOne` 类型化校验。**校验不通过就直接判失败，绝不偷偷帮你“猜着修 JSON”**。
     - **终态落库后才给续接钥匙**：`ModelService` 组装完整响应（校验 ≤ 2 MiB），在一个短事务里把终态和 `model_call.execution`（≤ 16 KiB，0004 迁移仅追加这一列可空 JSON）一起写库；凡是最终状态不是 `completed`（包括写库失败），立刻把 `continuation_token` 清空为 `None`。
   - **前端把好“草稿预览 → 干净 EOF 盖章”最后一道关**：
     - 流式传输期间，`text_delta` / `tool_delta` 只用来实时刷新当前预览视图。
     - 收到 `final` 事件时，浏览器 Hook（`useModelCall`）**不立刻标成功**，而是先校验不能有重复 `final` 并暂存到 `pendingFinal`。
     - 必须等 `await api.modelRequest(...)` 整条 HTTP 流**干净读到 EOF 且无异常返回**，再核对路由外层终态与内层 `result.status` 一致，才正式把视图置为 `completed` 并交给 Chat 写进下一轮上下文；如果中途抛错，异常分支立刻清空 `view.result`、`view.routed` 和待提交终态，只留下纯预览片段并标成 `incomplete` 或 `failed`。
   - **半途断流的克制处理**：不搞容易拼坏语义的“半截续写”，也无流偏移断点续传——保留已有片段标为未完成，不进下一轮历史；用户手动重新提交原问题时，用**新 `call_id` + 此前成功历史 + 原问题**重新生成一份独立答案。
3. **拿一个真实例子走一遍**：
   - **例子 A（Schema 拦截）**：要求返回 `{"sales": integer}`，模型完整吐出 `{"sales": "invalid"}` 并带正常 `[DONE]` → `LiteLLMChatAdapter` 里 `complete_output` 校验不通过，抛 `schema_validation_failed` → 后端清掉 `continuation_token`，落库记 `incomplete`，下发 `final` → 前端展示错误状态与预览，**绝不写入下一轮历史**。
   - **例子 B（半途断流 + 手动重提）**：模型刚吐出第一句“正在分析销售数据。”就发生 `httpx.ReadError` → 因为首分片转发前 `content_exposed` 已为 `True`，执行器立刻停止重试，返回 `incomplete` → 页面保留这半句并提示未完成，不进历史；用户点重发后带着新 `call_id` 重新跑通拿到完整回答，上下文完全干净。
4. **关键参数与出事兜底**：

| 关注点                   | 当前实现规则（核对源码）                                                                                                    | 为什么要这样兜底                                                        |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| 响应与摘要体积上限       | 单次 SSE 事件 / 响应包上限 `2 MiB`；`ExecutionSummary` JSON 上限 `16 KiB`（最多 2 项 Attempt）                              | 防止异常大包打爆内存或数据库 JSON 列                                    |
| Schema 校验错误采集      | `islice(Draft202012Validator(...).iter_errors(parsed), 20)` 惰性截断最多 20 项                                              | 遇到几万条违规字段的恶意/畸形输出时，防止一次性建全量列表把事件循环卡死 |
| 流协议异常拦截           | 缺 `start`、重复 `start`、重复 `final`、缺 `final`、尾帧多余数据、不完整 EOF、路由与模型终态不一致 → 全部拒收               | 任何半截流或协议错乱都绝不能伪装成 `completed` 进入后续上下文           |
| 分类失败 (`result=null`) | Chat 路由分类失败允许 `result=null`，前端保持失败展示，不合成假模型成功结果                                                 | 避免把路由错误误显示成空回答或塞进聊天历史                              |
| 历史数据迁移兼容         | Alembic `0003 → 0004` 仅对 `model_call` 加可空列 `execution JSON NULL`，无回填、无新表；旧记录查询安全返回 `execution=null` | 零停机风险最低，旧 Provider、凭据和历史调用零改动                       |

---

### 2.4 轮子四：零密钥可复现的 11 场景可靠性模拟台

1. **没它会怎样**：真实外部大模型厂商不会配合你在需要的时候刚好返回一次 429、下一秒再给你半途断流一次、再模拟一次底层连接关闭抛异常。靠祈祷线上出故障来验证可靠性，既烧钱又根本无法复现。
2. **核心思路（大白话）**：在管理员后台“Agent 与模型”页（`/platform/models`）内置了一套**“真内核 + 假网卡”的沙盒演练台**。
   - **100% 走真实执行链路**：只把最底层的 HTTP 传输替换成 `httpx.MockTransport`（`ScriptedProvider`），往上的 `SingleAttemptTransport`、`LiteLLMChatAdapter`、`Runtime`、`ReliableExecutor`、`ExecutionGate` 全部是线上同一套真实代码。
   - **彻底隔离，零副作用**：每跑一场演示都现场新建独立的 `ExecutionGate(2, 5)`，演示结束立刻丢弃（所以演示“关闭失败隔离”绝对不会消耗线上真实业务的 8 个执行槽），不访问真实外网、不消耗任何 API Key、也不往正式 `model_call` 表里插脏记录。
   - **严防演示接口沦为安全后门**：接口 `/v1/models/reliability/scenarios` 与 `/v1/models/reliability/runs` 走现有 BFF 平台管理员鉴权 + CSRF + 可信服务身份；输入 DTO 严格禁止多余字段（只接受预设场景枚举和 `call_id`，传 `base_url` 直接 `422` 拒掉）；整个进程同时最多跑 1 场，每场最多 20 条调用、20 秒硬上限，点“停止演示”或断连立刻取消整棵任务树。
3. **拿一个真实例子走一遍**：
   - 管理员在 `/platform/models` 选中**“并发与过载（`concurrency`）”**并点击运行：
     - 后端在隔离的 `ExecutionGate(2, 5)` 上同时启动 20 个协程调用 `ReliableExecutor`。
     - 浏览器通过 SSE 实时收到 `start → progress → final`：能亲眼看到活跃峰值 `peak_active <= 2`、逻辑进入峰值 `peak_inflight <= 5`、15 条调用被立刻拒绝（`runtime_overloaded` 且上游请求数为 0）、5 条调用成功提交、结束后 `active / inflight / quarantined` 全部归 0，面板根据真实执行统计判定 `passed: true`（并明确标注 `simulation: true`）。
4. **关键参数与出事兜底**：

| 关注点                | 当前实现规则（核对源码）                                                                                                                                                                                                                                                                                | 为什么要这样兜底                                                           |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| 预设场景清单（11 个） | `success`、`rate_limit`（429 恢复）、`unavailable`（503 恢复）、`exhausted`（次数耗尽）、`authentication`（401 停止）、`timeout`（已发送超时）、`interrupted`（半途断流）、`schema_invalid`（结构拦截）、`cancel`（执行中取消）、`concurrency`（20 并发撞 `K=2/N=5`）、`cleanup_failed`（关闭失败隔离） | 完整覆盖本课所有正常、可恢复、不可恢复、并发与清理边界，零外部依赖一键复现 |
| 并发与时长硬锁        | 单进程 `app.state.showcase_running` 互斥，同时最多 `1` 场；每场最多 `20` 条调用、总超时 `20s`                                                                                                                                                                                                           | 防止管理员误点或并发压演示页拖垮 Agent 进程                                |
| 权限与输入边界        | 必须 `platform + manage` 权限；严格 DTO 拒绝任意地址/密钥/脚本；不写 `model_call` 表                                                                                                                                                                                                                    | 保证演示入口作为正式交付上线也没有 SSRF 或脏数据风险                       |

---

## 3. 代码导览（不用啃全仓，只看这 6 个核心文件）

### 3.1 核心文件地图

从 `compass/L12-complete` 到 `compass/L13-complete` 共变更 **60 个文件（+4,890 / -167 行）**，其中包含数据库 0004 迁移与固定区间 SQL、自动生成的 OpenAPI / JSON Schema 契约和 4 组完整测试。**真正承载第 13 课核心架构思想的，只需要精读下面 6 处源码**：

| 对应概念           | 文件路径                                                                                                                                                             | 核心类 / 函数                                                   | 一句话说清它干嘛                                                                                            |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| 逻辑执行大脑       | [executor.py](../../../apps/agent/src/compass_agent/llm/executor.py)                                                                                                 | `ReliableExecutor.execute`、`LogicalRun`、`can_retry`           | 在单次 Runtime 外编排尝试循环、共享父期限、退避、`content_exposed` 封口、尝试摘要与分项用量汇总             |
| 进程共享闸门       | [admission.py](../../../apps/agent/src/compass_agent/llm/admission.py)                                                                                               | `ExecutionGate`、`enter/leave`、`finish_attempt`                | 管理进程唯一共享的 `N=32` 逻辑名额、`K=8` 执行槽与 `quarantined` 隔离计数                                   |
| 故障分层与单次传输 | [errors.py](../../../apps/agent/src/compass_agent/llm/errors.py)、[transport.py](../../../apps/agent/src/compass_agent/llm/transport.py)                             | `recovery_for`、`SingleAttemptTransport`、`CallResources.close` | 把公开错误码与内部 `recovery` 拆开；精确识别未发送连接失败、无正文 429/5xx 与关闭确认状态                   |
| 单次内核与清理     | [runtime.py](../../../apps/agent/src/compass_agent/llm/runtime.py)                                                                                                   | `Runtime.invoke`                                                | 负责单次 Attempt 的输入校验、标记 `adapter_started`、屏蔽取消做最多 2 秒资源清理并回传 `cleanup_confirmed`  |
| 阶段策略与关机收束 | [routing/service.py](../../../apps/agent/src/compass_agent/routing/service.py)、[lifecycle.py](../../../apps/agent/src/compass_agent/models/lifecycle.py)            | `RoutingService`、`ExecutionTasks`、`root_task`                 | 按阶段显式传 `LogicalPolicy(2 或 1)`；统一登记 HTTP 根任务并在 `shutdown` 时拒新、取消并有界收尾            |
| 前端提交与模拟演示 | [use-model-call.ts](../../../apps/web/src/features/models/use-model-call.ts)、[reliability/service.py](../../../apps/agent/src/compass_agent/reliability/service.py) | `useModelCall`、`run_showcase`、`CATALOG`                       | 前端暂存 `final` 等干净 EOF 后才提交上下文；后端用隔离 Gate + `ScriptedProvider` 驱动 11 个真实链路演示场景 |

> **版本演进提示**：当前工作区 `practice/L24` 在后续课次中给 `executor.py` 扩展了 `observation`（可观测）、`attempt_budget`（自主性预算）和 `recorder`（运行录制）三个可选钩子，但第 13 课的逻辑调用、闸门、退避与摘要主干与 `compass/L13-complete` 完全一致。

### 3.2 最值得看懂的两段核心逻辑（精简版）

**片段 1：取槽、边界复查、清理确认与退避主干（摘自 `compass/L13-complete` 版 `executor.py` 第 158～214 行）**

```python
async with asyncio.timeout_at(deadline):
    await self.gate.slots.acquire()
self.gate.start_attempt()
cleanup_confirmed = True  # 尚未分派给 Runtime，前面纯本地失败可安全还槽
try:
    started = loop.time()
    if started >= deadline:  # 关键边界（R2）：取槽后先查是否已到期，再构造 CallPolicy
        return run.finish("deadline_exceeded", "model_timeout")
    invocation = replace(
        request,
        policy=replace(
            request.policy,
            started_monotonic=started,
            deadline_monotonic=min(deadline, started + logical_policy.attempt_timeout_s),
        ),
    )
    attempt_id, started_at = uuid4(), datetime.now(UTC)
    cleanup_confirmed = False  # 一旦准备进入 Runtime，必须靠结果亲口确认清理完成
    result = await self.runtime.invoke(invocation, preview if emit else None)
    cleanup_confirmed = result.cleanup_confirmed
    run.observe(attempt_id, result, started_at)
finally:
    self.gate.finish_attempt(cleanup_confirmed=cleanup_confirmed)

if not cleanup_confirmed:
    return run.finish("cleanup_unconfirmed", "resource_cleanup_failed")
if result.status == "completed":
    return run.finish("completed")
if not can_retry(result, content_exposed):
    return run.finish("non_retryable")
if number == logical_policy.max_attempts:
    return run.finish("attempts_exhausted")
delay = self.jitter(0.1, 0.3)
if loop.time() + delay + 0.010 >= deadline:
    return run.finish("deadline_exceeded", "model_timeout")
async with asyncio.timeout_at(deadline):
    await self.sleep(delay)
```

看懂这 25 行，就彻底摸透了企业级可靠执行器的精髓：

1. **槽位所有权零错放**：`acquire()` 在 `try` 外面——等待时被取消或超时根本不会走进 `finally`，绝不会错把别人的执行槽给 `release()` 掉。
2. **两段式 `cleanup_confirmed` 切换**：进入 `try` 先置 `True`（还没发请求，如果 `started >= deadline` 直接提前返回就能干净还槽），真正调用 `runtime.invoke` 前翻成 `False`，从此只有拿到 `result.cleanup_confirmed == True` 才允许归还槽位，否则自动转入 `quarantined` 隔离。
3. **退避前先归还槽位、再检查剩余时间**：`sleep(delay)` 写在 `finally` 之后，意味着退避等待期间**已经把执行槽让给了别的请求**；而且睡前先算 `now + delay + 10ms` 会不会撞穿父期限，撞穿就不浪费时间直接收工。

**片段 2：“宁停勿错”的重试白名单与短板用量聚合（`executor.py` 第 76～79 行与第 117～126 行原文）**

```python
# 分项用量汇总：只要有任意一次尝试的某类用量为 None（未知），该类总账就诚实保持 None
values = {}
for name in ModelUsage.model_fields:
    parts = [getattr(a.usage, name) for a in self.attempts]
    values[name] = None if any(x is None for x in parts) else sum(parts)


# 重试白名单：7 个条件必须全部同时满足，缺一不可
def can_retry(result, content_exposed):
    return (
        result.status == "failed"
        and result.error is not None
        and result.error.code in {"model_rate_limited", "model_unavailable_upstream"}
        and result.error.recovery in {"not_sent_transient", "rejected_transient"}
        and not result.upstream_outcome_unknown
        and not content_exposed
        and result.cleanup_confirmed
    )
```

把这 7 个 `and` 记牢，面试被问“重试条件怎么设计”就能答得滴水不漏：**必须是失败终态 + 白名单错误码 + 明确可恢复分类 + 上游结果非未知 + 尚未向用户吐出任何正文/工具分片 + 底层连接已确认关闭干净**。

---

## 4. 普通写法 vs Compass 企业级设计（最值得学的 4 个硬核取舍）

> 本课在官方节点 `compass/L13-complete` 已经过一轮非常扎实的设计评审（发现并修正了 R1、R2 两个高价值 P1 边界坑），后续在当前 `practice/L24` 工作区中又沿同一套骨架平滑挂接了可观测与预算钩子。下面这 4 处取舍最能体现“普通写法”与“企业级工程架构”的分水岭：

### 取舍 1（防隐性重试放大｜源自设计评审 R1）：按服务端“阶段用途”给预算，绝不靠输入类型猜重试

- **普通写法**：在模型调用入口写一条规则“凡是 Chat 请求或 `GenerateInput` 就允许重试 2～3 次”，甚至顺手保留了 OpenAI/LiteLLM SDK 的默认重试。
- **Compass 做法**（`routing/service.py:60-65`、`model_api.py:113`）：`ModelService.run` 默认 `LogicalPolicy(max_attempts=1)` 保底，由 `RoutingService` 按阶段显式传入——只有 `role == "inference" and value.kind == "generate"` 给 `max_attempts=2`，而 JEV 分类、Flash 分类（注意它同样用 `GenerateInput`！）、平台诊断全都明确锁死为 `1`，同时底层 `SingleAttemptTransport` 显式 `retries=0`。
- **为什么值得学 / 什么场景会踩坑**：如果不按阶段区分，Flash 分类遇到 429 时也会悄悄重试，把一轮 Chat 膨胀成 5～6 次推理并吃掉主模型的父预算；同时把重试权限锁死在服务端阶段常量里，前端用户也无法通过改请求体给自己“开无限重试外挂”。

### 取舍 2（防临界超时炸成内部错误｜源自设计评审 R2）：拿到执行槽后、构造单次策略前必须再查一次 Deadline

- **普通写法**：排队等锁之前检查一次有没有超时，抢到信号量之后就直接用当前时间去计算单次超时并构造策略对象，把剩余时间校验留给下层 Runtime。
- **Compass 做法**（`executor.py:189-201`、`policy.py:52-53`）：进到拥有执行槽的 `try/finally` 内，先只读一次 `started = loop.time()` 并判断 `if started >= deadline`，一旦已到期立刻返回 `model_timeout / deadline_exceeded`、归还槽并保留前次摘要；通过后才用同一个 `started` 构造 `CallPolicy`。
- **为什么值得学 / 什么场景会踩坑**：评审时用边界探针直接复现了翻车——在临界时刻抢到槽或事件循环抖动 20ms 后，`deadline - started <= 0` 会先触发 `CallPolicy` 抛出 `ValueError("call duration must be within 180 seconds")`。外层兜底捕获这种未预期异常后，不仅丢了执行摘要，还会把本来 **0 出站**的超时误记为 `internal_error` 和“上游结果未知”。

### 取舍 3（防伪重试与连接泄漏）：拆开“公开错误码 vs 内部恢复资格”，清理失败宁可封槽绝不虚报满血

- **普通写法**：看到 `5xx`、`Timeout` 或网络异常就统一重试；关闭流时写个 `try: await stream.aclose() except: pass` 把错误吞掉，然后顺手把信号量 `release()` 放回池子。
- **Compass 做法**（`errors.py:111-123`、`transport.py:32-41`、`admission.py:35-40`）：`model_unavailable_upstream` 涵盖了大量网络和 HTTP 错误，单凭错误码绝不放行重试，必须配合 `recovery` 白名单（且收到 `2xx` 状态码后绝不放行）；底层 `aclose()` 只要报错或超时，`cleanup_confirmed=False`，该槽位立刻转入 `quarantined` 封存，不再放行新请求。
- **为什么值得学 / 什么场景会踩坑**：既防止“请求已到厂商扣费但客户端读超时”被反复重打，也防止半死不活的 HTTP 连接在后台悄悄耗尽进程文件描述符，把不可控雪崩变成可观测的容量告警。

### 取舍 4（MVP 架构克制 vs 过度设计）：为什么用“进程内闸门 + 一列 JSON”，不上 Redis 配额与独立 Attempt 表？

- **过度设计冲动**：一提“高并发可靠执行”，就忍不住先引入 Redis 分布式信号量、消息队列重试消费者、独立 `model_attempt` 数据库拆表、以及进程重启自动续跑。
- **Compass 做法**（`0004_reliable_execution.py`、`admission.py`）：严守 MVP 边界——当前阶段是单进程可靠执行，用进程内 `ExecutionGate(K=8, N=32)` 就能把本地并发与排队管得明明白白；单次调用最多 2 条尝试且总是随 `model_call` 一起查询，加一列可空 `execution JSON` 足够干净，零回填、零多余联表；进程重启不自动重放，避免对未知上游重复扣费。
- **为什么值得学（后续演进已验证）**：把 `ReliableExecutor` 保持为单次 `Runtime` 外面的薄协调层后，在当前 `practice/L24` 工作区里，后续课次的 Langfuse 观测埋点（`observation`）、自主性预算检查（`attempt_budget`）和持久化录制（`recorder`）全部直接以可选钩子平滑挂入，**没有任何推倒重来**。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑通一遍测试，再故意删掉一行边界检查亲眼看它怎么翻车，比背十遍概念记得更牢。

### 实验 1：一键验证可靠执行器 + 11 个模拟故障场景（约 30 秒）

在 Compass 根目录执行（Windows PowerShell 务必带上 UTF-8 环境变量）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_reliable_executor.py apps/agent/tests/test_reliability_showcase.py -q
```

你会看到 **26 项测试全部通过**（`test_reliable_executor.py` 13 项 + `test_reliability_showcase.py` 13 项，伴随 2 条无害的第三方 Pydantic `ReadOnly` 提示），一次性验证：

- 同配置/同输入快照 429 自动重试一次，分项用量准确汇总（未知字段保持 `None`）；
- `401` / Schema 失败 / 普通不可恢复异常立刻停止（只出站 1 次）；
- `K=2, N=5` 下 20 并发有 15 个快拒 `runtime_overloaded` 且 0 出站；排队取消绝不误放他人执行槽；退避中取消保留 Attempt 1 摘要；
- 首次与第二次取槽后到期均正确返回 `model_timeout / deadline_exceeded` 且释放槽位；
- 全部 **11 个管理员课堂模拟场景**通过真实 `Runtime + ReliableExecutor` 跑通，且 HTTP 入口严格拦截非平台管理员与非法参数（如自由 `base_url`）。

> **进阶可选**：想亲眼看 100 并发客户端 / 1,000 次短调用的受控本机压测，可额外运行 `.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_executor_load.py -q`（会在本地 `work/991/load-report.json` 输出一份压测报告，零真实 API 费用）；若本地已启动 Web 与 Agent 服务，也可直接用平台管理员账号打开 `/platform/models` 体验可视化“可靠性模拟测试”面板（推荐按 **429 恢复 → 401 停止 → 半途断流 → Schema 拦截 → 已发送超时 → 取消 → 并发过载 → 关闭失败隔离** 依次点一遍）。

### 实验 2：故障注入小实验——去掉“取槽后到期检查（R2 防线）”会发生什么？（约 3 分钟）

1. **改哪里**：打开 [executor.py](../../../apps/agent/src/compass_agent/llm/executor.py) 第 **190～191 行**，把下面两行临时注释掉：
   ```python
   # if started >= deadline:
   #     return run.finish("deadline_exceeded", "model_timeout")
   ```
2. **跑定向测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_reliable_executor.py -k deadline_after_acquire -q
   ```
3. **观察现象**：首次取槽和第二次取槽的两个边界用例会**瞬间全部失败**，报错不再是温和的 `model_timeout / deadline_exceeded`，而是直接炸出 `ValueError: call duration must be within 180 seconds`——你亲眼复现了第 13 课设计评审里最经典的 R2 临界竞争坑！
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/llm/executor.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事问你“高并发下怎么把大模型调用做可靠”，按这四步讲最清晰有力：

1. **痛点**：大模型调用耗时长、易抖动、按 Token 计费且默认流式输出。如果盲目重试、不管并发或直接拿流式片段当最终结果，高并发下立刻会遇到重试风暴、重复扣费、坏连接拖死进程、半截回答污染上下文四大翻车问题。
2. **四层方案**：我们在原本单次 `Runtime.invoke` 外面包了一层薄的 `ReliableExecutor` 和进程唯一共享的 `ExecutionGate`：
   - **有界重试**：拆清 `Logical Call` 和 `Attempt`，服务端按阶段显式定预算（只有主生成最多 2 次，JEV/Flash 分类和诊断各 1 次，整轮最多 4 次，关闭 SDK 隐藏重试），共用 180 秒父期限，只对“确知未发送的连接失败”或“无正文的 429/5xx”做一次 `0.1～0.3` 秒抖动退避后用同一快照重试。
   - **并发与清理隔离**：外门 `N=32` 挡过载快拒，内门 `K=8` 控制活跃槽，退避时先还槽；底层流关闭没确认就封存隔离槽，绝不虚报满血；进程关机统一取消并收束所有 HTTP 根任务。
   - **契约与最终提交**：服务端按 text/JSON/Schema/tools 严格校验并把最多 2 条摘要写入 `model_call.execution`；前端流式期间只做预览，暂存唯一 `final`，等整条流干净读到 EOF 且终态一致才正式进入下一轮上下文。
   - **可验证闭环**：内置 `MockTransport` 驱动的 11 场景管理员演练台，不花一分钱、零 API Key 就能跑透真实执行链路。
3. **关键防坑细节**：① 按服务端阶段传策略，避免同样用 `GenerateInput` 的 Flash 分类被误重试；② 拿到执行槽后、构造 `CallPolicy` 前先查到期，防临界超时炸 `ValueError`；③ `content_exposed` 在转发首分片前就封口，绝不中途换回答；④ 分项用量只要有一次未知就诚实保留 `null`，不拿 0 低估成本。
4. **验证与诚实边界**：本机单测（26 项执行器与 11 场景演示）、真实 PostgreSQL 17 迁移与集成（Agent 21 项 + Web 22 项）、浏览器 E2E（12 项）以及受控本地 100 客户端 / 1,000 调用压测（`K` 峰值 8、`N` 峰值 32、680 次过载快拒、结束后容量全部归零复原）均已验证通过。**边界也很明确**：Docker 容器实际部署和真实外部厂商故障注入尚未执行，本机 Mock 压测的 P50/P95 仅作正确性与容量边界观测，不等于生产真实吞吐 SLA。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                             | 一两句大白话答法                                                                                                                                                                                                     |
| ---------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **为什么请求已经发出去后超时了，不能自动重试？**                                         | 因为你根本不知道厂商是不是正在扣费生成、只是回包慢了。盲目重打既可能白花双倍钱，又会在高并发下放大上游压力；所以结果未知时宁可诚实停止、标 `upstream_outcome_unknown=true`，交给用户决定是否手动重发。               |
| **重试时为什么不顺手切到备用模型或换一家供应商？**                                       | 跨模型/跨厂商切换会改变回答风格、能力契约甚至数据合规域，属于路由降级决策，不应该藏在底层重试里悄悄偷换。本课的可靠执行坚守“同 Provider、同配置快照、同输入快照”，把单一职责做到极稳。                               |
| **并发闸门为什么要分 `N=32` 和 `K=8` 两层，清理失败还把槽封存？**                        | `K=8` 管住同时往外打和等清理的资源上限，`N=32` 管住排队等位区不至于无限堆爆内存；而清理失败意味着底层连接可能还在后台挂着，如果假装归还槽位，系统以为自己满血其实正在漏句柄，封存隔离才能守住真实资源红线。          |
| **流式输出到一半断流了，为什么不自动断点续传？**                                         | 现有模型厂商并没有通用的生成字节/Token 偏移恢复协议，靠让模型“接着半截废话续写”又极易拼出逻辑错乱的脏回答。稳妥做法是保留当前页半截预览并标未完成，**绝不放进下一轮上下文**，让用户一键用新 `call_id` 干干净净重算。 |
| **课后思考：如果未来模型自己能发现错误、重试并修正输出，企业系统的可靠性设计还要干嘛？** | 模型只能管自己推理窗口里的“语义纠错”，但永远替代不了系统层的物理边界与治理职责：高并发限流与多租户隔离、全局总超时与成本预算、底层连接与资源清理、输出契约与下游副作用幂等、以及可审计账单和人类随时喊停的终止权。   |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 30 秒说清 `Logical Call` 和 `Attempt` 的区别，以及为什么一轮 Chat 最坏严格封顶 4 次推理（JEV 1 + Flash 1 + 主生成 2）。
- [ ] 我能讲明白为什么“公开错误码”要和“内部 `recovery` 恢复资格”拆开，以及哪 7 个条件全部满足才允许重试。
- [ ] 我看懂了 `ExecutionGate` 的双层容量（`N=32`、`K=8`）、取槽后先查 Deadline（R2 防线），以及清理未确认时为什么要封存隔离槽。
- [ ] 我能解释清流式回答“先预览、暂存 `final`、等干净 EOF 才提交进下一轮上下文”的完整防线，以及半途断流时如何防止脏数据污染历史。
- [ ] 我清楚哪些已经在受控本机环境验证通过、哪些属于未验证项，不会把本地 Mock 压测指标包装成生产 SLA。

**已验证 vs 待真实环境验证项（心里有数）**：

- **已验证（本地受控环境）**：本次在当前工作区实跑 `test_reliable_executor.py` + `test_reliability_showcase.py` 共 **26 项单测全部通过**；官方 `compass/L13-complete` 交付基线已完成真实 PostgreSQL 17 迁移与集成（Agent 21 项 / Web 22 项）、浏览器 11 场景 E2E（12 项）及本地受控 100 客户端 / 1,000 调用并发验收。
- **待真实环境补齐的验证项**：Docker 容器化 profile 的实际启动与部署验收；接入真实外部模型厂商后的真实限流/网络故障观测与真实端到端延迟、吞吐基准测量。
