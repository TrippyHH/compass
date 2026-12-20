# 第 20 课学习笔记：异步 Run、多副本接管与资源治理

> **适用基线**：前置基线 `compass/L19-complete` → 官方一阶段 `compass/L20-complete`（`a8ae2b7`，同库队列 + 双 Worker 接管基线）→ 官方二阶段 `compass/L20-complete-r2`（`39a01a5`，多副本 Agent + 同镜像单实例 Scheduler 定时任务；当前工作区承接此终版并补齐 Windows 信号兼容）\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课把 Compass 从“单进程绑死 HTTP 跑任务”升级成**“同库队列 + 数据库时钟租约 + 同镜像双角色（多副本 Agent + 单实例 Scheduler）+ 跨副本一致流与白名单投影”**的企业级异步 Runtime，做到**长任务不断联、副本挂了安全接管不重做、大租户刷屏不拖垮别人、定时任务准点且不重复触发**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

第 19 课虽然把 Run 状态、Checkpoint（检查点）和人工审批存进了数据库，但如果执行引擎还停留在“单个 Agent 进程原地跑”，一旦上多租户长任务和定时报表，系统会在三个地方立刻翻车：

1. **一台机器扛不住，两台机器抢活直接“双脑撞车”**：一个经营分析任务要查库、跑 Python 沙箱、等审批，动辄跑几分钟。单进程部署既撑不住并发，发版重启还会把在途任务全打断；可一旦直接起两个 Agent 副本去抢数据库里的待办任务，要是副本 A 只是网络卡顿了 20 秒（没真死），副本 B 以为它死了已经接管跑完第 3 步，等 A 缓过神来把迟到的第 2 步结果或外部写入又提交一遍，就会出现**重复提交业务动作、预算乱账、前端事件流乱序**。
2. **一个大客户刷屏，全平台所有租户跟着排队卡死**：租户 A 的分析师一口气提交 50 个重分析任务，如果没有租户级并发、积压限制和公平轮询，租户 A 会瞬间占满全部执行槽和数据库队列，租户 B 连一个 3 秒的小查询都排不上；更糟的是，如果某个任务因为外部工具失联一直占着槽不释放，或者定时报表在队列满时无脑狂重试，整条链路就会雪崩。
3. **定时报表没人守夜，且过程展示容易把底裤漏给前端**：业务方想“每周一上午 9 点自动出经营周报”，还要能从 Web 页面和 Chat 对话里改同一份计划。如果只写个简单 `cron` 脚本，进程一重启要么漏跑要么重复发两条 Run；与此同时，把后台异步执行的过程实时推送给浏览器时，如果把工具原始 SQL 或受限字段直接放进事件流，一旦权限收紧或打开开发者工具，受限数据就泄密了。

> **先理清一个本课演进背景**：在《企业级Agent工程架构实战营》里，第 20 课代码经历了两步自然演进——第一阶段（`compass/L20-complete`，迁移 `0010`）先用“单 Agent + 2 个独立 HTTP Worker”跑通了同库队列、租约接管、租户配额和可见性过滤；第二阶段（`compass/L20-complete-r2`，迁移 `0015`）把 Worker 消费循环迁回 Agent 内部，彻底移除独立 Worker，升级为**多副本 Agent + 同镜像单实例 Scheduler**。两阶段共享同一套队列、租约、配额与诊断内核，下文以最终落地的多副本架构为主线讲透，并在第 4 节专门拆解为什么这样演进。

### 1.2 核心术语大白话速查表

> 下面这些词在技术方案和代码里会反复出现，先花 1 分钟看懂它们的大白话含义，后面读起来就毫无障碍。

| 术语 / 缩写                                                      | 大白话解释                                                                                                   | 在第 20 课里的作用                                                                   |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| **同库持久队列 (`agent_run_job`)**                               | 直接建在 Agent 自己 PostgreSQL 里的任务队列，配合 `agent_tenant_schedule` 记下每个租户上次领活时间           | 下单、写 Run、写初始事件和入队在**同一个数据库事务**里提交，不引入额外 MQ 也不会丢单 |
| **执行租约 (`Lease`) 与心跳 (`Heartbeat`)**                      | 副本领到一条 Run 后拿到的“限时施工证”（默认 15 秒过期），干活期间每 3 秒续签一次                             | 副本真崩溃时，施工证自动过期，别的健康副本就能合法接手                               |
| **执行世代 (`execution_epoch`)**                                 | 每次合法领取任务时新发的全局唯一 UUID（分布式里常说的 Fencing Token / 栅栏令牌）                             | 哪怕旧副本没死只是卡顿，等它迟到回来提交结果时，凭旧世代会被数据库直接拒之门外       |
| **回收隔离期 (`reclaiming`) 与回收令牌 (`recovery_token`)**      | 租约过期后的“事故现场封锁区”，健康副本先领限时回收令牌把旧现场清理核对干净，才决定放回队列                   | 绝不把过期任务直接塞回队列重跑，防止旧沙箱或未知外部操作还没确认就重复执行           |
| **同镜像双角色（多副本 `Agent` + 单实例 `Scheduler`）**          | 同一份 `apps/agent` 代码和容器镜像，按启动命令跑成两种分工：多副本 Agent 接单干活，单实例 Scheduler 专管闹钟 | Scheduler 挂了只延后新定时触发，完全不影响即时分析和在途任务继续跑                   |
| **调度角色租约 (`SchedulerLease`) 与核对 (`reconcile_pending`)** | 写在 `agent_runtime_control` 里的单活排他锁；交付超时或重试耗尽时先查账本确认到底接没接单                    | 防止误启两个 Scheduler 重复发单，也防止丢了 202 响应误判失败导致重复建 Run           |
| **策略指纹 (`policy_sha256`)**                                   | 把集群配额、预算档案、租约时长、上下文策略和允许域名等关键配置算出的 SHA-256 哈希                            | 所有 Agent 副本就绪前必须核对指纹，配置漂移的副本 `/readyz` 直接返 503 拒接新单      |
| **发布世代 (`publish_generation`) 与包去重 (`packetId`)**        | 每条 Run 往 Redis Streams 推进度时的单调递增版本号，加上按 `packetId` 做的哈希索引                           | 多副本切换发布者时，旧发布者写不进去，重复补发不会让前端看到两条一样的消息           |

### 1.3 整课全景图（即时与定时任务怎么走通同一条异步流水线）

```mermaid
flowchart TB
  WebNow["即时分析提交（Web / API）"] --> Admit["统一受理与准入（短事务锁 + 租户与集群积压校验）"]
  SchedPlan["定时任务计划（Web / Chat 审批写入）"] --> SchedScan["单实例 Scheduler（持角色租约按 IANA 时区扫描到期）"]
  SchedScan -->|"带触发 ID 与交付令牌调内部 HTTP"| Admit
  Admit -->|"超限返回 429 与 Retry-After"| Backpressure["背压退避（即时提示重试，定时延后或待核对）"]
  Admit -->|"原子写入 Run、job、命令回执与 Outbox"| Queue[("PostgreSQL 同库队列与租户公平表")]
  Queue -->|"按租户公平轮询 + SKIP LOCKED 领取"| Slot["多副本 Agent 消费槽（签发 execution_epoch 与 15 秒租约）"]
  Slot -->|"每 3 秒用数据库时钟续租 + 推进单步边界"| Exec["执行模型或工具并落盘 Checkpoint"]
  Exec -->|"等待人工审批或暂停"| Park["转 parked 并立刻归还执行槽"]
  Park -->|"有效审批或恢复"| Queue
  Exec -->|"副本失联或租约到期"| Reclaim["转 reclaiming 撤销旧 epoch（持回收令牌核对资源）"]
  Reclaim -->|"资源确认清理且安全"| Queue
  Reclaim -->|"远端效果未知或清理未确认"| Blocked["保持阻塞占槽，绝不盲目重放"]
  Exec -->|"按发布世代与 packetId 原子写入"| Stream["Redis Streams 与 SQL 投影（白名单过滤 + 游标续流）"]
```

