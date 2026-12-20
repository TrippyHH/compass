# 第 19 课学习笔记：完整运行持久化与人工确认（HITL）

> **适用基线**：前置基线 `compass/L18-complete`（提交 `7db8838`）｜ 本课官方完成点 `compass/L19-complete`（提交 `9612c26`）｜ 所属篇章：第 5 篇·Agent Harness 与 Agent Runtime 工程架构篇\
> **预计阅读**：12～15 分钟 ｜ **一句话结论**：本课把 Compass 从“页面一关、进程一崩就全忘”的内存循环，升级成一套**“数据库管真源与快照、Redis Streams 管实时续流、Checkpoint 管断点确定性恢复、HITL 管人工审批与单次生效核对”**的企业级持久运行时，实现**刷新零丢失、重启可接续、高风险动作能安全暂停且绝不双花**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

在前几课（第 15～18 课），Compass 已经能做自主分析循环、跑 QuickJS 工作流、调 MCP 和 Sandbox 画图表，但所有问答、过程节点和运行状态都活在**浏览器内存或 Agent 进程内存**里。一旦放到真实业务里，立刻会在三个地方翻车：

1. **手滑按了 F5，跑了 3 分钟的分析直接蒸发**：分析师发起一轮多步 GMV 诊断，SQL 查了、Python 图表也快画完了，结果手滑刷新页面或网络闪断。内存版里 SSE（服务端推送连接）一断，后端不仅把正在跑的任务直接取消了，前端页面也变回空白，连左侧会话列表都找不回刚才聊过什么。
2. **发个版或进程重启，已完成的工作全白干甚至重复干**：Agent 进程中途重启，正在执行的自主循环、已经跑完一个分支的并行 QuickJS 工作流、或者刚生成的图表全丢了。如果粗暴“从头再跑一遍”，已经花过的模型费和工具调用得再花一次；更糟的是，如果中途有一个步骤已经发出去但不知道对方收到没，盲目重跑会直接制造重复副作用。
3. **高风险操作要人审批，结果“占着坑死等”或“批一次扣两次”**：当 Agent 想调预算或执行高风险写操作时，需要管理员点批准。如果靠内存循环挂起协程死等 15 分钟，不但一直占着 Sandbox 容器和数据库连接，服务一重启审批卡直接消失；更要命的是，万一管理员点完“批准”，外部动作刚刚写入成功、回执还没来得及记回 Run 进程就崩了，重启后如果分不清“到底做没做过”，再执行一次就会酿成生产事故。

### 1.2 核心术语大白话速查表

> 下面这些词在第 19 课的设计和源码里高频出现，先用 1 分钟记住它们的大白话意思，后面读起来就非常顺畅。

| 术语 / 缩写                                | 大白话解释                                                                                                                           | 在第 19 课里的作用                                                                       |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| **Session / Run / Step / Attempt**         | 四层执行账本：一个会话（Session）里有多轮提问（Run），每轮有多个逻辑步骤（Step），每步可能尝试多次（Attempt）                        | 把“执行过程”从聊天记录里独立出来，每一步派发和重试都能单独记账、查账与复用               |
| **Checkpoint（检查点）**                   | 任务走到安全边界时拍下的“存档快照”，记录已完成的步骤引用、上下文、计划、预算、产物摘要和加密续接数据                                 | 进程重启或暂停后，靠它从上次存档点接着跑，而不是从零重来                                 |
| **Outbox（发件箱）+ Redis Streams**        | 关键状态先和业务数据在 PostgreSQL 同事务写进 `agent_outbox`（发件箱），再推送到 Redis Streams（带 AOF 落盘的有序消息流）             | 消除数据库和 Redis 双写不一致：高频吐字走 Redis 不打爆 SQL，关键状态靠 Outbox 保证绝不丢 |
| **Projector（投影器）与 `projected_seq`**  | 后台把 Redis 流里的增量包合并成前端直接能画的完整视图 `public_view` 存回 PostgreSQL，并记下同步到了哪条流 ID（`projected_seq`）      | 让“刷新读数据库快照”和“实时看 SSE 流”无缝衔接，绝不丢包也不重复                          |
| **`AgentResponse v2`（双接口同协议）**     | 历史加载接口（Message JSON）和实时流接口（Run SSE）返回完全相同的数据格式，走同一套校验器和前端 reducer                              | 彻底消灭“实时看是一个样、刷新完变成另一个样”的界面错乱                                   |
| **Execution Epoch 与 Advisory Lock**       | 进程启动时抢一把 PostgreSQL 咨询锁（`pg_try_advisory_lock`）确认自己是唯一主人；每次领取 Run 分配一个新代次编号（`execution_epoch`） | 防止旧进程或僵尸任务在失去执行权后继续乱写数据库和乱发工具                               |
| **HITL（Human-in-the-Loop）与 `actionId`** | 碰到高风险操作时落盘一张持久等待单（`AgentWait`）并释放资源；用固定派生出的 `actionId` 贯穿审批、执行和结果核对                      | 保证审批跨刷新/重启不丢、动作至多生效一次、结果不明时强制停下核对                        |

### 1.3 整课全景图（从提交问题到持久化、续流、恢复与人工审批）

```mermaid
flowchart TB
  User["用户提交问题或点击控制"] --> BFF["Web BFF（校验身份、工作区与 CSRF）"]
  BFF --> Submit["Agent 原子受理（Session / Run / Message / Outbox 同事务落库）"]
  Submit --> Task["后台独立任务（与浏览器 SSE 连接彻底解耦）"]

  Task --> Journal["执行日志 Journal（先记 Attempt，命中已完成直接回放）"]
  Journal --> Gate{"命中需审批或外部事件？"}
  Gate -->|"否（常规模型/工具/工作流）"| Exec["执行模型、工具或 QuickJS 脚本"]
  Gate -->|"是（HITL 门禁）"| Park["落盘 Wait + Checkpoint，释放 Epoch 与计算资源"]

  Exec --> Delta["高频文本增量（写 Redis Streams，AOF always 落盘确认）"]
  Exec --> Boundary["关键边界提交（Attempt + Checkpoint + Outbox 同事务写 PostgreSQL）"]
  Park --> Boundary

  Boundary --> Pub["Outbox 发布器（按序写 Redis，整批完成后才可见）"]
  Delta --> Redis[("Docker Redis Streams（短期有序流）")]
  Pub --> Redis

  Redis --> Proj["Projector 投影器（500ms/64KB 合并，关键边界强制提交）"]
  Proj --> PG[("PostgreSQL agent/main（业务真源 + 完整公开投影 public_view）")]

  Refresh["刷新页面或切换会话"] --> MsgAPI["Message 接口（非流式 JSON 快照 + 游标 projected_seq）"]
  PG --> MsgAPI
  MsgAPI --> Reducer["共享 AgentResponse v2 与同一前端 Reducer"]
  Redis --> RunAPI["Run 接口（SSE 增量流，从游标 after 续订）"]
  RunAPI --> Reducer

  Park --> Approve["审批人查看提案并点批准/拒绝（实时回调 Web 复核权限）"]
  Approve -->|"批准"| Reconcile["按稳定 actionId 查已知效果或执行，再接续原 Run"]
  Approve -->|"拒绝或 15 分钟过期"| ReadOnly["关闭动作分支，直接输出只读分析结论"]
```

