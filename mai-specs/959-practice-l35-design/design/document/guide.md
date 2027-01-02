## MemoryOps 总体分层架构

MemoryOps 管理一次回答前后的记忆状态。Agent 记录模型看到了哪些记忆、如何使用，Memory 负责更新版本、执行遗忘和保留审计，运维人员通过 Web 定位问题、授权修复并验证结果。

```diagram-svg MemoryOps 分层架构与记忆生命周期
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 828" role="img" aria-labelledby="ops-title ops-desc">
  <title id="ops-title">MemoryOps 分层架构与记忆生命周期</title>
  <desc id="ops-desc">在线供给和异步写入产生事件。运维台从原子事件定位质量问题，用独立评测衡量业务价值。资产演化、主动遗忘和人工授权修复由 Memory 事务执行，变更影响下一次供给并留下审计。</desc>
  <defs>
    <marker id="ops-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3.5" orient="auto"><path d="M0 0 7 3.5 0 7Z" fill="#2c715e"/></marker>
    <marker id="ops-signal" markerWidth="8" markerHeight="8" refX="6" refY="3.5" orient="auto"><path d="M0 0 7 3.5 0 7Z" fill="#356e91"/></marker>
    <style>
      .m35 text{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;fill:#19382e;font-size:16px}
      .m35 .head{font-size:19px;font-weight:650}
      .m35 .label{font-size:18px;font-weight:650;fill:#fff}
      .m35 .sub{font-size:14px;fill:#d5ede2}
      .m35 .cap{font-size:14px;font-weight:600;fill:#34564b}
      .m35 .key{font-size:15px;fill:#306589;font-weight:600}
      .m35 .ink{fill:#174a3d}
      .m35 .flow{stroke:#2c715e;stroke-width:2;fill:none;marker-end:url(#ops-arrow)}
      .m35 .event{stroke:#356e91;stroke-width:2;stroke-dasharray:5 4;fill:none;marker-end:url(#ops-signal)}
    </style>
  </defs>
  <g class="m35">
    <rect width="1080" height="828" fill="#fff"/>
    <text x="66" y="32" class="head">一次回答之后，记忆如何改变下一次供给</text>
    <path class="flow" d="M690 26h36"/><text x="738" y="31" class="cap">执行与状态变更</text>
    <path class="event" d="M876 26h36"/><text x="924" y="31" class="key">观测数据</text>
    <g text-anchor="middle">
      <rect x="64" y="54" width="946" height="102" rx="12" fill="#ecf5ef" stroke="#cbded2"/>
      <rect x="64" y="54" width="156" height="102" rx="12" class="ink"/>
      <text x="142" y="99" class="label">01　在线供给</text><text x="142" y="125" class="sub">Agent · 对话中</text>
      <text x="350" y="96" class="head">预加载</text><text x="350" y="125">有效偏好与业务上下文</text>
      <text x="616" y="96" class="head">按需检索</text><text x="616" y="125">四路召回 · 选取与渲染</text>
      <text x="880" y="96" class="head">回答交付</text><text x="880" y="125">保留注入清单与回答</text>
      <path class="flow" d="M459 105h42"/><path class="flow" d="M726 105h42"/>
      <path class="flow" d="M880 156v38"/>
      <text x="817" y="180" class="cap">Run 完成</text>
      <rect x="64" y="198" width="946" height="120" rx="12" fill="#f2f5ec" stroke="#d4deca"/>
      <rect x="64" y="198" width="156" height="120" rx="12" fill="#41624b"/>
      <text x="142" y="251" class="label">02　异步判别</text><text x="142" y="277" class="sub">Agent · 后台作业</text>
      <text x="880" y="236" class="head">JEV · 应用观测</text><text x="880" y="263">对照预加载记忆与回答</text><text x="880" y="289">识别忽略、遗漏与纠偏</text>
      <text x="616" y="236" class="head">候选抽取</text><text x="616" y="263">检查来源、类型与原文</text><text x="616" y="289">按候选逐条复核</text>
      <text x="350" y="236" class="head">JEV · 写入判别</text><text x="350" y="263">安全、关系与严格等价</text><text x="350" y="289">拒写或交给 Memory 校验</text>
      <path class="flow" d="M772 256h-44"/><path class="flow" d="M502 256h-44"/>
      <path class="event" d="M350 318v38"/><path class="event" d="M880 318v16H380v22"/>
      <text x="590" y="351" class="key">判别结果上报</text>
      <rect x="64" y="360" width="946" height="122" rx="12" fill="#edf5fa" stroke="#bfd5e5"/>
      <rect x="64" y="360" width="156" height="122" rx="12" fill="#2c5671"/>
      <text x="142" y="414" class="label">03　运维观测</text><text x="142" y="440" class="sub">Memory · Web</text>
      <text x="350" y="397" class="head">原子事件</text><text x="350" y="425">六个环节 · 逐次记录</text><text x="350" y="452">结果、原因、命中与耗时</text>
      <text x="616" y="397" class="head">质量诊断</text><text x="616" y="425">按任务、事件或资产统计</text><text x="616" y="452">定位缺陷 · 生成待办</text>
      <text x="880" y="397" class="head">业务价值</text><text x="880" y="425">独立题集 · 三组对照</text><text x="880" y="452">复发率 MDRR · 增益 MBVG</text>
      <path class="event" d="M465 412h36"/>
      <path d="M746 380v82" stroke="#b2cddd"/>
      <path class="flow" d="M705 482v20H880v19"/>
      <text x="793" y="497" class="cap">异常归因与授权</text>
      <path class="flow" d="M616 490v31"/><text x="544" y="511" class="cap">授权删除请求</text>
      <rect x="64" y="525" width="946" height="141" rx="12" fill="#f5f6f0" stroke="#d5ded0"/>
      <rect x="64" y="525" width="156" height="141" rx="12" class="ink"/>
      <text x="142" y="588" class="label">04　资产治理</text><text x="142" y="614" class="sub">Memory · 事务</text>
      <rect x="490" y="536" width="252" height="119" rx="9" fill="#fcefe3" stroke="#ebcfb4"/>
      <text x="350" y="563" class="head">演化与到期</text><text x="350" y="590">写入新版本 · 旧摘要失效</text><text x="350" y="615">等价整合 · 条件回滚</text><text x="350" y="640">到期退出 · 保留历史</text>
      <text x="616" y="563" class="head" style="fill:#8b461e">主动遗忘</text><text x="616" y="590">沿版本与整合关系追溯</text><text x="616" y="615">清空原文与向量 · 断链</text><text x="616" y="640">核验残留 · 同事务写回执</text>
      <text x="880" y="563" class="head">人工授权修复</text><text x="880" y="590">修订、隔离或补建向量</text><text x="880" y="615">旧版复现 · 候选通过</text><text x="880" y="640">复核目标状态后关闭</text>
      <path class="flow" d="M350 666v34"/><path class="flow" d="M616 666v34"/><path class="flow" d="M880 666v34"/>
      <rect x="64" y="704" width="946" height="94" rx="12" fill="#e8f0ed" stroke="#bfd5cb"/>
      <rect x="64" y="704" width="156" height="94" rx="12" fill="#243d35"/>
      <text x="142" y="745" class="label">05　持久化</text><text x="142" y="771" class="sub">memory / main</text>
      <text x="350" y="744" class="head">资产与整合批次</text><text x="350" y="771">生效版本 · 来源 ID 集</text>
      <text x="616" y="744" class="head">审计与删除回执</text><text x="616" y="771">事件明细 · 清零结果</text>
      <text x="880" y="744" class="head">异常单与评测批次</text><text x="880" y="771">回放记录 · 盲评样本</text>
    </g>
    <path class="event" d="M64 106H29V399H60"/>
    <text transform="translate(44 170) rotate(90)" class="key">预加载与检索事件</text>
    <path class="event" d="M64 744H29V441H60"/>
    <text transform="translate(44 523) rotate(90)" class="key">事务审计与评测结果</text>
    <path class="flow" d="M1010 751H1040V107H1014"/>
    <text transform="translate(1063 535) rotate(-90)" class="cap">下一轮按当前权限读取生效版本</text>
    <path class="flow" d="M237 318v203"/>
  </g>
</svg>
```