顺着图读完一次请求的四条主线：

1. **所有入口归一，先过准入门禁**：无论是用户点“发送”的即时分析，还是到点的定时任务，都必须经过 Agent 的统一受理事务——先用 `requestId` 查重，再检查集群与租户积压配额，超限立刻返回 `429` 背压，通过才把 Session、Run、`agent_run_job`、命令回执和初始 Outbox（事务发件箱）一次性落库。
2. **多副本公平领活，持租推进单步**：每个 Agent 副本启动后台消费槽，按“哪个租户最久没领过活”公平挑选就绪任务，用 `SKIP LOCKED` 跳过争用行，领到后签发新的 `execution_epoch` 和 15 秒租约；执行时每 3 秒续租一次，推进到下一个可恢复 Checkpoint 边界就把进度与回执一起提交。
3. **等待就让座，失联先封锁再接管**：任务一旦进入人工审批等待或用户暂停，确认资源释放后立刻转为 `parked` 归还执行槽，把机器让给别的租户；如果副本突然被杀、租约到期，健康副本先把它转成 `reclaiming` 撤销旧 `execution_epoch` 并领取限时回收令牌，确认沙箱和外部动作没有悬而未决的副作用后，才安全放回 `ready` 队列续跑。
4. **一致发布加白名单过滤，断线照样续接**：进度事件通过带 `publish_generation` 和 `packetId` 去重的 Redis Lua 脚本原子写入，前端刷新先加载 SQL 完整快照再凭 Redis Stream 游标续接；无论是实时 SSE（服务端实时事件流）还是历史快照，都经过同一套白名单过滤，敏感预览剥干净但保持包号和版本号不断链。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：同库持久队列、租户公平调度与多级背压

1. **没它会怎样**：如果接单后直接 `asyncio.create_task` 在进程内存里跑，进程重启任务就丢了；如果把队列拆到外部 MQ 又不做 Outbox，就会出现“数据库建了 Run 但发 MQ 失败”的幽灵任务；如果按先来后到 FIFO 抢任务，租户 A 连发 20 个任务就会把租户 B 饿死。
2. **核心思路（大白话）**：**把“挂号单”和“排队号”写进同一本账本，按租户轮流叫号，谁排队超标就当场劝退**。
   - **原子受理**：提交任务时先取事务级咨询锁 `pg_advisory_xact_lock(984001)`，检查积压没超限，再把 Session、Run、用户消息、初始投影、Outbox、幂等命令回执和 `agent_run_job(status='ready')` 在**同一笔短事务**里提交，客户端立刻拿 `202` 和 `runId` 走人，断开 HTTP 连接任务照常跑。
   - **铁律加锁顺序**：全系统严格遵守 **调度锁（需要时）→ Session → Run → job → Step/Attempt → Wait/Action** 的固定锁序，所有大模型、工具、Sandbox 和 Redis 网络调用全部放在数据库事务外面，彻底杜绝死锁和长事务拖垮连接池。
   - **租户轮流叫号 + 跳过争用**：`agent_tenant_schedule` 只记两列：`tenant_id` 和 `last_claimed_at`。领取任务时先过滤掉在途数已满的租户，按 `last_claimed_at` 最早（没领过的排最前）排序，再逐个用 `SELECT ... FOR UPDATE SKIP LOCKED` 锁 Session 和 Run——就算租户 A 的某条 Session 正在被别的操作锁住，也会直接跳过继续扫描租户 B，绝不被单点争用卡死。
   - **让座与占槽分明**：进入人工审批（`waiting`）或正常暂停（`paused`）且资源已释放的 Run，会转成 `parked` 归还执行槽，但仍保留积压名额，这样审批通过后不用重新跟人抢积压；而真正卡死在 `blocked`（恢复受阻）的 Run 退出积压，正在清理的 `reclaiming` 继续占执行槽，防止实际资源超卖。
3. **拿一个真实例子走一遍**：
   - 假设按课堂压测档配置：集群最多 2 个在途执行、每租户最多 1 个在途执行、每租户最多 4 个积压。
   - 租户 A 一口气提交 5 个分析任务：前 4 个顺利拿到 `202` 入队（1 个立刻被领走执行，3 个处于 `ready` 排队），第 5 个在准入检查就被拦下，直接返回 `429 runtime_tenant_backpressure`，数据库不会多出一条垃圾 Run。
   - 此时租户 B 提交 1 个任务：虽然队列里还有租户 A 的 3 个任务先到，但租户 A 已经占满 1 个在途槽且 `last_claimed_at` 更新过，空闲槽位会直接跳过 A、把租户 B 的任务领走执行（在官方 FM-18 压测里，A 满额且持锁争用时，B 首次领取仅耗时约 2.11 秒）。
   - 如果租户 A 的第 1 个任务走到广告预算审批，进入 `waiting` 并确认资源已释放，它的 job 转为 `parked` 释放执行槽，租户 A 的第 2 个任务马上补位开跑；等审批人点“批准”，第 1 个任务直接从 `parked` 变回 `ready` 重新排队，绝不绕过配额私自开跑。
4. **关键参数与出事兜底**：

| 关注点                                            | 当前实现规则                                                                                                                      | 为什么要这样兜底                                                                   |
| ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| 默认配额（交互与多副本档）                        | `COMPASS_RUNTIME_MAX_ACTIVE=1000`、`TENANT_ACTIVE=200`、`MAX_BACKLOG=3000`、`TENANT_BACKLOG=20`（隔离测试可缩至 `2/1` 与 `12/4`） | 运行中也计入积压，标准档下每租户天然封顶 20 条活跃积压；隔离小配额用于稳定复现背压 |
| 租户覆盖规则 (`COMPASS_RUNTIME_TENANT_OVERRIDES`) | 按可信租户 UUID 覆盖 `active`（1～200）或 `backlog`（1～20），且 `backlog` **只允许收紧、不允许放宽**                             | 防止误配置把单个租户调大挤爆全集群，启动校验不合法直接拒绝启动                     |
| 有界候选扫描                                      | `ready_candidates()` 每页最多查 32 条、最多翻 4 页（合计上限 128 个候选），且要求初始 Outbox 已投递完                             | 即使积压到 3,000 条，单次领取短事务也不会全表扫爆数据库                            |
| 旧版本遗留 Run 兼容                               | M5 遗留的 `waiting`/`paused`/`created` 没有 job 记录，升级后不自动全量派发，只在首次显式 Resume/审批时按当前配额补建 job          | 防止升级瞬间把历史陈年任务全部涌进队列打爆服务；满额返回 429 且保留原请求可重试    |