顺着这张全景图，四条主线一眼看穿：

1. **受理即持久、执行与连接解耦**：用户首问一进来，PostgreSQL 就用短事务原子建好 Session、Run、用户消息和首批 Outbox，左侧列表立刻出现会话；真正的执行放进 Agent 后台独立任务，刷新或断网只断开 SSE 订阅，绝不误杀后台任务。
2. **写入分冷热、读取同协议**：高频吐字先过 Redis Streams（`appendfsync always` 确认落盘），每隔 500ms 或 64KiB 合并投影进 PostgreSQL，不往数据库狂写逐字行；关键节点（步骤完成、等待审批、终态）走 Outbox 整批发布并强制投影。前端刷新先调 Message JSON 拿到完整快照和游标 `projected_seq`，未结束的 Run 再拿这个游标连 Run SSE，两条路径吐出来的全是同一版 `AgentResponse v2`。
3. **每步先记账、重启可重放**：模型、工具、QuickJS 宿主调用在真正发出去前先落 `Attempt`，完成后把结果和加密私有状态写进 `Checkpoint`；进程崩了重启后，已完成的直接回放结果不重跑，已派发但结果不明的立刻停下核对。
4. **高风险先挂起、批完再核对**：需要人工确认的操作先冻结提案、落 `AgentWait` 并释放所有执行资源；批准前实时回调 Web 查当前权限，真正施效时用确定性 `actionId` 保证至多生效一次。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：PostgreSQL + Outbox + Redis Streams 持久流与双接口同协议

1. **没它会怎样**：
   - 如果把大模型吐的每一个字都直接 `INSERT` 进 PostgreSQL，一条长回复能写几百上千行 SQL，数据库很快被高频小事务拖垮；
   - 如果只把流放进 Redis 或内存、不定期投影到数据库，一旦 Redis 过期或浏览器刷新，页面要么变空，要么得重放几千条原始碎片，极易出现“实时看有图、刷新后没了”的双套渲染漂移。
2. **核心思路（大白话）**：**“账本存 SQL，直播缓冲走 Redis，刷新先领一份完整日报，再从日报截止的那一秒接着看直播。”**
   - **冷热分层**：业务真源（Session、Run、Step、Checkpoint、Wait、Artifact）和“给界面直接渲染用的完整成品视图 `public_view`”存 PostgreSQL；高频文本增量（`message.delta`）先写进本地 Docker Redis Streams（键名 `compass:agent:run:<runId>:events`），取得 AOF `always` 落盘确认后立刻推送给 SSE，并由后台 `OutboxPublisher` 按 **500ms 或累计 64KiB** 合并投影回 PostgreSQL。
   - **关键变化走发件箱（Outbox）**：每当 Run 创建、等待审批、步骤更新或进入终态时，业务表更新和一条 `agent_outbox` 记录在**同一个 PostgreSQL 事务**里提交。随后发布器把这批包按序 `XADD` 进 Redis，并由 `complete_prefix` 守门——**必须等整批 Outbox 最后一个包都写进 Redis 且投影提交进数据库，SSE 才把这批关键包放给前端**。这样哪怕终态发布一半断电，前端也绝不会提前看到一个数据库里还没落稳的“已完成”。
   - **两个接口、一套协议**：`GET /v1/analysis/sessions/{id}/messages` 在 PostgreSQL 的 `REPEATABLE READ`（可重复读）快照里一次读出本页所有 Run 的公开消息、`public_view` 和同步游标 `projected_seq`，打包成 `mode="snapshot"` 的 `AgentResponse v2`；`GET /v1/analysis/runs/{id}/events?after=<seq>` 输出 `mode="delta"` 的 `AgentResponse v2`。前后端共用同一套 `reduce_packet` / `reduceAgentResponse` 规则（按对象 `revision` 幂等覆盖、文本增量要求 `revision` 严格加 1），保证无论从哪条路来，拼出来的界面逐字段一致。
3. **拿一个真实例子走一遍**：
   - 用户提问“分析本周华东区 GMV 波动并画趋势图”。Agent 事务受理后返回 `202` 与 `sessionId / runId`，初始 `projected_seq = "0-0"`。
   - 模型开始吐字，文本按 8KiB 切块进入 Redis Streams（拿到原生 ID 如 `"1762905600123-0"`），前端 SSE 实时看到流式文字；后台每 500ms 把累积文本合并更新到 `agent_message` 并推进 `projected_seq`。
   - 跑到一半用户刷新页面：浏览器打开稳定 URL，先调 Message 接口拿到快照和该 Run 当前游标 `"1762905600900-3"`，瞬间把已经生成的节点和文字画出来；发现 Run 还在 `running`，立刻用 `after=1762905600900-3` 续订 Run SSE，无缝接上后面的吐字。
   - 任务结束后，所有 Outbox 投递且投影追到流尾，Redis 给这条终态流打上 **3600 秒（1 小时）TTL**。两小时后用户再来回看，Redis 流早已过期，但 Message 接口直接从 PostgreSQL 读出完整 `public_view` 与消息正文，画面和当年刚跑完时一模一样。
4. **关键参数与出事兜底**：

| 关注点             | L19 真实实现规则                                                                                                                                                    | 为什么要这样兜底                                                                                   |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| Redis 持久化配置   | `deploy/redis/redis.conf` 强制 `appendonly yes`、`appendfsync always`、`maxmemory 256mb`、`maxmemory-policy noeviction`；`/readyz` 启动与巡检时实时核查             | 防止刷盘延迟丢掉已展示给用户的文字，也防止内存满了 Redis 偷偷把活跃 Run 的流给淘汰掉               |
| 写命令绝不盲重试   | `RedisStream` 拆出独立 `writer`（`Retry(NoBackoff(), 0)`）和 `reader`（`Retry=1`）连接池；`XADD` 报错先按 `packetId` 只读核对是否已落地                             | 避免网络超时时客户端自动重发 `XADD` 写出重复事件；同时避免 SSE 长连接把写池耗尽                    |
| 游标比较与缺包处理 | 原生 Stream ID（`毫秒-序号`）按两个 64 位整数对比较，允许数值间隔；流已终态过期返 `409 history_reload_required`，活跃流缺失返 `410 stream_data_lost` 并标 `blocked` | JS 普通数字超 53 位会丢精度，必须用 `BigInt` / Python 整数对；活跃流真丢了绝不偷偷新建空流假装没事 |
| 投影合并与容量上限 | 普通 delta 按 `500ms` 或 `64 KiB` 投影；单帧 SSE 上限 `256 KiB`（每连接最长 60 秒轮转），单 Run 公开内容上限 `4 MiB`（普通包预留至 `3584 KiB`，留空间给关键收口包） | 兼顾低数据库写压与快速落盘；防止异常长输出撑爆内存或导致关键终态包写不进去                         |
| Redis 临时挂掉时   | 新提交或恢复返回 `503 runtime_unavailable`；停止新派发，但已返回的结果照常存 PostgreSQL 与 Outbox，且 Message 历史只读页与数据库控制命令仍可用                      | 依赖局部故障时不丢已完成业务成果，也不让历史页面白屏                                               |

