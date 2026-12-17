# 958 · 第 37 课｜可信评测集构建——业务抽样、AI 辅助标注与可复现环境

| 项         | 值                                                                            |
| ---------- | ----------------------------------------------------------------------------- |
| Phase      | released                                                                      |
| Profile    | standard                                                                      |
| 优先级     | P1                                                                            |
| 负责人     | Compass 课程组                                                                |
| 交付日期   | 2026-12-18                                                                    |
| 涉及子系统 | Compass Web / EvalOps，复用 Agent 运行来源，定义后续 Agent 与 Memory 调用需求 |

## 一句话描述

在 Compass Web 落地通用评测集管理模块，以离线批量制题为主，保留第 36 课真实 Run 入库，建立 JEV 意图分流、Memory Search、Agentic Search、端到端回答四份评测集。

## 本课交付

1. **通用评测集管理**。沿用原有列表、卡片和详情设计。用户可以按任意评测目标建集、选题、标注、分组、查看分布、复核、发布与重载。列表按工作区中的实际数据展示。
2. **四份 Benchmark 数据**。按[四份评测集定义](spec/benchmark-plans.json)准备题目、特征分布、预期、环境与调用说明，在同一模块中各形成一条有独立版本的评测集记录。端到端回答集内用题型区分普通回答与循证回答，共用一张卡片和一个版本。
3. **首版构建**。按[构建方案](spec/CONSTRUCTION.md)整理 260 道去重选题，按 150 / 50 / 30 / 50 分配到四集，共 280 个成员。JEV 的 41 个二级意图每个至少有 3 道题，含验证与测试候选各 1 道独立基础题。先用 8 个验证成员核对调用材料，逐题复核预期，再从冻结版按用途选题。冒烟与回归复用验证题，独立盲测只选未曝光的测试题。
4. **金标准管理**。模型按 27 批生成题面，按成员分别拟稿。依据目录、隔离语料、固定资料和独立核算逐项校验。脚本预检后写入草稿。列表直接展示 AI 金标准并标为待复核。复核人逐条核对、修订、退回或签认，按集合冻结。
5. **后续使用**。第 38 课制定标准，第 39 课绑定实际模型与 Agent，执行、评分和诊断，第 40 课接入回归门禁。

## 跟课与复验

[第 37 课手册](../../docs/guides/lessons/lesson-37.md) · [借助 AI 构建评测集](design/AI_DATASET_GUIDE.md) · [离线阅读版](design/AI_DATASET_GUIDE.html) · [联调与复验](../../docs/guides/references/eval-datasets.md)

从 `lesson-36-checkpoint-20261217` 开始选练。本课工程检查点为 `lesson-37-checkpoint-20261218`。公开题包可重建 156 道验证题、168 个成员。公开的测试题位用于说明覆盖要求，实际测试题和授权材料留在受控环境。

## 资料入口

- [PRD](spec/PRD.md) 维护需求与验收标准。优先看[本课目标](spec/PRD.md#1-背景与目标)、[四份数据的题量与分层](spec/PRD.md#64-top-4-选题与分布)和[课次边界](spec/PRD.md#7-范围与边界)。
- [技术方案](design/TECH_DESIGN.md) · [离线阅读版](design/TECH_DESIGN.html) · [制题与复核分工表](design/README.md)
- [27 批制题与私有换题](design/GENERATION.md) · [导入包结构](spec/schema/offline-package-v1.schema.json) · [C080 样例](spec/schema/example-offline-package.json)
- [金标准管理原型](spec/prototype/index.html#sets/answer/gold) · [本地 HTTP 预览](design/README.md#原型预览)
- [260 题总表与逐题制标方案](spec/cases/README.md) · [意图分流](spec/cases/E01.md) · [记忆检索](spec/cases/E02.md) · [自主搜索](spec/cases/E03.md) · [端到端回答](spec/cases/E04.md)
- [四份评测集信息图](context/images/06-top4-benchmarks-280.png) · [41 个意图与 15 组易混对照](spec/cases/E01-COVERAGE.md)
- [评测集构建方案](spec/CONSTRUCTION.md) · [四图文字版与原图](context/benchmark_selection.md)
- [通用评测集管理原型](spec/prototype/index.html#sets) · [版本与成员清单](spec/SET_SCHEMA.md) · [调用说明](spec/INVOCATION.md)
- [素材索引](context/_INDEX.md) · [原始讨论](context/benchmark_top4.md)

[工程验收](test/ACCEPTANCE.md)列出交付检查和复测命令。[数据生产记录](design/production/IMPLEMENTATION.md)汇总首批七题的独立核验、四个教学冻结版、后续 253 道题的生成与分库导入。正式专家逐题签认、测试资格和全量发布仍待完成。