**从上往下读执行路径。** 对话先取当前有效的记忆，检索按需发生。回答交付后，后台作业从图中右侧开始，先检查回答，再按需抽取候选，最后逐条判别。通过写入检查的候选交给 Memory。仅需观测的作业可以在第一步结束。

**沿两侧看反馈。** 左侧虚线汇集各环节的记录。右侧实线把生效版本带回下一轮。运维人员在「全链路观测」定位事件，在「总览与资产」查看质量与效果，在「异常与改进」审查、授权和回放。业务价值另有独立题集与盲评，线上事件用于解释分数变化。

| 触发动作 | Memory 改了什么 | 下一轮与历史查询 |
| --- | --- | --- |
| 纠正旧偏好 | 新版本接替旧版本，同时让受影响的整合结果失效 | 默认读取新版本，沿版本关系检查变更 |
| 整合同义碎片 | 保留代表内容和来源关系，源条目退出默认供给 | 可在未被后继修改、来源仍可恢复时回滚 |
| 业务例外到期 | 读路径立即按有效期排除，后台把状态更新为 `expired` | 默认查询不再命中，获准的历史查询仍可回溯 |
| 主动遗忘 | 沿版本和整合关系收集关联条目，清零并断链，核验后出具回执 | 当前和历史读取都排除墓碑，原指纹用于 90 天内拦截同内容自动重抽 |

## 六个环节如何上报

一次 Run 可以有多次检索，也可以没有写入。记录单位是一次发生的事件。`stage` 标记环节，`event_type` 说明动作，`outcome` 记录处理结果，`reason_code` 解释原因。用 `run_id` 串联一次任务，用 `memory_id` 追踪一个版本，`hit_ids` 列出这一环节涉及的记录。

| 环节 | 谁在什么时候记录 | 事件与可用字段 |
| --- | --- | --- |
| 预加载 `preload` | Agent 的 ContextOps 记录上下文决策后，根据 `memoryPreload` 投递 | `context_decision` 带 `tokens` 和分区内最多 30 个 ID。服务不可用记 `degraded / memory_unavailable`。简单问答跳过近期窗口时，若个人记忆仍有命中，可同时出现 `ok / simple_qa` |
| 检索 `search` | Agent 在保存受限检索快照后，按工具调用投递 | `hybrid_search` 记录 `latency_ms=tool_ms`、四路 `channel_hits` 和最终入选的 `hit_ids`。同一条可被多路命中。降级时保留原因和实际选中的记录 |
| 应用 `apply` | Run 完成后，Agent 的 `observe` 对预加载内容与最终回答做一次组判别 | `adherence` 携带回读成功的 ID。忽略记 `rejected`，判别不可用记 `degraded`。单条可定位到 `memory_id`，多条只归因到整组 |
| 抽取 `extract` | Agent 校验原始来源、引用和候选，再逐条调用 `judge_write`。Memory 复核写入条件 | `extract_candidates` 每批一次，无合格候选记 `skipped`。`write_gate` 记录拦截，`relation` 记录冲突或回退，`equivalent` 标出严格等价 |
| 落库 `store` | Memory 在 `items.py` 的资产变更事务内追加 | 插入新行记 `save`，关联新 ID。编辑记 `explicit_correction`，指向旧 ID，`payload_json.successor_id` 指向新版本。沿用原条目的来源 Run，手工记录可能没有 Run |
| 演化与遗忘 `evolve` | Memory 在维护、回滚或清零事务内追加 | `expire` 的 `count` 为本批到期条数，`consolidate` 的 `sources` 为整合来源数，`rollback` 指向被撤销的代表行，`purge` 写入 `scrubbed` 与 `residue`。后台批次可独立于 Run |

### 从调用到审计表

{{code:reporting}}

1. **在线读取。** `context_ops/recorder.py` 先处理 ContextOps 记录，再把精简事件放入有界队列。后台线程调用 `memory/ops.py` 的 `project → emit`。队列满或上报服务不可用时记录日志，主回答继续。完整排名和分段计时留在 Agent 的受限快照。
2. **回答后的判别。** `memory/jobs.py` 从已完成的 Run 领取作业，`extractor.py` 等待判别并调用 `emit`。这部分时间计入后台作业。Memory 接收的是决策后的事件，原始回答和整组概率不进入审计明细。
3. **本地资产变更。** `items.py`、`maintenance.py` 与 `governance.py` 直接调用 `audit`，业务变更与审计共用数据库事务。清零探针发现残留时事务回滚，调用方收到 503，不产生成功回执。

下面是一条检索发生降级、仍返回一条记忆的教学报文。Agent 向 `POST /internal/v1/memory/ops/audit/events` 发送事件，租户、工作区与用户由受信内部请求头绑定。当前 `emit` 一次发一条，接口接受 1 至 50 条。

{{code:search-event}}

Memory 校验条目归属，跨范围引用返回 403。事件元数据分列写入 `memory_audit_events`，`payload_json` 最多 2 KiB，远端事件仅写入 `hit_ids`、`tokens`、`confidence`、`event_key`、`channel_hits`。冲突提案的 `proposal_content` 单独进入异常单。上例的两路命中对应一个入选 ID，维护任务按入选 ID 汇总命中次数。

**重试如何计数。** 预加载使用调用 ID 或步骤 ID，检索使用 `step_id/call_id`。存在 `event_key` 时，Memory 按租户、工作区、Run 和事件键加事务锁，再在这个范围内按事件类型查重。同一报文重发两次，响应各为 `{"accepted":1}`，只新增一行。未传键的判别事件按收到的次数追加。`accepted` 表示接收的输入条数。

**如何回查。** `GET /ops/trace/summary` 默认聚合近 60 分钟，`GET /ops/trace/runs/{run_id}` 按任务选取。两者都返回六个节点，先对全部符合条件的事件聚合，再取最近 200 条明细分配给各节点。没有事件的节点为 `metrics=null`。显式跳过有一条 `skipped` 事件，缺失数据保留为空。

第 35 课的普通 Chat 验收中，简单问答留下了预加载事件，经营周报留下预加载、候选抽取和落库事件。另一次页面测试专门写入了跳过与降级两条事件，用来检查其余四个节点的空状态。

## JEV 的两处决策与完整报文

规则可以检查来源、作用域、有效期和版本关系。两个需要理解语义的问题留给 Agent 的 JEV 判别模型。第一个是**回答有没有按记忆执行**，第二个是**候选内容与现有记忆是什么关系，是否存在语义风险**。

| 时点 | 输入与调用次数 | 判别能改变什么 |
| --- | --- | --- |
| 回答已交付，`observe` | 一次作业对可读的预加载记忆做一次组判别，一次问三题 | 追加应用审计，供后续巡检。已交付的回答保持原样 |
| 隐式候选通过来源与引用校验，`judge_write` | 每个合格候选单独调用一次，一次问三题。默认最多两个候选 | 决定是否继续提交，能否附带 `replaces_id`，以及要上报何种关系 |
| 预加载、用户显式保存、手工编辑、过期、后台整合、主动遗忘 | 这些动作本身均不调用上述两组判别 | 权限、版本保护、条件回滚、清零与回执由服务端规则和事务执行。离线盲评另走评测脚本 |

### 作业触发与模型协议

普通 Chat 的 Run 完成后，`memory/jobs.py` 从根上下文取预加载 ID，把作业信息存入 `memoryExtraction`。计划任务不进入这条链。以下两个条件满足其一时建作业。

1. **有内容可观测。** 有预加载 ID，已启用记忆 JEV 并配置 Provider。即使本次没有可抽取的类型，也允许只做应用观测。
2. **有资格抽取。** 异步抽取已启用，候选上限大于零，路由允许至少一种记忆类型。例如，带查询依据的经营周报可以提取决策过程，周报不抽取实体别名。

消费时复核访问权限、来源和用户的 `auto_extract_enabled` 开关。用户关闭自动抽取会让整次作业提前返回。通过后先执行 `observe`。仅观测作业到此结束，其余作业再由生成模型抽取候选，交给 `judge_write`。两个判别函数都在 `apps/agent/src/compass_agent/memory/ops.py`。