---

### 2.2 轮子二：数据库时钟租约、epoch 门禁与跨副本安全接管

1. **没它会怎样**：多副本环境里，本机时钟可能漂移，进程可能卡死或被 `SIGKILL` 强杀。如果只靠内存状态或本机时间判超时，或者超时后直接把任务改回 `ready`，就会出现“旧副本没死透又回来写库”以及“外部写操作还在半路就被新副本再发一遍”的灾难。
2. **核心思路（大白话）**：**一切以数据库实时表针为准，施工证上刻着唯一届次号，换人接盘前先拉警戒线清场**。
   - **三元组身份 + 唯一届次 (`execution_epoch`)**：每个消费槽的身份是 `<boot_id>:<slot>`，领取任务时数据库签发新的 `execution_epoch` 并写入 `agent_run.execution_epoch`，同时在 `agent_run_job` 记下 `worker_id`、`worker_boot_id` 和 `lease_expires_at = clock_timestamp() + 15s`。每步推进、每次外部模型/工具派发、每次结果提交前，都必须校验 `job.status == 'leased'`、`epoch` 一致且**拿锁后的数据库 `clock_timestamp()` 未过期**。
   - **单步幂等命令回执 (`worker_advance`)**：消费槽不是一口气把整个 Run 跑完，而是每次发一个 `AdvanceCommand(grant, expectedCheckpoint)` 只推进到下一个可恢复 Checkpoint 边界。服务端用 `uuid5(ADVANCE_NAMESPACE, run_id:epoch:expectedCheckpoint)` 算出固定幂等键存进 `agent_command`（忽略会被心跳刷新的 `expiresAt`），哪怕网络抖动重复发，也只执行一次，已经提交的旧回执还能只读重取。
   - **独立心跳 + 共享控制意图监听**：消费槽起一个独立协程 `monitor()`，每 0.25 秒读一次 Run 状态、每 `min(3, lease_seconds / 3)` 秒续租一次（默认 3 秒续一次 15 秒租约）。心跳只更新 `lease_expires_at`，不增加 `Run.version` 也不刷无用 Outbox。如果用户在副本 B 点了“取消”或“暂停”，副本 B 只写数据库共享状态（**绝不越权强撤副本 A 的活租约**），副本 A 的 `monitor()` 在 0.25 秒内看到 `cancelling` 就会主动通知本地执行器安全停手。
   - **先封锁 (`reclaiming`)、持令牌核对，再放行**：一旦副本 A 被强杀、15 秒没人续租，健康副本 B 的后台回收器调用 `claim_recovery()`：先在锁内把 `job.status` 改为 `reclaiming`、清空 `run.execution_epoch`（立刻封杀 A 的一切迟到写入），并签发一个限时 `recovery_token`（防止多个副本同时回收同一条 Run）。随后核对 Sandbox 分配记录、未知状态的 `AgentAction` 和未闭合的工具 `AgentAttempt`——全部确认干净才把 job 放回 `ready` 交给队列重新领取；哪怕副本 B 自己在回收中途也挂了，等 `recovery_expires_at` 过期后副本 C 照样能接力完成回收。
3. **拿一个真实例子走一遍**：
   - 双副本 Agent A 和 Agent B 同时在线。用户发起一个两步经营分析任务，Agent A 的槽位领到任务，拿到 `epoch = E1`，完成第 1 步（查出汇总数）并落盘 `Checkpoint #1`。
   - 刚进第 2 步时，直接对 Agent A 执行 `SIGKILL` 强杀。由于心跳彻底停止，约 15 秒后租约到期。
   - Agent B 扫描到过期任务，调用 `claim_recovery()` 撤销 `E1`、把任务转入 `reclaiming`、结算 A 崩溃前在途尾段消耗的活动时长（`settle_active`，最多记到租约到期时刻，不把排队时间算进活动预算），检查确认没有悬而未决的外部写动作和未释放沙箱，于是调用 `settle_reclaimed()` 清空旧租约并把 job 放回 `ready`。
   - 紧接着 Agent B 的消费槽领取该任务，签发新世代 `epoch = E2`，直接从 `Checkpoint #1` 续跑第 2 步并输出最终答案，第 1 步的 SQL 查询和工具调用**零重复**；如果此时人为回放一条带着旧 `E1` 的迟到提交或心跳，数据库直接拦截返回 `409 lease_lost`。
4. **关键参数与出事兜底**：

| 关注点                   | 当前实现规则                                                                                                                                                                                                        | 为什么要这样兜底                                                                                        |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| 租约与心跳周期           | 租约 TTL 默认 `15 秒`（`COMPASS_RUNTIME_LEASE_SECONDS`，允许 3～300 秒），心跳周期 `min(3, TTL/3)`，状态巡检 `0.25 秒`                                                                                              | 给足 5 次心跳容错，同时把跨副本接管总耗时压在 20 秒以内（官方实测单次强杀接管约 13.94 秒）              |
| 回收令牌防争抢           | `claim_recovery()` 每次最多取 16 条候选，签发 `recovery_token`，过期时间 `max(5, TTL)` 秒                                                                                                                           | 防止多副本同时回收同一 Run，也保证首个回收者自己崩溃时别的副本能接力（实测连续两次退出约 29.15 秒接续） |
| 未知外部效果与未确认沙箱 | 若存在非 `released`/`retained` 的 `SandboxAllocation`、`state='unknown'` 的 `AgentAction` 或未闭合 `tool`/`mcp`/`sandbox` Attempt，保持 `recovery_status='blocked'`、`reason_code='cleanup_unconfirmed'` 且继续占槽 | 宁可停下来等核对，绝不因租约过期自动重放可能已经生效的外部写操作                                        |
| 跨副本活动时长保守记账   | 开始推进边界时记录 `job.active_since`，收口或回收时 `until = min(clock_timestamp(), lease_expires_at)` 累加进 `run.active_ms`                                                                                       | 既不把排队和等审批算成执行超时，也不会因强杀丢失在途消耗时间导致预算漏洞                                |

---

### 2.3 轮子三：同镜像单实例 Scheduler、幂等交付与双入口定时任务

