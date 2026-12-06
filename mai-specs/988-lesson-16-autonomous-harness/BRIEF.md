# 988: 第 16 课：从 ReAct 到 Plan-and-Execute 建立受控自主执行

> Feature 988｜Profile standard｜状态：Agent/Web/契约/文档已交付；Agent 247 项测试（1 项需专用库跳过）、Web 80 项测试、lint/typecheck/build、契约与工作区边界通过。真实模型规划、发布库只读身份、PostgreSQL 临时查数与浏览器视觉/键盘验收待环境。

| 项 | 值 |
|---|---|
| Phase | review |
| Profile | standard |
| 优先级 | P1 |
| 负责人 | hujianlei |
| 目标日期 | 待填 |
| 涉及子系统 | agent,web |

## 一句话描述

在第 15 课的同一个同步 ReAct 循环中加入 Todo 规划、独立验证、预算与停止策略，并让分析 Chat 用计划浮条、临时查数与过程摘要展示受控自主执行。

## 背景

第 15 课已交付进程内同步 Agent Run：固定 Retail 查询工具、模型多轮工具闭环、SSE 进度、终止与 CSV。复杂经营诊断仍缺少步骤依赖、关键结论核验和确定性停止条件。第 16 课在同一 Run 内核上增加 M2 受控自主执行能力。

## 有效来源与阶段记录

- 需求来源：[PRD](spec/PRD.md)（第 16 课学员版，FR-01～FR-08 / BR-01～BR-06 / NFR-01～NFR-02 / AC-01～AC-11）。
- 素材索引：[context/_INDEX.md](context/_INDEX.md)。
- 技术方案：[TECH_DESIGN](design/TECH_DESIGN.md)（standard，含实施期调整）。
- 方案评审：[design_review](review/design_review.md)（原有条件通过；P1 条件已落实并复核）。
- 实施记录：[IMPLEMENTATION](IMPLEMENTATION.md)（T1～T9、设计调整、验证证据与未完成项）。
- 代码评审：[code_review](review/code_review.md)（有条件通过；6 项 P1 已修复，剩余为环境补验与 P2）。
- 测试计划：[TEST_PLAN](test/TEST_PLAN.md)（AC 对照、用例、已执行命令与未验证项）。

## 关键决策

- 在同一 `AgentExecutor` 循环内增加 `ControlledRun`，不引入第二套执行内核或图引擎。
- 计划使用单一 `todo_write` 工具、`expectedVersion` 乐观并发；Runtime 校验依赖、环、终态与选中状态，拒绝时保留上一有效版本。
- 关键结论通过 `submit_analysis` 的声明式 claims 对照真实查询结果；验证分规则、Schema、工具结果三层，不引入 LLM 评审。
- 预算采用派发前预留、回执后结算；缺失用量保留预留并计数。停止原因使用固定枚举，预算按维度拆分错误码。
- 轮次与时限默认 6 轮 / 180 秒，允许按次设置任意正整数或 `null`（不限）；不限时不绕过工具、Token、费用与停止策略。
- 证据冲突命中配置条件时返回 `handoff`，保留已验证步骤并交还控制权；持久审批留待后续课。
- 临时查数同时提供模型工具与 BFF 端点，共用只读服务、单条 SELECT、50 行 / 4 KiB 上限。
- 计划浮条绝对定位在输入框上方，展开不推挤布局；完成态保留 2 秒。

## 上下文索引

- [素材索引](context/_INDEX.md)

## 范围

- Agent：`runtime/plan.py`、`budget.py`、`verifier.py`、`stop_policy.py`、`controlled_run.py`、`adhoc.py`；执行器、Run API、上下文提示词、schemas、settings、契约导出。
- Web：契约与状态机、计划浮条、临时查数面板、过程摘要/用时/入参预览/渐进回答、商品 SPU 结果、BFF 路由。
- 文档与配置：ADR 0003、第 16 课课堂说明、Agent README、`.env.example`、Compose Agent 环境。
- 不做：跨 Run 持久计划、人工审批工作流、并行工具、Sandbox、异步 Worker、系统级 Eval。

## 验收

以 PRD AC-01～AC-11 为准。[TEST_PLAN](test/TEST_PLAN.md) 记录当前证据：AC-01～AC-08、AC-10 的受控路径与端点已通过；AC-09/AC-11 仅状态机、契约与构建通过。真实发布库、真实模型与浏览器验收保留待验，不用单测替代。