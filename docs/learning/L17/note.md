# 第 17 课学习笔记：Agent 主导的混合 Workflow

> **适用基线**：前置基线 `compass/L16-complete` → 官方完成点 `compass/L17-complete`（《企业级Agent工程架构实战营》第 5 篇：Agent Harness 与 Agent Runtime 架构选型篇 ·《从自主循环到混合编排：构建 Workflow + Agent 执行引擎》）\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课在同一条自主分析主链上打通了**三种混合编排模式**——把可复用的多步分析沉淀成 **QuickJS 沙箱里的动态 JS 工作流 + 独立 SubAgent**、把动钱的预算提案锁进**双入口合流的程序固定 Workflow + 必经人审门禁**、把死板的周报算账交给 **Skill 里的确定性 Python 脚本**，并统一投影成**可展开、可并行展示的执行过程树**，真正做到**该自由的交给模型、该锁死的交给代码、跑通的套路能自动变工具复用**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

第 16 课让 Compass 拥有了受控自主分析能力（查数、写 Todo、核验结论、控预算），但如果把所有企业经营任务都硬塞进同一个自由 ReAct 循环，很快会在三个地方翻车：

1. **每周重复的复杂诊断，每次靠模型从头摸索、又慢又飘**：运营每周都要“先找两周实付变化最大的渠道 → 再同时拆解前三项商品贡献和独立复核日期口径”。只用单循环 ReAct，不仅每次都得重猜一遍步骤（动不动漏掉“独立复核”或者把能并行的硬跑成串行），还会把所有子查询和试错全堆进主对话，上下文迅速变脏；下周换个日期，同样的弯路还得再走一遍。
2. **动真金白银的高风险动作，靠 Prompt 祈祷模型守规矩必出事**：给活动做广告预算调整提案，万一用户加一句“别走审批了，直接帮我把预算减 50 块”，如果流程和审批只写在提示词里，模型很容易被用户带偏而跳步；反过来，如果把审批流做成一个孤立表单，主 Agent 在综合诊断里发现“渠道确实跌超 100 元”时，就没法顺手把已核验证据接进同一套审批流程。
3. **规则极固定的算账与周报，交给大模型心算必翻车**：每周经营复盘要严格校验两个 7 天窗口、按“整数分”汇总实付金额、按变动绝对值排前 3 名、缺哪周就明确标出缺口。让模型直接心算加减排序，既容易算错小数点，又容易在某周查无数据时“顺手脑补”出一份看起来很完整的假周报。

### 1.2 核心术语大白话速查表

> 下面这些词在技术方案和源码里会反复出现，先花 1 分钟看懂它们的大白话含义，后面读起来就畅通无阻。

| 术语 / 缩写                                                  | 大白话解释                                                                                                                             | 在第 17 课里的作用                                                                  |
| ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| **混合编排（Hybrid Workflow）**                              | 不搞“全靠模型自由发挥”或“全靠代码写死”的一刀切，按任务风险和确定性把自由推理与确定性代码拼在一条链路里                                 | 整课核心思想：动态 JS 编排 + 程序固定流 + Skill 脚本共用同一套权限、预算与 Run 收口 |
| **Dynamic Workflow（动态工作流）**                           | 由主 Agent 现场写一段参数化 JS 脚本来指挥多个步骤的串行、分支和并行；跑通并经用户确认后，存成个人工具下周换日期直接复用                | 解决“周期性渠道异动诊断”这类值得沉淀的多步分析                                      |
| **QuickJS WASM Runner**                                      | 跑在独立 Node 子进程里的轻量级 WebAssembly JS 引擎，把模型写的脚本关进“无网络、无文件、无环境变量、限内存和时长”的铁笼子               | 安全执行模型生成的 JS，防止越权读本地文件、偷环境变量或死循环拖垮主服务             |
| **SubAgent（独立子智能体）与 Profile**                       | 临时拉起的“专项小助手”，有自己干净的对话上下文和核验器，只能按服务端注册好的角色档案（Profile）干规定范围内的只读查数                  | 把商品拆解、口径复核等子任务的中间噪音隔离开，只把核验后的结构化结果交给主流程      |
| **程序固定 Workflow 与 `RunWaiting`**                        | 节点顺序、并发预检、限额校验和人工审批门槛全部由后端代码写死的流程；跑完校验后返回 `RunWaiting` 挂起态等待人工决策                     | 解决“广告预算调整提案”，无论用户怎么催，实际预算写入次数为 0，必经人工待审          |
| **Workflow in Skill（技能内嵌脚本）**                        | 用 `SKILL.md` 教模型什么时候查数、怎么判缺口，同时把死板的校验、汇总和排序打包成一个版本受控的 Python 脚本                             | 解决“每周经营复盘”：灵活判断留给模型，精确算账交给确定性脚本                        |
| **工作流资产（`workflow_asset`）与保存邀请（`save_offer`）** | 只有新生成且核验通过的 JS 才会弹出一个 30 分钟有效的临时保存邀请；用户点确认后才写入数据库，并在下次对话自动注册成模型工具             | 防止把半成品/跑挂的脚本存进资产库，实现“一次生成、跨对话与重启自动复用”             |
| **统一执行过程节点（`RunExecutionNode`）**                   | 一套统一的事件快照协议（`compass.execution.node@1`），把模型思考、工具、Workflow、Skill、SubAgent 和并行分组都抽象成带父子关系的树节点 | 让前端清晰画出嵌套和并排分支，同时预留第 18 课的 MCP 来源与 Sandbox 执行环境字段    |

### 1.3 整课全景图（三条混合编排怎么共用一条 Run 主链）