1. **没它会怎样**：如果把定时轮询直接塞进多副本 Agent 每个进程里，两个副本会同时把同一条周报触发两次；如果让 Scheduler 直接绕过配额往 `agent_run` 表里硬插 Run，定时任务洪峰会把在线交互用户全挤死；如果网络超时重试 8 次就草率标失败，可能第 8 次其实已经接单成功，造成用户重复触发或状态错乱。
2. **核心思路（大白话）**：**同一套代码起个“专职闹钟进程”，只拿最小权限看表发提醒，真正干活必须走正门排队，丢了回执先对账再判死刑**。
   - **最小权限同镜像双角色**：Scheduler 和 Agent 共用同一个 Python 包和 Docker 镜像，只是入口换成了 `python -m compass_agent.scheduler.main`。它必须使用独立的受限数据库账号 `compass_agent_scheduler`（启动时如果发现和 Agent 共用 `DATABASE_URL`，或者 `COMPASS_SCHEDULER_TOKEN` 少于 16 位 / 与服务令牌相同，直接拒绝启动！）。数据库里通过 PostgreSQL RLS（行级安全策略）限定该账号只能更新 `agent_runtime_control` 里 `key='scheduler'` 的行，并只能通过 `security_barrier` 安全视图 `agent_scheduled_run_summary` 读取关联 Run 的状态摘要，碰不到任何业务正文和凭据。
   - **单活角色租约 + 四个独立循环**：`SchedulerRunner` 启动时先抢 `agent_runtime_control(key='scheduler')` 的单活租约（15 秒 TTL、每 3 秒续租，每次换主持单调递增 `generation`），第二台误启动的 Scheduler 抢不到直接退出码 `2`。拿到租约后并发跑 4 个互不阻塞的循环：每 0.5 秒派发交付（`dispatch`）、每 1 秒扫描到期计划（`scan`）、每 1 秒同步 Run 状态摘要（`synchronize`）、每 15 秒打一次积压观测日志（`observe_queue`）。
   - **时区、夏令时、漏跑合并与防重叠**：`Cron` 解析五段表达式按 IANA 标准时区（如 `Asia/Shanghai`）的本地墙钟计算、统一换算成 UTC（世界协调时间）存库——夏令时凭空消失的那一小时自动跳过，秋令时重复出现的墙钟取较早 UTC；如果 Scheduler 停机一整个周末漏掉多次触发，恢复后**只补最近一次**并记下 `coalesced_from_at`；如果同一条计划上次的交付还没结束、或者上一次 Run 还在排队/运行/等审批，新到期的时刻直接写 `skipped`（`reason_code='schedule_overlap'`），绝不叠罗汉。
   - **7 态交付机 + 必经核对关 (`reconcile_pending`)**：每次派发签发 10 秒有效的 `delivery_token` 并绑定当前 `delivery_generation`，带着 `trigger_id` 调 Agent 的 `POST /internal/scheduler/triggers/{id}/submit`。Agent 把 `trigger_id` 直接当作幂等 `requestId`，先复核该计划发起人当前的定时与分析权限，再在**同一事务**里完成常规 Run 受理、写 `agent_command` 并把 `agent_schedule_trigger` 标成 `submitted` 关联 `run_id`。如果遇到 `429` 或网络故障就按 `Retry-After` 和退避进 `retry_wait`；一旦 8 次尝试用完、超过 30 分钟窗口，或交付令牌过期（比如 Scheduler 在途崩溃丢了 202 响应），**绝不直接标失败**，必须进入 `reconcile_pending`，调 `POST /internal/scheduler/triggers/{id}/reconcile` 在相同锁序下只查账本——查到原回执就补齐 `submitted`，确认账本空空如也才真正关闭窗口记 `delivery_failed`。
   - **Web 与 Chat 管同一份计划**：Chat 内置拆成 `schedule_read`（列表/详情/历史）和 `schedule_write`（创建/修改/删除）两个工具，这样读操作直接放行，写操作复用 HITL（人工确认）确认卡，并且按提案种类走**计划所有者本人确认**（不需要找租户管理员审批，但原业务动作仍维持管理员审批）。而且 `schedule_write` 哪怕全局开了工具并行模式也强制单次串行派发，写入时在同库事务里把计划变更、工具 Attempt 输出和 Checkpoint 原子提交，防止提交后崩溃导致二次改版。
3. **拿一个真实例子走一遍**：
   - 分析员在 Web「定时任务」建了一条“周报分析”（每周一 09:00，`Asia/Shanghai`），版本号 `revision=1`。
   - 随后在 Chat 里说“把周报分析改到周二上午 9 点”：模型先调 `schedule_read` 查到唯一计划 ID 和 `revision=1`，再调 `schedule_write` 弹出带前后对比的确认卡；分析员自己点确认后，原 Run 恢复执行并在同一事务内把计划更新到 `revision=2`，回到 Web 刷新看到的就是同一条计划的新版本。
   - 周二 09:00 到点，Scheduler 扫描落盘一条 `pending` 触发记录（把计划输入重新加密冻结成触发快照），接着领取 10 秒交付令牌调 Agent 内部接口。假设此时租户 A 积压已满，Agent 返回 `429` 和 `Retry-After`；Scheduler 立刻把这条触发置为 `retry_wait` 延后重投，完全不影响租户 B 的定时和即时任务。几秒后配额空出，再次投递时就算 202 响应在回传网络里丢了，Scheduler 令牌过期后会进入 `reconcile_pending` 调用 `/reconcile`，精准找回已受理的 `run_id`，整条触发只关联这唯一一个 Run。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                                         | 为什么要这样兜底                                                        |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| 扫描、并发与重试上限 | 扫描批量 `BATCH_SIZE=32`，HTTP 在途上限 `MAX_INFLIGHT=4`，单触发最多 `MAX_ATTEMPTS=8` 次、窗口 `DELIVERY_WINDOW=30 分钟`，交付令牌 `TOKEN_TTL=10 秒` | 控制单次交付对 Agent 的冲击；防止陈年过期定时任务几小时后突然冒出来乱跑 |
| 变更与到期竞态       | 首次领取前若计划已停用、删除或 `revision` 变化，直接标 `skipped(schedule_changed)`；已开始交付的按冻结快照收口，已受理 Run 走原取消入口              | 避免用户刚停用任务，半路卡着的旧快照又突然把新任务跑起来                |
| 权限撤销与误用防护   | 每次交付前 Agent 复核发起人当前的 `schedule_run` 权限；定时 Run 自身只开放 `schedule_read`，禁止套娃改写定时计划                                     | 员工离职或被撤权后，历史建的定时任务不会继续在后台悄悄跑数据            |
| Scheduler 挂机影响面 | Agent 和 Scheduler 租约完全独立；Scheduler 停机期间即时提交、队列消费和 SSE 照常，重启后补扫并合并漏跑                                               | 闹钟坏了不连累在线客服和正在干活的工人，单点故障面最小化                |

---

### 2.4 轮子四：跨副本一致流发布、白名单可见性与集群策略治理