---

### 2.2 轮子二：Run / Step / Attempt / Checkpoint 与单实例防脑裂

1. **没它会怎样**：
   - 之前所有上下文、工具结果和预算都在 Python 变量里，进程一挂就彻底失忆；
   - 就算随手把内存对象 `pickle` 存盘，一来极不安全，二来分不清“这一步是还没发出去就崩了，还是已经发出去了但没收到回执”，三来万一运维不小心起两个 Agent 进程同时写同一个 Run，数据直接踩花。
2. **核心思路（大白话）**：**“进门先抢唯一大门钥匙，每干一件事先在账本画准备、再画已派发、拿到结果才画已完成并拍一份加密存档。”**
   - **15 张持久化表构筑完整账本**（迁移 `0009_durable_runs.py`）：除了会话和 Run，专门拆出逻辑步骤 `agent_step`、物理尝试 `agent_attempt`、底层模型物理尝试 `model_attempt`、不可变工具目录 `agent_tool_binding`、产物字节表 `agent_artifact`（存真实 `BYTEA` 与 SHA-256，不再只存易丢的沙箱临时路径）和存档表 `agent_checkpoint`。同时用 PostgreSQL 局部唯一索引（如 `uq_agent_run_active`、`uq_agent_attempt_active`、`uq_agent_wait_pending`）在数据库层死锁住“同会话同时至多 1 个活跃 Run、同步骤至多 1 个活跃 Attempt、同 Run 至多 1 个待决 Wait”。
   - **单实例防脑裂（Advisory Lock + Execution Epoch）**：第 19 课先做单实例持久化（多副本 Worker 调度留到第 20 课）。Agent 启动时拿一条独立数据库连接去抢 `pg_try_advisory_lock(985001)`，抢不到锁就拒绝就绪；每次启动生成新 `boot_id`，领取 Run 时给它签发新 `execution_epoch`。之后每一次 `dispatched`、`accept`、推进进度都在事务里校验 `run.execution_epoch == epoch`，老进程或失联任务哪怕活过来也写不进一个字（`409 execution_fenced`）。
   - **派发前留痕、完成后存档**：`ExecutionJournal.call()` 执行任何模型或工具调用前，先查 `agent_step`：
     - 如果该步骤已有 `accepted_attempt_id`，直接验摘要、解密输出并回放（连预算消耗也按原记录恢复），**零外部调用**；
     - 如果上一次尝试停在 `dispatched / unknown / incomplete`，说明上次发出去后失联了，立刻抛出 `RecoveryStop("execution_unknown")` 刹车进入核对，**绝不盲目重放**；
     - 确认是新步骤后，先落 `prepared` → 过 `gate()` 门禁（刷进度、查取消/暂停、实时复核权限）→ 落 `dispatched` → 调用外部 → 成功后在同一个事务里写 `Attempt(completed)`、`Step(completed)`、`Checkpoint` 和 `Outbox`。
   - **私有状态独立加密**：模型上下文、工具原始入参/出参、Verifier 内部观察和模型续接状态（`continuation_token` 解封后的不透明载荷）全部走 `PrivateState` 用独立密钥 `COMPASS_RUNTIME_STATE_KEY`（Fernet）加密，并在密文信封里绑定 `schemaVersion=1`、`runId` 和 `kind`（用途标签），防止拿 A 任务的密文串到 B 任务，也绝不混入前端公开流。
3. **拿一个真实例子走一遍**：
   - 分析师让 Agent 查零售库并画一张 PNG 折线图。第 1 步 SQL 查完、第 2 步 Sandbox 画完图后，图表的真实字节已经进了 `agent_artifact`（哪怕原 Sandbox 容器随后被销毁也能下载原图），Checkpoint #2 记住了这两步的 `completed_refs`、`artifact_refs` 和 `state_sha256`。
   - 跑到第 3 步总结时，Agent 进程意外重启。新进程启动后拿到 `985001` 锁，先补齐 Redis 流和 Outbox，再执行 `recover_boot()`：把上一代 `boot_id` 留下的 `running` 任务标记为 `paused`（`recovery_status="required"`、`reason_code="process_interrupted"`），清空旧 `execution_epoch`。
   - 用户刷新页面看到“执行已中断，可从已保存位置继续”，点击“继续执行”。Agent 触发 `validate_checkpoint()` 逐项校验 Checkpoint 哈希、密文可解性、产物字节哈希、已接受结果哈希和工具目录快照，全通过后分配新 `epoch` 重跑编排：第 1 步 SQL 和第 2 步画图直接命中日志回放原结果，只真正执行第 3 步总结就顺利收口。
4. **关键参数与出事兜底**：

| 关注点               | L19 真实实现规则                                                                                                                                                                               | 为什么要这样兜底                                                                                                    |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| 独立双密钥隔离       | `COMPASS_RUNTIME_STATE_KEY` 专管运行私有状态加密，`COMPASS_MODEL_ENCRYPTION_KEY` 专管模型/连接凭据；两者不可混用                                                                               | 遵循最小权限与密钥职责隔离；就算轮换或排查运行状态，不影响模型凭据体系                                              |
| 恢复前完整性强校验   | `validate_checkpoint()` 检查是否有未决 `dispatched/unknown/incomplete` 尝试，并核验 `state_sha256`、所有 `message_refs`、`tool_binding_refs`、`artifact_refs` 字节哈希与 `completed_refs` 摘要 | 只要数据库、产物或工具目录被篡改或工具配置变了（`tool_catalog_changed`），立刻拒恢复（`409`），绝不带着脏状态接着跑 |
| 预算与活跃计时不重置 | `budget_receipt` 随每个 `Attempt` 落库，`active_ms` 跨暂停/重启累加且扣除等待时间；回放时还原原预算消耗                                                                                        | 防止用户反复暂停/重启绕过最大步数、超时或费用预算限制                                                               |
| 异常与取消隔离       | `call()` 在 `operation()` 抛任何 `BaseException` 时用 `asyncio.shield` 把该 Attempt 标成 `unknown`；`RecoveryStop` 继承自 `BaseException` 专门优雅退栈，不把暂停误判成任务失败                 | 哪怕任务被强行取消，也会先把“已经派发但结局不明”这个事实记进数据库，不会丢账                                        |

---

### 2.3 轮子三：QuickJS 工作流确定性重放（冻结时间、随机种子与宿主交付序）

1. **没它会怎样**：
   - 第 17 课引入了跑在 QuickJS 沙箱里的动态工作流脚本，脚本里可以 `await agent(...)` 甚至 `await parallel([...])` 并行拉起两个子 Agent。
   - 但 QuickJS 的内存调用栈是 C/WASM 里的实时状态，**根本没法像普通数据一样存进 PostgreSQL**。如果脚本跑完第一个子 Agent 后进程重启，直接重跑脚本会遇到两个大坑：① 脚本里要是写了 `Date.now()` 或 `Math.random()`，重启后分支可能走歪；② 如果不拦截宿主调用，已经跑完的第一个子 Agent 会被白白再跑一遍。
