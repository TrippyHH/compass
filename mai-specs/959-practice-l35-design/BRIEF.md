# 959: 第 35 课 记忆运维与自演进

| 项         | 值                     |
| ---------- | ---------------------- |
| Phase      | done                   |
| Profile    | standard               |
| 优先级     | P1                     |
| 负责人     | hujianlei              |
| 目标日期   | 2027-01-02（实际完成） |
| 涉及子系统 | memory,agent,web       |

## 一句话描述

实现记忆可观测、评测调优、演化与遗忘。

## 背景

沿用个人 practice/L34，根据官方第 35 课 PRD 与设计独立开发。

## 关键决策

[PRD](spec/PRD.md) 为验收依据，沿用[技术设计](design/TECH_DESIGN.md)，个人基线差异见[设计评审](review/design_review.md)。

## 上下文索引

- [素材索引](context/_INDEX.md)

## 交付与验证

- [实现说明](IMPLEMENTATION.md)和[迁移及恢复](../../apps/memory/db/main/README.md)
- [测试计划](test/TEST_PLAN.md)、[业务验收](test/ACCEPTANCE.md)和[评测复现](test/VERIFICATION.md)
- [代码评审](review/code_review.md)
