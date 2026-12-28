# 966: PRD：第 28 课｜轻量插件市场、云端 MCP 接入与 Tool Search · 方案适配

| 项         | 值                                 |
| ---------- | ---------------------------------- |
| Phase      | done                               |
| Profile    | standard                           |
| 优先级     | P1                                 |
| 负责人     | hujianlei                          |
| 验收日期   | 2026-12-28                         |
| 涉及子系统 | Agent、Web、ContextOps、agent/main |

## 一句话描述

从插件市场或个人地址接入远程 MCP，经质检启用后，在分析工作步按需检索、审批、调用并追溯声明开销。

## 背景

课程参考版本 5d3d557eb8d9。工作文档见[个人 PRD](spec/PRD.md)、[个人技术方案](design/TECH_DESIGN.md)。

## 关键决策

以个人 L27 `7706ed1` 为起点，按 AC-01 至 AC-06 验收。保留个人沙箱隔离，0021 用作个人版本衔接。

## 上下文索引

- [素材索引](context/_INDEX.md)

<!-- compass-source L28 5d3d557eb8d9a350a916ef72e987fd956fe85d87 design -->

## 课程参考 · L28 · 5d3d557eb8d9

仅采用同一课程版本中的 [PRD](spec/PRD.md)、[原型](spec/plugins-prototype.html)、[技术方案](design/TECH_DESIGN.md)和[代码设计](design/CODE_DESIGN.md)。在个人分支独立实现。

## 交付记录

- [设计评审](review/design_review.md)与[实施记录](IMPLEMENTATION.md)
- [测试计划](test/TEST_PLAN.md)与[业务验收](test/ACCEPTANCE_REPORT.md)
- [代码评审](review/code_review.md)与[本机演练指南](../../examples/showcases/lesson-28-mcp-plugins/README.md)