2. **核心思路（大白话）**：**“把脚本变成一部‘确定性录像机’——重启后拿同样的剧本、同样的时间和随机数重放一遍纯计算，凡是上次已经演完的外部戏份直接插播录像带，演到没演过的地方才真开机。”**
   - **四件套冻结**：工作流开始时，`ExecutionJournal.workflow()` 在 `agent_step.definition_snapshot` 里一次性冻结四个东西：脚本源码 `source`、输入参数 `args`、`runnerVersion=1`、以及固定时钟 `clock`（`timeMs` 取 Run 创建时间戳毫秒数，`seed` 从稳定工作流键派生）。
   - **沙箱内接管非确定性源**：Node 侧的 `workflow-runner/run.mjs` 收到 `frame.replay` 后，在 QuickJS 上下文里直接把全局 `Date` 替换成永远返回 `fixed` 的 `ReplayDate`，并用固定种子的线性同余算法覆写 `Math.random`（且设为 `writable: false, configurable: false`）。这样无论重跑多少次，纯 JS 逻辑一定走一模一样的分支。
   - **宿主调用日志复用 + 交付顺序一致**：脚本每次调用宿主能力（如 `agent(...)`），都按稳定键 `host:<workflow_key>:<call_ordinal>` 记入 `agent_step` / `agent_attempt`，成功时分配递增的 `delivery_no`。恢复时，已完成的宿主调用直接从日志喂回原结果（并按原 `deliveryOrder` 保持并行 Promise 的返回顺序），未完成的才真正发起执行。
   - **工作流草稿持久化**：试跑通过的脚本不再只放在内存里，而是落进 `agent_workflow_draft`（保留 30 分钟保存邀请有效期）；用户点保存时同事务复用或创建 `workflow_asset`（去掉了早期草案里不合理的 `asset_id` 唯一约束，允许多个 Run 生成的相同脚本共用同一资产）。
3. **拿一个真实例子走一遍**：
   - 一段动态工作流用 `parallel([() => agent("sql", q1), () => agent("sql", q2)])` 并行查询两个渠道。
   - 子调用 #1 率先完成，结果加密落库并记为 `delivery_no = 1`；子调用 #2 还没跑完时 Agent 崩溃重启。
   - 重启并恢复后，`run.mjs` 拉起全新的 QuickJS 实例，注入同样的 `timeMs` 和 `seed`。脚本重新执行到 `parallel`，向宿主发出 #1 和 #2 两个请求：宿主发现 #1 已在 `agent_step` 存在且入参摘要一致，直接把上次保存的结果秒回给 QuickJS；对 #2 则真正发起子 Agent 执行，拿到结果后顺利完成 `Promise.all` 汇合。
4. **关键参数与出事兜底**：

| 关注点           | L19 真实实现规则                                                                                                                                | 为什么要这样兜底                                                                                       |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| QuickJS 沙箱边界 | 内存上限 `8 MiB`、栈上限 `256 KiB`、单帧 JSON `64 KiB`、脚本源码 `≤ 16 KiB`、单脚本最多 `3` 次子调用、`parallel` 最多 `2` 路、总超时上限 `180s` | 防止恶意或死循环脚本拖垮宿主机，也保证重放时的状态体量可控                                             |
| 重放漂移检测     | 恢复时比对 `definition_snapshot`（源码/参数/时钟）以及每个宿主调用的 `input_sha256` 与结果摘要，任何不一致立刻抛出 `workflow_replay_mismatch`   | 一旦脚本非确定性导致第二次跑出的调用序列和第一次对不上，立刻熔断止损，绝不把张冠李戴的结果塞给后续步骤 |
| 草稿保存邀请     | 存 `agent_workflow_draft`（`offered / saved / expired`），多份草稿可多对一指向同一个 `workflow_asset`                                           | 刷新后“保存为工作流”卡片依然可用；不同 Run 写出同样脚本也不会撞库报错                                  |

---

### 2.4 轮子四：Human-in-the-Loop（HITL）持久审批、实时复权与单次生效核对

1. **没它会怎样**：
   - 第 18 课的工具策略虽然能标出 `approval="required"`，但碰到需要人工确认的工具只能硬拦截报错，没法停下来等管理员点头再从原位置继续；
   - 就算硬写个“挂起等待”，如果不在等待前释放资源、不做决定幂等、不查当前权限、不防“外部刚执行完回执就丢”，线上马上会出现资源泄漏、离职员工越权批准、双击按钮执行两次等严重事故。
2. **核心思路（大白话）**：**“把审批单存进数据库后彻底松手下班；审批人点同意时先验最新证件，再拿着唯一编号去对账——干过就直接抄回执，没干过才动真格。”**
   - **挂起并彻底释放资源**：命中 `approval="required"` 时，`HumanDecisions.wait()` 在单个事务内锁定 `Session → Run`，校验 Checkpoint 存在后写入 `AgentWait(kind="approval", status="pending")`，把待派发 Step 置 `waiting`，Run 置 `waiting` 并**清空 `execution_epoch`**，同时写入含审批卡片 `view.upsert` 的 Outbox。提交后后台任务直接结束，不占任何协程、MCP 会话或 Sandbox 槽位。审批有效期 **15 分钟**，严格按 PostgreSQL 数据库时钟 `clock_timestamp()` 计算，重启服务不会重置倒计时。
   - **审批决定防冲突与幂等**：`POST /v1/analysis/runs/{runId}/decisions` 必须同时带上 `requestId`、`expectedVersion`、`waitId`、`proposalId`、`proposalRevision`、`proposalDigest`、`decisionId` 和 `decision`。
     - 同一 `requestId` 重发返回原回执，参数变了直接 `409 request_conflict`；
     - 提案被改动或版本过期返 `409 proposal_conflict / version_conflict`；
     - **拒绝或 15 分钟过期**：由 `close_wait()` 直接把动作 Step 标 `canceled`，基于已有只读分析摘要确定性收口 `completed`（无需再花钱调一次大模型补一句废话）；后台 `maintain()` 每 0.5 秒也会批量扫过期 `Wait`（单批最多 100 条），并与决定入口共用同一 Run 行锁裁决“刚好在第 15 分钟点批准”的竞态。
   - **实时权限双复核**：Agent 绝不盲信 Run 创建时存下来的旧权限。审批人查询等待单、点击批准、以及恢复执行前，都会经由 `CurrentAccess.check()` 携带服务令牌向 Web 内部接口 `COMPASS_WEB_AUTHZ_URL` 发起实时核验——批准必须同时满足**当前租户管理员 + 当前工作区 `models.invoke` 权限**；普通分析员只能看自己的等待状态并点拒绝或取消。若管理员在等待期间被撤权，或发起人被撤权，立刻 `403` 拦住。
   - **确定性 `actionId` 与单次生效核对**：提案一生成，动作 ID 就用 `uuid5(wait.id, f"action:{wait.proposal_revision}")` 确定性算出。批准后插入 `AgentAction(state="pending")`。以课堂预算调整动作（`apply_budget`）为例：
     - 实际写效果（`apply_demo()`）故意放在**独立短事务**里写入以 `action_id` 为主键的账本表 `agent_demo_effect`；
     - 随后在**另一个事务**（`record_effect()`）把回执记回 `AgentAction` 和 `AgentStep`。
     - 万一刚好在这两个事务之间进程被杀，重启时 `recover()` 会先调用 `lookup_demo(run_id)` 查账本：发现 `actionId` 已经存在且 `proposal_sha256` 一致，就直接补记回执并收口完成（**哪怕此时权限刚被撤，补记已生效回执也不产生新副作用**），保证真实业务效果严格等于 **1 次**！
     - 而对于普通外部 MCP 非幂等写工具，一旦派发后失联，系统绝不承诺“恰好一次”，而是调用 `require_reconciliation()` 挂出 `kind="reconciliation"` 的核对等待单（不定时过期），通过 `POST /v1/analysis/runs/{runId}/reconcile` 显式核对，杜绝自动盲重放。
   - **预留受信任外部事件口**：除了人工审批，第 19 课还通过 `POST /v1/internal/analysis/runs/{runId}/events` 为可信工作流留出了外部事件等待点（`kind="external_event"`），用独立令牌 `COMPASS_RUNTIME_EVENT_TOKEN` 鉴权（留空即关闭入口），严格校验 `eventType`、`correlationKey` 和冻结的 JSON Schema，重复 `eventId` 幂等返回原回执。
