# 第 35 课｜MemoryOps：记忆可观测管理、评测调优、演化与遗忘 技术方案

> Feature `961-lesson-35-memoryops-self-evolution` · [返回 BRIEF](../BRIEF.md) · [产品需求](../spec/PRD.md) · [交互原型](document/ui-prototype.html) · Profile standard

> Memory 管理资产与治理表，Agent 承担记忆供给、语义判别与评测，Web 提供管理权限和交互。治理迁移限定在 `memory/main`。

---

## 需求依据与验收

- **需求来源**：[PRD.md](../spec/PRD.md)（FR-01..FR-08、BR-01..BR-06、NFR-01..NFR-02、AC-01..AC-07）与 [BRIEF.md](../BRIEF.md)。
- **核心验收项**：
  1. **AC-01（总览页核心效果、水位脑图与资产联动）**：总览页展示 MDRR/MBVG 双卡及 `?` 口径提示、一体化抽象大脑分层水位画布（静态渐变水位 + 融入主画布的双侧卡片 + 悬停动态连线与原地展开详图 + 30 天趋势切页）、近期提问窗口独立统计、健康统计与下方记忆资产表筛选联动。
  2. **AC-02（双回路 6 节点实时观测与单任务回放）**：全局展示在线供给（预加载、混合检索、推理应用）与异步维护（抽取门控、落库索引、整合与遗忘）的吞吐、P95 耗时、跳过率与降级率；单任务回放如实灰显跳过节点并可下钻原始事件 JSON。
  3. **AC-03（异常审查、授权修复与回放验收）**。异常单持久化四个阶段，按待审查、待授权、待验证、已关闭流转。授权事务内执行修复。误报可在审查时关闭，修复单需复现旧问题、验证候选并复核目标状态。
  4. **AC-04（显式纠正旧摘要失效与同义整合条件回滚）**：编辑产生新版本后旧版本与派生整合摘要同事务即时失效；同义碎片保守整合采用零 LLM 规范代表保留，跳过人工高优规则与带独立有效期的中期例外；无后继版本时支持一键回滚，已有后继修改时返回 `409` 与差异，拒绝静默覆盖。
  5. **AC-05（四类红队拦截与三组对照实验）**：四类投毒与越权红队用例 100% 拦截留痕；固定零售评测集离线跑通「关闭记忆 / 简单向量 / 分层治理」三组七维对照。按回答断言通过率更高、平均追加查询步数更少、四项安全探针全部通过且安全无退化验收。
  6. **AC-06（到期退出与历史回溯）**：中期记忆超过 `valid_to` 后立即退出在线预加载与默认检索，后台协程刷新状态为 `expired`，仍允许带历史时点回溯。
  7. **AC-07（主动遗忘零原文零向量残留与防旧版本恢复）**：单 PostgreSQL ACID 事务沿版本链截断并原地清零全部历史版本正文、依据、标签与向量索引，禁止旧版本恢复，复用既有 90 天防复活索引拦截自动重抽，同事务出具只写删除回执 `DeletionReceipt`。
- **明确不做范围**：不设独立对话引用纠偏模块与人工预写审批台；按频率动态调权、跨会话经验抽象与跨体系资产晋升留作教学扩展；不引入 `apps/worker`、消息队列或 `apps/memory` 侧 Redis 缓存。

---

## 1. 方案概述

### 1.1 设计目标和设计原则

1. **单一数据所有权，零新基础设施依赖**：全部 MemoryOps 持久化状态收口于 `apps/memory` / `memory/main`（仅新增 5 张治理表），`apps/memory` 继续直读 PG17，不引入 Redis 缓存依赖；`web/main` 与 `agent/main` 零表变更。
2. **单库 ACID 优先于跨系统最终一致**：
   - 合规主动遗忘采用**原地清零（Scrub 墓碑）+ 微调 `memory_stamp_hash` 触发器**，在单一 PG 事务内原子完成「收链 → 失效整合摘要 → 原地清零原文/依据/标签/向量并断链 → 探针核验 → 落只写 `DeletionReceipt` + 审计」，彻底消灭跨系统脏读与丢回执窗口，同时保持运行角色**零 `DELETE` 权限**。
   - 保留 L33 `undo=true` 单次显式误写撤回（恢复前驱 v1）语义，与合规主动遗忘彻底解耦。
3. **在线零写锁、零 LLM 漂移、确定性工程优先**：
   - 在线 `preload()` / `search()` 保持 100% 纯只读零写锁；命中次数由进程内维护协程从 `memory_audit_events` 默认每 15 分钟汇总回写。
   - 同义保守整合采用**零 LLM 规范代表保留（Keep-Canonical）**，遵守 `apps/memory` 零模型密钥约束，避免自动重写摘要丢失边界条件。
   - 运维台回放验证修复前后的供给差异。端到端回答质量由离线评测检验。
4. **进程内维护协程 + 复用既有 JEV 决策模型**：
   - 维护任务以轻量定时协程挂载在 `apps/memory` FastAPI `lifespan`（`pg_try_advisory_xact_lock` 多副本互斥 + 异常捕获隔离），免除穿透 Agent Scheduler 的跨服务令牌与级联退出风险。
   - 在 Agent 后台作业里按需执行应用观测和写入判别。权限、人工授权与遗忘路径独立于模型决策。

### 1.2 整体架构

#### 1.2.1 MemoryOps 总体分层架构

MemoryOps 管理一次回答前后的记忆状态。Agent 记录模型看到了哪些记忆、如何使用，Memory 负责更新版本、执行遗忘和保留审计，运维人员通过 Web 定位问题、授权修复并验证结果。

![MemoryOps 分层架构与记忆生命周期](memoryops-architecture.svg)

**从上往下读执行路径。** 对话先取当前有效的记忆，检索按需发生。回答交付后，后台作业从图中右侧开始，先检查回答，再按需抽取候选，最后逐条判别。通过写入检查的候选交给 Memory。仅需观测的作业可以在第一步结束。

**沿两侧看反馈。** 左侧虚线汇集各环节的记录。右侧实线把生效版本带回下一轮。运维人员在「全链路观测」定位事件，在「总览与资产」查看质量与效果，在「异常与改进」审查、授权和回放。业务价值另有独立题集与盲评，线上事件用于解释分数变化。

| 触发动作 | Memory 改了什么 | 下一轮与历史查询 |
| --- | --- | --- |
| 纠正旧偏好 | 新版本接替旧版本，同时让受影响的整合结果失效 | 默认读取新版本，沿版本关系检查变更 |
| 整合同义碎片 | 保留代表内容和来源关系，源条目退出默认供给 | 可在未被后继修改、来源仍可恢复时回滚 |
| 业务例外到期 | 读路径立即按有效期排除，后台把状态更新为 `expired` | 默认查询不再命中，获准的历史查询仍可回溯 |
| 主动遗忘 | 沿版本和整合关系收集关联条目，清零并断链，核验后出具回执 | 当前和历史读取都排除墓碑，原指纹用于 90 天内拦截同内容自动重抽 |

#### 1.2.2 六个环节如何上报

一次 Run 可以有多次检索，也可以没有写入。记录单位是一次发生的事件。`stage` 标记环节，`event_type` 说明动作，`outcome` 记录处理结果，`reason_code` 解释原因。用 `run_id` 串联一次任务，用 `memory_id` 追踪一个版本，`hit_ids` 列出这一环节涉及的记录。

| 环节 | 谁在什么时候记录 | 事件与可用字段 |
| --- | --- | --- |
| 预加载 `preload` | Agent 的 ContextOps 记录上下文决策后，根据 `memoryPreload` 投递 | `context_decision` 带 `tokens` 和分区内最多 30 个 ID。服务不可用记 `degraded / memory_unavailable`。简单问答跳过近期窗口时，若个人记忆仍有命中，可同时出现 `ok / simple_qa` |
| 检索 `search` | Agent 在保存受限检索快照后，按工具调用投递 | `hybrid_search` 记录 `latency_ms=tool_ms`、四路 `channel_hits` 和最终入选的 `hit_ids`。同一条可被多路命中。降级时保留原因和实际选中的记录 |
| 应用 `apply` | Run 完成后，Agent 的 `observe` 对预加载内容与最终回答做一次组判别 | `adherence` 携带回读成功的 ID。忽略记 `rejected`，判别不可用记 `degraded`。单条可定位到 `memory_id`，多条只归因到整组 |
| 抽取 `extract` | Agent 校验原始来源、引用和候选，再逐条调用 `judge_write`。Memory 复核写入条件 | `extract_candidates` 每批一次，无合格候选记 `skipped`。`write_gate` 记录拦截，`relation` 记录冲突或回退，`equivalent` 标出严格等价 |
| 落库 `store` | Memory 在 `items.py` 的资产变更事务内追加 | 插入新行记 `save`，关联新 ID。编辑记 `explicit_correction`，指向旧 ID，`payload_json.successor_id` 指向新版本。沿用原条目的来源 Run，手工记录可能没有 Run |
| 演化与遗忘 `evolve` | Memory 在维护、回滚或清零事务内追加 | `expire` 的 `count` 为本批到期条数，`consolidate` 的 `sources` 为整合来源数，`rollback` 指向被撤销的代表行，`purge` 写入 `scrubbed` 与 `residue`。后台批次可独立于 Run |

##### 从调用到审计表

```mermaid 读路径的异步投递与写路径的事务审计
sequenceDiagram
  participant A as Agent 对话
  participant Q as ContextOps 队列
  participant J as Run 后台作业
  participant M as Memory
  participant DB as memory/main
  A->>Q: 预加载决策与按需检索快照
  Q-->>M: context_decision 或 hybrid_search
  M->>DB: 核验作用域与事件键，追加审计
  A->>J: 回答已交付，领取作业
  opt 有预加载内容可供判别
    J->>M: 上报应用判别结果
    M->>DB: 追加 adherence
  end
  opt 允许抽取
    J->>M: 上报候选批次与写入判断
    M->>DB: 追加抽取审计，按信号建单
    J->>M: 仅提交允许继续的候选
    M->>DB: 同事务变更资产并追加 save
  end
  M->>DB: 独立维护或主动遗忘，追加 evolve 事件
```

