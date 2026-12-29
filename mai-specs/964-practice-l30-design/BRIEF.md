# 964: PRD：第 30 课｜DataAgent 场景 Skill（下）：脚本协同、文件自进化与高管看板报告构建 · 方案适配

| 项         | 值                                        |
| ---------- | ----------------------------------------- |
| Phase      | done                                      |
| Profile    | standard                                  |
| 优先级     | P1                                        |
| 负责人     | hujianlei                                 |
| 开始日期   | 2026-12-29                                |
| 完成日期   | 2026-12-30                                |
| 涉及子系统 | Agent、Web、Sandbox、agent/main、共享契约 |

## 一句话描述

分析师从授权数据生成经营看板和复盘报告，核验后发布，工作区可审查、修订和回滚经验规则。

## 背景

课程参考版本 5d3d557eb8d9。工作文档见[个人 PRD](spec/PRD.md)、[个人技术方案](design/TECH_DESIGN.md)。

## 关键决策

仅从个人 L29 基线独立实现。发布门禁按 PRD 执行，保留只读内核与工作区增量层。参见[设计评审](review/design_review.md)和[测试计划](test/TEST_PLAN.md)。

## 上下文索引

- [素材索引](context/_INDEX.md)

<!-- compass-source L30 5d3d557eb8d9a350a916ef72e987fd956fe85d87 design -->

## 课程参考 · L30 · 5d3d557eb8d9

## 交付记录

从个人 `practice/L29@e846bae` 独立开发至 `practice/L30`。本课六项 AC 完成验证，范围与限制见验收记录。

- [设计评审](review/design_review.md) · [实现及部署说明](IMPLEMENTATION.md)
- [测试计划](test/TEST_PLAN.md) · [业务验收](test/ACCEPTANCE_REPORT.md)
- [沙箱验收](test/SANDBOX_ACCEPTANCE.md) · [浏览器验收](test/UI_ACCEPTANCE.md) · [双维评测](test/DASHBOARD_EVAL.md)
- [代码评审](review/code_review.md)
