# 989: 第 15 课：从 LLM Runtime 到 Agent Runtime 搭建执行内核

> Feature 989｜Profile standard｜状态：Agent Run、BFF、分析 Chat、契约与课堂文档已交付；Agent 198 项测试（1 项需专用库跳过）、Web 71 项测试、lint/typecheck/build 与受控上游/独立 Retail 测试库/浏览器联调通过。真实发布库 `a_east`（AC-01/13/15）与真实模型工具调用待环境。

| 项 | 值 |
|---|---|
| Phase | review |
| Profile | standard |
| 优先级 | P1 |
| 负责人 | hujianlei |
| 目标日期 | 待填 |
| 涉及子系统 | agent,web |

## 一句话描述

在分析 Chat 走通一次发送对应一个多轮 Agent Run：Agent 内同步执行器、固定 Retail 查询工具、BFF 进度转发、工具卡片与最终回答文件，以及可核对的终止清理。

## 背景

第 14 课已交付模型调用、路由、可靠执行与观测；分析 Chat 仍是一次单次模型调用，没有多轮工具闭环、运行进度和终止能力。

## 有效来源与阶段记录

- 需求来源：[PRD](spec/PRD.md)（第 15 课学员版，2026-12-06 归档，FR-01～FR-12 / BR-01～BR-12 / AC-01～AC-15）。
- 技术方案：[TECH_DESIGN](design/TECH_DESIGN.md)（沿用课程 standard 方案，2026-12-06 归档）。
- 方案评审：[design_review](review/design_review.md)（有条件通过；P0 无，P1 条件在实施中落实）。
- 实施记录：[IMPLEMENTATION](IMPLEMENTATION.md)（T1～T7、设计调整、验证证据与未完成项）。
- 代码评审：[code_review](review/code_review.md)（有条件合并；BFF 路由用例已补，真实 Retail 清理确认待验）。
- 测试计划：[TEST_PLAN](test/TEST_PLAN.md)（AC 对照、已执行命令与未验证原因）。

## 关键决策

- 执行内核采用进程内 Python async 顺序 ReAct 循环，复用第四篇 RoutingService/ModelService/ReliableExecutor，不引入 Agent SDK 或图引擎。
- 一个活动 Run 注册表 + 原生 SSE 进度流 + 独立 cancel POST；Run ID 由 Agent 生成，终态只由 Run 主任务写。
- Retail 只读查询用一个课堂绑定（tenant/workspace/release/摘要/角色/schema）+ 专用 DSN；未配置时 Chat 正常但零工具。
- 文件只随成功终态返回一份有界 CSV（Base64），不新增数据库表与迁移。
- 旧单次推理 POST 在 Run 链路切换后下线，返回 404；GET 调用记录保留。

## 上下文索引

- [素材索引](context/_INDEX.md)

## 范围

- Agent：`runtime/`（控制、执行器、上下文、Retail、CSV）、`run_api.py`、schemas、settings、契约导出。
- Web：`analysis/runs` BFF 路由与 SSE 校验、分析 Chat 运行卡片/折叠/文件/终止。
- 文档与配置：ADR、课堂说明、`.env.example`、Compose Agent 私有环境。
- 不做：持久 Run/Checkpoint、并行工具、Sandbox、异步 Worker、提示词持久化。

## 验收

以 PRD AC-01～AC-15 为准。实施后逐项记录已执行证据；真实 Retail 发布库与真实浏览器链路在当前环境不具备时保留待验，不用单测替代。
