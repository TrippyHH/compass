# 963: PRD：第 31 课｜企业级 MCP 工具网关、默认数据场景接入与 MCP App 实战 · 方案适配

| 项         | 值                                              |
| ---------- | ----------------------------------------------- |
| Phase      | done                                            |
| Profile    | standard                                        |
| 优先级     | P1                                              |
| 负责人     | hujianlei                                       |
| 目标日期   | 2026-12-30                                      |
| 涉及子系统 | MCP Gateway、Agent、Web、PostgreSQL、部署与契约 |

## 一句话描述

在个人 L30 上独立实现企业 MCP 工具网关，支持按权限检索、持久审批、审计和两种对话内交互卡片。

## 背景

课程参考版本 5d3d557eb8d9。工作文档见[个人 PRD](spec/PRD.md)、[个人技术方案](design/TECH_DESIGN.md)。

## 关键决策

在个人 L30 已有持久 Run 与工具检索基础上接入独立网关。凭据由网关托管，Web 只签发短时委托。三套内置服务与两张交互卡片覆盖经营分析和审批写入。

## 上下文索引

- [素材索引](context/_INDEX.md)

<!-- compass-source L31 5d3d557eb8d9a350a916ef72e987fd956fe85d87 design -->

## 课程参考 · L31 · 5d3d557eb8d9

本课仅参考上述版本的 PRD、原型和设计文档。个人工程基线为 `practice/L30@9a5abd4`。

## 交付与复核

- [设计评审](review/design_review.md) · [实现记录](IMPLEMENTATION.md) · [测试计划](test/TEST_PLAN.md)
- [业务验收](test/ACCEPTANCE_REPORT.md) · [界面验收与截图](test/UI_ACCEPTANCE.md) · [代码评审](review/code_review.md)

2026-12-30 完成 PRD 八项验收。全仓检查、构建、独立网关镜像和冒烟均通过。外部模型、生产业务和全栈部署的验证边界见验收报告。
