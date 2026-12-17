# Lesson 35 任务：MemoryOps——记忆可观测管理、评测调优、演化与遗忘

## 任务来源

- 单课大纲：[`lesson_outline.md`](lesson_outline.md)
- 总大纲来源：`course/curriculum/v5/chapter8_outline_replan.md`（`uncommitted`）
- 内容版本：`v5`
- 课程轨道：`formal`

## 课程目标与边界

脚手架抽取的原文区是初始课程范围；`geektime-lesson-outline-refiner` 将在同一文件中与课程负责人协同形成页级大纲。本课在**第 32 课已建立的软删/过期过滤骨架与第 33–34 课分层抽取存储、多源自适应检索应用能力**之上，重点构建记忆的可观测管理、评测调优、演化与遗忘闭环：补齐审计表与 L26 ContextOps Decision Trace 联调、效用反馈与自然衰减、Offline Consolidation 后台睡眠整合演化、跨体系资产晋升、级联真删除（主动遗忘，清索引/缓存/窗口并出回执）、Memory Poisoning 红队攻防与三组对照评测调优，并点亮 Web「记忆治理」台与 Chat 一键纠偏。

## 待验证命题

以下命题须在页级大纲批准后的 Research 阶段查证一手信源与工程基准，不得预先视为已证实结论：

1. **Memory Poisoning 攻击面与防护基准**：查证 MINJA、AgentPoison、间接 Prompt Injection 污染长期记忆等公开安全论文与 OWASP Agentic Security 指南中的典型攻击手法及工程防御手段。
2. **Offline Consolidation / Sleep-time Compute 机制**：调研 Letta Sleep-time Compute、Generative Agents Reflection 等后台记忆整理与压缩提炼机制的触发频率、成本控制与防腐化回滚设计。
3. **级联真删除（Right to be Forgotten）一致性保障**：验证主库 + `pgvector` 向量索引 + Redis 缓存在分布式异步删除下的最终一致性与删除核验回执模式。
4. **Memory 评测基准与对照指标**：参考 LoCoMo、LongMemEval 等记忆基准的评测维度，设计贴合 Compass 零售 DataAgent 的三组对照实验（`Memory Off` vs `Naive Top-K` vs `Governed Layered Memory`）。

## 交付要求

- 深度研究只写入 `research/synthesis.md` 和 `research/reports/`。
- 内容设计只写入 `design/slide_blueprint.md`。
- `outline_refinement_status` 未达到 `approved` 时不得开始深度研究。
- 定稿后下游不得修改 `brief/lesson_outline.md`；发现大纲与证据冲突时记录冲突并请求课程负责人决策。