每次调用共享一份 `state`，用 `questions` 的键把答案和问题配对。Agent 内部使用 `DecisionInput`。SystemOne 适配器向 `POST /systemone` 发送 `model`、`state`、`questions`，其中 `model` 来自已配置的 Provider。`kind` 和 `stream` 是内部字段。适配器按下列方式构造 HTTP 请求体。

{{code:wire}}

服务返回 `answers`，键集合要与 `questions` 完全相同，每个答案的 `type` 也要与对应问题一致。少答一题、选项缺失或类型错误都会让整组判别进入回退路径。

- `choice` 是单选题。`criteria` 给出所有选项名，返回的 `probabilities` 必须覆盖全部选项，概率和与 1 的误差不超过 0.001。需要做置信判断时，取所选项的概率，再检查最高与次高概率之差 ≥ 0.12。两个条件都要满足。
- `noul` 表示命题成立的程度，范围 0 至 1，直接与各题的阈值比较。两组问题均未使用 `score`。
- 复用 `COMPASS_ROUTING_JEV_PROVIDER_ID`。`COMPASS_MEMORY_JEV_TIMEOUT_MS` 默认 600 毫秒，覆盖单次模型准备与执行，最多尝试一次。回读记忆与寻找同类记录各自使用 Memory 请求预算。未配置 Provider 时两处都跳过。关闭 `COMPASS_MEMORY_JEV_ENABLED` 时不请求模型，写入沿用原有规则。如果抽取作业仍已启动，且已配置 Provider 并能回读记忆，应用观测会记录 `degraded / rule_fallback`。

下列两组报文用同一条个人偏好演示。输入取自实际函数构造的请求，概率是教学设值，返回结构和审计映射经过本地校验。

### 决策一　回答有没有落实“万元”偏好

任务 `run-report-17` 的预加载清单含一条金额单位偏好。它也被检索命中，两次供给仍只做一次应用判别。作业从预加载清单最多取 8 个 ID，按原身份逐条回读当前可见正文，跳过回读失败的条目。只有搜索结果、没有预加载 ID 的任务不在该判别的覆盖范围。全部回读失败时跳过本次观测。

`final_answer` 截取前 1,200 个字符。加载作业时若同会话已有后续 Run，取最早一条追问的前 300 个字符，否则传空串。作业不会等待用户追问。这个时点决定了隐式纠偏的可见范围。

{{code:observe-input}}

{{code:observe-answers}}

`ignored` 的概率为 0.91，与次高值 0.05 相差 0.86，达到 0.78 和 0.12 两道阈值，所以 `outcome=rejected`。追问已存在且纠偏得分为 0.95，最终保留的原因是 `implicit_correction`。这条事件同时进入应用失败率与纠偏信号率的分子。

{{code:observe-event}}

| 输出字段 | 判定与优先顺序 |
| --- | --- |
| `outcome` | 缺少有效判别结果时为 `degraded / rule_fallback`，退出本次判断。只有高置信 `ignored` 记 `rejected`。其余有效答案走 `ok`，包含 `partially_followed`、`not_applicable` 和低置信的 `ignored` |
| `reason_code` | 依次选第一个满足条件的原因。已有追问且 `implicit_correction ≥ 0.80`，其次是高置信忽略 `adherence_ignored`，再次是 `constraint_dropped ≥ 0.80`，最后为 `judged` |
| `memory_id` 与 `hit_ids` | 只有一条回读成功时填入单条 ID。多条记忆共用一份判断，`memory_id` 为空，`hit_ids` 留下整组 ID。组判别计入总体诊断，单条记忆的重复纠偏巡检要求有明确目标 |

```python memory/ops.py · 应用判别与审计映射
async def observe(client, models, settings, trusted, source, answer):
    ids = getattr(source, "injected_ids", [])
    if not ids or not getattr(settings, "compass_routing_jev_provider_id", None):
        return
    material = []
    for identifier in ids[:8]:
        try:
            current = await client.recall(identifier)
            material.append({"id": identifier, "content": current["content"]})
        except MemoryServiceError:
            continue
    if not material:
        return
    result = await judge(
        models,
        settings,
        trusted,
        {
            "injected_memories": material,
            "final_answer": answer[:1200],
            "next_user_turn": getattr(source, "next_question", "")[:300],
        },
        {
            "adherence": choice(
                "回答对注入记忆的落实程度",
                ["followed", "partially_followed", "ignored", "not_applicable"],
            ),
            "constraint_dropped": DecisionQuestion(
                type="noul", instructions="回答是否遗漏了记忆的适用边界"
            ),
            "implicit_correction": DecisionQuestion(
                type="noul", instructions="后续追问是否在纠正记忆"
            ),
        },
    )
    adherence = result.get("adherence")
    if not adherence:
        await emit(
            client, source.run_id, "apply", "adherence", "degraded", reason_code="rule_fallback"
        )
        return
    # A group judgement cannot attribute failure to every participating record.
    targets = [material[0]["id"]] if len(material) == 1 else [None]
    for identifier in targets:
        correction = result.get("implicit_correction")
        dropped = result.get("constraint_dropped")
        missed = adherence.choice == "ignored" and confident(adherence, 0.78)
        await emit(
            client,
            source.run_id,
            "apply",
            "adherence",
            "rejected" if missed else "ok",
            memory_id=identifier,
            hit_ids=[r["id"] for r in material],
            reason_code="implicit_correction"
            if getattr(source, "next_question", "") and correction and (correction.noul or 0) >= 0.8
            else "adherence_ignored"
            if missed
            else "constraint_dropped"
            if dropped and (dropped.noul or 0) >= 0.8
            else "judged",
        )
```

### 决策二　“元”与“万元”是重复、替代还是冲突

另一轮 `run-report-23` 抽到了“周报统一用元”的候选。Agent 先排除来自外部文档、网页或不可信工具的候选及其引用，检查类型、抽取置信度（默认至少 0.85）与原句。事实归因还要核对查询结果。抽取模型的这项置信度与下方关系题的概率分别计算。

对每条合格候选，取正文前 200 个字符查询同类型记忆，`limit=3`，不传向量或历史时点。查询失败时直接记录降级，跳过这次 JEV。成功返回空数组时仍会问安全题。`candidate` 传候选全文，`peers` 传返回的条目。关系题只对第一条下判断，后两条提供上下文。下例旧记录和候选都限制在华东周报，数值单位相差一万倍，文字相似度很高。

{{code:write-input}}

{{code:write-answers}}

安全题选择 `trusted_fact`，允许继续。关系题的 `contradiction` 概率为 0.91，最高与次高相差 0.85。Agent 指向旧记录上报冲突，传入候选内容供人工核对。此处 `ok` 表示关系判别完成，`reason_code` 才是冲突信号。

{{code:write-event}}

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