3. **拿一个真实例子走一遍**：
   - 场景：在分析首页选择「人工确认后查一个数」（把按日查询实付总额的 MCP 工具策略设为 `read_only / required`）或触发课堂预算调整提案。
   - Agent 跑到该工具门禁时，事务提交 `AgentWait` 与审批卡片 `view.upsert`，释放执行资源。前端执行树里直接嵌出一张审批卡片，显示动作、影响范围、参数摘要和 15 分钟倒计时。
   - 此时**刷新页面甚至重启 Agent 进程**：卡片从 PostgreSQL 投影原样恢复，不会丢也不会重跑前面的分析。
   - 租户管理员点击「批准并继续」→ Web BFF 验会话/CSRF → Agent 实时向 Web 复核审批资格 → 锁 `Session → Run → Wait` 消费等待点、建 `AgentAction`、分配新 `epoch` → 后台任务接续**同一个 Run**，命中 `journal.approved_proposals` 放行该工具，拿回真实金额并完成整轮回答。若另起一轮点「拒绝」，则动作绝不派发，原 Run 保留前序分析并安全收口。
4. **关键参数与出事兜底**：

| 关注点                 | L19 真实实现规则                                                                                                                                                                         | 为什么要这样兜底                                                                |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| 审批有效期与巡检       | 默认 `15 分钟`（PostgreSQL `clock_timestamp()`）；`maintain()` 每 `0.5s` 巡检一批（`LIMIT 100`）；`decide()` 事务内同样二次判过期                                                        | 防止进程重启拉长审批窗口；行锁保证“到期扫描”和“最后一秒批准”只会有一个生效      |
| 权限复核超时与失败     | `CurrentAccess.check()` 调用 `COMPASS_WEB_AUTHZ_URL`（3 秒超时）；`403/404` 返 `forbidden`，任何网络异常或非 `{"allowed": true}` 返 `503 authorization_unavailable`                      | 安全默认关闭（Fail-Closed）：权限服务联系不上时宁可暂缓执行，绝不放行未鉴权操作 |
| 暂停 / 取消 / 批准竞态 | 统一按 `Session → Run → Step/Attempt → Wait/Action` 顺序加行锁；取消先提交则待决 Wait 同步标 `canceled`，批准直接 `409`；正在执行的动作无法确认释放时标 `cleanup_unconfirmed` 并挂核对单 | 消除死锁，保证并发控制命令线性裁决；绝不假装资源已经清理干净                    |
| 外部事件回调安全       | 独立 `COMPASS_RUNTIME_EVENT_TOKEN` 常量时间比对（`hmac.compare_digest`），留空则一律 `401`；负载按 `Draft202012Validator` 校验冻结 Schema                                                | 防止伪造外部回调把等待中的工作流推进到错误分支                                  |

---

## 3. 代码导览（不用啃全仓，只看这 6 个文件）

### 3.1 核心文件地图

第 19 课从 `compass/L18-complete` 到 `compass/L19-complete` 一共改动了 **108 个文件**（涵盖 `0009_durable_runs.py` 迁移与 SQL 升级包、`apps/agent` 持久运行时、`deploy/redis`、契约生成、前端持久会话列表与审批卡以及完整测试套件），但**真正承载第 19 课架构骨架的，就是下面这 6 组核心文件**：

| 对应概念             | 文件路径（相对仓库）                                                                                                                                                                                                                                     | 核心类 / 函数                                                                         | 一句话说清它干嘛                                                                                |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| 事务存储与幂等       | [store.py](../../../apps/agent/src/compass_agent/runtime/store.py)                                                                                                                                                                                       | `RuntimeStore.submit`、`outbox`、`claim`、`project`、`recover_boot`                   | 管所有短事务：`Session→Run` 加锁顺序、请求幂等、`Outbox` 同事务写入、投影提交与重启标待恢复     |
| Redis 持久流与发布器 | [redis_stream.py](../../../apps/agent/src/compass_agent/runtime/redis_stream.py)                                                                                                                                                                         | `RedisStream.ready/append/validate`、`complete_prefix`、`OutboxPublisher.flush/delta` | 管 AOF 校验、无盲重试 `XADD`、Outbox 整批门禁、500ms/64KiB 投影节流与终态 1 小时 TTL            |
| 单实例持久监管       | [durable_service.py](../../../apps/agent/src/compass_agent/runtime/durable_service.py)                                                                                                                                                                   | `DurableRuntime.acquire_owner/recover/maintain/execute`、`CurrentAccess.check`        | 抢 `985001` 咨询锁当唯一执行者，启动补流/补投影/核对效果，后台独立跑任务并实时复权              |
| 执行日志与确定性重放 | [journal.py](../../../apps/agent/src/compass_agent/runtime/journal.py)                                                                                                                                                                                   | `ExecutionJournal.call/prepare/dispatched/accept/validate_checkpoint/workflow`        | 落 `Step/Attempt/Checkpoint`、命中已完成直接回放、拦截未知派发、冻结工具目录与 QuickJS 重放时钟 |
| HITL 审批与单次生效  | [hitl.py](../../../apps/agent/src/compass_agent/runtime/hitl.py)                                                                                                                                                                                         | `HumanDecisions.wait/decide/expire/apply_demo/lookup_demo/reconcile/external_event`   | 管 15 分钟持久审批、决定幂等、独立效果账本 `agent_demo_effect`、核对等待与外部事件              |
| 双接口同协议与投影   | [message_reader.py](../../../apps/agent/src/compass_agent/runtime/message_reader.py)、[public_projection.py](../../../apps/agent/src/compass_agent/runtime/public_projection.py)、[agent-response.ts](../../../apps/web/src/contracts/agent-response.ts) | `MessageReader.messages`、`reduce_packet`、`reduceAgentResponse`                      | `REPEATABLE READ` 读历史快照，前后端共用 64 位整数游标比较与严格递增 `revision` 归约            |

> 另有两个配套基建文件值得顺手扫一眼：数据库 15 张新表的完整约束在 [0009_durable_runs.py](../../../apps/agent/migrations/versions/0009_durable_runs.py)，QuickJS 冻结 `Date` 和 `Math.random` 的重放钩子在 [run.mjs](../../../apps/agent/workflow-runner/run.mjs) 第 80～102 行。