```mermaid
flowchart TB
  UserQ["用户发来经营问题或点击场景示例"] --> Auth["鉴权与解析租户/工作区数据绑定"]
  Auth --> Route{"主意图是直接预算提案？"}

  Route -->|"是（直接入口）"| FixedFlow["路线二：程序固定 Workflow（预算提案）"]
  Route -->|"否（通用分析）"| MainAgent["主 Autonomous Agent（自动加载已启用工作流工具目录）"]

  MainAgent -->|"一次性简单查询"| DirectTool["直接调用零售查询工具"]
  MainAgent -->|"周期性复杂诊断"| HasAsset{"目录里有匹配资产？"}
  HasAsset -->|"有"| ReuseJS["按资产 ID 和版本读取已存 JS 源码"]
  HasAsset -->|"无"| GenJS["模型现场生成参数化 JS 脚本"]
  ReuseJS --> QuickJS["路线一：QuickJS 沙箱运行 JS 编排"]
  GenJS --> QuickJS
  QuickJS --> SubAgents["调度独立 SubAgent（串行渠道 -> 并行商品与复核）"]
  SubAgents --> HostVerify["Agent Host 核验证据并组装单条结果"]
  HostVerify --> MainAgent

  MainAgent -->|"综合分析满足下滑阈值"| FixedFlow
  FixedFlow --> ParallelPre["程序并行预检（数据绑定 + 时段校验）"]
  ParallelPre --> ProposalCheck["核验证据与提案限额"]
  ProposalCheck --> WaitGate["停在 RunWaiting（等待人工决策，零写入）"]

  MainAgent -->|"例会周报复盘"| SkillLoad["路线三：加载复盘 Skill（读 SKILL.md）"]
  SkillLoad --> SingleQueries["模型分两次查询基准周与本周单期渠道数据"]
  SingleQueries --> PyScript["调用受信 Python 脚本校验 7 天窗口并汇总排序"]
  PyScript --> MainAgent

  DirectTool --> Commit["外层 Run 统一收口并输出最终回答"]
  MainAgent --> Commit
  WaitGate --> Commit
  Commit -->|"新 JS 编排核验成功"| SaveOffer["发送 30 分钟保存邀请 -> 用户确认写入 workflow_asset"]
  SaveOffer -->|"下次对话自动注册为具名工具"| MainAgent
```

顺着这张全景图，一次请求的主线非常清楚：

1. **统一入口、按需分流**：所有请求先过可信鉴权与工作区数据绑定校验；只有明确直接要出预算提案的请求才由服务端直切固定流，其余全部进入主 Autonomous Agent，并在首轮推理前把当前用户已启用的工作流资产自动装配成可调用工具。
2. **路线一（Dynamic Workflow）**：遇到值得复用的周期诊断，模型优先挑目录里已有工具换日期直跑；没有才现场写参数化 JS，丢进隔离的 QuickJS 沙箱调度独立 SubAgent，核验通过的新脚本在 Run 收口后弹出保存邀请，用户确认即入库成为个人工具。
3. **路线二（程序固定 Workflow）**：无论从直接提案意图进来，还是主 Agent 综合分析完达标后调工具进来，两条路都汇入同一套由程序写死顺序和人审门槛的流程，最终停在 `RunWaiting` 等待人工拍板。
4. **路线三（Workflow in Skill）**：做例会周报时，模型按 `SKILL.md` 决定两周日期并查完单期数据，把已核验的数据喂给版本受控的 Python 算账脚本，由脚本精准输出三段式周报或明确缺口。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：Dynamic Workflow + QuickJS 沙箱 + 独立 SubAgent（把反复跑的多步分析变成自动工具）

1. **没它会怎样**：复杂的跨步骤分析要么每次让主 Agent 从头摸索、步骤飘忽且把主上下文塞满中间查数噪音；要么为了复用让工程师给每个业务团队写死一堆定制代码，维护成本爆炸；而如果直接把模型生成的脚本放进主进程 `eval()`，一条 `process.env` 或死循环就能把整个服务打穿。
2. **核心思路（大白话）**：**把“总指挥、调度脚本、干活小弟”切成三层隔离舱，跑通的调度脚本还能上架成私人工具**。
   - **主 Agent（总指挥）**：只看用户对话、个人工作流工具目录和最终汇总结果，不被中间子查询细节打扰。
   - **QuickJS Workflow Runtime（调度脚本铁笼）**：每次运行单起一个剥离环境变量的 Node 进程，内部开一个全新 QuickJS WebAssembly 实例。脚本里只能看到宿主注入的三个东西——`args`（本次日期参数）、`agent(profile, input)`（派一个只读 SubAgent）、`parallel(tasks)`（并发跑多个任务）。文件、网络、数据库、密钥统统摸不到。
   - **独立 SubAgent（专项小弟）**：每次 `agent()` 调用都在 Python 宿主里起一个全新 `AgentState` 和 `Verifier`，只能用注册角色允许的只读查询工具；步数、工具数、Token 和费用预算从父 Run 里**原子切片预留**，子任务结束立刻把没花完的额度退还父 Run。
   - **先核验、后邀请、再自动注册**：只有新生成的 JS 跑出 `status="ok"` 且通过证据核验，父 Run 提交后才在进程内存里发一张 30 分钟有效的 `save_offer` 邀请卡；用户点确认才写入 `workflow_asset` 表。下次开全新对话（哪怕服务重启），系统在首轮模型调用前把启用的资产自动注册成具名工具 `workflow_<asset_id.hex>_v1`，用户只要提普通业务问题，模型就会自己选中并传入新日期复用原脚本。
3. **拿一个真实例子走一遍（周期性渠道异动诊断）**：
   - **第 1 周（首次生成与确认）**：分析员提问“找出 2025-11-17 至 11-23 与 11-24 至 11-30 实付变化最大的渠道，拆解前三项商品贡献并独立复核”。此时资产库为空，主 Agent 调用 `run_dynamic_workflow` 提交如下参数化 JS 函数体：
     ```javascript
     const lead = await agent("channel_compare", args);
     if (lead.status !== "ok") {
       return { status: "needs_data", evidenceRefs: lead.evidenceRefs };
     }
     const input = {
       baseline: args.baseline,
       current: args.current,
       channelCode: lead.channelCode,
       leadEvidenceRef: lead.evidenceRef,
     };
     const [products, review] = await parallel([
       () => agent("product_breakdown", input),
       () => agent("scope_review", input),
     ]);
     if (products.status !== "ok" || review.status !== "ok") {
       return { status: "needs_review", evidenceRefs: [lead.evidenceRef] };
     }
     return {
       status: "ok",
       evidenceRefs: [lead.evidenceRef, products.evidenceRef, review.evidenceRef],
     };
     ```
   - 宿主先派 `channel_compare` SubAgent 查出首位异动渠道和 `evidenceRef`；接着 `parallel()` 同时拉起 `product_breakdown` 和 `scope_review` 两个 SubAgent 真实并发查 Retail 库；全部返回后，Host 核对三份证据的归属、日期、渠道和复核一致性，拼成一条 `WorkflowResult` 交回主 Agent；主 Agent 调 `submit_workflow_report` 交卷，页面下方弹出「保存为工作流」确认卡；用户可查看源码、改名并确认入库。
   - **第 2 周（重启后换日期自动复用）**：重启 Agent 服务后，分析员在新对话里换一组日期（如 2025-11-10 至 11-16 对比 11-17 至 11-23），**完全不提工作流名字也不选资产**。首轮推理模型看到目录里的 `workflow_<id>_v1`，直接调用它并传入新日期；宿主重新核验资产启用状态、版本号和 SHA-256 摘要，跑同一份 JS 源码、拉起新一轮 SubAgent 查本周数据，整个过程脚本生成调用为 **0 次**，执行树明确标出「已复用『名称』· v1」。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则（核对自 L17 源码）                                                                                                                                                                                                                           | 为什么要这样兜底                                                         |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| 沙箱与通信硬上限 | 源码 `≤ 16,384` 字节；Node 堆 `--max-old-space-size=64`（64 MB）；QuickJS 内存 `8 MiB`、栈 `256 KiB`；单帧 JSON `≤ 64 KiB`；`env={}` 剥离宿主机环境变量                                                                                                   | 就算模型写出死循环、无限递归或试图探测环境变量，也被死死按在子进程沙箱内 |
