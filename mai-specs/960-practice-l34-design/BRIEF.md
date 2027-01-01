# 960 第 34 课 · 多源记忆的自适应检索与应用

| 项         | 值                        |
| ---------- | ------------------------- |
| Phase      | dev                       |
| Profile    | standard                  |
| 优先级     | P1                        |
| 负责人     | hujianlei                 |
| 目标日期   | 2026-12-31                |
| 涉及子系统 | Agent、Memory、PostgreSQL |

## 一句话描述

主任务按需取回可见记忆，核对原始依据和历史版本，避免用历史结论覆盖当前账本。

## 背景

课程参考版本 5d3d557eb8d9。工作文档见[个人 PRD](spec/PRD.md)、[个人技术方案](design/TECH_DESIGN.md)。

## 关键决策

以个人 L33 为基线。见[设计评审](review/design_review.md)和[测试计划](test/TEST_PLAN.md)。

## 上下文索引

- [素材索引](context/_INDEX.md) · [实现说明](IMPLEMENTATION.md)
- [业务验收](test/ACCEPTANCE_REPORT.md) · [代码评审](review/code_review.md)
- [第二轮盲测报告](test/round2/REPORT.md) · [匿名答卷](test/round2/BLIND.md) · [人工复核表](test/round2/human.csv) · [离线校验](test/round2/verify.py)
- [首轮匿名材料](test/BLIND_REVIEW.md) · [首轮人工复核表](test/HUMAN_REVIEW.csv)

工程验证和受控链路已完成。真实模型的回答质量未达到 PRD 门槛，人工盲评待完成。

<!-- compass-source L34 5d3d557eb8d9a350a916ef72e987fd956fe85d87 design -->

## 课程参考 · L34 · 5d3d557eb8d9

只引入本课 PRD、评测设计和技术设计资料，基于个人分支独立实现。