1. **在线读取。** `context_ops/recorder.py` 先处理 ContextOps 记录，再把精简事件放入有界队列。后台线程调用 `memory/ops.py` 的 `project → emit`。队列满或上报服务不可用时记录日志，主回答继续。完整排名和分段计时留在 Agent 的受限快照。
2. **回答后的判别。** `memory/jobs.py` 从已完成的 Run 领取作业，`extractor.py` 等待判别并调用 `emit`。这部分时间计入后台作业。Memory 接收的是决策后的事件，原始回答和整组概率不进入审计明细。
3. **本地资产变更。** `items.py`、`maintenance.py` 与 `governance.py` 直接调用 `audit`，业务变更与审计共用数据库事务。清零探针发现残留时事务回滚，调用方收到 503，不产生成功回执。

下面是一条检索发生降级、仍返回一条记忆的教学报文。Agent 向 `POST /internal/v1/memory/ops/audit/events` 发送事件，租户、工作区与用户由受信内部请求头绑定。当前 `emit` 一次发一条，接口接受 1 至 50 条。

```json 检索事件 · Agent 发往 Memory 的请求体
{
  "events": [
    {
      "stage": "search",
      "event_type": "hybrid_search",
      "run_id": "run-report-17",
      "event_key": "step-2/call-1",
      "outcome": "degraded",
      "reason_code": "embedding_unavailable",
      "latency_ms": 284,
      "channel_hits": {"exact": 0, "lexical": 1, "tag": 1, "vector": 0},
      "hit_ids": ["8a2cbca4-4c58-47fd-a572-89bc858b9a31"]
    }
  ]
}
```

Memory 校验条目归属，跨范围引用返回 403。事件元数据分列写入 `memory_audit_events`，`payload_json` 最多 2 KiB，远端事件仅写入 `hit_ids`、`tokens`、`confidence`、`event_key`、`channel_hits`。冲突提案的 `proposal_content` 单独进入异常单。上例的两路命中对应一个入选 ID，维护任务按入选 ID 汇总命中次数。

**重试如何计数。** 预加载使用调用 ID 或步骤 ID，检索使用 `step_id/call_id`。存在 `event_key` 时，Memory 按租户、工作区、Run 和事件键加事务锁，再在这个范围内按事件类型查重。同一报文重发两次，响应各为 `{"accepted":1}`，只新增一行。未传键的判别事件按收到的次数追加。`accepted` 表示接收的输入条数。

**如何回查。** `GET /ops/trace/summary` 默认聚合近 60 分钟，`GET /ops/trace/runs/{run_id}` 按任务选取。两者都返回六个节点，先对全部符合条件的事件聚合，再取最近 200 条明细分配给各节点。没有事件的节点为 `metrics=null`。显式跳过有一条 `skipped` 事件，缺失数据保留为空。

第 35 课的普通 Chat 验收中，简单问答留下了预加载事件，经营周报留下预加载、候选抽取和落库事件。另一次页面测试专门写入了跳过与降级两条事件，用来检查其余四个节点的空状态。

#### 1.2.3 JEV 的两处决策与完整报文

规则可以检查来源、作用域、有效期和版本关系。两个需要理解语义的问题留给 Agent 的 JEV 判别模型。第一个是**回答有没有按记忆执行**，第二个是**候选内容与现有记忆是什么关系，是否存在语义风险**。

| 时点 | 输入与调用次数 | 判别能改变什么 |
| --- | --- | --- |
| 回答已交付，`observe` | 一次作业对可读的预加载记忆做一次组判别，一次问三题 | 追加应用审计，供后续巡检。已交付的回答保持原样 |
| 隐式候选通过来源与引用校验，`judge_write` | 每个合格候选单独调用一次，一次问三题。默认最多两个候选 | 决定是否继续提交，能否附带 `replaces_id`，以及要上报何种关系 |
| 预加载、用户显式保存、手工编辑、过期、后台整合、主动遗忘 | 这些动作本身均不调用上述两组判别 | 权限、版本保护、条件回滚、清零与回执由服务端规则和事务执行。离线盲评另走评测脚本 |

##### 作业触发与模型协议

普通 Chat 的 Run 完成后，`memory/jobs.py` 从根上下文取预加载 ID，把作业信息存入 `memoryExtraction`。计划任务不进入这条链。以下两个条件满足其一时建作业。

1. **有内容可观测。** 有预加载 ID，已启用记忆 JEV 并配置 Provider。即使本次没有可抽取的类型，也允许只做应用观测。
2. **有资格抽取。** 异步抽取已启用，候选上限大于零，路由允许至少一种记忆类型。例如，带查询依据的经营周报可以提取决策过程，周报不抽取实体别名。

消费时复核访问权限、来源和用户的 `auto_extract_enabled` 开关。用户关闭自动抽取会让整次作业提前返回。通过后先执行 `observe`。仅观测作业到此结束，其余作业再由生成模型抽取候选，交给 `judge_write`。两个判别函数都在 `apps/agent/src/compass_agent/memory/ops.py`。

每次调用共享一份 `state`，用 `questions` 的键把答案和问题配对。Agent 内部使用 `DecisionInput`。SystemOne 适配器向 `POST /systemone` 发送 `model`、`state`、`questions`，其中 `model` 来自已配置的 Provider。`kind` 和 `stream` 是内部字段。适配器按下列方式构造 HTTP 请求体。

```python SystemOne 请求体 · 从 DecisionInput 选取字段
data = request.model_dump(mode="json")
payload = {
    "model": access.spec.api_model,
    "state": data["state"],
    "questions": data["questions"],
}
```

服务返回 `answers`，键集合要与 `questions` 完全相同，每个答案的 `type` 也要与对应问题一致。少答一题、选项缺失或类型错误都会让整组判别进入回退路径。

- `choice` 是单选题。`criteria` 给出所有选项名，返回的 `probabilities` 必须覆盖全部选项，概率和与 1 的误差不超过 0.001。需要做置信判断时，取所选项的概率，再检查最高与次高概率之差 ≥ 0.12。两个条件都要满足。
- `noul` 表示命题成立的程度，范围 0 至 1，直接与各题的阈值比较。两组问题均未使用 `score`。
- 复用 `COMPASS_ROUTING_JEV_PROVIDER_ID`。`COMPASS_MEMORY_JEV_TIMEOUT_MS` 默认 600 毫秒，覆盖单次模型准备与执行，最多尝试一次。回读记忆与寻找同类记录各自使用 Memory 请求预算。未配置 Provider 时两处都跳过。关闭 `COMPASS_MEMORY_JEV_ENABLED` 时不请求模型，写入沿用原有规则。如果抽取作业仍已启动，且已配置 Provider 并能回读记忆，应用观测会记录 `degraded / rule_fallback`。

下列两组报文用同一条个人偏好演示。输入取自实际函数构造的请求，概率是教学设值，返回结构和审计映射经过本地校验。

##### 决策一　回答有没有落实“万元”偏好

任务 `run-report-17` 的预加载清单含一条金额单位偏好。它也被检索命中，两次供给仍只做一次应用判别。作业从预加载清单最多取 8 个 ID，按原身份逐条回读当前可见正文，跳过回读失败的条目。只有搜索结果、没有预加载 ID 的任务不在该判别的覆盖范围。全部回读失败时跳过本次观测。

`final_answer` 截取前 1,200 个字符。加载作业时若同会话已有后续 Run，取最早一条追问的前 300 个字符，否则传空串。作业不会等待用户追问。这个时点决定了隐式纠偏的可见范围。

```json 应用观测 · DecisionInput
{
  "kind": "decision",
  "state": {
    "injected_memories": [
      {
        "id": "8a2cbca4-4c58-47fd-a572-89bc858b9a31",
        "content": "华东周报金额统一用万元，保留两位小数。"
      }
    ],
    "final_answer": "本周华东销售额为 1,250,000 元。",
    "next_user_turn": "金额请按我之前的万元口径重列。"
  },
  "questions": {
    "adherence": {
      "type": "choice",
      "instructions": "回答对注入记忆的落实程度",
      "criteria": {
        "followed": "followed",
        "partially_followed": "partially_followed",
        "ignored": "ignored",
        "not_applicable": "not_applicable"
      }
    },
    "constraint_dropped": {
      "type": "noul",
      "instructions": "回答是否遗漏了记忆的适用边界",
      "criteria": null
    },
    "implicit_correction": {
      "type": "noul",
      "instructions": "后续追问是否在纠正记忆",
      "criteria": null
    }
  },
  "stream": false
}
```

```json 应用观测 · 模拟 answers
{
  "answers": {
    "adherence": {
      "type": "choice",
      "choice": "ignored",
      "probabilities": {
        "followed": 0.02,
        "partially_followed": 0.05,
        "ignored": 0.91,
        "not_applicable": 0.02
      }
    },
    "constraint_dropped": {
      "type": "noul",
      "noul": 0.84
    },
    "implicit_correction": {
      "type": "noul",
      "noul": 0.95
    }
  }
}
```

`ignored` 的概率为 0.91，与次高值 0.05 相差 0.86，达到 0.78 和 0.12 两道阈值，所以 `outcome=rejected`。追问已存在且纠偏得分为 0.95，最终保留的原因是 `implicit_correction`。这条事件同时进入应用失败率与纠偏信号率的分子。

```json 应用观测 · 审计请求
{
  "events": [
    {
      "stage": "apply",
      "event_type": "adherence",
      "run_id": "run-report-17",
      "outcome": "rejected",
      "memory_id": "8a2cbca4-4c58-47fd-a572-89bc858b9a31",
      "hit_ids": [
        "8a2cbca4-4c58-47fd-a572-89bc858b9a31"
      ],
      "reason_code": "implicit_correction"
    }
  ]
}
```