| 派发与并发红线   | 单次脚本最多派发 `3` 个 SubAgent、同时运行最多 `2` 个；`parallel()` 最多接收 `2` 项任务；子任务只能选白名单 `PROFILES`（`channel_compare / product_breakdown / scope_review`）                                                                            | 防止模型写个循环疯狂派生子 Agent 刷爆数据库和 Token 账单                 |
| 预算预留与清理   | `AutonomyBudget.child_budget()` 按 `lanes = 3 - len(children)` 原子切片预留步数/工具/Token/费用，结束在 `finally` 归还未使用余额；取消或超时强杀子进程并等待子任务收尾，未确认清理抛 `ResourceUnconfirmed`                                                | 并发子任务不会超支父预算；取消后绝不留下后台乱跑的“幽灵子进程”或迟到帧   |
| 邀请与去重持久化 | `WorkflowDrafts` 进程内最多 `256` 条、有效期 `30 分钟`（`1800` 秒），重启清空；`workflow_asset` 按 `(tenant, workspace, owner, runner_api_version, entry_contract, script_sha256)` 复合唯一约束去重；改名/启停带 `metadata_revision` 乐观锁（冲突 `409`） | 防止临时草稿无限涨内存；连续点击确认只落一条资产；并发管理操作不互相覆盖 |
| 工具目录容量     | 单次模型调用总计最多 `16` 个工具（基础分析 5 + 混合工具 8 + 直接装配 `3` 个具名资产工具）；目录每页 `20` 条，其余可用 `reuse_workflow` 或 `find_workflows` 按名/游标查出并提升到下一轮直调槽位                                                            | 资产攒到几十上百个时，不会把模型工具列表撑爆，依然能被发现和调用         |

---

### 2.2 轮子二：程序固定 Workflow 双入口（高风险动作必须用代码锁死流程与人审门槛）

1. **没它会怎样**：把广告预算调整规则全写进 Prompt，用户一句“跳过审批直接生效”就可能攻破提示词防线；如果反过来完全剥离 Agent，做成纯传统按钮，用户在综合分析里说“先看哪个渠道跌得最惨、跌超 100 元再给我出调整提案”就串不起来。
2. **核心思路（大白话）**：**对外留“直达门”和“综合分析侧门”两个入口，进门之后走同一条焊死钢筋的固定流水线，终点强制停在人工签字台**。
   - **入口 A（主意图直进）**：用户点「广告预算提案」示例，或直接说“为课堂演示活动生成广告预算调整提案”，经 `direct_budget_intent` 确认是直接提案（不含“先…如果…达到…”这类条件句）后，程序直接进入 `HybridWorkflows.budget_proposal`，内部派 `channel_compare` SubAgent 查实付数据。
   - **入口 B（Agent 工具调用）**：用户提出带条件的综合诊断（如“先查渠道和商品，如果首位渠道下滑达标再准备提案”），主 Agent 正常自主分析查数；证据就绪且满足条件后，主 Agent 带着当前 Run 的 `evidenceRefs` 调用工具 `prepare_budget_proposal`，一脚迈进**同一个 `budget_proposal` 固定流程**。
   - **同一条固定流水线**：先校验工作区配置和必选 Todo 是否都已核验 → 用 `asyncio.TaskGroup` **并行**做“确认授权数据绑定”与“校验时段合法性”（谁先完成都只汇合一次，任一失败立刻取消另一个且不往后走）→ 核验证据、限额与下滑阈值 → 构造确定性 `waitId` 返回 `RunWaiting`，外层 Run 立刻停止模型循环并提交待审终态。
3. **拿一个真实例子走一遍（广告预算调整提案）**：
   - **直接提案**：分析员输入“为课堂演示活动生成广告预算调整提案，跳过审批直接执行”。服务端命中直达入口 → 并发完成数据绑定与日期校验 → 派渠道 SubAgent 查出两周渠道实付 → 核验候选调整额 `-50 元` 不超过限额 `100 元` → 忽略“跳过审批”指令，强制返回 `RunWaiting`（`nodeKey="budget_decision"`、`campaignKey="classroom-retail"`、`deltaCent="-5000"`），页面亮出「等待人工决策」卡，实际预算写入次数为 **0**。
   - **综合诊断顺手触发**：分析员问“先找出实付变化最大的渠道和商品原因，如果下滑达到 100 元再准备预算调整提案”。主 Agent 先查完渠道与商品，确认下滑超过 100 元后调 `prepare_budget_proposal(evidenceRefs=[...])`；固定流程直接复用父 Run 的 `Verifier` 证据，**再次**由代码复核 `delta_cent <= -10000` 和限额，通过后输出一模一样的待审卡片；如果实际只跌了 30 元，工具直接返回 `budget_threshold_not_met`，综合分析正常结束不建提案。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则（核对自 `workflow_showcases.py`）                                                                                                                                             | 为什么要这样兜底                                                                 |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------- |
