# 素材索引 — 961

| 文件 | 类型 | 来源与原名 | 关键内容摘要 | 收集日期 | 派生自 |
|---|---|---|---|---|---|
| [chapter8_outline_replan.md](./chapter8_outline_replan.md) | md | 课程仓库第八篇重排计划 | 第八篇记忆篇四课渐进演进边界，第 35 课在 L32–L34 基础上深做 MemoryOps 可观测管理、基于三组对照实验的评测调优、后台整合演化与跨体系晋升、级联真删除（主动遗忘）与防投毒红队。 | 2026-12-06 | — |
| [lesson_outline.md](./lesson_outline.md) | md | 课程仓库第 35 课单课大纲（冻结原文快照） | 第 35 课教学目标、核心技术拆解、产品落地与验收标准。 | 2026-12-06 | — |
| [lesson_outline_by_page.md](./lesson_outline_by_page.md) | md | 课程仓库第 35 课逐页大纲草案（18 页） | 第 35 课 18 页详细编排与调研 Prompt。 | 2026-12-06 | — |
| [task.md](./task.md) | md | 课程仓库第 35 课任务包 | 第 35 课范围边界与待验证命题。 | 2026-12-06 | — |
| [Compass-MemoryOps (1).html](./Compass-MemoryOps%20(1).html) | html | 课程负责人提供的 MemoryOps 参考原型设计 | 四模块 MemoryOps 控制台设计：总体概览（MDRR/MBVG/JEV 盲评/L2 六项诊断指标）、记忆资产（多维筛选/双时间轴/版本血缘）、全链路观测（6 阶段流图与原子 Trace）、异常与改进中心（归因/待办/候选回放与旧版负对照闭环）。 | 2026-12-10 | — |

## 关键发现

- 本课补齐第 32 课延后的 memory_audit_events 审计表与整理日志表，接入第 26 课 ContextOps Decision Trace 实现全链路可观测。
- 本课点亮 Web 最后一个记忆管理页「记忆与资产 → 记忆治理（admin/memory/memories）」与 Chat 端一键纠偏交互，并完成红队攻防与 Memory Off / Naive Top-K / Governed Layered Memory 三组对照评测。

## 开放问题

- Offline Consolidation 后台整合任务在 apps/worker 中的调度周期、单租户最大批处理量与回滚快照保留策略。
- 跨体系资产晋升（Memory → L30 Skill learned/ 或 L22 语义层）的跨服务提案契约与审批入口。
