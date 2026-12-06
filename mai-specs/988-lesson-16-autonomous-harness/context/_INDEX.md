# 素材索引 — 988

| 文件 | 类型 | 来源与原名 | 关键内容摘要 | 收集日期 | 派生自 |
|---|---|---|---|---|---|
| [PRD](../spec/PRD.md) | 需求 | 第 16 课学员版 `lesson-16-learning-materials/PRD.md` | 8 条功能需求、6 条业务规则、2 条非功能要求、AC-01～AC-11，覆盖 Todo 规划、验证、预算、停止、人工移交与 Chat 计划浮条/临时查数/过程摘要 | 2026-12-06 | 原文归档 |
| 课程技术方案 | 参考 | 第 16 课学员版 `lesson-16-learning-materials/TECH_DESIGN.md` | 受控执行架构、Runtime 类型、时序、预算与课堂预置；仅作参考，本 Feature 设计见 [TECH_DESIGN](../design/TECH_DESIGN.md) | 2026-12-06 | 原文归档（外部路径） |
| 第 15 课实现 | 基线 | [989 BRIEF](../../989-lesson-15-agent-runtime/BRIEF.md)、`apps/agent/src/compass_agent/runtime/` | 同步 ReAct 执行器、RunControl/RunRegistry、Retail 固定 SQL、SSE 与终止 | 2026-12-06 | 现有代码 |

## 关键发现

- 现有执行器固定 `MAX_STEPS = 6`、单一 `retail_sales` 工具、无计划/预算/独立验证；终态只有 completed/failed/canceled/cleanup_unconfirmed。
- Agent 的 `GenerateInput.tools` 最多 16 个，`RunPacket.seq` 上限 256；20 轮扩展后事件预算需要同步调整。
- Web 的 Run 状态机与 BFF 只认识五类事件和四种终态；新增计划、验证、预算与 handoff 需要同步契约、校验和界面。
- Chat 已有工具卡、折叠、CSV 下载、终止与 Markdown；计划浮条与临时查数需要新的状态与路由。

## 开放问题

- 真实 Retail 发布库与真实模型在本机未配置；涉及真实 SQL/RLS 与真实模型规划稳定性的验收待环境。
- 生产是否需要持久化计划与恢复由第 19 课承担，本课保持进程内。