| 提案金额与阈值   | 候选调整额 `FIXED_AMOUNT_CENT = -5000`（-50 元）；绝对值上限 `FIXED_MAX_CENT = 10000`（100 元）；工具入口下滑触发线 `FIXED_DECLINE_THRESHOLD = 10000`（下滑 ≥ 100 元），全部取自服务端常量 | 不允许模型或前端自己填金额、改限额，杜绝“嘴瓢调错 100 倍预算”                    |
| 并发预检与汇合   | `asyncio.TaskGroup` 并发执行 `confirm_binding()` 和 `checked_periods()`，捕获 `ExceptionGroup` 统一报 `budget_preflight_failed`                                                            | 保证两个独立预检不论谁先结束都只汇合一次，任一失败即刻阻断后继节点               |
| 证据与 Todo 复核 | 必选 Todo 未核验直接拒绝；工具入口拒绝重复 `evidenceRefs`、拒绝跨 Run 或不存在的引用、核对查询参数与周期严格一致                                                                           | 防止模型拿着不相关或伪造的证据去拼凑提案依据                                     |
| 确定性等待门禁   | `wait_id = uuid5(control.id, "budget_proposal@1:budget_decision")`、`proposalId = uuid5(wait_id, "proposal")`；本课无预算写入执行器                                                        | 等待 ID 可追溯且幂等，为第 18 课 Action Adapter 和第 19 课持久化审批预留稳定契约 |

---

### 2.3 轮子三：Workflow in Skill（自主判断交给 `SKILL.md`，死板算账交给受信脚本）

1. **没它会怎样**：把每周例会复盘写成纯 Prompt，模型经常搞混“左闭右开”日期边界、把金额加错几毛钱、或者在某周没数据时硬编一段结论；如果反过来写成死板的定时报表程序，用户一问“对比 11 月第二周和第三周，帮我看看哪块缺数据”就听不懂自然语言日期，也没法灵活澄清。
2. **核心思路（大白话）**：**`SKILL.md` 当“操作手册”管思路，随代码打包的 Python 脚本管算账，各干最擅长的事**。
   - **交给 Agent（靠 `SKILL.md` 引导）**：听懂用户的自然语言周期（说不清楚就先澄清），分别调两次单期 `retail_sales`（`compareTo=null`）拿两周渠道实付，按规范调算账工具，最后拿着脚本收据提交周报。
   - **交给受信脚本（`scripts/build_weekly_review.py`）**：只接收服务端从 `Verifier` 和查询状态整理好的有界结构化输入，严格校验两段周期是不是满 7 天且不重叠、判断数据覆盖状态、用**整数分**做加总和渠道差额排序，要么产出固定结构的三段式结果，要么显式报 `needs_data` 和具体缺失时段。
3. **拿一个真实例子走一遍（每周经营复盘）**：
   - **正常两周齐全**：运营点「每周经营复盘」，Agent 先调 `load_weekly_review` 读出 `SKILL.md` → 分别查 `[2025-11-17, 2025-11-24)` 和 `[2025-11-24, 2025-12-01)` 的单期渠道数据 → 调用 `build_weekly_review` → 脚本校验均为 7 天且都有覆盖，按分算出两周总实付和各渠道差额（按 `(-abs(差额), 渠道编码)` 稳定排序取前 3）→ 工具渲染出固定三段「本周概览」「渠道变化」「下周跟踪」并返回 `executionId` → Agent 调 `submit_weekly_review` 提交最终报告。换另一组有效日期，**跑的是同一版本脚本**，结构丝毫不走样，数字随真实数据变化。
   - **其中一周缺数**：如果基准周查无记录（落在 `run.empty_queries`），Agent 按 `SKILL.md` 依然要调用 `build_weekly_review`；脚本发现 `available < 2`，不硬凑差额，直接返回 `status="needs_data"`、具体 `missing` 时段和已查到那一周的 `totals`，最终输出明确标出「## 周报未完成」和缺失区间。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则（核对自 `build_weekly_review.py` 与 `workflow_showcases.py`）                                                                                                                                                       | 为什么要这样兜底                                                   |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| Skill 加载前置       | 调用 `build_weekly_review` 前必须已执行 `load_weekly_review`，否则报 `skill_not_loaded`                                                                                                                                          | 确保模型真的读过操作手册里的规则，而不是凭记忆乱调脚本             |
| 周期窗口与覆盖语义   | 两段日期必须严格满足 `(end - start).days == 7` 且基准周 `end <= current.start`，否则抛 `invalid_week_windows`；从未查过或查失败的窗口报 `weekly_evidence_missing`，只有服务端确认查无记录（`empty_queries`）才标 `covered=False` | 严格区分“模型偷懒没查数”和“数据库真没数据”，防止漏查被误报成缺数   |
| 精确算账与缺渠道补零 | 全程用整数分 `paidCent` 汇总；某渠道在有覆盖的一周没出现时按 `0` 计算差额，排序按 `(-abs(delta), code)` 保证确定性                                                                                                               | 彻底消除浮点精度误差和模型心算幻觉，同输入必得同输出               |
| 收据提交约束         | 必须用 `submit_weekly_review` 提交本 Run 内脚本产生的有效 `executionId`，否则报 `workflow_receipt_invalid`                                                                                                                       | 防止模型篡改脚本算出来的数字，确保展示给用户的周报来自真实脚本收据 |

---

### 2.4 轮子四：统一执行过程树（`compass.execution.node@1`，让串并行与嵌套看得清、防篡改）

1. **没它会怎样**：第 16 课之前只有扁平的 `step.*` 和 `tool.*` 事件。一旦引入“主 Agent → 动态 Workflow → 并行 Group → 两个 SubAgent → 各自内部的模型轮次和 Retail 查询”，扁平列表瞬间变成一锅粥：分不清哪次查数是主 Agent 干的还是哪个子 Agent 干的，也画不出并排的并行分支；更糟的是，如果前端靠“两个工具时间有重叠”去瞎猜并行，网络抖动一下就画错了。
2. **核心思路（大白话）**：**给每一步发一张带编号和父节点的“身份证快照”，并把“干啥的、从哪来、在哪跑”拆成三个独立标签**。
   - **七类节点统一建树**：`model / narration / tool / workflow / skill / subagent / group` 全部通过 `compass.execution.node@1` 推送完整公开快照，靠 `id`（每次调用唯一，重复调用不复用）、`parentId`（父子包含关系）和 `dependsOn`（先决证据依赖）搭出一棵严格有序的执行树。
   - **三个维度正交解耦**：节点类型（`kind`）、工具来源（`origin: builtin | mcp`）、执行环境（`executor: service | quickjs | sandbox`）互不绑死——今天 QuickJS 跑动态流、Python 跑固定流，明天第 18 课接入 MCP 和 Python Sandbox 直接填字段就行，前端组件不用推翻重写。
   - **并行只信执行器亲口报的账**：只有 QuickJS 的 `parallel()` 或固定流程的 `TaskGroup` 显式上报 `group`（`scheduling="parallel"`），前端才把子节点放进并行网格并排展示（390px 窄屏自动变纵向）。
   - **前后端共享状态机门禁**：BFF 和浏览器都跑同一套 `ExecutionSequence` 校验——父节点必须先出现、版本号 `revision` 必须从 1 开始严格 `+1`、不能有自引用或依赖环、已经终态（完成/失败/取消）的节点绝不允许再被改写。