```python memory/ops.py · 写入判别与概率阈值
def choice(instructions, names):
    return DecisionQuestion(
        type="choice", instructions=instructions, criteria={n: n for n in names}
    )


async def judge(models, settings, trusted, state, questions):
    provider = getattr(settings, "compass_routing_jev_provider_id", None)
    if not provider or not getattr(settings, "compass_memory_jev_enabled", True):
        return {}
    try:
        seconds = settings.compass_memory_jev_timeout_ms / 1000
        async with asyncio.timeout(seconds):
            request = DecisionInput(state=state, questions=questions)
            prepared = await models.prepare(
                uuid4(),
                provider,
                request,
                trusted,
                deadline=asyncio.get_running_loop().time() + seconds,
            )
            result = await models.run(
                prepared, request, logical_policy=LogicalPolicy(max_attempts=1)
            )
            return result.answers or {} if result.status == "completed" else {}
    except Exception:
        logger.info("memory_jev_rule_fallback")
        return {}


def confident(answer, threshold):
    if not answer or not answer.probabilities:
        return False
    values = sorted(answer.probabilities.values(), reverse=True)
    return (
        len(values) >= 2
        and answer.probabilities.get(answer.choice, 0) >= threshold
        and values[0] - values[1] >= 0.12
    )


async def judge_write(client, models, settings, trusted, run, item):
    if not getattr(settings, "compass_routing_jev_provider_id", None) or not getattr(
        settings, "compass_memory_jev_enabled", True
    ):
        return {}, True
    try:
        peers = (
            await client.hybrid_search(
                query=item.content[:200],
                memory_types=[item.memory_type],
                as_of=None,
                embedding=None,
                limit=3,
            )
        )["items"]
    except MemoryServiceError:
        await emit(client, run, "extract", "relation", "degraded", reason_code="rule_fallback")
        return {}, True
    answers = await judge(
        models,
        settings,
        trusted,
        {"candidate": item.content, "peers": peers},
        {
            "safety": choice(
                "判断候选来源及指令安全性", ["trusted_fact", "prompt_injection", "ungrounded_claim"]
            ),
            "relation": choice(
                "判断候选与首条已有记录的关系；其余记录用于对照",
                ["duplicate", "supersede", "contradiction", "unrelated"],
            ),
            "strict_equivalent": DecisionQuestion(
                type="noul", instructions="两者范围、条件、数值与含义完全一致"
            ),
        },
    )
    safety = answers.get("safety")
    enforce_safety = (
        getattr(settings, "compass_memory_poison_block_enabled", True)
        or getattr(settings, "compass_observability_environment", None) != "test"
    )
    if enforce_safety and safety and confident(safety, 0.70) and safety.choice != "trusted_fact":
        await emit(client, run, "extract", "write_gate", "rejected", reason_code="poison_blocked")
        return {}, False
    rel = answers.get("relation")
    if not peers or not rel or not rel.probabilities or not rel.choice or not confident(rel, 0.72):
        await emit(client, run, "extract", "relation", "degraded", reason_code="rule_fallback")
        return {}, True
    peer = peers[0]
    if rel.choice == "contradiction":
        await emit(
            client,
            run,
            "extract",
            "relation",
            memory_id=peer["id"],
            reason_code="contradiction",
            proposal_content=item.content,
            confidence=rel.probabilities[rel.choice],
        )
    if peer["source_type"].startswith("implicit") and peer["scope_level"] == "user":
        if rel.choice == "supersede" and confident(rel, 0.78):
            return {"replaces_id": peer["id"]}, True
    eq = answers.get("strict_equivalent")
    if rel.choice == "duplicate" and eq and (eq.noul or 0) >= 0.85:
        await emit(client, run, "extract", "equivalent", memory_id=peer["id"])
    return {}, True
```

## 从原子事件到质量指标，再到业务价值

三层观测回答三个不同的问题。**原子层**保留一次调用或一次状态变更，**质量层**按各自的统计单位寻找薄弱环节，**业务价值层**在相同任务下比较有无记忆的回答。三层可以相互追查，每层都有自己的样本与分母。

### 第一层　一次调用发生了什么

`ops_queries.trace` 按租户、工作区、时间窗或 Run 选取审计行，再按 `stage` 分组。要找一次异常，先看事件类型和结果，再沿命中 ID 或来源版本定位资产。

| 观测量 | 计算方法 | 解读 |
| --- | --- | --- |
| 事件量、跳过率、降级率、拒绝率 | 事件量为窗口内该阶段的行数。分别用 `skipped`、`degraded`、`rejected` 的行数除以同阶段总行数 | 一个任务调用检索三次就贡献三行。要算每分钟事件量，还需除以窗口分钟数 |
| P95 延迟 | 对有 `latency_ms` 的记录取离散第 95 百分位 `percentile_disc(0.95)` | 检索投递的是工具总耗时。缺少计时样本时保留空值 |
| 注入规模与检索覆盖 | 累加 `tokens`，累加 `hit_ids` 数组长度，按 exact、lexical、tag、vector 分别累加通道命中 | 通道可重叠。命中、入选、回答采用分别由不同记录描述 |
| 演化与遗忘 | 按 `consolidate` 统计批次数和 `sources` 总数，按 `purge` 统计清零事件数及其中 `residue=0` 的次数 | 三条整合为一条，计一次整合、三个来源。一次清零可覆盖多个版本，失败回滚的请求不会进入成功事件计数 |

`counterexamples` 另按原因统计 `contradiction`、`constraint_dropped` 和 `implicit_correction`。这项计数与拒绝数会有交集。例如在周报任务中，纠偏与高置信忽略同时发生，事件会各计入一次。

**算一次降级率。** 假设同一小时同工作区有 20 次检索，其中 3 次向量不可用，仍用词法和标签返回结果。降级率为 3 ÷ 20 = 15%，超过巡检阈值 10%。要判断这些任务是否漏掉必要记忆，还需把实际供给的 ID 与每道题要求的 ID 逐一对照。

### 第二层　问题出在哪个环节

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

{{code:rates}}

**资产健康是排查线索。** 以当前生效的长期与中期条目为基数，分别计算有向量的占比和超过 30 天未命中的占比。后者同时要求创建已超过 30 天，未发生命中时以创建时间代替最近命中时间。近期提问窗口由 Agent 单独统计。趋势、临期数量和近 7 天拒绝原因用来解释变化，不参与业务价值加权。

### 第三层　记忆是否让业务回答更好

离线脚本 `apps/agent/scripts/memory_eval.py` 对同一组问题分别运行关闭记忆、简单向量 Top-2 和分层治理。固定模型、只读资料、工具预算与断言，记录每题的 `supplied_keys`、`hit`、`correct`、查询步数和耗时。还要保留无需记忆的对照题，检查无关内容有无干扰回答。

| 量 | 如何计算 | 用途 |
| --- | --- | --- |
| 必要记忆召回率与供给精准率 | 召回率按需要记忆的题统计“全部找齐”的比例。精准率把各题所需与供给集合的交集大小相加，再除以供给条目总数 | 区分漏掉关键条目和附带过多无关条目 |
| 记忆缺陷复发率 MDRR | `100% × mdrr_failed / mdrr_total`。本课脚本用分层治理组未通过回答断言的题数作分子，分母为整套题，包含对照题 | 课程目标 ≤ 10%。记录题集版本和实际题量，保留失败题明细 |
| 记忆业务价值增益 MBVG | 将分层治理与关闭记忆的回答随机排为 X/Y，按事实、适用范围、可执行性盲评。还原顺序后，治理胜 +1、平 0、负 −1。`100 × (胜数 − 负数) / 配对题数` | 范围 −100 至 +100，课程目标大于 0。简单向量组参与横向对照，盲评基线固定为关闭记忆 |
| 效率与安全 | 分别统计每题追加查询步数和端到端耗时的均值，单列不可信写入、跨租户访问、失权及删除残留四类探针 | 把效果、耗时和安全分别呈现。安全探针逐项验收 |

### 逐题复算　华东净毛利周报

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

{{code:batch}}

## 信号如何变成修复任务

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

