# 962: 第 32 课 · Memory 分层架构与独立服务边界

| 项         | 值                                           |
| ---------- | -------------------------------------------- |
| Phase      | done                                         |
| Profile    | standard                                     |
| 优先级     | P1                                           |
| 负责人     | hujianlei                                    |
| 目标日期   | 2026-12-30                                   |
| 涉及子系统 | Memory、Agent、Web、PostgreSQL、Redis 和部署 |

## 一句话描述

用户显式保存的偏好和阶段性例外可跨会话生效，遗忘后停止召回。

## 背景

课程参考版本 5d3d557eb8d9。工作文档见[个人 PRD](spec/PRD.md)、[个人技术方案](design/TECH_DESIGN.md)。

## 关键决策

独立记忆库只保存中长期条目，近期关注从个人 Agent 消息读取。沿用 L31 持久 Run，通过服务端委托调用 Memory。范围差异与放行条件见[设计评审](review/design_review.md)。

## 上下文索引

- [素材索引](context/_INDEX.md)

<!-- compass-source L32 5d3d557eb8d9a350a916ef72e987fd956fe85d87 design -->

## 交付物

[实施记录](IMPLEMENTATION.md) · [测试计划](test/TEST_PLAN.md) · [业务验收](test/ACCEPTANCE_REPORT.md) · [代码评审](review/code_review.md)