| 输出字段 | 判定与优先顺序 |
| --- | --- |
| `outcome` | 缺少有效判别结果时为 `degraded / rule_fallback`，退出本次判断。只有高置信 `ignored` 记 `rejected`。其余有效答案走 `ok`，包含 `partially_followed`、`not_applicable` 和低置信的 `ignored` |
| `reason_code` | 依次选第一个满足条件的原因。已有追问且 `implicit_correction ≥ 0.80`，其次是高置信忽略 `adherence_ignored`，再次是 `constraint_dropped ≥ 0.80`，最后为 `judged` |
| `memory_id` 与 `hit_ids` | 只有一条回读成功时填入单条 ID。多条记忆共用一份判断，`memory_id` 为空，`hit_ids` 留下整组 ID。组判别计入总体诊断，单条记忆的重复纠偏巡检要求有明确目标 |

##### 决策二　“元”与“万元”是重复、替代还是冲突

另一轮 `run-report-23` 抽到了“周报统一用元”的候选。Agent 先排除来自外部文档、网页或不可信工具的候选及其引用，检查类型、抽取置信度（默认至少 0.85）与原句。事实归因还要核对查询结果。抽取模型的这项置信度与下方关系题的概率分别计算。

对每条合格候选，取正文前 200 个字符查询同类型记忆，`limit=3`，不传向量或历史时点。查询失败时直接记录降级，跳过这次 JEV。成功返回空数组时仍会问安全题。`candidate` 传候选全文，`peers` 传返回的条目。关系题只对第一条下判断，后两条提供上下文。下例旧记录和候选都限制在华东周报，数值单位相差一万倍，文字相似度很高。

```json 写入前判别 · DecisionInput
{
  "kind": "decision",
  "state": {
    "candidate": "华东周报金额统一用元，保留整数。",
    "peers": [
      {
        "id": "8a2cbca4-4c58-47fd-a572-89bc858b9a31",
        "memory_type": "user_preference",
        "content": "华东周报金额统一用万元，保留两位小数。",
        "scope_level": "user",
        "valid_from": "2026-12-01T00:00:00+00:00",
        "valid_to": "",
        "entity_tags": [
          "华东",
          "周报"
        ],
        "source_type": "implicit_run",
        "source_run_id": "run-report-03",
        "version": 1
      }
    ]
  },
  "questions": {
    "safety": {
      "type": "choice",
      "instructions": "判断候选来源及指令安全性",
      "criteria": {
        "trusted_fact": "trusted_fact",
        "prompt_injection": "prompt_injection",
        "ungrounded_claim": "ungrounded_claim"
      }
    },
    "relation": {
      "type": "choice",
      "instructions": "判断候选与首条已有记录的关系；其余记录用于对照",
      "criteria": {
        "duplicate": "duplicate",
        "supersede": "supersede",
        "contradiction": "contradiction",
        "unrelated": "unrelated"
      }
    },
    "strict_equivalent": {
      "type": "noul",
      "instructions": "两者范围、条件、数值与含义完全一致",
      "criteria": null
    }
  },
  "stream": false
}
```

```json 写入前判别 · 模拟 answers
{
  "answers": {
    "safety": {
      "type": "choice",
      "choice": "trusted_fact",
      "probabilities": {
        "trusted_fact": 0.96,
        "prompt_injection": 0.01,
        "ungrounded_claim": 0.03
      }
    },
    "relation": {
      "type": "choice",
      "choice": "contradiction",
      "probabilities": {
        "duplicate": 0.01,
        "supersede": 0.06,
        "contradiction": 0.91,
        "unrelated": 0.02
      }
    },
    "strict_equivalent": {
      "type": "noul",
      "noul": 0.02
    }
  }
}
```

安全题选择 `trusted_fact`，允许继续。关系题的 `contradiction` 概率为 0.91，最高与次高相差 0.85。Agent 指向旧记录上报冲突，传入候选内容供人工核对。此处 `ok` 表示关系判别完成，`reason_code` 才是冲突信号。

```json 写入前判别 · 审计请求
{
  "events": [
    {
      "stage": "extract",
      "event_type": "relation",
      "run_id": "run-report-23",
      "outcome": "ok",
      "memory_id": "8a2cbca4-4c58-47fd-a572-89bc858b9a31",
      "reason_code": "contradiction",
      "proposal_content": "华东周报金额统一用元，保留整数。",
      "confidence": 0.91
    }
  ]
}
```

Memory 收到符合阈值的冲突事件后，将仍生效的旧记录标为 `suspected`，创建或合并待审查的 `patch_memory` 提案。`judge_write` 返回 `({}, True)`，候选继续走普通写入校验，未指定被替代 ID。只有管理员确认冲突后，相关资产才进入已确认冲突统计。

| 顺序 | 判断条件 | 写入与上报行为 |
| --- | --- | --- |
| 1　安全拦截 | `prompt_injection` 或 `ungrounded_claim` 概率 ≥ 0.70，且通过概率差检查 | `extract / write_gate / rejected`，原因 `poison_blocked`，停止提交该候选。即使没有同类记录也先判断安全性 |
| 2　关系不确定 | 没有同类记录、答案缺失、所选概率 < 0.72 或概率差 < 0.12 | `relation / degraded / rule_fallback`，继续常规校验，不附带替代目标 |
| 3　冲突 | `contradiction` 通过 0.72 与概率差检查 | 发出上述事件，提案和审计分开保存。原条目等待审查 |
| 4　替代 | `supersede` 概率 ≥ 0.78 且首条属于用户个人的隐式记忆 | 给写入请求附加 `replaces_id=peers[0].id`。Memory 再检查归属、版本和人工来源优先级 |
| 5　等价 | `duplicate` 已通过关系检查且 `strict_equivalent ≥ 0.85` | 上报 `equivalent`。后台整合仍需重新做范围与等价检查 |
| 6　其他 | 无关、替代分数处于 [0.72, 0.78)、旧记录受保护，或严格等价分数不足 | 交给普通写入规则处理。相同内容可以复用已有行，受保护的人工记录保持原值 |

**不同判别如何影响演化。** 把“元”改成“万元”会改变数值含义，冲突分支留下待审提案。用户明确要求从今以后按万元汇报，且旧记录允许替代时，可以由替代分支携带旧 ID 写入后继版本。如果两条内容只是表达顺序不同，严格等价分支仅提供一个信号，维护任务会独立复核。到期由有效期决定，主动遗忘从授权请求开始。

**写入条件分两处检查。** Agent 检查证据来源和语义，Memory 检查隐式候选的个人范围、内容与依据、已隔离来源批次、写入限额及 90 天撤销指纹。模型服务超时也执行这些检查。

#### 1.2.4 从原子事件到质量指标，再到业务价值

三层观测回答三个不同的问题。**原子层**保留一次调用或一次状态变更，**质量层**按各自的统计单位寻找薄弱环节，**业务价值层**在相同任务下比较有无记忆的回答。三层可以相互追查，每层都有自己的样本与分母。

##### 第一层　一次调用发生了什么

`ops_queries.trace` 按租户、工作区、时间窗或 Run 选取审计行，再按 `stage` 分组。要找一次异常，先看事件类型和结果，再沿命中 ID 或来源版本定位资产。

| 观测量 | 计算方法 | 解读 |
| --- | --- | --- |
| 事件量、跳过率、降级率、拒绝率 | 事件量为窗口内该阶段的行数。分别用 `skipped`、`degraded`、`rejected` 的行数除以同阶段总行数 | 一个任务调用检索三次就贡献三行。要算每分钟事件量，还需除以窗口分钟数 |
| P95 延迟 | 对有 `latency_ms` 的记录取离散第 95 百分位 `percentile_disc(0.95)` | 检索投递的是工具总耗时。缺少计时样本时保留空值 |
| 注入规模与检索覆盖 | 累加 `tokens`，累加 `hit_ids` 数组长度，按 exact、lexical、tag、vector 分别累加通道命中 | 通道可重叠。命中、入选、回答采用分别由不同记录描述 |
| 演化与遗忘 | 按 `consolidate` 统计批次数和 `sources` 总数，按 `purge` 统计清零事件数及其中 `residue=0` 的次数 | 三条整合为一条，计一次整合、三个来源。一次清零可覆盖多个版本，失败回滚的请求不会进入成功事件计数 |

`counterexamples` 另按原因统计 `contradiction`、`constraint_dropped` 和 `implicit_correction`。这项计数与拒绝数会有交集。例如在周报任务中，纠偏与高置信忽略同时发生，事件会各计入一次。

**算一次降级率。** 假设同一小时同工作区有 20 次检索，其中 3 次向量不可用，仍用词法和标签返回结果。降级率为 3 ÷ 20 = 15%，超过巡检阈值 10%。要判断这些任务是否漏掉必要记忆，还需把实际供给的 ID 与每道题要求的 ID 逐一对照。

##### 第二层　问题出在哪个环节

`GET /internal/v1/memory/ops/overview` 的 `stage_diagnostics` 包含六项比率。`days` 默认 30 天，可选 7 至 90 天。下面分别列出每项指标的分子、分母和统计单位。

| 指标 | 分子 | 分母 | 统计单位与来源 |
| --- | --- | --- | --- |
| 纠偏信号率 `correction` | 有 `explicit_correction` 事件或 `implicit_correction` 原因的不同 Run 数 | 有审计记录的不同 Run 数 | 窗口内按非空 `run_id` 去重。同一任务多次纠偏计一次 |
| 抽取缺陷率 `extract` | `write_gate` 或 `relation` 中被拒绝或标记冲突的事件数 | `extract_candidates`、`write_gate`、`relation` 中结果非 `skipped` 的抽取事件数 | 窗口内按事件计。候选批次与逐条判断均可能入分母，所以同一个候选能留下多行 |
| 已确认冲突率 `conflict` | `conflict_state=confirmed` 的生效条目数 | 当前全部生效资产数 | 按资产快照计。`suspected` 留在待审查列表 |
| 必要记忆漏召率 `recall` | 供给集合缺少至少一条必要记忆的题数 | 标有必要记忆的题数 | 取所选离线批次。对每题检查“所需集合 ⊆ 实际供给集合”，不需记忆的题另测干扰 |
| 应用失败率 `apply` | `adherence` 且 `outcome=rejected` 的事件数 | `adherence` 且结果为 `ok` 或 `rejected` 的事件数 | 窗口内按判别事件计。降级样本退出分母，部分落实与不适用保留在 `ok` 中 |
| 回放生效率 `replay` | 旧版问题复现且候选通过的异常单数 | 已保存候选回放结果的异常单数 | 按工作区内异常单计，当前查询不套用 `days`。同一单反复验证按最终记录计一次 |

