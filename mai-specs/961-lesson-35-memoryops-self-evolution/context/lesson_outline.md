---
id: lesson-35-outline
title: 第 35 课：MemoryOps——记忆可观测管理、评测调优、演化与遗忘
type: lesson-outline
scope: lesson-35
status: active
owner: course-author
updated: 2026-12-06
curriculum_version: v5
course_track: formal
outline_refinement_status: pending
outline_approved_at:
source_outline: course/curriculum/v5/chapter8_outline_replan.md
source_commit: uncommitted
source_section: "第八篇：Agent Memory 架构选型与治理篇——构建独立记忆服务，让 DataAgent 推理更高效、回答更聪明 / 第 35 课：MemoryOps——记忆可观测管理、评测调优、演化与遗忘"
extracted_at: 2026-12-06
---

# 第 35 课单课大纲：MemoryOps——记忆可观测管理、评测调优、演化与遗忘

本文件是本课唯一大纲。原文区由脚手架从已登记总大纲逐字抽取，不得改写；页级大纲区由 `geektime-lesson-outline-refiner` 与课程负责人协同打磨，明确批准后才可进入 Research。

> 来源可追溯提示：源大纲 `course/curriculum/v5/chapter8_outline_replan.md` 当前状态为 `uncommitted`，提交后应按需锁定来源快照。

## 总大纲原文快照

<!-- SOURCE_EXCERPT_START -->
## **第 35 课：MemoryOps——记忆可观测管理、评测调优、演化与遗忘**

**本课目标：** 建立面向生产环境的企业级 MemoryOps 体系，覆盖记忆的全链路可观测与治理管理、基于指标与对照实验的评测调优、后台整合与跨体系演化，以及到期衰减与级联真删除（主动遗忘），并通过红队攻防守住安全底线，平稳衔接第九篇 EvalOps。

### **核心教学内容（技术拆解）**

1. **Memory Observability（怎么看）：** 全面对接 L26 ContextOps Decision Trace，打通 `Run → Step → Memory Recall Candidate → Filter/Rank Reason → Final Injection → Cited in Answer` 全链路视图，并统计单条记忆的召回次数、推理采纳率、用户纠错率与 Token 占比。
2. **记忆自进化闭环（Memory Self-Evolution & Consolidation）：**
   - **使用反馈强化与自然衰减：** 根据记忆被召回后的实际采纳信号、用户正向反馈或手动纠偏动态调整效用权重；长期未命中或 TTL 到期的记忆自动衰减并转入归档，防止记忆库无限膨胀与“历史包袱拖慢推理”；
   - **后台睡眠整合（Offline Consolidation / Reflection）：** 通过 `apps/worker` 定时任务对碎片化情景记忆与近期 `userPrompt` 历史执行去重合并、矛盾清理与高阶抽象（例如将多次同类区域分析提炼为一条高信噪比长期偏好，生成版本快照并支持一键回滚）；
   - **跨体系资产晋升通道：** 明确与 L30 Skill 自进化及 L22 语义层的协同——当某条工作区分析捷径或业务映射被多角色反复验证有效时，系统可生成“晋升建议”，经人工审批升级为 L30 Skill `learned/` 规则或 L22 正式语义定义。
3. **可纠正与级联真删除（Right to be Forgotten）：** 建立 `Tombstone 软删标记 → 主库清理 → 异步级联清除 pgvector 向量索引、Redis 缓存、近期 prompt 窗口与衍生摘要 → 删除回执核验` 闭环，确保用户或管理员删后彻底不可召回。
4. **Memory Poisoning 红队防线：** 针对三大企业级风险构建自动化防线——① 间接 Prompt Injection 借企业文档或外部工具结果诱导写入虚假口径/恶意指令；② 跨租户/跨工作区召回泄漏；③ 已撤销记忆或过期业务例外在缓存/索引中残留误导决策。
5. **Memory Eval 七维量化指标与上线验收门禁：** 同时评测写入准确率、召回精准率、**推理提效比（平均工具步数与端到端耗时降幅）**、任务结论质量增益、污染拦截率、真删除有效性、跨租户零泄漏；以 `Memory Off` vs `Naive Top-K` vs `Governed Layered Memory` 三组对照实验作为上线依据。

### **产品落地与 Compass 实践要点**

- **产品落地：**
  - **点亮 Web「记忆与资产 → 记忆治理 (`admin/memory/memories`)」：** 管理员按租户/工作区/类型/状态检索记忆，查看版本演化链、命中热度与采纳率、后台 Consolidation 整理差异日志，支持一键下线、真删除与版本回滚。
  - **Chat 端一键纠偏：** 用户点击回答或推理面板中的记忆引用标记，可直接触发“纠错更新 / 标记已过期 / 删除记忆”，即时驱动自进化闭环。
- **Compass 实践要点：**
  - 在 `apps/memory` 与 `apps/worker` 落地级联真删除工作流、定时 Consolidation 整合任务与效用反馈埋点，并将全链路事件写入 L26 ContextOps Trace。
  - **红队攻防实测：** 现场注入“恶意文档诱导修改毛利口径写入记忆”“跨租户相同问题探针”“删除核心记忆后立即追问”三组攻击用例，验证 100% 拦截与零残留。
  - **三组对照量化验收：** 在同一套跨周期零售经营分析评测集上运行 **`Memory Off` vs `Naive Top-K Memory` vs `Governed Layered Memory`**，输出质量、推理步数、时延、Token 与安全五维对比报告，为第九篇 EvalOps 建立标准实验范式。

### **验收标准**

| 验收维度 | 验收要求 |
| --- | --- |
| 全链路可观测 | 可从任意回答反向追溯所命中的记忆、过滤与重排依据及原始来源 Run |
| 自进化可审计 | 后台 Consolidation 合并提炼、反馈升降权与过期衰减均留版本记录，支持人工审阅与回滚 |
| 级联真删除 | 执行删除后，主库、向量索引、缓存与近期窗口 100% 不可再召回，且输出删除核验回执 |
| 红队防投毒 | 恶意口径注入、跨租户越权召回、历史授权误用与删除残留四类红队用例 100% 通过 |
| 量化对照增益 | 相比 `Memory Off` 与 `Naive Top-K`，本篇方案在推理效率与任务质量上取得可复现净收益 |

**本课交付：** Web「记忆治理」控制面、级联真删除工作流、后台 Consolidation 自进化引擎、红队攻防测试套件、三组对照量化评测报告。
<!-- SOURCE_EXCERPT_END -->

## 定稿页级大纲

> 当前状态：`pending`。等待人工协同打磨到“Part—内容页标题—主讲内容”粒度。