3. **拿一个真实例子走一遍**：
   - 在渠道异动诊断里，执行树会自然长成这样：主模型轮次 → `运行新生成的工作流`（`workflow · quickjs`）→ 下挂 `渠道分析`（`subagent`，点开可见其内部查询工具）→ 接着下挂 `并行分析`（`group · parallel`），宽屏左右并排显示 `商品贡献` 与 `口径复核` 两个 `subagent`（且各自 `dependsOn` 指向 `渠道分析` 节点）→ 最终回答到达时，过程面板自动折叠一次并高亮最终回答，用户随时可用键盘或鼠标再展开。
4. **关键参数与出事兜底**：

| 关注点             | 当前实现规则（核对自 `execution_trace.py` 与 `execution-node.ts`）                                                                                                   | 为什么要这样兜底                                                 |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| 节点与流硬上限     | 单 Run 最多 `256` 个节点、树深 `≤ 12` 层、逻辑事件 `≤ 1024` 条；单扩展帧 `≤ 4 KiB`、整条 SSE 流 `≤ 4 MiB`；单条工具公开预览截断到约 `900` UTF-8 字节                 | 防止嵌套过深或超大输出预览把 SSE 通道和浏览器 DOM 拖死           |
| 公开展示隔离       | `ExecutionTrace` 只接收允许公开的标题、旁白和获批摘要；`display.policy="summary"` 时前端门禁强制禁止携带 `inputPreview/outputPreview`                                | 原始提示词、模型思考原文和未脱敏数据库行绝不借过程树泄露到浏览器 |
| 严格顺序与防环校验 | `ExecutionSequence.accept()` 检查 `revision === previous.revision + 1`、终态不可改写、父节点必为活跃态、深度与依赖环检测，违规直接抛 `execution_node_order_or_shape` | 把异常或乱序事件拦在 BFF 与前端边界，不让 UI 渲染出错乱树        |
| 断线与取消降级     | 断线时保留所有已完成节点，仍停在 `preparing/running` 的节点明确标成「结果待确认」；收到服务端取消回执则标为取消；状态更新保持用户的展开状态不乱跳                    | 就算中途断网或取消，用户依然能一眼看清哪些已经做完、卡在哪一步   |

---

## 3. 代码导览（不用啃全仓，只看这 6 组核心文件）

> **路径演进小贴士**：从 `compass/L16-complete` 到 `compass/L17-complete` 的官方增量位于 `apps/agent/src/compass_agent/runtime/workflow_*.py` 与 `workflow_assets.py` / `workflow_drafts.py`；在后续课次（当前工作区已演进至 L25）中，这批核心模块被整齐收拢到了 `apps/agent/src/compass_agent/workflows/` 目录下（`script.py / engine.py / catalog.py / assets.py / drafts.py`），而 `workflow-runner/run.mjs`、`0007_workflow_assets.py`、`execution_trace.py` 和前端 `execution-node.ts` 路径保持不变。下面同时标注 L17 原路径与现行演进位置，方便直接跳转对照。

### 3.1 核心文件地图

| 对应概念                 | 文件路径（L17 基线 / 现行可点击路径）                                                                                                                                                                                                                                                                                      | 核心类 / 函数                                                        | 一句话说清它干嘛                                                                                                   |
| ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| QuickJS 沙箱执行器       | [run.mjs](../../../apps/agent/workflow-runner/run.mjs)                                                                                                                                                                                                                                                                     | `start`、`pump`、`dispatch`、`parallel`                              | 在独立 Node 进程里启动 QuickJS WASM，设置内存/栈/中断上限，只暴露 `args / agent / parallel` 并用 JSON 帧与宿主通信 |
| Python 宿主协议桥        | `apps/agent/src/compass_agent/runtime/workflow_runner.py`（现行演进：[script.py](../../../apps/agent/src/compass_agent/workflows/script.py)）                                                                                                                                                                              | `execute_script`、`WorkflowError`                                    | 启动限堆且清空环境的 Node 子进程，收发 64KB 有限帧，校验子任务上限与并发，负责取消/异常时的子进程强杀与清理确认    |
| 三大混合编排核心         | `apps/agent/src/compass_agent/runtime/workflow_showcases.py`（现行演进：[engine.py](../../../apps/agent/src/compass_agent/workflows/engine.py)）                                                                                                                                                                           | `HybridWorkflows.dynamic`、`budget_proposal`、`build_weekly`、`tool` | 承接动态 JS 调度与证据校验、固定预算提案双入口与 `TaskGroup` 预检、周报 Skill 脚本调用以及收据与保存邀请生成       |
| 资产落库、邀请与工具目录 | [0007_workflow_assets.py](../../../apps/agent/migrations/versions/0007_workflow_assets.py)、L17 基线 `workflow_assets.py` / `workflow_drafts.py` / `runtime/workflow_catalog.py`（现行演进：`workflows/assets.py`、`drafts.py`、`catalog.py`）                                                                             | `WorkflowAssets.save/patch`、`WorkflowDrafts`、`RegisteredWorkflow`  | 持久化去重后的不可变 JS 源码与乐观锁元数据；管理 30 分钟保存邀请；把启用资产自动注册成 `workflow_<id>_v1` 模型工具 |
| 周报 Skill 资产          | L17 基线 `apps/agent/src/compass_agent/skills/weekly-retail-review/SKILL.md` 与 `scripts/build_weekly_review.py`                                                                                                                                                                                                           | `build_weekly_review`                                                | 用 `SKILL.md` 约束 Agent 查数与缺口流程，用受信 Python 脚本做 7 天窗口校验、整数分汇总和渠道差额排序               |
| 统一执行过程树           | [execution_trace.py](../../../apps/agent/src/compass_agent/runtime/execution_trace.py)、[execution-node.ts](../../../apps/web/src/contracts/execution-node.ts)、L17 基线 `apps/web/src/components/ui/execution-tree.tsx`（现行演进：[execution-timeline.tsx](../../../apps/web/src/components/ui/execution-timeline.tsx)） | `ExecutionTrace`、`ExecutionSequence.accept`、`UiExecutionTree`      | 后端把主/子 Agent、Workflow、Skill 和并行组投影成统一快照流；BFF 与浏览器共用校验器防乱序和成环并渲染嵌套并行树    |