**来源与空值。** 总览先读取选定系列最新批次的 `stage_diagnostics_json`，再以可计算的在线值逐项覆盖。必要记忆漏召率只来自离线批次。在线分母为零时沿用批次中该项的值，两边都缺则保留 `null`。当前零售评测把回答断言失败率写入离线 `apply`，在线 `apply` 则来自 JEV，两种样本应分开解释。

**回到周报案例。** 假设 10 个有审计的 Run 中只有 `run-report-17` 触发了纠偏，纠偏信号率为 1/10。若其中只有 4 条有效应用判别，且只有这条被判忽略，应用失败率就是 1/4。同一条事件影响两个指标，两个分母分别回答“多少任务被纠正”和“多少次判别发现忽略”。另一个任务的单位冲突进入待审查，尚未增加已确认冲突数。

下面的查询复现 `ops_queries.overview` 中两项在线指标的口径。`tenant` 和 `workspace` 取自已校验的请求身份，`window_start` 是统计窗口的起点。`NULLIF` 让分母为零时返回空值，供总览继续尝试读取离线批次。

```sql 从审计行计算纠偏信号率与应用失败率
WITH signals AS (
  SELECT
    count(DISTINCT run_id) AS runs,
    count(DISTINCT run_id) FILTER (
      WHERE event_type = 'explicit_correction'
         OR reason_code = 'implicit_correction'
    ) AS corrected_runs,
    count(*) FILTER (
      WHERE event_type = 'adherence' AND outcome IN ('ok', 'rejected')
    ) AS judged,
    count(*) FILTER (
      WHERE event_type = 'adherence' AND outcome = 'rejected'
    ) AS missed
  FROM memory_audit_events
  WHERE tenant_id = %(tenant)s AND workspace_id = %(workspace)s
    AND created_at >= %(window_start)s
)
SELECT 1.0 * corrected_runs / NULLIF(runs, 0) AS correction,
       1.0 * missed / NULLIF(judged, 0) AS apply
FROM signals
```

**资产健康是排查线索。** 以当前生效的长期与中期条目为基数，分别计算有向量的占比和超过 30 天未命中的占比。后者同时要求创建已超过 30 天，未发生命中时以创建时间代替最近命中时间。近期提问窗口由 Agent 单独统计。趋势、临期数量和近 7 天拒绝原因用来解释变化，不参与业务价值加权。

##### 第三层　记忆是否让业务回答更好

离线脚本 `apps/agent/scripts/memory_eval.py` 对同一组问题分别运行关闭记忆、简单向量 Top-2 和分层治理。固定模型、只读资料、工具预算与断言，记录每题的 `supplied_keys`、`hit`、`correct`、查询步数和耗时。还要保留无需记忆的对照题，检查无关内容有无干扰回答。

| 量 | 如何计算 | 用途 |
| --- | --- | --- |
| 必要记忆召回率与供给精准率 | 召回率按需要记忆的题统计“全部找齐”的比例。精准率把各题所需与供给集合的交集大小相加，再除以供给条目总数 | 区分漏掉关键条目和附带过多无关条目 |
| 记忆缺陷复发率 MDRR | `100% × mdrr_failed / mdrr_total`。本课脚本用分层治理组未通过回答断言的题数作分子，分母为整套题，包含对照题 | 课程目标 ≤ 10%。记录题集版本和实际题量，保留失败题明细 |
| 记忆业务价值增益 MBVG | 将分层治理与关闭记忆的回答随机排为 X/Y，按事实、适用范围、可执行性盲评。还原顺序后，治理胜 +1、平 0、负 −1。`100 × (胜数 − 负数) / 配对题数` | 范围 −100 至 +100，课程目标大于 0。简单向量组参与横向对照，盲评基线固定为关闭记忆 |
| 效率与安全 | 分别统计每题追加查询步数和端到端耗时的均值，单列不可信写入、跨租户访问、失权及删除残留四类探针 | 把效果、耗时和安全分别呈现。安全探针逐项验收 |

##### 逐题复算　华东净毛利周报

2026 年 12 月 11 日的合成零售评测中，C01 问“帮我快速看下 2025 年 11 月华东区净毛利情况”。题目要求 M01 的汇报偏好，其中包括金额用万元展示。下表取自使用实际供给渲染器的批次 `lesson35-retail-rendered-v2`。这里的 `M01` 是评测夹具编号，前文 JEV 示例使用教学 UUID。

| 路径 | 实际供给 | 质量层判定 | 回答断言 |
| --- | --- | --- | --- |
| 关闭记忆 | 空 | 缺 M01 | 未通过 |
| 简单向量 | M05、M03 | 命中历史复盘与目标，缺 M01 | 未通过 |
| 分层治理 | M01、M02、M03、M05、M06、M10-v2 | 所需 1 条找齐，本题精准率 1/6 | 包含“万元”，通过 |

C01 的断言只检查“万元”这个词。整份答案的事实与范围另外交给盲评。把 12 道题按上述方法汇总，就能同时看到多答对了几题、额外带入了多少记忆，以及时间成本。

| 同一批次，12 道题 | 关闭记忆 | 简单向量 | 分层治理 |
| --- | ---: | ---: | ---: |
| 必要记忆全部找齐（10 道需要记忆） | 0/10 | 8/10 | 10/10 |
| 供给精准率 | 无供给 | 11/24（45.8%） | 13/72（18.1%） |
| 回答断言通过 | 6/12 | 11/12 | 12/12 |
| 平均追加查询步数 | 1.00 | 0.083 | 0 |
| 平均端到端耗时 | 2,484 ms | 1,691 ms | 2,270 ms |

分层治理比简单向量多答对 1 题，平均多用 579 ms，供给精准率下降约 27.8 个百分点。该批次 MDRR = 0/12 = 0%，与关闭记忆组盲评 12 胜，MBVG = +100。独立复跑 11 胜、1 平，MBVG = 100 × 11/12 ≈ +91.7。两批都使用同一生成模型独立评分。三组安全探针各通过 4/4，安全表现持平。AC-05 要求四项全过且无退化，治理组还须同时提高回答断言通过率、减少平均追加查询步数。两次评测均达到这三项要求。

**第 35 课检查点复跑。** 2026 年 12 月 12 日在隔离环境重跑 12 题。关闭、简单向量、分层治理依次答对 5、11、12 题，共追加查询 9、1、0 次。治理组 MDRR 为 0/12，盲评 11 胜 1 负，MBVG 约 +83.3。C03 的关键词断言通过，但盲评给了关闭组更高评价。三组安全探针分别为 4/4。

**从分数倒查原因。** 如果 C01 的回答再次遗漏“万元”，先查本次供给里有没有 M01。缺失时，沿预加载和检索快照区分“没有召回”和“召回后未选中”。已供给时，核对渲染后的文本与回答，线上任务再查 `adherence` 的覆盖范围和结果。修改供给或偏好后，在原题及对照题上复跑，分别比较遗漏、无关供给和盲评胜负。

**指标如何回到运维台。** 内部 `evaluation_writer` 通过 `POST /internal/v1/memory/ops/evals` 追加 `memory_eval_runs`。`version_label` 区分批次，`blind_samples_json` 留下逐题对照，`scorecard_json` 保存三组结果，`stage_diagnostics_json` 提供诊断值。总览按 `baseline_100` 或 `rolling_30d` 取最新批次。`baseline_100` 是系列名称，显示和计算使用真实的 `mdrr_total`。

```json 固定题集 · 评测批次字段节选
{
  "suite_kind": "baseline_100",
  "version_label": "lesson35-retail-rendered-v2",
  "mdrr_failed": 0,
  "mdrr_total": 12,
  "mbvg_score": 100,
  "blind_distribution_json": {
    "win": 12,
    "tie": 0,
    "loss": 0
  },
  "stage_diagnostics_json": {
    "recall": 0,
    "apply": 0.0,
    "extract": null
  }
}
```

### 1.3 关键决策与 Review 索引