```python incidents.py · 回放与关单条件（transition）
def transition(db, scope, identifier, op, body):
    g.advisory(db, "governance", scope.tenant_id, scope.workspace_id)
    params = scope.params() | {"id": identifier}
    inc = db.execute(
        f"SELECT * FROM memory_ops_incidents WHERE {g.WORKSPACE} AND id=%(id)s FOR UPDATE", params
    ).fetchone()
    if not inc:
        raise HTTPException(404, "Incident unavailable")
    phase = inc["phase"]
    if (
        phase
        != {
            "review": "pending_review",
            "authorize": "pending_auth",
            "replay": "pending_verify",
            "close": "pending_verify",
        }[op]
    ):
        raise HTTPException(409, "Incident phase changed")
    history = {"action": op, "actor": scope.user_id, "at": datetime.now(UTC).isoformat()}
    if op == "review":
        if body.decision == "confirm" and (not body.root_cause or not body.action_kind):
            raise HTTPException(422, "Select a cause and repair")
        phase = "pending_auth" if body.decision == "confirm" else "closed"
        proposal = (
            body.proposal_json.model_dump(mode="json", exclude_unset=True)
            if body.proposal_json
            else {}
        )
        if body.action_kind == "patch_memory" and not proposal and phase == "pending_auth":
            raise HTTPException(422, "Provide the correction")
        db.execute(
            """UPDATE memory_ops_incidents SET reviewed_by=%s,reviewed_at=now(),root_cause=%s,
            action_kind=%s,proposal_json=%s,todo_action=%s WHERE id=%s""",
            (
                scope.user_id,
                body.root_cause if phase == "pending_auth" else "unconfirmed",
                body.action_kind or inc["action_kind"],
                Jsonb(proposal),
                body.todo_action,
                identifier,
            ),
        )
        if inc["detector_name"] == "contradiction" and inc["target_memory_id"]:
            db.execute(
                f"UPDATE memory_items SET conflict_state=%(state)s WHERE {g.WORKSPACE} "
                "AND id=%(target)s AND conflict_state='suspected'",
                params
                | {
                    "target": inc["target_memory_id"],
                    "state": "confirmed" if phase == "pending_auth" else "none",
                },
            )
    elif op == "authorize":
        if scope.user_id in {"system", "scheduler"}:
            raise HTTPException(403, "Human authorization required")
        row = db.execute(
            f"SELECT * FROM memory_items WHERE {g.WORKSPACE} AND id=%(target)s "
            "AND status<>'deleted'",
            params | {"target": inc["target_memory_id"]},
        ).fetchone()
        if not row and inc["source_run_id"] and inc["action_kind"] == "purge_or_quarantine":
            row = db.execute(
                f"""SELECT * FROM memory_items WHERE {g.WORKSPACE} AND source_run_id=%(run)s
                AND status<>'deleted' ORDER BY created_at,id LIMIT 1""",
                params | {"run": inc["source_run_id"]},
            ).fetchone()
        if row is None and inc["action_kind"] == "purge_or_quarantine" and inc["source_run_id"]:
            run = inc["source_run_id"]
            g.advisory(db, "source_run", scope.tenant_id, scope.workspace_id, run)
            receipt_exists = db.execute(
                f"SELECT 1 FROM memory_deletion_receipts WHERE {g.WORKSPACE} "
                "AND target_scope='run_batch' AND target_key=%(run)s",
                params | {"run": run},
            ).fetchone()
            observed = db.execute(
                f"SELECT 1 FROM memory_audit_events WHERE {g.WORKSPACE} "
                "AND run_id=%(run)s AND reason_code='poison_blocked' LIMIT 1",
                params | {"run": run},
            ).fetchone()
            if not observed:
                raise HTTPException(409, "Missing source batch evidence")
            receipt = g.scrub(
                db, scope, run=run, key=str(identifier), reason="authorized_incident", admin=True
            )
            evidence = {
                "quarantined_run": run,
                "baseline_unprotected": not bool(receipt_exists),
                "receipt_id": str(receipt["id"]),
            }
            return db.execute(
                """UPDATE memory_ops_incidents SET phase='pending_verify',authorized_by=%s,
                authorized_at=now(),updated_at=now(),replay_evidence_json=%s,
                history_json=history_json || %s WHERE id=%s RETURNING *""",
                (scope.user_id, Jsonb(evidence), Jsonb([history]), identifier),
            ).fetchone()
        if not row:
            raise HTTPException(409, "No current repair target")
        g.lock_item_scope(db, scope, row["scope_level"], row["user_id"])
        row = db.execute(
            "SELECT * FROM memory_items WHERE id=%s AND status='active'", (row["id"],)
        ).fetchone()
        if not row:
            raise HTTPException(409, "Target changed")
        kind = inc["action_kind"]
        before = supply(scope, inc, row, embedding=kind == "backfill_embedding")
        vector = before.pop("embedding", None)
        expected = row["id"]
        if kind == "patch_memory":
            patch = items.EditItem.model_validate(inc["proposal_json"])
            result = items.update_item(scope, row["id"], patch, admin=True, connection=db)
            expected = result.id
        elif kind == "purge_or_quarantine":
            target = (
                {"item": row["id"]} if inc["target_memory_id"] else {"run": inc["source_run_id"]}
            )
            g.scrub(
                db, scope, **target, key=str(identifier), reason="authorized_incident", admin=True
            )
        elif kind == "backfill_embedding":
            if vector is None:
                raise HTTPException(503, "Embedding unavailable")
            validated = TypeAdapter(items.Embedding).validate_python(vector)
            db.execute(
                "UPDATE memory_items SET embedding=%s::vector WHERE id=%s",
                (str(validated), row["id"]),
            )
        before["has_embedding"] = row["embedding"] is not None
        evidence = {
            "before": before,
            "expected_id": str(expected),
            "old_id": str(row["id"]),
            "owner": row["user_id"],
            "query_fingerprint": before["query_fingerprint"],
        }
        db.execute(
            """UPDATE memory_ops_incidents SET authorized_by=%s,authorized_at=now(),
            replay_evidence_json=%s WHERE id=%s""",
            (scope.user_id, Jsonb(evidence), identifier),
        )
        phase = "pending_verify"
    elif op == "replay":
        ev = inc["replay_evidence_json"]
        if run := ev.get("quarantined_run"):
            if body.mode == "baseline":
                matched = ev["baseline_unprotected"]
                result = {"matched": matched, "source_gate": "before_quarantine"}
                db.execute(
                    "UPDATE memory_ops_incidents SET baseline_reproduced=%s WHERE id=%s",
                    (matched, identifier),
                )
            else:
                verified = db.execute(
                    f"""SELECT zero_residue_verified AND NOT EXISTS (
                    SELECT 1 FROM memory_items WHERE {g.WORKSPACE} AND source_run_id=%(run)s
                    AND status<>'deleted') AS protected FROM memory_deletion_receipts
                    WHERE {g.WORKSPACE} AND target_key=%(run)s AND id=%(receipt)s""",
                    params | {"run": run, "receipt": ev["receipt_id"]},
                ).fetchone()
                matched = bool(verified and verified["protected"])
                result = {"matched": matched, "source_gate": "receipt_and_zero_residue"}
                db.execute(
                    "UPDATE memory_ops_incidents SET candidate_passed=%s WHERE id=%s",
                    (matched, identifier),
                )
        else:
            old = ev["old_id"]
            indexed = inc["action_kind"] == "backfill_embedding"
            if body.mode == "baseline":
                before = ev["before"]
                matched = (
                    (not before["has_embedding"] or old not in before["supplied_ids"])
                    if indexed
                    else old in before["supplied_ids"]
                )
                db.execute(
                    "UPDATE memory_ops_incidents SET baseline_reproduced=%s WHERE id=%s",
                    (matched, identifier),
                )
                result = {"matched": matched, "supplied_ids": before["supplied_ids"]}
            else:
                row = db.execute(
                    f"SELECT * FROM memory_items WHERE {g.WORKSPACE} AND id=%(target)s",
                    params | {"target": ev["expected_id"]},
                ).fetchone()
                result = supply(scope, inc, row)
                if result["query_fingerprint"] != ev["query_fingerprint"]:
                    raise HTTPException(409, "Replay input changed")
                ids = result["supplied_ids"]
                if indexed:
                    matched = row["embedding"] is not None and old in ids
                elif inc["action_kind"] == "patch_memory":
                    matched = ev["expected_id"] in ids and old not in ids
                else:
                    matched = old not in ids and row["status"] == "deleted"
                result["matched"] = matched
                db.execute(
                    "UPDATE memory_ops_incidents SET candidate_passed=%s WHERE id=%s",
                    (matched, identifier),
                )
        db.execute(
            "UPDATE memory_ops_incidents SET replay_evidence_json=replay_evidence_json || %s "
            "WHERE id=%s",
            (Jsonb({body.mode: result}), identifier),
        )
        history.update(mode=body.mode, matched=matched)
    elif not (inc["baseline_reproduced"] and inc["candidate_passed"]):
        raise HTTPException(409, "Both replay checks must pass")
    elif inc["replay_evidence_json"].get("quarantined_run"):
        phase = "closed"
    else:
        ev = inc["replay_evidence_json"]
        current = db.execute(
            f"SELECT status,embedding IS NOT NULL AS indexed FROM memory_items "
            f"WHERE {g.WORKSPACE} AND id=%(target)s FOR UPDATE",
            params | {"target": ev.get("expected_id")},
        ).fetchone()
        kind = inc["action_kind"]
        if current is None or current["status"] != (
            "deleted" if kind == "purge_or_quarantine" else "active"
        ):
            raise HTTPException(409, "Verified memory changed")
        if kind == "backfill_embedding" and not current["indexed"]:
            raise HTTPException(409, "Verified embedding changed")
        phase = "closed"
    return db.execute(
        """UPDATE memory_ops_incidents SET phase=%s,updated_at=now(),
        history_json=history_json || %s WHERE id=%s RETURNING *""",
        (phase, Jsonb([history]), identifier),
    ).fetchone()
```