1. **没它会怎样**：扩成双副本后，三个隐蔽问题会同时爆发——① 副本 A 和副本 B 同时补发同一条 Run 的 Outbox 到 Redis，前端收到重复或乱序事件；② 运维改了副本 A 的配额或预算环境变量忘了改副本 B，同一条 Run 换副本接管后规则突然变了；③ 把工具原始输入输出直接塞给前端或靠简单删除事件包来做权限过滤，要么泄露敏感 SQL，要么导致 `seq`/`revision` 断号把前端状态机搞崩。
2. **核心思路（大白话）**：**推流靠 Lua 脚本验世代防重复，扩容靠指纹防配置漂移，看过程靠服务端白名单占位保序**。
   - **Redis 三键一体 + Lua 原子发布 (`stream_publication.py`)**：每条 Run 在 Redis 里维护三个同生共死的键：事件流本身 `<key>`、发布元数据 `<key>:publication`（记 `generation`、`count`、`first`、`last`、`bytes`）、包去重索引 `<key>:packets`（`packetId → seq`）。发布者往 Redis 追加批次时，整个逻辑在一段原子 Lua 脚本 `APPEND` 里完成：
     1. 校验 `published_generation > generation`？是就返回 `'stale'`（`409 publish_lease_lost`），直接封杀旧发布者；
     2. 校验 `anchor`（已投影游标 `projected_seq`）还在不在流里、三键长度与首尾 ID 是否一致？不一致立刻返回 `'lost'`（`410 stream_data_lost`），绝不往残缺流里硬写，引导客户端安全重载或标记恢复受阻；
     3. 逐个查 `packetId` 是否已发过（已发过且内容一致直接幂等跳过，内容不同报错 `'conflict'`），总大小不得超过 `4 MiB`（`4194304` 字节）；
     4. 全部通过才 `XADD` 写入并同步更新元数据；等 Run 到达终态且投影完成后，`RETAIN` 脚本统一给三键设 `3600 秒` 过期时间一起回收。
   - **策略指纹防副本漂移 (`deployment.py`)**：Agent 启动就绪检查会调用 `policy_fingerprint()`，把集群/租户容量、预算快照、租约秒数、密钥版本、工具批处理模式、上下文策略、Sandbox 池和路由配置拼成一个确定性 JSON 算出 SHA-256。首个健康副本把指纹注册进 `agent_runtime_control(key='execution')`；后续任何副本只要指纹对不上，`/readyz` 直接返回 `503 runtime_policy_mismatch` 拒绝接单和领活。同时，每条 Run 受理时会把当时的 `budget_snapshot` 冻进 `config_snapshot`，换副本接管永远沿用原预算快照。
   - **白名单重投影 + 安全占位保序 (`public_visibility.py`)**：公开事件流进入发布前，以及用户读取 Message 快照、SSE 实时流或断线重连时，**共用同一套 `public_event` / `visible_response` 过滤函数**。它一律剥掉 `inputPreview` / `resultPreview` 等原始预览；当调用方不具备查看详情权限（`details=False`）时，**不删除数据包**，而是把工具详情替换成安全摘要占位对象，**原封不动保留 `objectId`、`revision`、`packetId`、`seq` 和外层 `cursors`**。前端收到后整帧校验照常通过，只有当同一 Run 同时出现完整的助手 `message.upsert(status=completed)` 和 `run.upsert(status=completed)` 时才自动折叠「分析过程」一次，绝不被旁白里碰巧出现的“最终回答”字样误导。
   - **运维诊断与保守成本统计 (`diagnostics.py`)**：平台管理员调用 `GET /v1/analysis/runs/{id}/timeline` 拼合调度事件、Step、Attempt、ModelCall 和内部命令（关联 `scheduleId`、`triggerId`、`workerId`、`epoch`），但绝不吐 Prompt、工具正文和凭据；租户管理员调用 `GET /v1/analysis/runtime/usage` 查看配额、各状态 job 计数、已结算 Token/费用，以及**所有未确认/超时模型尝试的保守预留占额 (`unknownAttempts`、`reservedTokens`、`reservedCostMicrousd`)**——未知成本明确标 `null` 和预留额，绝不伪装成 `0` 元。
3. **拿一个真实例子走一遍**：
   - 租户管理员在流推送进行到一半时，撤销了某位成员的明细查看权限（`details` 从 `true` 收紧为 `false`）。
   - Agent 的 SSE 连接在最长 5 秒的权限复查周期内感知到变化，立刻关闭原连接；前端自动重连后，服务端用 `visible_response(..., details=False)` 对同一份事件包重投影——里面的 `{"password":"secret-984","sql":"select private_table"}` 被彻底抹除，工具完成事件退化为安全占位 `"工具调用状态已更新。"`，但 `packetId`、`seq="100-1"`、`revision=3` 和 `cursors` 一分不差，前端不断流、不报错、也没漏出半个敏感字符。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                                           | 为什么要这样兜底                                                                      |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| Redis 流完整性与限额 | 单 Run 流总字节上限 `4 MiB`，终态且投影完成后三键统一 `EXPIRE 3600 秒`；流丢失返回 `410`，终态过期返回 `409 history_reload_required`                   | 防止单条失控任务打爆 Redis 内存；确保流损坏或过期时能安全回退到 SQL 完整 Message 快照 |
| SSE 轮转与权限复查   | 单条 SSE 连接定期轮转、权限最长 5 秒复查；权限变更或撤权时主动断开旧流并强制客户端重载                                                                 | 避免用户被撤权后，靠着一条没关的长连接继续偷看后续执行详情                            |
| 策略变更运维口令     | 修改集群配额或预算等公共策略前，先停所有 Agent 和 Scheduler，将 `agent_runtime_control` 中 `key='execution'` 的 `policy_sha256` 置空，再按统一配置重启 | 强制所有副本齐步升级，杜绝滚动变更期间新旧策略混跑导致接管异常                        |
| 观测出口故障隔离     | 外部遥测（如 Langfuse）出口故障时，持久 Outbox、Timeline、Runtime Usage 查询与主任务推进均不受影响                                                     | 可观测性是诊断辅助，绝不能反过来拖垮生产执行链路                                      |

---

## 3. 代码导览（不用啃全仓，只看这 6 组核心文件）

从 Git 真实增量看，第 20 课分两步落地：

- **一阶段（`compass/L19-complete` → `compass/L20-complete`，提交 `a8ae2b7`）**：共变更 **91 个文件（+15,051 / -265）**，落盘迁移 `0010_run_scheduler.py`、`run_scheduler.py`、`worker_runs.py`、`diagnostics.py`、`public_visibility.py` 以及双 Worker 进程故障验收套件；
- **二阶段（`compass/L20-complete` → `compass/L20-complete-r2`，提交 `39a01a5`）**：移除独立 `apps/worker`，把消费槽迁入 `run_consumer.py`，落盘迁移 `0015_scheduled_tasks.py`，补齐 `deployment.py`、`stream_publication.py`、`scheduler/` 整套定时调度器，以及 Web「定时任务」页面和 Chat 读写工具。

真正承载核心架构的，就是下面这 **6 组 Python 文件**（配 `0010_run_scheduler.py` 与 `0015_scheduled_tasks.py` 两份数据库迁移）：

### 3.1 核心文件地图