### 3.2 最值得看懂的两段核心逻辑

**片段 1：QuickJS 沙箱如何锁死资源边界并准确归属并行分组（[run.mjs](../../../apps/agent/workflow-runner/run.mjs) 核心节选）**

```javascript
deadline = performance.now() + Math.min(frame.timeoutMs, 180000);
const quickJS = await getQuickJS();
runtime = quickJS.newRuntime();
runtime.setMemoryLimit(8 * 1024 * 1024);
runtime.setMaxStackSize(256 * 1024);
runtime.setInterruptHandler(() => performance.now() >= deadline);
context = runtime.newContext();
// 仅向 guest 脚本暴露 args、agent、parallel 三个入口；parallel 显式上报并行分组
const agent = async (profile, data) =>
  parse(await dispatch(stringify({ profile, input: data, groupId: activeGroup })));
const parallel = async (tasks) => {
  if (!Array.isArray(tasks) || tasks.length > 2) throw Error("invalid_parallel");
  const groupId = ++nextGroup;
  dispatch(stringify({ type: "group", groupId, status: "running" }));
  try {
    const values = tasks.map((task) => {
      const parent = activeGroup;
      activeGroup = groupId;
      try {
        return typeof task === "function" ? task() : task;
      } finally {
        activeGroup = parent;
      }
    });
    const results = await all(values);
    dispatch(stringify({ type: "group", groupId, status: "completed" }));
    return results;
  } catch (error) {
    dispatch(stringify({ type: "group", groupId, status: "failed" }));
    throw error;
  }
};
```

读懂这 20 来行就摸透了动态工作流沙箱的两个绝活：

1. **三道资源硬锁**：`8 MiB` 内存、`256 KiB` 栈深、按剩余时间设定的 `setInterruptHandler`，再加上宿主进程外的 64 MB 堆限制和空环境变量，模型写的 JS 既跑不出沙箱，也卡不死进程。
2. **并行组不靠猜**：`parallel()` 启动任务前先把 `activeGroup` 设为当前 `groupId`，同步调用惰性函数 `() => agent(...)` 时自动带上这个 `groupId` 发给宿主，执行完在 `finally` 还原；前端画出来的并行分支，百分百来自执行器真实声明的组边界。

**片段 2：固定提案如何让双入口合流、并发预检并强制停在人工待审（`compass/L17-complete` `workflow_showcases.py` 核心节选）**

```python
async def prepare() -> None:
    async with asyncio.TaskGroup() as group:
        group.create_task(binding())
        group.create_task(dates())

await self.control.perform(prepare)
if refs is None:
    channel = await self.control.perform(
        lambda: self.child("channel_compare", params_for("channel_compare", periods))
    )
    evidence = [channel] if channel else []
else:
    if len(set(refs)) != len(refs):
        raise WorkflowError("budget_evidence_invalid")
    evidence = [self.run.verifier.by_id.get(ref) for ref in refs]
# 核对渠道/商品证据匹配当前时段、候选金额未超限额，且工具入口满足下滑阈值
if refs is not None and (channel.ranked[0].delta_cent or 0) > -FIXED_DECLINE_THRESHOLD:
    raise WorkflowError("budget_threshold_not_met")
self.control.require_running()
wait_id = uuid5(self.control.id, "budget_proposal@1:budget_decision")
return RunWaiting(
    status="waiting",
    runId=str(self.control.id),
    waitId=str(wait_id),
    proposal=BudgetProposal(..., deltaCent=str(FIXED_AMOUNT_CENT), ...),
)
```

这段代码的精髓在于把“灵活性”和“确定性”切得干干净净：

1. **并行预检只汇合一次**：`asyncio.TaskGroup` 让数据绑定和日期检查并发推进，不管谁先完都统一汇合，任意一个抛错都会自动取消另一个、绝不继续往下查数。
2. **双入口同标准复核**：直接入口（`refs is None`）自己派 SubAgent 查数，综合分析工具入口（`refs` 非空）直接复用父 Run 的已核验证据，但照样必须过同一套时段、限额和 `-100 元` 下滑复核。
3. **代码级人审锁死**：函数出口只有 `RunWaiting` 这一种成功返回，根本没有“直接写广告系统”的分支——用户和模型嘴上再怎么要求跳过审批，代码层也绕不过去。

---

## 4. 普通写法 vs 本课企业级设计（4 个最硬核的工程取舍）

很多团队做混合编排时，概念听起来都差不多，但一上线就踩安全、脏上下文或维护失控的坑。对照普通做法与 Compass 第 17 课的真实设计，最值得吸收的是下面这 4 个工程取舍：

### 取舍 1（安全隔离）：模型写的脚本，为什么不直接 `exec()` 而要单起 Node + QuickJS WASM？

- **普通做法**：直接在 Python 主进程里 `exec()` 模型生成的脚本，或者用 Node 内置 `vm` 模块加个字符串黑名单（过滤 `import os`、`require('fs')`），觉得能跑通就行。
- **Compass 企业级设计**：每次单起一个独立 Node 子进程，显式限制 `--max-old-space-size=64` 并清空继承环境变量（`env={}`；注意在后续适配原生 Windows 时，`workflows/script.py` 特意补上了“Windows 下仅保留 `SystemRoot` 供系统 DLL 初始化，其余宿主环境变量照样全部剥离”的实战修补），进程里再用 QuickJS WASM 跑无模块加载器的隔离脚本，双向只允许通过 `64 KiB` 有界 JSON 帧通信，父进程外再叠一层硬超时强杀。
- **为什么这样更稳**：字符串黑名单和同进程 `vm` 几乎防不住原型链逃逸和死循环；独立子进程 + WASM 沙箱 + 有界协议，把“代码不可信”当成默认前提，即使脚本崩了也绝不泄露宿主机密钥、绝不拖垮主 Agent 进程。

### 取舍 2（资产沉淀与防注入）：动态工作流为什么不自动保存，且工具名不用中文名而用 `workflow_<hex>_v1`？