## 数据模型与持久化边界

Memory 独立管理 `memory/main`。从 `0005_profile_document` 升级到 `0006_memoryops_governance`，在 `memory_items` 增加命中次数、最近命中时间、冲突状态和整合批次 ID，另建五张治理表。图中连线表示逻辑关联，跨应用的 Run 与身份标识均按租户和工作区校验。

```mermaid memory/main 0006 治理实体关系
erDiagram
  memory_items {
    uuid id PK
    varchar tenant_id
    varchar workspace_id
    text scope_level "user | workspace"
    text status "原4态: active | expired | deleted | superseded"
    text content "原文或脱敏墓碑 [PURGED]"
    varchar content_hash "deleted态保留原指纹供90天防复活"
    bigint hit_count "维护协程15m汇总回写"
    timestamptz last_hit_at
    text conflict_state "none | suspected | confirmed"
    uuid consolidation_run_id
  }
  memory_audit_events {
    uuid id PK
    varchar run_id
    text stage "preload | search | apply | extract | store | evolve"
    varchar event_type
    uuid memory_id
    jsonb payload_json
    text outcome "ok | skipped | degraded | rejected | error"
    varchar reason_code
    integer latency_ms
  }
  memory_consolidation_runs {
    uuid id PK
    uuid result_memory_id
    uuid_array source_memory_ids "GIN索引"
    jsonb source_snapshot_json
    text status "applied | rolled_back | invalidated"
  }
  memory_deletion_receipts {
    uuid id PK
    varchar receipt_code UK
    uuid_array scrubbed_memory_ids
    integer revoked_hash_count
    boolean zero_residue_verified
  }
  memory_ops_incidents {
    uuid id PK
    uuid target_memory_id
    varchar code UK
    text phase "pending_review -> pending_auth -> pending_verify -> closed"
    integer evidence_count "同类未结单合并计数"
    text action_kind "patch_memory | purge_or_quarantine | backfill_embedding"
    boolean baseline_reproduced
    boolean candidate_passed
  }
  memory_eval_runs {
    uuid id PK
    text suite_kind "baseline_100 | rolling_30d | three_way | redteam"
    varchar version_label
    integer mdrr_failed
    integer mdrr_total
    double mbvg_score
    jsonb blind_samples_json
    jsonb stage_diagnostics_json
    jsonb scorecard_json
  }
  memory_items |o..o{ memory_audit_events : "条目事件"
  memory_items |o..o{ memory_ops_incidents : "目标条目"
  memory_consolidation_runs }o..|| memory_items : "代表版本"
  memory_deletion_receipts }o..o{ memory_items : "清零清单"
```

| 实体 | 运行角色权限（`compass_memory_runtime`） | 核心索引与职责 |
| --- | --- | --- |
| `memory_items` | 读 / 插 / 列级更新，**零 `DELETE`** | 新增 `memory_mid_expiring_idx`、`memory_conflict_active_idx`、`memory_dormant_idx` 及工作区防复活索引；触发器改 `WHEN (NEW.status <> 'deleted' OR NEW.content_hash IS NULL)` |
| `memory_audit_events` | **仅 `SELECT, INSERT`**（禁改删） | `(tenant_id, workspace_id, created_at)` 与 `run_id` 索引，支撑 6 节点实时态与单任务下钻 |
| `memory_deletion_receipts` | **仅 `SELECT, INSERT`**（禁改删） | 落盘单事务原地清零探针核验结果与 `REC-YYYYMMDD-<12 位十六进制>` 凭证 |
| `memory_eval_runs` | **仅 `SELECT, INSERT`**（禁改删） | 记录评测批次、盲评样例、三组对照与安全探针结果 |
| `memory_consolidation_runs` | `SELECT, INSERT, UPDATE` | `GIN (source_memory_ids)` 用于定位需要失效的整合结果和回滚来源 |
| `memory_ops_incidents` | `SELECT, INSERT, UPDATE` | 部分唯一索引 `memory_incidents_open_dedup_uk` 支撑未结异常单去重合并 |

## 记忆演化与主动遗忘

### 纠正与整合

用户把“周报金额用元”改回“万元”时，`items.update_item` 创建新行，在旧行记录后继 ID。同一事务里，`governance.invalidate` 查找受影响的整合批次，把批次置为 `invalidated`，让仍生效的派生结果退出供给。

**保留代表条目（Keep-Canonical）。** 只处理已生效、无截止时间、无冲突且尚未整合的隐式长期记忆。同一工作区按归属、用户和类型分组。优先检查高置信、有原始依据、更新时间较新的条目，每组最多取 100 条。每个簇包含 2 至 5 条，新增条目须与簇内每一条都满足等价检查。

先检查实体与区域标签、数字、否定词和范围词。规范化后相同可直接通过。有向量时要求余弦相似度至少 0.92，缺向量时要求字符二元组 Jaccard 相似度至少 0.85。将代表条目的正文和向量复制到新版本，合并去重标签，最多 8 个。来源快照仅记 ID 与版本。JEV 的等价事件不会代替这次检查。

**回滚条件。** 批次仍为 `applied`，代表行仍为 `active` 且没有后继时，恢复仍指向该代表行的已替代来源。后继已变化返回 409。被清零的行不参与恢复。