| 对应概念                 | 文件路径                                                                                                                                                                                                                                                                                               | 核心类 / 函数                                                                                                                  | 一句话说清它干嘛                                                                  |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------- |
| 同库队列、租约与回收大脑 | [run_scheduler.py](../../../apps/agent/src/compass_agent/runtime/run_scheduler.py)                                                                                                                                                                                                                     | `RunScheduler`（`enqueue`、`claim`、`ready_candidates`、`heartbeat`、`prepare_advance`、`claim_recovery`、`settle_reclaimed`） | 管全套准入锁、租户公平领取、数据库时钟续租、单步幂等回执与安全回收状态机          |
| 副本内消费槽与心跳监控   | [run_consumer.py](../../../apps/agent/src/compass_agent/runtime/run_consumer.py)                                                                                                                                                                                                                       | `run_slot`、`consume`                                                                                                          | 替代旧独立 Worker：领活、每 3 秒续租 + 0.25 秒监听跨副本取消/暂停意图、逐边界推进 |
| 集群策略指纹与协议门禁   | [deployment.py](../../../apps/agent/src/compass_agent/runtime/deployment.py)                                                                                                                                                                                                                           | `require_internal_mode`、`policy_fingerprint`、`verify_policy`、`budget_snapshot`                                              | 校验数据库版本与内部协议模式，计算并核对全集群共享配置的 SHA-256 指纹             |
| 多副本 Redis 原子发布    | [stream_publication.py](../../../apps/agent/src/compass_agent/runtime/stream_publication.py)                                                                                                                                                                                                           | `APPEND` / `RETAIN` Lua 脚本、`append_batches`                                                                                 | 校验发布世代与流完整性、按 `packetId` 去重原子追加，并在终态后统一回收三键        |
| 定时调度器与幂等交付     | [repository.py](../../../apps/agent/src/compass_agent/scheduler/repository.py)、[admission.py](../../../apps/agent/src/compass_agent/scheduler/admission.py)、[lease.py](../../../apps/agent/src/compass_agent/scheduler/lease.py)、[cron.py](../../../apps/agent/src/compass_agent/scheduler/cron.py) | `ScheduleRepository`、`TriggerAdmissionService.apply`、`SchedulerLeaseStore`、`Cron`                                           | 维护单活角色租约、按 IANA 时区扫描与合并漏跑、带交付令牌走 Agent 统一受理及核对   |
| 白名单过滤与只读诊断     | [public_visibility.py](../../../apps/agent/src/compass_agent/runtime/public_visibility.py)、[diagnostics.py](../../../apps/agent/src/compass_agent/runtime/diagnostics.py)                                                                                                                             | `public_event`、`visible_response`、`RuntimeDiagnostics`（`timeline`、`usage`）                                                | 实时流与快照共用白名单脱敏占位；拼装脱敏运维 Timeline 与含保守预留额的租户用量    |

### 3.2 最值得看懂的两段核心逻辑

**片段 1：为什么租约一过期不能直接放回队列——`reclaiming` 安全核对门禁（`run_scheduler.py` 第 739～788 行精简）**

```python
# 1. 只要还有未释放沙箱、未知状态外部动作、未闭合工具调用或未确认清理 -> 死守阻塞占槽，绝不重放
unknown_tool = tx.scalar(unresolved.where(AgentStep.kind.in_(("tool", "mcp", "sandbox"))).limit(1))
if allocation or effect or unknown_tool or run.cleanup_status == "unconfirmed":
    if run.recovery_status != "blocked" or run.reason_code != "cleanup_unconfirmed":
        run.recovery_status, run.reason_code = "blocked", "cleanup_unconfirmed"
        self.store.outbox(tx, session, run, [self.event(run, job, "cleanup_unconfirmed")])
    return

# 2. 资源确认干净后，再按优先级裁决去向：取消收口 > 异常/未知挂起 > 暂停或等待审批 > 安全重入队
if run.status == "cancelling" and not unknown:
    run.status, run.finished_at, run.cleanup_status = "canceled", self.clock(tx), "confirmed"
    job.status = "done"
elif unknown or recovery_error or run.recovery_status == "blocked":
    run.status = "paused" if run.status != "cancelling" else "cancelling"
    run.recovery_status, job.status = "blocked", "parked"
elif run.control_intent == "pause" or wait or run.status in TERMINAL:
    job.status = "done" if run.status in TERMINAL else "parked"
else:
    job.status, job.ready_at = "ready", self.clock(tx)
    run.status, run.reason_code, run.recovery_status = "paused", "queued", "ready"
self.clear_lease(job)
self.acknowledge(tx, run, "interrupted", "lease_lost")
```

读懂这 20 行就读懂了分布式故障恢复最值钱的一条铁律：**超时只证明“原执行者失联了”，绝不证明“原执行者的活没干完”**。所以第 1 步先拦住一切未确认的外部副作用与沙箱，第 2 步严格按“取消优先、暂停/审批让座、安全才回队列”收口，顺手把旧 `worker_advance` 回执标成 `interrupted` 并清空旧租约。

**片段 2：Scheduler 交付为什么要“双锁 + 核对分支 + 受理后再验一次时钟”（`scheduler/admission.py` 第 74～120 行精简）**

```python
with store.transaction() as tx:
    # 1. 严格锁序：角色租约锁 -> 统一准入锁 -> 幂等命令查重 -> 触发行锁
    role = lock_role(tx)
    store.scheduler.admission(tx)
    previous = store.command(tx, context, trigger_id, store.submission_payload(command))
    trigger = tx.scalar(select(AgentScheduleTrigger).where(AgentScheduleTrigger.id == trigger_id).with_for_update())
    if previous is not None:
        return TriggerAdmission(outcome="accepted", runId=previous.run_id)  # 重复投递直接返回原 Run

    # 2. 拿锁后用数据库实时时钟校验交付令牌与世代
    now = verify_delivery(tx, role, trigger, token, "reconcile_pending" if reconciliation else "dispatching")
    if reconciliation:
        # 核对模式绝不建新 Run：确认账本无记录且预算耗尽才关闭窗口，否则放回 retry_wait
        closed = exhausted(trigger, now) or trigger.reason_code in PERMANENT
        clear_delivery(trigger)
        trigger.delivery_status = "delivery_failed" if closed else "retry_wait"
        return TriggerAdmission(outcome="closed" if closed else "ready")

    # 3. 真正走 Agent 同一套受理事务，提交前再复查一次数据库时钟，防止等锁或初始化跨过截止时刻
    receipt = store.submit_in_transaction(tx, command, context, run_environment=run_environment, ...)
    accepted_at = verify_delivery(tx, role, trigger, token, "dispatching")
    if accepted_at >= trigger.delivery_deadline_at:
        raise ModelError("scheduler_delivery_stale", 409)
    trigger.run_id, trigger.accepted_at, trigger.delivery_status = UUID(receipt["runId"]), accepted_at, "submitted"
```

这段代码的精妙之处有三层：① 即使 Scheduler 崩溃重启把同一触发再发一次，第 1 步通过 `trigger_id` 查 `agent_command` 直接原样返回原 `runId`；② 预算耗尽时的 `reconciliation=True` 复用完全同一条锁路径，只读账本、绝不造新 Run；③ `submit_in_transaction` 之后还要**再调一次 `verify_delivery`**，把“等锁或初始化耗时跨过令牌/截止时间”的极端边界彻底封死。

---

## 4. 普通写法 vs Compass 企业级设计（最值得学的 4 个硬核取舍）

> 当前工作区直接承接并运行官方 `compass/L20-complete-r2` 终版代码（并在 `scheduler/main.py` 补齐了 Windows 事件循环不支持 `add_signal_handler` 时的 `signal.signal` 回退）。相比抠局部代码差异，本课最值得带走的是下面这 **4 组真正决定分布式可靠性、扩展性与运维成本的架构取舍**。

### 取舍 1（拓扑演进）：为什么要把独立 HTTP Worker 迁回 Agent，改造成“多副本 Agent + 同镜像单 Scheduler”？