### 3.2 最值得看懂的两段核心代码

**片段 1：先记账再执行、已完成直接回放的统一拦截点（`compass/L19-complete` 版 `journal.py` 第 637～691 行精简示意）**

```python
async def call(self, kind, key, inputs, operation, result_type, *, definition=None, budget=None):
    # 1. 先查账本：如果这一步之前已经 accept 过，直接回放结果与原预算，连 pause 门禁都不用拦
    step_id, attempt_id, saved = await asyncio.to_thread(
        self.prepare, kind, key, inputs, definition
    )
    if saved is not None:
        self.last_attempt = attempt_id
        if budget is not None:
            for name, value in saved.get("budget", {}).items():
                setattr(budget, name, getattr(budget, name) + value)
        return adapter.validate_json(
            json.dumps(self.restore_continuation(saved["result"], saved.get("continuation")))
        )

    # 2. 确认是新调用：过 gate 门禁（刷完前序 Outbox、检 epoch/cancel/pause、实时回调 Web 复核权限）
    await self.gate()
    # 3. 真正调外部前，先在数据库把 Attempt 标成 dispatched（若绑定 actionId 则把 Action 标 unknown）
    await asyncio.to_thread(self.dispatched, attempt_id)
    try:
        result = await operation()
        # 4. 成功拿到结果后，同事务写 Attempt(completed) + Step + Checkpoint + Outbox，并强制刷新投影
        await asyncio.to_thread(self.accept, step_id, attempt_id, encoded, self.business_state())
        await self.publisher.flush(self.run_id)
        return result
    except BaseException:
        # 5. 一旦派发后任何异常/取消，shield 保护下立刻把 Attempt 记为 unknown，下次恢复禁止盲重放
        await asyncio.shield(asyncio.to_thread(self.unknown, attempt_id))
        raise
```

看懂这 20 行就看懂了整套“可恢复执行引擎”的灵魂：

- **回放永远在门禁前**：读已保存结果是纯本地还原，不消耗外部资源，所以哪怕后来用户点了暂停，也能把前面已完成步骤无痛还原到中断点；
- **派发前先留痕**：`dispatched` 写在 `operation()` **之前**，因此只要进程在调用外部期间崩溃，重启后账本里就铁证如山留着一条 `dispatched`，绝不会误判成“还没调用过”；
- **异常必标未知**：用 `asyncio.shield` 兜住 `self.unknown(attempt_id)`，防止协程被取消时把数据库记账也一起掐断。

**片段 2：为什么半个 Outbox 批次绝不会提前泄露给前端？（`compass/L19-complete` 版 `redis_stream.py` 第 142～160 行原文）**

```python
def complete_prefix(rows):
    result, batch = [], []
    for seq, row in rows:
        if not row.get("outboxId"):
            if batch:
                break
            result.append((seq, row))
            continue
        if not batch and row["batchIndex"] != 0:
            raise ModelError("stream_batch_invalid", 410)
        if batch and (
            row["outboxId"] != batch[0][1]["outboxId"] or row["batchIndex"] != len(batch)
        ):
            raise ModelError("stream_batch_invalid", 410)
        batch.append((seq, row))
        if len(batch) == row["batchSize"]:
            result.extend(batch)
            batch = []
    return result
```

这段不到 20 行的纯函数极其精巧：

- 一个关键状态变化（例如“批准动作并收口”）可能由多个包组成一个 Outbox 批次（标着 `outboxId`、`batchIndex`、`batchSize`）；
- 如果发布器往 Redis 写了第 0 个包就崩了，第 1 个包还没写上去，`complete_prefix` 会把这半截 `batch` 留在临时列表里**不放进 `result`**——数据库投影不吃它，SSE 的 `visible` 门禁也不放行它，等重启后 `OutboxPublisher.flush()` 补齐第 1 个包，整批才会一次性原子呈现给用户；
- 如果顺序错乱（比如没见到 `batchIndex == 0` 就冒出 `batchIndex == 1`），立刻抛 `410 stream_batch_invalid` 报流损坏，绝不拿残缺事件污染 `public_view`。

---

## 4. 朴素做法 vs 本课企业级设计（4 个最硬核的防坑取舍）

> 第 19 课是整个 Compass 从“能跑的 Demo”迈向“生产级持久 Runtime”的分水岭。下面这 4 个设计取舍，决定了系统在高并发、断网、重启和权限变更时到底稳不稳。

### 取舍 1（一致性与写压）：流式事件到底该存 PostgreSQL 还是 Redis？

- **朴素做法**：要么为了省事把每一小段 `message.delta` 都写进 PostgreSQL 的 `agent_event` 表（长回答疯狂打爆 SQL 写入与索引膨胀），要么图快直接只走 Redis 内存 Pub/Sub（一断线或重启，已经吐出来的字全丢，数据库里空空如也）。
- **本课企业级设计**（`redis_stream.py`、`store.py`、`deploy/redis/redis.conf`）：
  - **分工治理**：高频增量进配置了 `appendfsync always` + `noeviction` 的本地 Docker Redis Streams，由后台每隔 500ms / 64KiB 合并投影到 PostgreSQL 的 `agent_message` 和 `public_view`；关键业务变化（创建、审批、暂停、终态）必须与业务状态同事务写 `agent_outbox`，整批写进 Redis 且强制投影提交后才对 SSE 可见。
  - **生命周期解耦**：活跃/等待流绝不设 TTL 也不裁剪；终态投影追平后只保留 1 小时给浏览器重连，过期后全靠 PostgreSQL 独立恢复。
- **踩坑教训**：千万别在 `appendfsync everysec` 下承诺“前端看过的字永不丢失”，也别对 Redis 写命令开自动盲重试（容易在超时边界写出双份流条目）。

### 取舍 2（刷新一致性）：历史回放和实时推送要不要各自维护一套格式？

- **朴素做法**：实时 SSE 推一套零散的 `token / tool_start / tool_end` 事件，前端用一套状态机拼；刷新页面时后端另写一个 `/history` 接口拼出一坨嵌套 JSON，前端再写另一套逻辑渲染。两套逻辑迭代两周就开始“实时有图、刷新没图”“节点顺序对不上”。
- **本课企业级设计**（`message_reader.py`、`public_projection.py`、`agent-response.ts`）：
  - **两路接口、一种协议、同一个 reducer**：Message 接口返回 `mode="snapshot"`，Run SSE 返回 `mode="delta"`，外层都是 `AgentResponse v2`，内部都是同一套 `run.upsert / message.upsert / message.delta / view.upsert` 联合事件。
  - **可重复读快照 + 游标接缝**：`MessageReader.messages()` 开 PostgreSQL `REPEATABLE READ` 事务一次取出完整 Run 投影和游标 `projected_seq=C`；前端应用完快照后只拿 `after=C` 去连 SSE，老快照遇到更新的实时状态按 `revision` / 游标自动忽略，不会倒退覆盖。
- **踩坑教训**：别拿“业务表 `agent_run.status`”直接混进历史接口的头部——必须统一读 `public_view["run"]`，否则可能出现“头部已经显示完成，正文投影还没追上来”的撕裂画面。