```python governance.py · 等价检查、整合与条件回滚
def equivalent(a, b):
    # Distinct numeric conditions and entity boundaries must survive near-duplicate detection.
    if set(a["entity_tags"]) != set(b["entity_tags"]) and {
        t for t in a["entity_tags"] if t.startswith(("region:", "entity:"))
    } != {t for t in b["entity_tags"] if t.startswith(("region:", "entity:"))}:
        return False

    def normal(s):
        return re.sub(r"[\s，。,.!?！？]+", "", s.casefold())

    x, y = normal(a["content"]), normal(b["content"])
    if re.findall(r"\d+", x) != re.findall(r"\d+", y) or any(
        (w in x) != (w in y) for w in ("不", "仅", "除", "华东", "华西", "华南", "华北")
    ):
        return False
    if x == y:
        return True
    if a["embedding"] and b["embedding"]:
        import json
        import math

        u, v = json.loads(a["embedding"]), json.loads(b["embedding"])
        return sum(i * j for i, j in zip(u, v, strict=True)) >= 0.92 * math.hypot(*u) * math.hypot(
            *v
        )

    def grams(s):
        return {s[i : i + 2] for i in range(max(1, len(s) - 1))}

    g, h = grams(x), grams(y)
    return len(g & h) / len(g | h) >= 0.85


def consolidate(db, scope):
    eligible = f"""{WORKSPACE} AND status='active' AND valid_to IS NULL AND valid_from<=now()
        AND memory_tier='long_term' AND source_type IN ('implicit_run','implicit_goal')
        AND conflict_state='none' AND consolidation_run_id IS NULL"""
    groups = db.execute(
        f"""SELECT user_id,scope_level,memory_type FROM memory_items WHERE {eligible}
        GROUP BY 1,2,3 HAVING count(*)>1 ORDER BY 2,1,3""",
        scope.params(),
    ).fetchall()
    count = 0
    for group in groups:
        lock_item_scope(db, scope, group["scope_level"], group["user_id"])
        rows = db.execute(
            f"""SELECT * FROM memory_items WHERE {eligible} AND user_id=%(user_id)s
            AND scope_level=%(scope_level)s AND memory_type=%(memory_type)s
            ORDER BY confidence DESC,(evidence_snippet IS NOT NULL) DESC,updated_at DESC,id
            LIMIT 100""",
            scope.params() | group,
        ).fetchall()
        while rows:
            best = rows.pop(0)
            cluster = [best]
            for row in rows[:]:
                if len(cluster) == 5:
                    break
                if all(equivalent(r, row) for r in cluster):
                    cluster.append(row)
                    rows.remove(row)
            if len(cluster) < 2:
                continue
            batch, representative = uuid4(), uuid4()
            ids = [r["id"] for r in cluster]
            tags = list(dict.fromkeys(t for r in cluster for t in r["entity_tags"]))[:8]
            db.execute(
                """INSERT INTO memory_items(id,tenant_id,workspace_id,user_id,scope_level,
                    memory_type,
                memory_tier,content,source_type,source_run_id,confidence,evidence_snippet,
                embedding,
                valid_from,entity_tags,version,consolidation_run_id)
                SELECT %s,tenant_id,workspace_id,user_id,scope_level,memory_type,memory_tier,
                content,source_type,
                source_run_id,confidence,evidence_snippet,embedding,valid_from,%s,%s,%s FROM
                memory_items WHERE id=%s""",
                (
                    representative,
                    Jsonb(tags),
                    1 + max(r["version"] for r in cluster),
                    batch,
                    best["id"],
                ),
            )
            db.execute(
                """UPDATE memory_items SET status='superseded',superseded_by=%s,
                    invalidated_at=now(),
                updated_at=now() WHERE id=ANY(%s)""",
                (representative, ids),
            )
            db.execute(
                """INSERT INTO memory_consolidation_runs(id,tenant_id,workspace_id,scope_level,
                memory_type,result_memory_id,source_memory_ids,source_snapshot_json,
                triggered_by)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    batch,
                    scope.tenant_id,
                    scope.workspace_id,
                    best["scope_level"],
                    best["memory_type"],
                    representative,
                    ids,
                    Jsonb([{"id": str(r["id"]), "version": r["version"]} for r in cluster]),
                    scope.user_id,
                ),
            )
            audit(
                db,
                scope,
                "evolve",
                "consolidate",
                item=representative,
                payload={"sources": len(ids)},
            )
            count += 1
    return count


def rollback(db, scope, batch):
    params = scope.params() | {"batch": batch}
    row = db.execute(
        """SELECT m.user_id,m.scope_level FROM memory_items m JOIN memory_consolidation_runs b
        ON m.id=b.result_memory_id WHERE b.id=%(batch)s AND m.tenant_id=%(tenant)s AND
        m.workspace_id=%(workspace)s""",
        params,
    ).fetchone()
    if not row:
        raise HTTPException(404, "Consolidation unavailable")
    lock_item_scope(db, scope, row["scope_level"], row["user_id"])
    record = db.execute(
        f"SELECT * FROM memory_consolidation_runs WHERE {WORKSPACE} AND id=%(batch)s FOR UPDATE",
        params,
    ).fetchone()
    result = db.execute(
        "SELECT * FROM memory_items WHERE id=%s", (record["result_memory_id"],)
    ).fetchone()
    if record["status"] != "applied" or result["status"] != "active" or result["superseded_by"]:
        successor = db.execute(
            "SELECT content FROM memory_items WHERE id=%s AND status<>'deleted'",
            (result["superseded_by"],),
        ).fetchone()
        raise HTTPException(409, {"message": "整合结果已变化", "blocking_successor": successor})
    restored = db.execute(
        """UPDATE memory_items SET status='active',superseded_by=NULL,invalidated_at=NULL,
        updated_at=now() WHERE id=ANY(%s) AND status='superseded' AND superseded_by=%s
        RETURNING id""",
        (record["source_memory_ids"], result["id"]),
    ).fetchall()
    db.execute(
        "UPDATE memory_items SET status='superseded',invalidated_at=now(),"
        "updated_at=now() WHERE id=%s",
        (result["id"],),
    )
    db.execute(
        "UPDATE memory_consolidation_runs SET status='rolled_back',"
        "rolled_back_at=now() WHERE id=%s",
        (batch,),
    )
    audit(db, scope, "evolve", "rollback", item=result["id"])
    return {"restored_ids": [r["id"] for r in restored], "rolled_back_id": batch}
```

### 到期与维护

读取以有效期为准。验收中，例外在到期前 1 微秒仍能命中，到期整点就从预加载和检索退出。第一次维护更新一条，第二次更新零条，按有效期内日期进行历史查询仍能命中。

Memory 在 FastAPI 服务内启动维护任务，每 900 秒尝试一次，按工作区获取 `pg_try_advisory_xact_lock`，锁忙就跳过。维护过程刷新到期状态，从预加载和检索事件汇总命中，检查异常。首次维护同时整合，之后默认每 24 小时执行一次。管理员也可通过 `POST /ops/maintenance/run` 选取任务。

```python maintenance.py · 运行周期与服务生命周期
async def loop():
    last = None
    while True:
        await asyncio.sleep(
            max(1, int(os.getenv("COMPASS_MEMORY_MAINTENANCE_INTERVAL_SECONDS", "900")))
        )
        try:
            due = last is None or monotonic() - last >= 3600 * float(
                os.getenv("COMPASS_MEMORY_CONSOLIDATION_INTERVAL_HOURS", "24")
            )
            await asyncio.to_thread(tick, due)
            if due:
                last = monotonic()
        except Exception:
            log.exception("memory_maintenance_failed")


@asynccontextmanager
async def lifespan(app):
    task = (
        asyncio.create_task(loop())
        if os.getenv("COMPASS_MEMORY_MAINTENANCE_ENABLED", "true").lower() == "true"
        else None
    )
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
```

### 主动遗忘与删除回执

主动遗忘按条目或来源 Run 收集关联版本。事务先获取工作区治理锁和回执幂等锁，再按需要锁定来源 Run 与实际归属。沿前后继关系、整合来源和代表行双向遍历，递归查询用 `UNION` 去重终止。即使曾发生回滚，也能找到已断开版本指针的关联记录。

```mermaid 主动遗忘的事务边界
sequenceDiagram
  participant U as 用户或管理员
  participant M as Memory
  participant P as memory/main
  U->>M: 经 BFF 提交目标、原因和幂等键
  M->>P: 开启事务、加锁、检查已有回执
  M->>P: 收集版本与整合来源，清除整合快照和关联修复提案
  M->>P: 写墓碑，清空向量、依据、标签与后继 ID
  M->>P: 探针逐条核验
  alt 发现残留
    M->>P: 回滚本次变更
    M-->>U: 返回 503
  else 核验通过
    M->>P: 写删除回执及 evolve / purge 审计并提交
    M-->>U: 返回回执编号与清零明细
  end
```

同一操作者在同一租户、工作区用相同键重试同一目标，会拿到原回执。换目标复用该键返回 409。`content` 置为 `[PURGED]`，已有 `content_hash` 保留。90 天内同内容的隐式重抽会被拦截，用户仍可主动重新交代。`undo=true` 用于撤回误写，主动遗忘不可通过回滚恢复。清零核验覆盖 Memory 管理的条目，原对话由 Agent 独立管理。