- **前期做法（`compass/L20-complete` 单 Agent + 双 HTTP Worker）**：Agent 独占整库执行锁，2 个独立 `apps/worker` 进程通过 `/internal/runtime/jobs/*` HTTP 接口领活、续租、驱动推进。
- **终版做法（`compass/L20-complete-r2` 多副本 Agent + 单实例 Scheduler，见 ADR 0005 架构决策记录）**：移除 `apps/worker`，把 `run_consumer.py` 消费槽直接搬进 Agent，多个 Agent 副本同时接单、执行和续流；把定时触发抽成同镜像的单实例 Scheduler 角色。
- **为什么这样更合理**：在“单 Agent + HTTP Worker”形态里，大模型调用、工具执行、数据库连接和 Checkpoint 提交全压在同一个 Agent 进程上，Worker 扩展的只是“轮询驱动壳子”，却凭空多出一套内部 HTTP 协议、独立镜像和 Worker 凭据管理，真正的计算瓶颈一点没扩开。演进成多副本 Agent 后，**接单、消费、模型与工具计算一起水平扩展**；而定时调度器单独拆成最小权限单实例角色，停机不影响即时任务，也不必过早引入 Kafka 或独立调度平台。
- **什么时候才继续拆**：ADR 0005 也写明了触发条件——只有当持续积压来自新的重计算隔离或租户物理池隔离需求时，才进一步拆独立计算 Worker Pool 或专用 Broker。

### 取舍 2（时间陷阱）：校验租约和令牌过期，用本机时间/`NOW()` 还是锁后 `clock_timestamp()`？

- **普通写法**：在 Python 里用 `datetime.now(UTC)` 比对过期时间，或者在 SQL 里顺手写 `WHERE lease_expires_at > NOW()`。
- **什么场景会翻车**：① 多副本机器之间哪怕差几秒时钟，就会互相把对方活生生的租约判死；② 更隐蔽的是 PostgreSQL 的 `NOW()` 等价于**事务开始时间** `transaction_timestamp()`——如果一个迟到请求在事务开头等行锁等了 10 秒，拿到锁时租约其实已经过期，但 `NOW()` 依然停在 10 秒前，直接把过期写者放行（官方 FM-06 与 FM-37 专门做过真实等锁 10.04 秒跨过 TTL 的故障实验）。
- **Compass 做法**：全线在**拿到行锁之后**调用 `func.clock_timestamp()` 读取数据库这一毫秒的真实墙钟，甚至在 `TriggerAdmissionService.apply` 完成 Run 初始化后还要再查一次，彻底消灭“等锁跨过 TTL”的时间窗口。

### 取舍 3（故障安全）：租约超时 / HTTP 丢响应时，能不能直接重入队或直接标失败？

- **普通写法**：后台扫到租约过期的任务，一行 `UPDATE status = 'ready'` 放回队列；定时任务调接口超时重试 8 次全失败，直接标 `delivery_failed` 完事。
- **什么场景会翻车**：① 外部工具或沙箱操作可能在网络超时后其实已经落了地，直接重入队会让新副本把有副作用的操作再做一遍；② Scheduler 第 8 次发 HTTP 时，可能 Agent 已经把 Run 提交成功了，只是回包丢在半路，草率标成 `delivery_failed` 会误导用户手动重跑，结果同一份周报跑出两条 Run。
- **Compass 做法**：**未知即隔离、判死先对账**。执行层引入 `reclaiming` 状态与 `recovery_token`，未确认资源和未知 `AgentAction` 死守阻塞占槽、绝不重放；定时交付层引入 `reconcile_pending` 状态与只读 `/reconcile` 接口，只有拿到锁后亲眼确认命令账本里没记录，才敢盖章 `delivery_failed`。

### 取舍 4（运维防漂移与权限防泄密）：滚动改配置 + 前端藏字段 vs 策略指纹门禁 + 服务端保序占位

- **普通写法**：线上起两个副本，改配置时先改一台重启看看效果；或者把工具完整输出推给浏览器，靠前端代码判断权限决定展不展示，甚至在后端把没权限的 SSE 事件直接 `continue` 丢掉。
- **什么场景会翻车**：① 两台副本配额或预算档案不一致时，Run 在 A 上启动、挂掉后被 B 接管，可能突然套用更大额度或因模型档案不匹配直接卡死；② 前端藏字段开浏览器 Network 面板一眼看穿；③ 后端硬删事件包会导致 `seq` 和对象 `revision` 跳号，前端整帧校验和增量归约直接崩溃。
- **Compass 做法**：① `deployment.py` 把公共策略算成 `policy_sha256` 写进 `agent_runtime_control`，配置漂移的副本 `/readyz` 直接 `503`，并且 Run 受理时把预算冻结进快照；② `public_visibility.py` 坚持服务端白名单过滤，无权看详情时输出安全占位对象、**死守 `objectId` / `revision` / `packetId` / `seq` / `cursors` 不变**，确保实时流、快照和断线重连体验完全一致。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑一次验证、再故意弄坏一个小保护看它怎么报警，比纯看十页架构图记得更牢。

### 实验 1：一键验证公开可见性过滤与执行权契约（约 1 分钟，零外部依赖）

在 Compass 根目录执行（Windows PowerShell 务必先设 UTF-8 编码）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_runtime_visibility.py -q
```

你会立刻看到 **10 项测试全部通过**（本机实测约 4～5 秒），验证了本课四项关键防线：

- 原始工具返回里的敏感内容（`secret-984`、`private_table`）在发布前即被彻底剔除，只保留允许的计数；
- `details=False` 时，事件和执行节点退化为安全占位，但 `objectId`、`revision`、`packetId`、`seq` 和 `cursors` 纹丝不动；
- `ExecutionGrant` 严格拒绝夹带的越权字段（例如伪造 `tenantId`）；
- `CurrentAccess.visibility` 对残缺或类型非法的授权响应一律按 fail-closed（拿不准就默认拒绝）拦截。

**进阶全栈验收（本地已启动 PostgreSQL + Redis 时可选）**：

跑真库调度、接管与预算限额集成测试：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_run_scheduler_integration.py apps/agent/tests/test_run_scheduler_limits.py -q
```

单独检查 Scheduler 角色租约与数据库就绪状态：

```powershell
uv run --locked --env-file .env --package compass-agent python -m compass_agent.scheduler.main --check
```

### 实验 2：故障注入小实验——去掉工具预览清洗，亲眼看敏感信息如何漏出（约 3 分钟）

1. **改哪里**：打开 [public_visibility.py](../../../apps/agent/src/compass_agent/runtime/public_visibility.py) 第 100 行，把 `payload["resultPreview"] = None` 临时注释掉（模拟忘记在服务端清洗工具原始预览）。
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_runtime_visibility.py -q
   ```
3. **观察现象**：`test_raw_tool_result_is_removed_before_publication_and_permission_filter_keeps_identity` 会立刻报错失败——`{"password":"secret-984","sql":"select private_table"}` 直接透穿了 `public_event()` 进入公开事件载荷。你会直观体会到：为什么公开投影必须在服务端按白名单主动剥离原始输出，绝不能指望前端隐藏。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/runtime/public_visibility.py
   ```

> **拓展故障演练提示（启动 `pnpm start` 双副本环境后）**：故意用不同的 `COMPASS_RUNTIME_TENANT_BACKLOG` 启动第二个 Agent 副本，访问它的 `/readyz` 会直接收到 `503 runtime_policy_mismatch`，直观看到策略指纹如何拦住配置漂移副本。

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事问“你们是怎么把单进程 Agent 改造成支持多副本、高可靠、带定时任务的企业级 Runtime 的”，按这四步讲最稳：