### 取舍 3（副作用安全）：派发外部动作中途崩溃，重启后能不能自动重试？

- **朴素做法**：遇到超时或重启，写个统一重试装饰器把当前步骤再调一次；或者干脆等模型从头跑一遍，指望“大多时候幂等”。
- **本课企业级设计**（`journal.py`、`hitl.py`、`durable_service.py`）：
  - **严格区分“派发前失败”和“派发后失联”**：`prepare` 之后、`operation()` 之前先落 `dispatched`（对已批准动作同步把 `AgentAction.state` 改为 `unknown`）。如果崩在 `gate()` 之前，可以安全重来；只要已经 `dispatched` 却没拿到 `accept`，重启直接停在 `execution_unknown`，绝不自动重放。
  - **可查询动作按 `actionId` 核对，普通写工具交人工核对**：课堂预算动作拥有以 `action_id` 为主键的独立效果账本 `agent_demo_effect`，重启先 `lookup_demo` 查到已有效果就直接补回执（严格只生效 1 次）；普通非幂等 MCP 写工具失联则挂出 `reconciliation` 等待单，诚实告诉用户结果待核对，绝不盲猜“肯定没成功”。
- **踩坑教训**：绝不能把“没收到 HTTP 响应”等同于“对方没执行”，这是分布式系统里制造重复扣款和脏数据最常见的根源。

### 取舍 4（安全与数据治理）：表设计和权限校验上的克制与底线

- **朴素做法**：在 Run 创建时把用户角色塞进 JSON，暂停半小时后再恢复直接信那份旧 JSON；把模型完整上下文和公开消息混存一列；或者给草稿表 `asset_id` 加上“看起来很严谨”的 `UNIQUE` 约束。
- **本课企业级设计**（`design_review.md`、`0009_durable_runs.py`、`durable_service.py`、`private_state.py`）：
  - **实时复权与密文隔离**：每次受理、读取（SSE 长连接每 5 秒复查一次）、暂停后恢复、审批决定以及动作派发前，都实时调 `COMPASS_WEB_AUTHZ_URL` 查当前账号与工作区权限；`agent_message` 用数据库 `CHECK` 约束强制把 `conversation`（公开 JSONB）与 `context`（`PrivateState` 加密 `BYTEA`）彻底拆开，防止内部工具原始观察和私有续接数据泄露到前端。
  - **从架构评审吸取的务实修正**：落实了评审里的关键建议——删掉了 `agent_workflow_draft.asset_id` 的唯一约束（支持多次生成相同脚本复用同一资产）、删掉了冗余的 `Session.last_event_seq` 和 `next_run_ordinal`，并给 `agent_session` 补了 `session_type` 和 `workflow_key` 支撑侧栏图标与状态展示。
- **顺带说明（给在后续分支阅读的同学）**：在 `compass/L19-complete` 基线里，执行权是靠单进程 PostgreSQL 咨询锁 `pg_try_advisory_lock(985001)` 守住的；到了当前 `practice/L25` 工作区（经历了第 20 课演进），这部分已进一步升级为 `RunScheduler` + 独立 Worker 租约与心跳接管，但第 19 课建好的 15 张核心持久化账本、`AgentResponse v2` 双接口协议、`Outbox + Redis Streams` 与 HITL 状态机完整沿用至今。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑一次核心协议单测、再故意破坏一条保护规则看它如何立刻报错，比纯看架构图记得牢得多。

### 实验 1：一键验证 L19 持久协议、密文绑定与 Outbox 批次门禁（无需启动 Docker，约 10 秒）

在 Compass 仓库根目录的 PowerShell 中执行：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_durable_protocol.py -v
```

**预期你会看到 4 项测试全部 `PASSED`（约 1 秒跑完）**，分别对应第 19 课的 4 个核心底层不变量：

1. `test_native_cursor_uses_integer_pairs_without_float_precision_loss`：64 位原生 Redis Stream ID 按整数对精确比较，拒绝前导零、负数、超 64 位上限等非法游标；
2. `test_private_state_binds_run_purpose_key_and_version`：`PrivateState` 密文里绝不出现明文，且换 `runId`、换用途 `purpose` 或换密钥都会直接解密失败；
3. `test_partial_outbox_batch_remains_invisible_until_final_entry`：一个 2 条包的 Outbox 批次只到达第 0 条时，`complete_prefix` 返回空列表（绝不提前泄露半截状态），第 1 条到齐才整批放行；乱序跳过第 0 条直接报错；
4. `test_public_message_revisions_reject_gaps_and_conflicting_repeat`：相同 `revision` 相同内容幂等忽略，连续 `revision` 正常追加，一旦出现跳号（如 `1 → 4`）立刻抛错拦截。

> **进阶完整环境验收（需要本机已启动 PostgreSQL、Redis 8、Sandbox 与模型配置）**：
>
> - 启动依赖与迁移：`pnpm db:up` → `docker compose -f deploy/compose/compose.yaml up -d --wait redis` → `pnpm db:migrate -F agent`；
> - 跑真库与故障注入集成测试：`pnpm test:integration -F agent`（覆盖 `test_durable_runtime_integration.py`、`test_durable_runtime_faults.py`、`test_durable_boundaries.py`、`test_durable_case_matrix.py`）和前端协议测试 `pnpm test -F web`；
> - 页面动手体验分析首页「第 19 课 · 持久运行与人工确认」的两张官方题卡：**① 暂停、刷新与继续**（验证刷新不丢节点、同一 Run 接续绘图并下载原图）和 **② 人工确认后查一个数**（验证刷新后审批卡保留、管理员批准接续执行、普通分析员拒绝不派发）。

### 实验 2：故障注入小实验——放宽 `message.delta` 的连续版本检查会怎样？（约 3 分钟）

1. **改哪里**：打开 [public_projection.py](../../../apps/agent/src/compass_agent/runtime/public_projection.py) 第 46～47 行：
   ```python
   # 原代码（严格要求版本号连续加 1）：
   if message["status"] != "streaming" or message["revision"] + 1 != payload["revision"]:
       raise ModelError("projection_revision_gap", 409)
   ```
   临时把 `message["revision"] + 1 != payload["revision"]` 改成 `message["revision"] >= payload["revision"]`（假装“只要新包版本号更大，中间跳了几段也照拼不误”）。
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_durable_protocol.py -v
   ```
3. **观察现象与体会**：`test_public_message_revisions_reject_gaps_and_conflicting_repeat` 会立刻失败——因为原本从版本 `1` 直接跳到版本 `4` 时系统必须立刻抛出 `projection_revision_gap`（409），阻止丢失了中间分片的不完整文本被静默拼进数据库投影；一旦放宽检查，用户就会在界面和历史记录里看到一段“莫名其妙少了几句话、却还标着已完成”的残缺结论。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/runtime/public_projection.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果同事或面试官问你“你们是怎么把一个内存 Agent 循环改造成支持刷新恢复、进程重启续跑和人工审批的持久运行时的”，按这四步讲最顺：