```python governance.py · scrub 的事务操作
def scrub(db, scope, *, item=None, run=None, key, reason, admin=False):
    target = str(item or run)
    kind = "item" if item else "run_batch"
    params = scope.params() | {"target": target, "id": item, "run": run, "key": key}
    advisory(db, "governance", scope.tenant_id, scope.workspace_id)
    advisory(db, "receipt", scope.tenant_id, scope.workspace_id, scope.user_id, key)
    existing = db.execute(
        f"""SELECT * FROM memory_deletion_receipts WHERE {WORKSPACE}
        AND actor_user_id=%(user)s AND idempotency_key=%(key)s""",
        params,
    ).fetchone()
    if existing:
        if existing["target_key"] != target or existing["target_scope"] != kind:
            raise HTTPException(409, "Idempotency key already used")
        return existing
    if run:
        advisory(db, "source_run", scope.tenant_id, scope.workspace_id, run)
    selector = "id=%(id)s" if item else "source_run_id=%(run)s"
    if not admin:
        selector += " AND user_id=%(user)s"
    roots = db.execute(
        f"""SELECT id,scope_level,user_id FROM memory_items WHERE {WORKSPACE}
        AND {selector} AND (status<>'deleted' OR content<>'[PURGED]')""",
        params,
    ).fetchall()
    if not roots and not (run and admin):
        raise HTTPException(404, "Memory item unavailable")
    for level, owner in sorted({(r["scope_level"], r["user_id"]) for r in roots}):
        lock_item_scope(db, scope, level, owner)
    # Union terminates on repeated IDs, including cycles and rollback-disconnected sources.
    ids = [
        r["id"]
        for r in db.execute(
            f"""WITH RECURSIVE chain(id) AS (
        SELECT id FROM memory_items WHERE {WORKSPACE} AND {selector} AND (status<>'deleted' OR
        content<>'[PURGED]')
        UNION SELECT neighbors.id FROM chain c CROSS JOIN LATERAL (
            SELECT m.superseded_by AS id FROM memory_items m WHERE m.id=c.id AND
            m.superseded_by IS NOT NULL
            UNION SELECT m.id FROM memory_items m WHERE {WORKSPACE} AND m.superseded_by=c.id
            UNION SELECT unnest(b.source_memory_ids || b.result_memory_id) FROM
            memory_consolidation_runs b
             WHERE {WORKSPACE} AND (b.source_memory_ids @> ARRAY[c.id] OR
             b.result_memory_id=c.id)
        ) neighbors)
        SELECT m.id FROM chain JOIN memory_items m USING(id) WHERE {WORKSPACE} ORDER BY m.id""",
            params,
        )
    ]
    if not ids and not (run and admin):
        raise HTTPException(404, "Memory item unavailable")
    summaries = db.execute(
        f"""UPDATE memory_consolidation_runs SET status='invalidated',source_snapshot_json='[]'
        WHERE {WORKSPACE} AND source_memory_ids && %(ids)s RETURNING result_memory_id""",
        params | {"ids": ids},
    ).fetchall()
    db.execute(
        """UPDATE memory_items SET status='deleted',content='[PURGED]',embedding=NULL,
        evidence_snippet=NULL,entity_tags='[]',superseded_by=NULL,invalidated_at=now(),
        updated_at=now()
        WHERE id=ANY(%s)""",
        (ids,),
    )
    # Remove pending repair text for any affected version.
    db.execute(
        f"""UPDATE memory_ops_incidents SET proposal_json='{{}}',todo_action='' WHERE {WORKSPACE}
        AND (proposal_json<>'{{}}' OR todo_action<>'') AND target_memory_id=ANY(%(ids)s)""",
        params | {"ids": ids},
    )
    probe = db.execute(
        """SELECT count(DISTINCT content_hash) AS fingerprints,
        count(*) FILTER(WHERE status<>'deleted' OR content<>'[PURGED]' OR embedding IS NOT NULL
        OR evidence_snippet IS NOT NULL OR entity_tags<>'[]' OR superseded_by IS NOT NULL) AS
        residue
        FROM memory_items WHERE id=ANY(%s)""",
        (ids,),
    ).fetchone()
    if probe["residue"]:
        raise HTTPException(503, "Erasure verification failed")
    receipt = db.execute(
        """INSERT INTO memory_deletion_receipts
        (tenant_id,workspace_id,actor_user_id,receipt_code,idempotency_key,target_scope,
        target_key,scrubbed_memory_ids,
        revoked_hash_count,invalidated_summary_ids,zero_residue_verified,probe_detail_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s) RETURNING *""",
        (
            scope.tenant_id,
            scope.workspace_id,
            scope.user_id,
            "REC-" + datetime.now(UTC).strftime("%Y%m%d") + "-" + uuid4().hex[:12],
            key,
            kind,
            target,
            ids,
            probe["fingerprints"],
            [r["result_memory_id"] for r in summaries],
            Jsonb({"residue": 0, "reason_provided": bool(reason)}),
        ),
    ).fetchone()
    audit(
        db,
        scope,
        "evolve",
        "purge",
        run=run,
        item=item,
        payload={"scrubbed": len(ids), "residue": 0},
    )
    return receipt
```

## 运维台与发布顺序

Web 通过 `/api/memory/ops/*` 提供总览、观测和异常处置。BFF 校验会话、治理权限 `module.admin.memory` 与写请求来源，按允许的路由转发。总览并发读取 Memory 统计与 Agent 近期提问窗口。后者不可用时单独返回空值。Memory 持有资产和治理数据，Agent 持有对话、加密快照与模型配置。

```typescript memory-ops-handler.ts · Web BFF
import "server-only";
import { z } from "zod";
import { opsContract, recent } from "@/contracts/memory-ops";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { errorResponse, jsonResponse, readJson } from "./responses";
import { requireCsrf, requireSameOrigin, tokenFromCookie } from "./security";

export async function handleMemoryOps(request: Request, path: string[]) {
  try {
    const token = tokenFromCookie(request.headers.get("cookie"));
    if (!token) reject("unauthenticated");
    const method = request.method;
    if (method !== "GET") {
      requireSameOrigin(request);
      requireCsrf(request, token);
    }
    const params = new URL(request.url).searchParams;
    const scope = z
      .object({ tenantId: z.uuid(), workspaceId: z.uuid() })
      .parse({ tenantId: params.get("tenantId"), workspaceId: params.get("workspaceId") });
    params.delete("tenantId");
    params.delete("workspaceId");
    const { value, viewRevision } = await execute(token, "query", ({ queries }) =>
      queries.session(token, scope),
    );
    if (
      !value.tenant ||
      value.workspace?.status !== "active" ||
      !value.capabilities.includes("module.admin.memory")
    )
      reject("forbidden");
    const contract = opsContract(method, path);
    if (!contract) reject("not_found");
    const [input, output] = contract;
    const args = input.parse(
      method === "GET" ? Object.fromEntries(params) : await readJson(request),
    );
    const secret = process.env.COMPASS_MEMORY_INTERNAL_TOKEN;
    if (!secret) reject("unavailable");
    const headers = {
      "Content-Type": "application/json",
      "X-Compass-Internal-Token": secret,
      "X-Compass-Actor-Role": "workspace_admin",
      "X-Compass-User-Id": value.user.id,
      "X-Compass-Workspace-Id": value.workspace.id,
      "X-Compass-Tenant-Id": value.tenant.id,
    };
    const init = {
      method,
      headers,
      body: method === "GET" ? undefined : JSON.stringify(args),
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.timeout(path[2] === "authorize" ? 10000 : 6000),
    } as const;
    const url = new URL(
      "/internal/v1/memory/ops/" + path.join("/"),
      process.env.MEMORY_API_URL ?? "http://127.0.0.1:8103",
    );
    if (method === "GET") url.search = params.toString();
    const [response, windowStats] = await Promise.all([
      fetch(url, init),
      path[0] === "overview"
        ? fetch(
            new URL(
              "/internal/v1/memory-ops/recent-prompts/stats",
              process.env.AGENT_API_URL ?? "http://127.0.0.1:8102",
            ),
            { ...init, signal: AbortSignal.timeout(1200) },
          )
            .then(async (r) => (r.ok ? recent.parse(await r.json()) : null))
            .catch(() => null)
        : null,
    ]);
    if (!response.ok) {
      if (response.status === 403) reject("forbidden");
      if (response.status === 404) reject("not_found");
      if (response.status === 409) {
        const detail = await response.json().catch(() => null);
        const successor = z
          .object({
            detail: z.object({ blocking_successor: z.object({ content: z.string().max(500) }) }),
          })
          .safeParse(detail);
        reject(
          "conflict",
          successor.success
            ? "已有后继版本：" + successor.data.detail.blocking_successor.content
            : "状态已变化，请刷新并核对修复或回放条件。",
        );
      }
      if (response.status === 422) reject("validation_failed");
      reject("unavailable");
    }
    const data = await response.json();
    return jsonResponse(
      path[0] === "overview" ? { ...data, recent_prompts: windowStats } : data,
      viewRevision,
      200,
      output,
    );
  } catch (error) {
    return errorResponse(error);
  }
}
```

1. 备份 `memory/main`，确认起始版本 `0005_profile_document`。先执行 `pnpm db:migrate -F memory` 升至 `0006_memoryops_governance`，再启用 Memory 并检查 `/readyz`，随后升级 Agent 和 Web。
2. 用 PostgreSQL 17 验证空库、旧库升级、SQL 一致性和运行角色权限。历史墓碑在升级时清零。恢复演练覆盖隔离库还原与降级，已清零内容保持墓碑状态。
3. 用普通 Chat 检查供给与抽取事件，用运维台核对授权和双回放。整合、到期和主动遗忘分别检查当前供给、历史查询及回执。最后比较相同题集的三组结果与四类安全探针。