1. **痛点**：单进程同步跑长任务有四大死穴——HTTP 断开或重启任务就断、多副本抢活容易“双脑”和迟到写入覆盖、大租户刷屏把共享资源占满拖垮其他租户、定时报表既怕漏跑又怕重复触发，同时实时推过程给前端还容易把原始敏感数据漏出去。
2. **核心架构方案**：我们采用**“同库持久队列 + 数据库时钟租约 + 同镜像双角色（多副本 Agent + 单实例 Scheduler）+ 跨副本一致流发布”**。
   - **受理与公平队列**：所有即时和定时提交都进 Agent 同一笔短事务，过 `requestId` 幂等、集群/租户积压配额（默认 3000/20）后原子写入 Run、job 和初始 Outbox；消费槽按租户 `last_claimed_at` 公平轮询加 `SKIP LOCKED` 领活，等审批就 `parked` 让座。
   - **安全接管**：领活签发唯一 `execution_epoch` 和 15 秒租约、每 3 秒用数据库 `clock_timestamp()` 续租；副本挂了先转 `reclaiming` 撤销旧世代、领限时 `recovery_token` 核对沙箱与外部动作，确认安全才放回队列，未知效果死守占槽绝不盲目重放。
   - **定时调度**：同镜像单实例 Scheduler 用受限数据库账号和单活租约按 IANA 时区扫到期计划，支持夏令时、漏跑合并和防重叠，带交付令牌走 Agent 统一受理；丢响应或重试耗尽必须走 `reconcile_pending` 只查账本确认后才收口。
   - **多副本一致与安全展示**：Redis Streams 靠 Lua 脚本校验 `publish_generation` 和 `packetId` 原子去重；副本就绪必须核对集群 `policy_sha256` 防止配置漂移；实时流和历史快照共用白名单过滤，无权看详情时输出安全占位且保住 `seq`/`revision` 不断链。
3. **关键演进与防坑**：我们最初用过“单 Agent + 双 HTTP Worker”，复盘发现计算瓶颈仍在单 Agent 上还多了一套内部协议，所以迁回 Agent 内部消费槽实现真正水平扩容；同时踩平了三个高频分布式坑——拿锁后必须用 `clock_timestamp()` 而非 `NOW()`、跨副本取消由持租者自己观察共享状态收口而不让别的副本越权撤租、未知模型尝试成本保留预留额绝不记成 0。
4. **验证与边界**：本机单测直接验证了可见性过滤、保序占位与执行权模型（10/10 通过）；官方 `FAILURE_MATRIX.md` 在隔离真实 PostgreSQL + Redis + 多进程环境里记录了双 Worker 基线（FM-00～FM-23）及双角色版（FM-24～FM-42，含单次强杀约 13.94 秒接管、10.04 秒等锁跨 TTL 拦下旧请求、48 条热点争用下另一租户正常领活）。**边界也很清楚**：这些数据来自本机可控夹具与双副本课堂环境，真实生产大流量下的准入锁等待、连接池水位与跨机房延迟仍需按实际部署压测定档。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                | 一两句大白话答法                                                                                                                                                                                                                                       |
| --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **为什么用 PostgreSQL 同库队列，不上 Kafka / RabbitMQ / Celery？**          | 因为 Run 状态、幂等命令、Outbox、租户配额和队列本来就在同一个数据库里，放同库能一笔事务原子提交，彻底省掉“库写了但 MQ 没发出去”的双写不一致，还能用短事务和 `SKIP LOCKED` 做精确租户公平调度；等以后真遇到高吞吐或物理计算池隔离瓶颈再拆也不迟。       |
| **为什么租约过期后不直接改回 `ready`，非要多一个 `reclaiming` 状态？**      | 因为租约过期只能说明原副本失联了，不能证明它之前派发的沙箱或外部写接口已经停干净。先转 `reclaiming` 撤掉旧 `execution_epoch`、占着槽位把资源和未知动作核对清楚，确认安全才放回 `ready`，这样绝不会因为超时重放搞出重复副作用或超卖资源。               |
| **判断租约到期为什么不能用 Python 时间或 SQL 的 `NOW()`？**                 | 多台机器本机时钟会有漂移；而在 PostgreSQL 里 `NOW()` 是事务**开始**那一刻的时间，如果一个请求等行锁等了 10 秒才拿到锁，`NOW()` 还是 10 秒前的值，会把早就过期的写者放行。必须在拿到行锁之后再读 `clock_timestamp()` 才是真正实时的数据库时钟。         |
| **定时任务 Scheduler 挂了或者 HTTP 丢了 202 响应怎么办？会不会重复跑？**    | Scheduler 挂机完全不影响即时分析和在途任务；重启后漏掉多次只补最近一次并记下合并起点。每次触发以 `trigger_id` 当幂等 `requestId` 调 Agent 统一受理，就算丢了 202 响应，重发或进 `reconcile_pending` 对账都能找回同一个 `runId`，绝不会重复建两条 Run。 |
| **多副本同时往 Redis Streams 推进度，怎么保证前端不重复、不乱序、不断流？** | 每条 Run 有单调递增的发布世代 `publish_generation` 和按 `packetId` 建的哈希索引，每次写入都在 Redis Lua 脚本里原子完成：世代过旧直接拒绝、发过的 `packetId` 自动去重、发现流残缺或游标丢失立刻返 `410` 阻止乱写并引导重载 SQL 完整快照。               |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能讲清第 20 课为什么从“单 Agent + 双 HTTP Worker”演进到“多副本 Agent + 同镜像单实例 Scheduler”，以及它们各自负责什么边界。
- [ ] 我明白 `execution_epoch`、锁后 `clock_timestamp()`、`reclaiming` 隔离期和 `recovery_token` 是怎样配合堵死“双脑、迟到写入、重复副作用”的。
- [ ] 我明白同库队列如何靠固定加锁顺序、`last_claimed_at` 公平排序和 `SKIP LOCKED` 防止大租户饿死小租户，以及 `parked`/`reclaiming`/`blocked` 分别怎么计入配额。
- [ ] 我能说清 Scheduler 的 7 态交付机、为什么重试耗尽必须走 `reconcile_pending` 对账，以及 Web 和 Chat 怎么共用同一套计划服务与所有者确认流。
- [ ] 我能解释集群策略指纹 `policy_sha256`、Redis Lua 原子世代发布和服务端保序占位过滤分别在防什么线上坑。

**已验证与待在真实环境补齐的验证项（心里有数）**：

- **本机已实跑验证**：零外部依赖的公开可见性、保序占位与执行权契约单测（`apps/agent/tests/test_runtime_visibility.py`，10/10 通过）；核心源码、迁移（`0010` / `0015`）及默认配置均已逐行核验。
- **官方验收基线参考**：`compass-ref` 故障矩阵 `FAILURE_MATRIX.md` 记录了隔离真库与多进程下的 FM-00～FM-42 验收观测，但其指标属于课堂可控夹具数据，不直接等同于生产 SLA（服务等级承诺）。
- **待在本机全栈环境亲手补齐的实操**：运行 `pnpm start` 拉起双副本 Agent + Scheduler 后，按 `lesson-20.md` 验收清单亲手做完三件事——① 运行中强杀执行 Run 的那个 Agent 进程，观察约 15 秒后另一副本从 Checkpoint 接续完成；② 在 Web「定时任务」建任务，再在 Chat 里查询修改并确认，核对版本递增与执行历史；③ 故意改坏第二副本配额环境变量，确认其 `/readyz` 返回 `503 runtime_policy_mismatch`。