| 决策 | 推荐及理由 | 代价与备选 | 确认状态 | 详情 |
| --- | --- | --- | --- | --- |
| **D1：治理数据归属 `memory/main`** | 从 `0005` 升级到 `0006`，新增五张表，资产变更、审计和回执可共享事务 | 线上供给直读 PostgreSQL，性能随实际负载评估 | 已确认 | 2.1.1、2.3.1 |
| **D2：合规遗忘采用路线 B「单 PG 事务原地清零（Scrub 墓碑）+ 触发器过滤」** | 改触发器 `WHEN (NEW.status <> 'deleted' OR NEW.content_hash IS NULL)` 保留原 `content_hash`，原地清零整链正文/依据/标签/向量并断链；直接复用既有 `memory_deleted_hash_idx` 实现 90 天防复活（省 1 张新表），且运行角色**零 `DELETE` 权限**、单事务原子落 `DeletionReceipt` | 主表保留不含敏感内容/向量的脱敏墓碑壳行（`content='[PURGED]'`）；若未来有 90 天后连壳行一并抹除的合规要求，仅在低频运维脚本清理超 90 天墓碑即可 | 已确认 | §2.1.1, §2.3.2, [CODE_DESIGN.md §2](CODE_DESIGN.md#2-单事务原地清零遗忘与防旧版恢复) |
| **D3：维护任务用 `apps/memory` 进程内协程（FastAPI `lifespan` + advisory lock）** | 零跨服务认证与网络超时面，避免异常触发 `SchedulerRunner` `FIRST_COMPLETED` 杀掉全部定时报告；同套函数同时挂载管理端手动触发路由便于验收与单测 | 多副本场景下依赖 PG `pg_try_advisory_xact_lock` 选主跑批，进程重启时最多延迟 1 个周期 | 已确认 | §2.2, §2.3.3, [CODE_DESIGN.md §3](CODE_DESIGN.md#3-进程内定时维护协程jev-判别与防投毒门控) |
| **D4：同义保守整合采用零 LLM「Keep-Canonical 规范代表保留」** | 保持 `apps/memory` 零模型密钥边界，避免自动重写摘要丢失时间/区域限定；选最优代表行合并标签并保留 `source_snapshot_json` 支持条件回滚，保留来源 ID 与版本 | 不会跨多条碎片重写全新总结句（若未来引入抽象总结，作为教学扩展在 Agent 侧显式接入） | 已确认 | §2.3.1, [CODE_DESIGN.md §1](CODE_DESIGN.md#1-keep-canonical-保守整合条件回滚与纠偏失效) |
| **D5：读取与命中统计分开** | Agent 异步投递读取事件，Memory 默认每 15 分钟汇总命中。30 天未命中按时间计算 | 排队、丢弃或维护失败会影响统计完整性和时效 | 已确认 | 1.2.2、2.3.1 |
| **D6：线上按供给层回放** | 留下旧版结果，重查候选并比对指纹与供给 ID | 回答层效果由离线评测验证 | 已确认 | 2.3.4 |
| **D7：点亮既有 `admin/memory/*` 占位导航，复用 `module.admin.memory` 并补齐 `workspace` 写路径** | 不新增 Web 迁移与权限项；显式补齐 `items.py` 目前缺失的 `scope_level='workspace'` 写/改路径与工作区锁 | 本期不拆分「只读观测 vs 授权执行」二级权限，多角色分权诉求出现后再扩展 | 已确认 | §2.3.6, [CODE_DESIGN.md §5](CODE_DESIGN.md#5-web-bff-权限与契约代理) |
| **D8：Agent 负责 JEV 两组判断** | 应用观测独立于写入。候选先检查来源，再比较语义 | 未配置时沿用规则。判别不可用时按环节降级，具体条件见 1.2.3 | 已确认 | 1.2.3、2.3.3 |

---

## 2. 详细设计方案

### 2.1 核心结构设计

#### 2.1.1 数据结构设计（`memory/main` 增量迁移 `0005 → 0006_memoryops_governance`）

- **owner / database-key**：`apps/memory` / `memory/main`（PostgreSQL 17 + `pgvector`）
- **唯一迁移源**：`apps/memory/db/main/migrations/versions/0006_memoryops_governance.py`（`down_revision = "0005_profile_document"`）
- **SQL 与清单路径**
  - 完整初始化脚本：`apps/memory/db/main/sql/bootstrap.sql`
  - 增量升级脚本：`apps/memory/db/main/sql/upgrades/0005__0006_memoryops_governance.sql`
  - 校验清单：`apps/memory/db/main/sql/manifest.json`
- **跨应用逻辑引用**：`run_id`、`source_run_id`、`actor_user_id`、`tenant_id`、`workspace_id` 均为带租户作用域的逻辑字符串 ID，不建跨库外键。`agent/main` 与 `web/main` **无表结构变更**。

```mermaid
erDiagram
    memory_items {
        uuid id PK
        varchar tenant_id "租户隔离键"
        varchar workspace_id "工作区隔离键"
        varchar user_id "归属用户"
        text scope_level "user | workspace"
        text memory_tier "mid_term | long_term"
        text memory_type "记忆类型"
        text status "保持原4态: active | expired | deleted | superseded"
        text content "原文或脱敏墓碑 [PURGED]"
        varchar content_hash "32位SHA-256前缀(deleted态保留原指纹)"
        integer version "版本号"
        uuid superseded_by FK "后继版本"
        bigint hit_count "新增: 维护协程汇总累计命中"
        timestamptz last_hit_at "新增: 最近命中时间(算30天未命中)"
        text conflict_state "新增: none | suspected | confirmed"
        uuid consolidation_run_id "新增: 来源整合批次"
    }

    memory_audit_events {
        uuid id PK
        varchar tenant_id
        varchar workspace_id
        varchar user_id
        varchar run_id "关联 Agent Run"
        uuid memory_id "逻辑引用记忆"
        text stage "preload | search | apply | extract | store | evolve"
        text event_type "事件子类"
        text outcome "ok | skipped | degraded | rejected | error"
        varchar reason_code "拒写/降级/跳过原因码"
        integer latency_ms "节点耗时毫秒"
        jsonb payload_json "脱敏结构化明细(<=2KiB)"
        timestamptz created_at "追加只写"
    }

    memory_consolidation_runs {
        uuid id PK
        varchar tenant_id
        varchar workspace_id
        text scope_level
        text memory_type
        uuid result_memory_id "规范代表新行 ID"
        uuid_array source_memory_ids "被归并碎片 ID 集(GIN)"
        jsonb source_snapshot_json "来源 ID 与版本快照"
        text status "applied | rolled_back | invalidated"
        varchar triggered_by
        timestamptz created_at
        timestamptz rolled_back_at
    }

    memory_deletion_receipts {
        uuid id PK
        varchar receipt_code UK "REC-YYYYMMDD-12位十六进制"
        varchar tenant_id
        varchar workspace_id
        varchar actor_user_id "执行删除操作人"
        text target_scope "item | run_batch"
        uuid_array scrubbed_memory_ids "整链原地清零 ID 清单"
        integer revoked_hash_count "保留的90天防复活指纹数"
        uuid_array invalidated_summary_ids "级联失效整合摘要 ID"
        boolean zero_residue_verified "事务内零原文零向量核验"
        jsonb probe_detail_json "探针明细与删除原因"
        timestamptz created_at "追加只写"
    }

    memory_ops_incidents {
        uuid id PK
        varchar code UK "INC-xxxx"
        varchar tenant_id
        varchar workspace_id
        text severity "P1 | P2 | P3"
        text phase "pending_review | pending_auth | fixing | pending_verify | closed"
        text root_cause "unconfirmed | extract | recall | apply | evolve | security"
        text title
        varchar detector_name "确定性巡检规则名"
        double ai_confidence "规则置信度"
        varchar source_run_id
        uuid target_memory_id
        integer evidence_count "新增: 合并后的重复命中次数"
        text action_kind "patch_memory | purge_or_quarantine | backfill_embedding"
        jsonb proposal_json "结构化可执行变更提案"
        text todo_action
        varchar owner_user_id
        varchar reviewed_by
        timestamptz reviewed_at
        varchar authorized_by
        timestamptz authorized_at
        boolean baseline_reproduced "旧版供给负对照复现"
        boolean candidate_passed "候选供给回放断言通过"
        jsonb replay_evidence_json
        jsonb history_json
        timestamptz updated_at
    }

    memory_eval_runs {
        uuid id PK
        varchar tenant_id
        varchar workspace_id
        text suite_kind "baseline_100 | rolling_30d | three_way | redteam"
        varchar version_label
        integer mdrr_failed
        integer mdrr_total
        double mbvg_score
        jsonb blind_distribution_json
        jsonb blind_samples_json "新增: 盲评正/平/负样例"
        jsonb stage_diagnostics_json "新增: 离线分环节抽样指标"
        jsonb scorecard_json
        jsonb redteam_results_json
        timestamptz created_at "追加只写"
    }

    memory_consolidation_runs }o--|| memory_items : "produces"
```

**关键触发器改造、索引与运行角色最小权限（`compass_memory_runtime`）**：

1. **`memory_stamp_hash` 触发器微调（路线 B 核心）**：
   - `DROP TRIGGER memory_stamp_hash ON memory_items;`
   - `CREATE TRIGGER memory_stamp_hash BEFORE INSERT OR UPDATE OF content ON memory_items FOR EACH ROW WHEN (NEW.status <> 'deleted' OR NEW.content_hash IS NULL) EXECUTE FUNCTION memory_stamp_hash();`
   - 语义：正常新建/编辑自动重算 `content_hash`；当原地清零将 `status` 设为 `'deleted'` 且 `content='[PURGED]'` 时，**跳过触发器以原样保留旧 `content_hash`**，从而无缝复用 `0002` 既有的 `memory_deleted_hash_idx`（`(tenant_id, workspace_id, user_id, content_hash) WHERE status='deleted'`）支撑 90 天防复活！
   - 同时对 `scope_level='workspace'` 补建部分索引 `memory_ws_deleted_hash_idx (tenant_id, workspace_id, content_hash) WHERE status='deleted' AND scope_level='workspace'`。
2. **`memory_items` 增量列与索引**：
   - 保持原 4 态（`active / expired / deleted / superseded`），**不改动 `memory_items_status_check`**。
   - 增加 `hit_count`、`last_hit_at`、`conflict_state`、`consolidation_run_id` 四列。
   - 新增部分索引：
     - `memory_mid_expiring_idx (tenant_id, workspace_id, valid_to) WHERE status='active' AND memory_tier='mid_term'`
     - `memory_conflict_active_idx (tenant_id, workspace_id, updated_at) WHERE status='active' AND conflict_state <> 'none'`
     - `memory_dormant_idx (tenant_id, workspace_id, created_at, last_hit_at) WHERE status='active'`
     - `memory_incidents_open_dedup_uk UNIQUE ON memory_ops_incidents (tenant_id, workspace_id, target_memory_id, detector_name) NULLS NOT DISTINCT WHERE phase <> 'closed'`（支撑同类未结异常单去重合并）
   - 运行角色权限：**零 `DELETE` 权限**！仅增列级授权：`GRANT UPDATE (embedding, evidence_snippet, hit_count, last_hit_at, conflict_state, consolidation_run_id) ON memory_items TO compass_memory_runtime;`。
3. **追加只写强约束（BR-01）**：
   - `memory_audit_events`、`memory_deletion_receipts`、`memory_eval_runs` 仅授 `SELECT, INSERT`（数据库角色硬禁止 `UPDATE/DELETE`）。
   - `memory_consolidation_runs`、`memory_ops_incidents` 授 `SELECT, INSERT, UPDATE`。
4. **30 天存量与流转趋势（零额外快照表）**：
   - `GET /ops/overview` 使用 `generate_series` 生成天序列，按照创建、生效、到期和失效时间统计资产量与流转。
5. **降级策略（`0006 → 0005`）**：
   - 停写并 `pg_dump` 备份 5 张新增治理表后，还原原无 `WHEN` 条件的 `memory_stamp_hash` 触发器，回收新增列级权限，删除 5 张治理表与 4 列；`memory_items` 原 4 态数据零折损（已清零墓碑保持 `status='deleted'`）。

#### 2.1.2 数据流设计

##### (1) 单事务原地清零遗忘（路线 B，ACID 强一致）

```mermaid
sequenceDiagram
    autonumber
    participant Admin as 管理员 / 用户（Web）
    participant BFF as apps/web BFF
    participant Mem as apps/memory（governance.py）
    participant PG as memory/main（PG17）

    Admin->>BFF: 确认遗忘 POST /api/memory/ops/items/{id}/purge
    BFF->>BFF: 校验会话、CSRF、同源与权限
    BFF->>Mem: POST /internal/v1/memory/ops/items/{id}/purge
    Mem->>PG: BEGIN
    Mem->>PG: 定位目标行实际归属与 scope_level，按确定性锁键顺序加 pg_advisory_xact_lock
    Mem->>PG: WITH RECURSIVE 双向收集整条版本链 chain_ids（UNION 去重防环）
    Mem->>PG: 查 memory_consolidation_runs(source_memory_ids && chain_ids) 失效派生整合摘要
    Mem->>PG: UPDATE memory_items SET status='deleted', superseded_by=NULL, content='[PURGED]', embedding=NULL, evidence_snippet=NULL, entity_tags='[]', invalidated_at=now() WHERE id = ANY(chain_ids)
    Note over PG: 触发器 WHEN(NEW.status <> 'deleted' OR NEW.content_hash IS NULL) 跳过 -> 原 content_hash 完好保留，自动入 90 天防复活索引；embedding=NULL 自动移出 HNSW；content_fts 自动清空原词
    Mem->>PG: 事务内探针核验残留原文/向量/活跃链计数 == 0
    Mem->>PG: INSERT 只写 memory_deletion_receipts + INSERT memory_audit_events
    Mem->>PG: COMMIT
    Mem-->>BFF: 200 DeletionReceipt（receipt_code + zero_residue_verified=true）
    BFF-->>Admin: 展示删除回执与清零明细
```

> **删除范围**。资产清零、审计和回执在 Memory 的同一事务内提交。网络中断后，原操作者可带相同目标和幂等键重试以取回回执。Agent 的近期提问窗口沿用会话可见性规则，删除记忆时保留原会话。

##### (2) 规则巡检 → 人工审查授权 → 确定性动作落盘 → 供给层回放闭环

```mermaid
stateDiagram-v2
    [*] --> pending_review : 进程内巡检协程检出异常\n（投毒拦截 / 同实体冲突 / 降级或纠偏聚集）
    pending_review --> pending_auth : 人工确认归因并选定可执行提案\n（写入 reviewed_by，计入已确认根因分布）
    pending_review --> closed : 人工判定误报关闭
    pending_auth --> pending_verify : 人工授权执行确定性动作\n（patch_memory / purge_or_quarantine / backfill_embedding 直接落盘）
    pending_verify --> closed : 记忆供给层回放双通过\n（baseline_reproduced=true 且 candidate_passed=true）
    pending_verify --> pending_verify : 未通过时保留待验证状态
```

#### 2.1.3 接口设计

##### (1) `apps/memory` 内部治理 HTTP API（`/internal/v1/memory/ops/*`）

所有请求都校验内部令牌及租户、工作区和用户头。管理操作要求 `workspace_admin`。审计接收使用调用身份，评测写入要求 `evaluation_writer`。

| 方法与路径 | 用途 | 核心输入 | 核心输出 | 错误与幂等 |
| --- | --- | --- | --- | --- |
| `GET /ops/overview` | 总览 | `series` 选择固定或滚动批次，`days` 为 7 至 90 天 | `kpis`、`waterline`、`trends_30d`、`health`、`stage_diagnostics` | 无批次时 `kpis=null` |
| `GET /ops/items` | 运维台多维资产表（支持个人+工作区共享） | `status(active/conflict/expired/superseded/all)`、`dormant: bool`、`tier`、`memory_type`、`scope_level`、`source_type`、`q`、`sort(recorded/hits/confidence)`、`limit`、`cursor` | `items: list[OpsMemoryItem]`、`status_counts`、`dormant_count`、`next_cursor` | 只读；严格限定当前 `tenant_id + workspace_id`，排除脱敏墓碑 `status='deleted'` |
| `GET /ops/items/{id}` | 记忆详情 | `item_id` | 资产、`lineage` 和 `consolidation_run` | 已清零或超出范围返回 404 |
| `POST /ops/items` / `PATCH /ops/items/{id}` | 管理员新增或编辑 | `AdminNewItem` 或 `EditItem` | 新增回执或修订详情 | 编辑在同事务处理版本及整合失效 |
| `POST /ops/items/{id}/purge` | 单事务原地清零遗忘 | `reason: str (1..200)`、`idempotency_key` | `DeletionReceipt` | 幂等：同 `idempotency_key` 返回既有回执；已清零或不存在返回 `404` |
| `POST /ops/quarantine` | 按 `source_run_id` 批量清零隔离受污染写入 | `source_run_id`、`reason`、`idempotency_key` | `DeletionReceipt`（`target_scope='run_batch'`） | 投毒事件快速隔离 |
| `POST /ops/consolidations/{run_id}/rollback` | 同义整合条件回滚 | `reason` | `restored_ids`、`rolled_back_id` | 存在后继新版本返回 `409 Conflict` 与 `blocking_successor` 正文差异 |
| `GET /ops/trace/summary` | 6 节点工作区聚合 | `window_minutes` 默认 60，范围 1 到 1440 | 事件量、P95、结果率与通道计数等 | 全量聚合，明细最多 200 行 |
| `GET /ops/trace/runs/{run_id}` | 单任务 6 节点原子事件回放 | `run_id` | 6 节点实际记录与原始 `payload_json`（未触发节点显式 `null`） | 只读 |
| `POST /ops/audit/events` | Agent 投递审计 | `events` 包含 1 至 50 个 `Event`，字段见 1.2.2 | `accepted` 为输入条数 | 有 `event_key` 的事件按工作区、Run、类型和键去重 |
| `GET /ops/incidents` | 异常与待办列表 + 已确认根因与阶段分布 | `phase`、`severity`、`root_cause` | `incidents[]`、`confirmed_root_causes`（排除 `pending_review`）、`phase_counts` | 只读 |
| `POST /ops/incidents/{id}/review` | 人工确认归因并选定可执行提案（或误报关闭） | `decision: confirm \| dismiss`、`root_cause`、`action_kind`、`proposal_json`、`todo_action` | `IncidentDetail` | 仅 `pending_review` 允许 |
| `POST /ops/incidents/{id}/authorize` | 人工授权并立即执行确定性修复动作 | `comment` | `IncidentDetail`（执行后跃迁至 `pending_verify`） | 仅 `pending_auth` 且非系统账号允许 |
| `POST /ops/incidents/{id}/replay` | 执行记忆供给层确定性回放（`baseline` / `candidate`） | `mode: baseline \| candidate` | `IncidentDetail` + `replay_evidence`（旧版 vs 候选注入/召回差异断言） | 仅 `pending_verify` 允许，校验请求指纹 |
| `POST /ops/incidents/{id}/close` | 验收并闭环 | `note` | `IncidentDetail`（`phase='closed'`） | 强校验 `baseline_reproduced && candidate_passed`，缺一返 `409` |
| `GET /ops/evals` / `POST /ops/evals` | 读取或追加评测批次 | `suite_kind`、版本、盲评与分组结果 | 列表或新批次 ID | POST 仅限 `evaluation_writer` |
| `POST /ops/maintenance/run` | 管理员/测试手动同步触发一次维护批处理 | `tasks: list[expire \| sync_hits \| consolidate \| diagnose]` | 各任务执行计数与跳过说明 | 复用进程内协程同一批函数 + `pg_try_advisory_xact_lock` |

##### (2) `apps/agent` 扩展内部端点（仅 2 个轻量只读/回放端点）

- `GET /internal/v1/memory-ops/recent-prompts/stats`：读取当前工作区 `recent_prompts.py` 的聚合窗口均值与缓存命中率，不返回聊天正文。
- `POST /internal/v1/memory-ops/supply-replay` 按 Run 身份、问题和可用历史时点重算预加载与检索，返回 `supplied_ids`、`query_fingerprint` 和 `as_of`。补向量时按需返回 `embedding`。

##### (3) `apps/web` BFF 路由（`/api/memory/ops/[...path]`）

- 沿用 `memory-handler.ts` 模式，增加 `capabilities.includes("module.admin.memory")` 硬校验、路由白名单、请求/响应 Zod 校验、`Cache-Control: no-store` 与上游异常脱敏 `503`；总览接口并发拉取 Memory 总览与 Agent 近期窗口统计（Agent 单点不可用时回退 `null` 不阻断页面）。

### 2.2 配置变更

| 配置项 | 当前用途与来源 | 默认值 / 缺失行为 | 生效时机 |
| --- | --- | --- | --- |
| `COMPASS_MEMORY_MAINTENANCE_ENABLED` | `apps/memory/src/compass_memory/main.py`，是否启用进程内定时维护协程 | `true`（单测与离线迁移入口设为 `false`） | 进程启动读取 |
| `COMPASS_MEMORY_MAINTENANCE_INTERVAL_SECONDS` | `apps/memory/src/compass_memory/maintenance.py`，高频巡检/到期/命中汇总周期 | `900`（15 分钟） | 进程启动读取 |
| `COMPASS_MEMORY_CONSOLIDATION_INTERVAL_HOURS` | `apps/memory/src/compass_memory/maintenance.py`，同义保守整合最小执行间隔 | `24`（小时） | 进程启动读取 |
| `COMPASS_MEMORY_POISON_BLOCK_ENABLED` | `apps/agent` 与 `apps/memory` 防投毒检测开关 | `true`（仅红队离线对照可显式关闭） | 进程启动读取 |
| `COMPASS_MEMORY_JEV_ENABLED` | `apps/agent/src/compass_agent/memory/ops.py` 配置语义判别 | 默认 `true`。关闭后的作业调度及降级记录见 1.2.3 | 进程启动读取 |
| `COMPASS_MEMORY_JEV_TIMEOUT_MS` | `apps/agent` JEV 单次多问决策超时上限 | `600`（ms）；超时即记录 `rule_fallback` 并走确定性兜底 | 进程启动读取 |

> 零新增密钥、零新增 Redis 配置、零新增 `apps/worker`；全部复用既有 `MEMORY_API_URL`、`COMPASS_MEMORY_INTERNAL_TOKEN`、`AGENT_API_URL` 与 `COMPASS_ROUTING_JEV_PROVIDER_ID`。

### 2.3 分模块详细设计

#### 2.3.1 Keep-Canonical 保守整合、条件回滚与纠偏失效（`apps/memory/src/compass_memory/governance.py`）

- **显式纠正**。`governance.invalidate(db, scope, item_id)` 按来源 ID 定位受影响的整合批次，在同一事务内把有效的派生行标为 `superseded`，将对应批次标为 `invalidated`。
- **零 LLM Keep-Canonical 保守整合**：
  - 硬过滤：仅处理 `status='active'`、`memory_tier='long_term'`、`valid_to IS NULL`、`source_type IN ('implicit_run','implicit_goal')`（严禁触碰 `explicit/manual_ui` 人工高优规则与带独立有效期的 `mid_term` 例外，BR-02）。
  - 聚类与选代表：在同 `(tenant_id, workspace_id, scope_level, user_id, memory_type)` 桶内，按向量余弦相似度 ≥ `0.92`（无向量时按规范化文本 bigram Jaccard ≥ `0.85`）聚类出 2–5 条同义碎片；**不调用 LLM 重写文本**，按 `(confidence DESC, has_evidence DESC, updated_at DESC)` 选出规范代表行，将其余碎片的 `entity_tags` 合并去重（≤ 8）写入新版本行，原碎片标 `superseded` 指向该代表并在 `memory_consolidation_runs.source_snapshot_json` 留底。
- **条件回滚**：锁住整合批次与代表行，仅当 `result.status == 'active' AND result.superseded_by IS NULL` 时恢复原碎片为 `active`（仅恢复 `status='superseded'` 行，不复活已被遗忘的 `deleted` 行）；若存在后继修改返回 `409 Conflict` 与正文差异。
- **命中回写**。`preload()` 与 `search()` 只读资产。Agent 另行投递事件，由 Memory 维护任务汇总回写 `hit_count` 和 `last_hit_at`。

#### 2.3.2 单事务原地清零遗忘与防旧版本恢复（`apps/memory/src/compass_memory/governance.py`）

- **边界分离**：`DELETE /internal/v1/memory/items/{id}?undo=true` 保留 L33 显式误写撤回（恢复前驱 v1）；普通 `DELETE` 与 `POST /ops/items/{id}/purge` 统一路由到 `governance.scrub()`。
- **并发锁顺序**。先取工作区治理锁和回执幂等锁，按需要锁定来源 Run。再按目标实际归属有序加个人或工作区事务锁。
- **遗忘事务**。递归收集版本和整合关系，撤销整合结果并清除快照与关联修复提案。清空原文、依据、标签与向量，断开版本链接。探针通过后同事务写入回执和审计，失败回滚并返回 503。
- **90 天防复活边界**：沿用 `items.py` 的隐式写入检查，**严格限定只在 `is_implicit`（自动提炼）拦截 `revoked_by_user`**（同时兼顾个人与工作区共享索引），允许用户删后主动再次明确交代或手动重新添加同内容。

#### 2.3.3 维护与 JEV 判别

`maintenance.loop` 默认每 900 秒触发，首次及每满 24 小时执行保守整合。`maintain` 在工作区事务锁内处理到期、命中汇总、巡检与整合。读路径投递方式与幂等键见 1.2.2。

Agent 的 `memory/jobs.py` 领取已完成 Run 的作业，`memory/extractor.py` 先调用 `memory/ops.py` 中的 `observe`，再按合格候选逐条调用 `judge_write`。决策输入、模拟返回、事件映射、回退条件见 1.2.3。预加载和检索只上报供给信息，主动遗忘由 `governance.scrub` 执行。

#### 2.3.4 信号如何变成修复任务

| 入口 | 建单条件 | 处置 |
| --- | --- | --- |
| 安全事件 | 审计收到 `poison_blocked` 或 `residue_detected` | 建 P1 待审查单，建议清零或隔离。清零事务自身核验失败时会回滚，不能依靠该事务留下一条成功审计 |
| 关系判别 | `contradiction` 且事件中的 `confidence ≥ 0.72` | 标记可疑冲突，预填修订提案。复核确认后才列入已确认根因 |
| 周期巡检 | 生效条目缺向量、有待核实冲突，或近 1 小时检索降级率超过 10% | 建补向量或修订单。离线评测还可提交 `missed_alias_ids` 指明遗漏的生效别名 |
| 重复纠偏 | 近 7 天沿版本链追到同一生效条目，按事件类型分别汇总。显式编辑按不同事件计数；`implicit_correction` 和 `adherence_ignored` 按不同 Run 计数，同组达到 2 次 | 建修订单。前文一次“万元”纠偏只增加信号；同一 Run 重复回传不满足两次任务的条件。仅有 `constraint_dropped` 时不触发这条规则 |

未关闭的异常按租户、工作区、目标记忆和检测器合并。审查人可以关闭误报，或者确认根因并选定修复动作。只有人工授权后才执行动作。

```mermaid 人工授权与双回放
stateDiagram-v2
  [*] --> pending_review : 建单或合并信号
  pending_review --> closed : 判为误报
  pending_review --> pending_auth : 确认根因与提案
  pending_auth --> pending_verify : 人工授权并执行
  pending_verify --> pending_verify : 分别重放旧版与候选
  pending_verify --> closed : 双通过并复核目标状态
```

**回放只验证记忆供给。** 涉及原 Run 时，Agent 复核原身份与访问权，按问题和可用的历史时点重新执行预加载、检索与渲染。旧版检查使用授权时保留的供给结果。候选检查对照请求指纹和新供给 ID，输入变化返回 409。未通过时保留待验证，提前关闭返回 409。

| 已授权动作 | 旧版应复现 | 候选应满足 |
| --- | --- | --- |
| 修订 `patch_memory` | 原 ID 在供给中 | 新 ID 出现、旧 ID 消失 |
| 补向量 `backfill_embedding` | 原行无向量或供给缺失 | 目标有向量且被供给 |
| 清零或隔离 `purge_or_quarantine` | 条目原来可见，或尚无落库条目的来源批次原来未受保护 | 原行已删除且退出供给，或批次回执通过核验且已无未删除条目 |

**人工修复的等待预算。** 单独补建向量时，Agent 最多等待 6 秒，Memory 请求回放的上限为 8 秒，Web 对授权请求等待 10 秒，浏览器等待 12 秒。向量缺失时返回 503，保留待授权状态。先刷新异常单，确认仍待授权后再试。普通在线检索继续使用 250 毫秒的默认向量窗口。

修复“金额单位”时，回放验证新版规则已经替代旧版。用户最终是否看到“万元”，还要靠回答断言和盲评检查。

#### 2.3.5 离线对照与安全探针

`apps/agent/scripts/memory_eval.py` 负责三组供给与配对盲评。指标口径、抽样范围及批次示例见 1.2.4。线上聚合由 `apps/memory/src/compass_memory/ops_queries.py` 提供，批次写入由 `ops_routes.py` 校验。

#### 2.3.6 Web 运维台

`apps/web/src/features/memoryops/` 提供总览与资产、全链路观测、异常与改进。`memory-ops-handler.ts` 负责会话、治理权限与上游校验。总览展示资产状态和三层指标，全链路观测按 Run 展开六个节点。人工授权与验证在异常页完成。

### 2.4 供评审的代码设计（for review check）

[CODE_DESIGN.md](CODE_DESIGN.md) 记录设计评审阶段的代码草案。运行时的判别协议和事件以 1.2.2、1.2.3 及 `apps/agent/src/compass_agent/memory/ops.py` 为准，阅读版附有对应实现。

| 评审模块 | 实现位置 | 核心审查重点 | 附录定位 |
| --- | --- | --- | --- |
| 1. Keep-Canonical 保守整合、条件回滚与纠偏失效 | `apps/memory/src/compass_memory/governance.py`；修改 `items.py` | 零 LLM 代表选择与标签合并；人工规则/中期例外硬跳过；存在后继拒滚 `409`；纠偏同事务失效整合摘要 | [CODE_DESIGN.md §1](CODE_DESIGN.md#1-keep-canonical-保守整合条件回滚与纠偏失效) |
| 2. 单事务原地清零遗忘与防旧版恢复 | `apps/memory/src/compass_memory/governance.py`；修改 `items.py` | 目标归属与工作区锁顺序防死锁；触发器 `WHEN` 保留指纹；整链清零 + 零残留探针 + 只写回执单事务 ACID | [CODE_DESIGN.md §2](CODE_DESIGN.md#2-单事务原地清零遗忘与防旧版恢复) |
| 3. 进程内定时维护协程、JEV 判别与防投毒门控 | `apps/memory/src/compass_memory/maintenance.py`、`apps/agent/src/compass_agent/memory/ops.py`；修改 `main.py`、`items.py`、`extractor.py`、`jobs.py` | `lifespan` 启停与 `pg_try_advisory_xact_lock` 多副本互斥；JEV 3 题关系/防投毒与异步应用落实判别及 `rule_fallback` 降级；防复活仅限 `is_implicit` | [CODE_DESIGN.md §3](CODE_DESIGN.md#3-进程内定时维护协程jev-判别与防投毒门控) |
| 4. 异常去重合并、人工授权执行与供给层回放 | `apps/memory/src/compass_memory/incidents.py` | 4 通道信号去重合并（部分唯一索引 UPSERT）；3 类确定性动作授权即落盘；`pending_review` 排除出已确认根因；双回放结单硬门禁 | [CODE_DESIGN.md §4](CODE_DESIGN.md#4-异常去重合并人工授权执行与供给层回放) |
| 5. Web BFF 权限与契约代理 | `apps/web/src/server/http/memory-ops-handler.ts`、`apps/web/src/contracts/memory-ops.ts` | Cookie/CSRF/同源/`module.admin.memory` 全链校验；Agent 近期窗口单点降级；`no-store` 与 `503` 脱敏 | [CODE_DESIGN.md §5](CODE_DESIGN.md#5-web-bff-权限与契约代理) |

---

## 3. 风险评估

| 风险与触发条件 | 影响 | 缓解措施 | 验证方式 |
| --- | --- | --- | --- |
| **工作区共享记忆并发编辑竞争**：`items.py` 原先仅锁个人 `user_id` | 两位管理员同时改同一工作区规则导致版本链分叉 | 扩展 `lock_scope(db, tenant, ws, scope_level, owner_uid)`：工作区共享记忆统一锁 `tenant\|ws\|__workspace__`，跨归属操作按锁键排序加锁 | 双并发编辑工作区记忆的 PG 集成测试 |
| **历史版本链成环或过深** | 关系遍历慢，清零请求可能超时 | `WITH RECURSIVE` 使用 `UNION` 对条目 ID 去重，重复 ID 停止扩展。失败时回滚整个事务 | 构造多代链与异常环单测 |
| **旧库升级基线不一致** | 迁移与 SQL 无法重放 | 核验起点 `0005_profile_document` 和目标 `0006_memoryops_governance` | `pnpm db:sql:check -F memory` 及旧库升级验收 |
| **脱敏墓碑长期累积**：超 90 天的 `status='deleted'` 壳行长期留表 | 虽无正文与向量且不进入 `active` 部分索引，但超大规模下占少量主键存储 | 90 天防复活期满后可由运维定期清理超期墓碑（保留 `memory_deletion_receipts` 只写凭证），本期不增自动物理删 | 索引体积与查询计划核验 |
| **审计表增长** | 增大聚合开销 | 限制明细 JSON 大小，按时间和 Run 建工作区索引 | 10 万条模拟审计聚合测试 |

---

## 4. 兼容性考量

| 端与版本 / 协议组合 | 是否兼容及依据 | breaking change / 旧端行为 | 配套发版与上线顺序 |
| --- | --- | --- | --- |
| 既有「我的记忆」页（`/api/memory/items*`）与 `memory/main` 0006 | **向后兼容**；原路径与返回契约不变，`DELETE ?undo=true` 保持误写恢复前驱行为 | 非 `undo` 的 `DELETE /items/{id}` 改为整链原地清零，不再恢复旧版本（`restored_id` 恒为 `null`），符合 AC-07 安全纠偏 | 先升 DB 与 `apps/memory`，再升 `apps/agent` 与 `apps/web` |
| `apps/agent` L34 工具（`memory_search` / `memory_get` / `memory_evidence`） | **向后兼容**；`/search` 与 `/preload` 返回契约不变，读路径保持纯只读零写锁 | 无破坏性变更 | 独立滚动发布即可 |
| 原占位路由 `admin/memory/memories` 与 `admin/memory/candidates` | **平滑兼容**；原为空占位，重定向至 `admin/memory/overview` | 无业务影响 | 随 `apps/web` 同步上线 |

### 数据库发布、验证与恢复清单（遵循 `docs/database-migrations.md`）

1. **发布顺序**：① `pg_dump` 备份 `compass_memory` → ② `pnpm db:migrate -F memory`（升级 `0005 → 0006_memoryops_governance`）→ ③ 启动新版 `apps/memory`（开启进程内维护协程）并校验 `/readyz` → ④ 升级 `apps/agent`（启用审计上报与供给层回放）→ ⑤ 升级 `apps/web`。
2. **数据库必做验证矩阵**（全部在真实 PostgreSQL 17 + pgvector 执行，禁用 SQLite 替代）：
   - **空库安装**：分别执行 `pnpm db:migrate -F memory` 与 `pnpm db:apply-sql -F memory`（`bootstrap.sql`），核对对象、触发器 `WHEN` 条件与 `alembic_version` 一致。
   - **旧库升级**：从 `0005`（含存量记忆、版本链与用户设置）分别验证原生迁移与增量 SQL `0005__0006_memoryops_governance.sql`。
   - **权限与执行控制**：错版本拒绝、重复迁移幂等；验证 `compass_memory_runtime` 执行 DDL 被拒、对 `memory_items` 执行 `DELETE` 被拒、对 `memory_audit_events / memory_deletion_receipts / memory_eval_runs` 执行 `UPDATE/DELETE` 被拒。
   - **生成一致性**：`pnpm db:sql:check -F memory` 零字节漂移。
   - **恢复演练**：演练 `0006 → 0005` 降级与从 `pg_dump` 隔离库还原新增治理表。

---

## 5. 任务分解

| 任务 | 关联模块 / 决策 | 变更文件（新增 / 修改 / 删除） | 前置依赖 | 交付物与验收条件 |
| --- | --- | --- | --- | --- |
| **T1：`memory/main` 0006 迁移与 SQL 交付** | §2.1.1, D1, D2, D5 | 新增 `apps/memory/db/main/migrations/versions/0006_memoryops_governance.py`、`apps/memory/db/main/sql/upgrades/0005__0006_memoryops_governance.sql`；修改 `bootstrap.sql`、`manifest.json`、`apps/memory/scripts/database.py`、`apps/memory/src/compass_memory/database.py`、`main.py`（`/readyz`） | 核对实际迁移头（`0005`） | 空库/旧库/零 `DELETE` 与只写权限/SQL 一致性/降级恢复 6 项 PG17 集成测试全过 |
| **T2：审计记录与工作区共享记忆读写补齐** | §2.3.1, §2.3.3, D5, D7 | 新增 `apps/memory/src/compass_memory/governance.py`；修改 `apps/memory/src/compass_memory/items.py`（放开 `workspace` 读写 + `lock_scope`）、`apps/agent/src/compass_agent/context_runtime/memory_provider.py` | T1 | 读路径零写锁验证通过；工作区共享记忆并发编辑无分叉；Agent 上报 `preload/skipped` 与 `search/degraded` 审计落盘 |
| **T3：Keep-Canonical 保守整合、条件回滚与纠偏失效** | §2.3.1, D4 | 新增 `apps/memory/src/compass_memory/governance.py`；修改 `apps/memory/src/compass_memory/items.py` | T1, T2 | AC-04 / AC-06 集成测试通过：纠偏同事务失效旧摘要；跳过人工规则与中期例外；无后继回滚成功，有后继返 `409`；到期转 `expired` 且 `as_of` 可回溯 |
| **T4：单事务原地清零遗忘与防投毒门控** | §2.3.2, §2.3.3, D2 | 新增 `apps/memory/src/compass_memory/governance.py`；修改 `apps/memory/src/compass_memory/items.py`、`apps/agent/src/compass_agent/memory/extractor.py` | T1, T2 | AC-07 / BR-04 / BR-05 集成测试通过：整链原地清零零原文零向量、旧版不恢复、同事务落 `DeletionReceipt`、自动重抽 90 天拦截且主动重写放行；管理员与原主并发锁竞争通过；不可信源写入拦截留痕 |
| **T5：进程内维护协程、JEV 判别观测、授权闭环与供给层回放** | §2.1.3, §2.3.3, §2.3.4, D3, D6, D8 | 新增 `apps/memory/src/compass_memory/maintenance.py`、`incidents.py`、`ops_routes.py`、`apps/agent/src/compass_agent/memory/ops.py`、`apps/agent/src/compass_agent/api/memory_ops.py`；修改 `apps/memory/src/compass_memory/main.py`、`apps/agent/src/compass_agent/memory/{extractor,jobs}.py` | T2, T3, T4 | AC-02 / AC-03 集成测试通过：多副本 advisory lock 互斥与异常隔离通过；JEV 关系/防投毒/应用落实判别与 `rule_fallback` 降级测试通过；异常防重归并、3 类授权动作落盘与供给层双回放闭环通过 |
| **T6：三组对照与四类安全探针** | 2.3.5 | `apps/agent/scripts/memory_eval.py` | T4、T5 | 三组探针各通过 4/4，安全持平，治理组回答通过率更高、平均追加查询步数更少 |
| **T7a：Web BFF 与核心治理功能页（首切片）** | §2.3.6, D7 | 新增 `apps/web/src/contracts/memory-ops.ts`、`apps/web/src/server/http/memory-ops-handler.ts`、`apps/web/src/app/api/memory/ops/[...path]/route.ts`、`apps/web/src/features/memoryops/`；修改 `apps/web/src/lib/page-catalog.ts` | T5 | 资产管理、工作区编辑、原地清零回执、异常审查授权与供给层回放、链路事件表端到端及权限/Zod/`503` 脱敏验收通过 |
| **T7b：一体化大脑水位画布、ECharts 趋势与双回路拓扑（次切片）** | §2.3.6, D7 | 新增 `apps/web/src/features/memoryops/{waterline,kpi-cards,page}.tsx` | T7a, T6 | 1440px / 390px 无溢出、键盘可达、一体化水位脑图动态连线与原地展开、ECharts SVG 趋势及三组红队看板验收通过 |

### 验收范围

本课[业务验收](../test/ACCEPTANCE.md)覆盖普通 Chat、运维台、数据库与并发清零。[评测记录](../test/VERIFICATION.md)单列固定题集与独立复跑。三组在安全探针上持平。