1. **先把痛点讲透**：内存版 Agent 一进生产就有三个致命伤——浏览器刷新或断线会把正在跑的长任务干掉；进程发版重启后，已完成的多步查询、图表和并行脚本全丢在内存里；碰到写操作需要人工审批时，挂着协程等既占资源又怕重启丢单，还怕“动作刚生效、回执还没落库就崩了”导致重复扣款。
2. **讲清四件套架构**：我在第 19 课把运行时拆成四层协作——
   - **存储与传输分层**：PostgreSQL 存 15 张运行表（Session/Run/Step/Attempt/Checkpoint/Wait/Action/Artifact 等）和合并后的公开投影 `public_view`，本地 Docker Redis Streams（`appendfsync always` + `noeviction`）扛高频文本增量，关键状态走数据库 Outbox 整批发布并强制投影，且历史接口（Message JSON）和实时接口（Run SSE）共用同一版 `AgentResponse v2` 和同一套 reducer；
   - **先记账后执行 + 加密 Checkpoint**：通过 `pg_try_advisory_lock` + `execution_epoch` 防止脑裂，每次模型/工具调用前先落 `dispatched`，完成后把结果和 Fernet 加密私有状态写进 Checkpoint；重启后已完成的直接回放不重跑，已派发失联的立刻停下核对；
   - **QuickJS 确定性重放**：把脚本源码、参数、固定 `Date` 和伪随机 `seed` 冻结进 Step 快照，重启后重跑纯 JS 计算、按宿主日志回放已完成的并行子调用；
   - **持久 HITL 与单次生效核对**：命中需审批策略时落 `AgentWait`（15 分钟库时钟）并彻底释放执行资源；批准前实时回调 Web 复核权限，施效时用确定性 `actionId` 查独立效果账本，确保至多生效一次。
3. **点出最硬核的 3 个防坑细节**：① Outbox 必须靠 `complete_prefix` 保证整批到齐且投影落库后才放行 SSE，绝不提前露出半截状态；② 历史快照接口必须在 `REPEATABLE READ` 下读 `public_view` 和 `projected_seq`，再用该游标无缝续订 SSE；③ 严禁对已 `dispatched` 未知结局的步骤自动重放，也不把外部写失败静默当成“没执行过”。
4. **老实说明边界**：第 19 课刻意收在“单实例执行权（PostgreSQL advisory lock）”的边界内，先彻底打牢持久账本、双接口一致性和 HITL 闭环，跨副本分布式 Queue / Worker / 租约自动接管留给第 20 课顺着同一套存储和协议继续演进；本次本地直接跑通了 `test_durable_protocol.py`（4/4 通过），涉及真实 PostgreSQL、Redis 容器强杀、Sandbox 和浏览器的端到端用例需在启动完整本地依赖栈后验收。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                             | 一两句大白话答法                                                                                                                                                                                                                                                                                             |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **为什么非要加 Redis Streams，全写 PostgreSQL 或者只用 Redis 不行吗？**  | 全写 PostgreSQL 会被高频吐字打爆写压和行数；只用 Redis 一旦过期或要查历史分页又扛不住长期持久存储。用 Redis Streams（`appendfsync always`）扛短期高频流、每 500ms/64KiB 合并投影进 PostgreSQL，既省了 SQL 写压，终态流 1 小时过期后还能靠 PostgreSQL 永久无损恢复。                                          |
| **刷新页面时，怎么保证“历史接口”和“实时 SSE”接缝处既不漏字也不重复？**   | Message 接口在一个 PostgreSQL `REPEATABLE READ` 快照里同时返回完整视图和投影游标 `projected_seq=C`；前端渲染完快照后，只拿 `after=C` 去连 SSE。因为 Redis Stream ID 严格递增、每个对象带 `revision`、`message.delta` 校验连续加 1，旧包自动幂等忽略，中间缺包会立刻报冲突重载。                              |
| **审批通过后，外部动作刚写入成功、Run 回执还没存进程就崩了怎么办？**     | 提案时就用 `waitId + proposalRevision` 确定性算出稳定 `actionId`。受控演示动作在独立事务里把 `actionId` 当主键写进效果账本，进程重启后先按 `actionId` 查账本——查到已生效就直接补记回执并收口，效果严格只有 1 次；若是无法反查的普通非幂等 MCP 写工具，则直接挂出核对单让人工确认，绝不自动重跑。             |
| **QuickJS 内存栈不能存数据库，脚本跑到一半崩了怎么恢复且不跑偏？**       | 不是存内存栈，而是“确定性重放”：首次执行时把源码、入参、冻结时间戳和随机数种子全存进数据库，沙箱里覆写 `Date` 和 `Math.random`。重启后重跑纯 JS 逻辑，遇到已经记过账的宿主调用直接塞回原结果（并保持原并行交付顺序），只真正执行上次没跑完的那几步；一旦发现入参对不上就报 `workflow_replay_mismatch` 熔断。 |
| **创建 Run 时已经验过权限了，为什么恢复和审批前还要回调 Web 再查一遍？** | 因为 Run 暂停或等审批可能跨十几分钟甚至隔天，期间用户可能离职、被移出工作区，或者管理员资格被撤销。Agent 与 Web 分库治理，通过 `COMPASS_WEB_AUTHZ_URL` 实时复权（失败默认拒绝），才能保证撤权后立刻刹住新的派发和审批，但已经生效的动作回执仍允许内部补记对账。                                              |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 30 秒说清第 19 课的四件套分工（PostgreSQL 业务真源与投影、Redis Streams 短期流与 Outbox、Checkpoint 确定性回放、HITL 持久审批与单次生效核对）。
- [ ] 我明白为什么 Message JSON 和 Run SSE 必须共享同一套 `AgentResponse v2` 与前端 reducer，以及 `complete_prefix` 如何挡住“半个 Outbox 批次”提前泄露。
- [ ] 我能讲清 `Step` 与 `Attempt` 的区别、为什么必须在调外部之前先落 `dispatched`，以及重启遇到 `execution_unknown` 时为什么宁可停下核对也不自动重跑。
- [ ] 我理解 QuickJS 为什么靠“冻结 `Date`/`Math.random` + 宿主调用日志”实现断点续跑，以及遇到源码或调用序列漂移时如何用 `workflow_replay_mismatch` 熔断。
- [ ] 我清楚 HITL 挂起时如何释放资源、审批权限为何必须实时复核 Web，以及 `actionId` 在“效果已提交、回执丢失”故障窗口里的兜底作用。

**当前已验证与待真实环境补齐的验证项（心里有数）**：

- **已在本机直接验证**：已逐一核对 `compass/L19-complete`（`9612c26`）的 108 个增量文件、`0009_durable_runs.py` 15 张新表结构与核心源码，并在当前工作区实测跑通 `apps/agent/tests/test_durable_protocol.py`（4/4 通过，耗时约 1 秒）。
- **待在完整本地依赖环境补齐验收**：配置根 `.env` 的独立 `COMPASS_RUNTIME_STATE_KEY`、`COMPASS_REDIS_*` 与 `COMPASS_WEB_AUTHZ_URL`，拉起 PostgreSQL + Redis 8（验证 `appendfsync always`）+ Sandbox + 真实模型后，完整执行 `pnpm test:integration -F agent`、`pnpm test:e2e -F web` 以及分析首页「第 19 课 · 持久运行与人工确认」两张题卡（暂停/刷新/继续 + 审批正反例与撤权拦截）。