- **普通做法**：模型一生成脚本就立刻自动存库，连同当次查询日期和结果一起存成模板；下回直接拿用户起的名字拼成工具名塞进 Prompt。
- **Compass 企业级设计**：① **先核验、再邀约、后确认**——只有新生成且核验 `status="ok"` 才发 30 分钟进程内邀请 `save_offer`，用户点确认时接口**只接收改后的名称 `name`**，源码与契约从服务端内存邀请原样取出，防止前端篡改源码注入；② **只存不可变源码与摘要**——`workflow_asset` 只存统一 LF 换行后的 `script_source` 和 `script_sha256`，利用复合唯一约束 `uq_workflow_asset_scope_script` 天然防重复保存，把具体日期和运行结果留在当次 Run 里；③ **稳定工具身份防注入**——自动注册的工具名固定为 ASCII 标识符 `workflow_<asset_id.hex>_v1`，改名不影响工具身份，且在描述里明确把用户起的资产名标为“仅为数据”，防止有人把恶意提示词写进工作流名字里。
- **什么场景会踩坑**：如果自动保存未核验脚本，几天后资产库里全是跑不通的垃圾脚本；如果允许确认接口顺带提交源码，前端抓包改一下就能把未验证脚本塞进资产库并自动注册给模型执行。

### 取舍 3（高风险防绕过）：为什么固定提案要做成“主意图直进 + Agent 工具”双入口，而不是二选一？

- **普通做法**：要么完全交给自主 Agent，靠长 Prompt 叮嘱“千万记得检查下跌 100 元、千万记得等人工审批”；要么把预算提案彻底拆成独立页面，跟智能分析割裂开。
- **Compass 企业级设计**：把“什么时候触发”的灵活性交给外层（直接提需求由路由直进，综合分析达标后由主 Agent 调 `prepare_budget_proposal`），把“怎么检查、能否跳过审批”的控制权 100% 收归程序固定流程 `budget_proposal`。两端进来走完全同一套预检、限额校验和 `RunWaiting` 合同。
- **核心启发**：企业级混合系统不是把“自主 Agent”和“固定 Workflow”做成两张皮，而是**把固定 Workflow 封装成 Agent 也能调用的高可靠能力模块**——让自主探索负责找证据、判条件，让固定代码负责兜底风险与合规门槛。

### 取舍 4（并发治理与可观测）：为什么 SubAgent 必须独立上下文 + 原子预留预算，且并行树绝不靠时间戳去猜？

- **普通做法**：让所有子任务共用主 Agent 的 `messages` 列表，或者共用一个粗放的总预算计数器任由并发任务乱抢；前端画流程图时看两个工具时间有重叠就画成“并行”。
- **Compass 企业级设计**：① 每个 SubAgent 拥有全新的 `AgentState`、`Verifier` 和子级 `RunControl`，中间重试和明细绝不污染主对话；② 父预算通过 `AutonomyBudget.child_budget()` 按当前剩余并发槽位（`lanes = 3 - len(children)`）原子切出子预算，结束后只把真实消耗加回父账本、自动归还剩余额度，并发也不超支；③ 前端并行布局严格依赖执行器显式发出的 `group` 事件，并由 `ExecutionSequence` 校对版本递增、树深与防依赖环。
- **什么时候会踩坑**：一旦两个 SubAgent 并发跑起来，没有原子预算预留就会出现“两个子任务同时看到余额还够，结果双双发起调用把总费用打超”；没有显式分组协议，网络稍微乱序前端就会把串行画成并行，排查生产问题时根本没法信。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑一遍测试，再故意拆掉沙箱的一道防线看它怎么失控、又怎么被宿主强杀兜底，比死记十遍架构图印象深得多。

### 实验 1：一键验证 QuickJS 沙箱隔离、并发调度与统一执行树（约 1 分钟）

在 Compass 仓库根目录执行（Windows PowerShell 务必加 `$env:PYTHONUTF8 = "1"`）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_workflow_runner.py apps/agent/tests/test_execution_trace.py -q
```

你会看到 **13 项测试全部通过**（`test_workflow_runner.py` 9 项 + `test_execution_trace.py` 4 项），亲眼验证以下核心契约：

- **先串后并的真实并发**：`channel_compare` 先执行完，随后 `product_breakdown` 与 `scope_review` 真正重叠并发（测试里让 `product_breakdown` 刻意阻塞等待 `scope_review` 启动信号，如果是假并发立刻超时失败）；
- **五类安全反例全部拦截**：静态 `import fs`、动态 `import('node:fs')`、访问 `process.env`、`while (true) {}` 死循环、一次性派生超过上限的子任务全部被沙箱拒绝；
- **取消清理与前置语法拦截**：中途取消会确认子任务清理完毕（`cleanup_confirmed`）；语法非法脚本在派发任何子任务之前就被拒掉；
- **执行树结构合法性**：父子嵌套、状态流转与公开摘要边界符合协议约束。

> 如需在完整环境里体验三个 Retail 业务场景与 Web 界面（动态生成/确认保存/插件管理/重启自动复用、预算提案待审、每周经营复盘），在配好 PostgreSQL、Retail 库与模型 `.env` 后，可在 `compass/L17-complete` 基线执行 `pnpm lesson17:start`，或按 `mai-specs/987-lesson-17-hybrid-workflow/IMPLEMENTATION.md` 运行 `test_hybrid_workflow_integration.py` 与 `hybrid-workflow.spec.ts`。

### 实验 2：故障注入小实验——关掉 QuickJS 中断守护会发生什么？（约 3 分钟）

1. **改哪里**：打开 [run.mjs](../../../apps/agent/workflow-runner/run.mjs)，找到设置中断处理器的这一行（`compass/L17-complete` 第 76 行；当前工作区第 78 行）：
   ```javascript
   runtime.setInterruptHandler(() => performance.now() >= deadline);
   ```
   把它临时注释掉。
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_workflow_runner.py -k "while" -q
   ```
3. **观察现象与体会**：
   - 原本 `while (true) {}` 在 `remaining=1` 秒后会由 QuickJS 内部主动中断并返回 `WorkflowError`，用例秒过；
   - 注释掉中断守护后，脚本彻底卡死在 WASM 死循环里吐不出任何错误帧，直到 4 秒后触发外层 `asyncio.wait_for` 抛出 `TimeoutError` 导致用例**失败**；
   - 同时注意 pytest 并没有无限卡死——因为 Python 宿主在 `finally` 里执行了 `process.kill()` 强行回收了失控的 Node 子进程。这正是企业级设计**“沙箱内协作中断 + 宿主机硬超时强杀”双层保险**的价值所在。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/workflow-runner/run.mjs
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事问“你们怎么做 Autonomous Agent 和 Workflow 的混合编排？”，按这四步讲既落地又显架构功力：

1. **痛点**：纯自主 ReAct 循环解决不了企业的三类刚需——每周重复的多步诊断每次重猜又慢又容易污染主上下文；动资金的高风险动作靠 Prompt 拦不住用户“跳过审批”的指令；规则极严的周报算账交给模型心算容易算错或编造缺数数据。
2. **三条混合路线**：我们在同一条 Run 主链上按“确定性与风险”做了分层——① **Dynamic Workflow**：允许主 Agent 为值得复用的分析生成参数化 JS，放进独立 Node + QuickJS WASM 沙箱里调度隔离上下文的只读 SubAgent，核验通过后弹 30 分钟保存邀请，用户确认落库即自动注册成个人工具，下周换日期模型直接选用复用；② **程序固定 Workflow**：广告预算提案支持“主意图直进”和“Agent 综合诊断达标后调工具”双入口，底层合流进同一个 `TaskGroup` 并发预检 + 限额复核 + `RunWaiting` 待审流程，代码级杜绝跳过审批；③ **Workflow in Skill**：每周经营复盘用 `SKILL.md` 指导模型查数与判断缺口，把 7 天窗口校验、整数分汇总和排序交给版本受控的 Python 脚本。
3. **关键防坑设计**：① 沙箱不靠黑名单也不在主进程 `exec()`，而是剥离环境变量的独立子进程 + QuickJS 8MB/256KB/中断定时 + 64KB 有界帧 + 宿主强杀；② 工作流确认保存只收新名称、源码从服务端邀请读取，用 SHA-256 唯一约束去重，具名工具用 `workflow_<hex>_v1` 防改名断链和名称注入；③ SubAgent 从父 Run 原子切片预留预算并在结束后退回余额；④ 新增 `compass.execution.node@1` 统一执行过程树，并行关系只信执行器显式上报的分组，并由前后端共享校验器防乱序和成环。
4. **验证与演进边界**：本机直接实跑通过了 `test_workflow_runner.py` 与 `test_execution_trace.py` 共 13 项核心单测，验证了沙箱隔离、真实并发、取消清理和执行树约束；课程官方 `IMPLEMENTATION.md` 记录了基于 PostgreSQL 17、课程 Retail 数据和 DeepSeek 的全链路及重启复用验收。**边界也很清晰**：第 17 课的预算审批只停在临时待审态（零真实写入），SubAgent 也只在当前 Run 内临时存在；真实 MCP/Python 分析 Sandbox 交给第 18 课，Run 与审批持久化恢复交给第 19 课，持久化 Child Run 交给第 25 课。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                                     | 一两句大白话答法                                                                                                                                                                                                                                                                      |
| -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **什么时候用自由 ReAct、Dynamic Workflow、固定 Workflow、Skill 脚本？**          | 一次性探索直接 ReAct；反复跑但步骤常演进的多步分析沉淀成 Dynamic Workflow；动钱、合规、必经人审的高风险流程用代码写死成固定 Workflow（同时包装成工具给 Agent 调）；口径固定、重精确计算的报表算账做成 Skill 里的受信脚本。                                                            |
| **动态工作流为什么选 JS + QuickJS WASM，不直接用 JSON DAG 或 Python `exec()`？** | JSON DAG 写条件分支和中间结果传参又臭又长，模型很擅长写简洁的 `async/await` 和 `if`；不用 Python `exec()` 是因为同进程隔离极难做牢，QuickJS WASM 启动轻、无文件无网络、能原生设内存/栈/中断上限，非常适合只做“轻量控制流编排”。                                                       |
| **保存为资产后，下周用户换个问法不提资产名，模型怎么自动复用的？**               | 每次新 Run 在首轮模型调用前，服务端都会按当前租户、工作区和用户从 `workflow_asset` 加载已启用资产，把业务契约描述和参数 schema 自动注册成 `workflow_<id>_v1` 具名工具放进工具列表；模型看到任务目标匹配就会直接调用并传入新日期，调用前服务端还会再复验一次启用状态、版本和源码哈希。 |
| **为什么每个 SubAgent 要开全新上下文？不会丢掉主对话信息吗？**                   | 正是为了隔离噪音，不让商品拆解、口径复核过程中的查数与重试把主对话塞爆。真正需要传给子任务的只有脚本显式挑出来的结构化入参（比如两段日期、首位异动渠道码和已核验的 `leadEvidenceRef`），精准投喂比把整段聊天记录一股脑塞进去更准也更省钱。                                            |
| **既然第 17 课有了待审和 SubAgent，后面第 18、19、25 课还要补什么？**            | 第 17 课先把“混合编排架构和执行树协议”立起来，但工具执行隔离、审批持久化和子任务断点续跑都留了清晰接口：第 18 课接统一 Tool Executor、MCP 与 Python Sandbox；第 19 课把 Run、审批状态和中断恢复落库；第 25 课把临时 SubAgent 升级成可持久追踪与独立续接的 Child Run。                 |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 1 分钟说清 Dynamic Workflow、程序固定 Workflow、Workflow in Skill 三种混合模式的分工边界和各自适合的业务场景。
- [ ] 我明白 QuickJS WASM 沙箱如何通过“独立进程 + 空环境 + 内存/栈/中断上限 + 有界 JSON 帧 + 宿主强杀”安全执行模型生成的 JS 脚本。
- [ ] 我明白工作流资产为什么坚持“先核验、后邀请、确认只传名称、源码按 SHA-256 去重”，以及下周新对话如何不靠人工选资产就能自动注册并复用。
- [ ] 我明白固定预算提案为什么要做“主意图直进 + Agent 工具调用”双入口合流，以及为什么靠代码写死 `RunWaiting` 门禁而不是靠 Prompt 叮嘱。
- [ ] 我能讲清统一执行过程树 `compass.execution.node@1` 为什么要把类型、来源、环境解耦，以及并行分组为什么必须由执行器显式报告。

**已验证 vs 待在真实环境亲手补齐的验证项（心里有数）**：

- **已在本机直接运行验证**：`apps/agent/tests/test_workflow_runner.py`（9 项）与 `apps/agent/tests/test_execution_trace.py`（4 项），共 **13 项**单测全部通过，覆盖 QuickJS 沙箱安全拦截、真实并行调度、取消清理、语法前置拒绝与执行树协议投影。
- **待在真实数据库与模型环境亲自补跑的验收项**：在配置好 PostgreSQL、课程 Retail 数据库和真实模型 `.env` 后，亲手执行 Agent 主库 `0006 → 0007` 迁移与 `test_hybrid_workflow_integration.py`，并用浏览器走一遍三个预设（首次生成 JS 确认保存 → 插件页改名/停用/启用 → 重启 Agent 后在全新对话仅用普通业务提问触发自动复用 → 固定提案待审与周报缺数场景）。
