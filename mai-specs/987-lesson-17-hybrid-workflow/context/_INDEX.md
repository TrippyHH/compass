# 素材索引 — 987

| 文件 | 类型 | 来源与原名 | 关键内容摘要 | 收集日期 | 派生自 |
|---|---|---|---|---|---|
| [PRD](../spec/PRD.md) | 需求 | 第 17 课学员版 `lesson-17-learning-materials/PRD.md` | FR-01～FR-11、BR-01～BR-06、NFR-01、AC-01～AC-19 | 2026-12-06 | 原文归档 |
| 课程技术方案 | 参考 | 第 17 课学员版 `TECH_DESIGN.md` | 三场景、资产表、执行节点；本仓库适配见 [TECH_DESIGN](../design/TECH_DESIGN.md) | 2026-12-06 | 外部路径 |
| 第 16 课实现 | 基线 | 第 16 课 `runtime/`、Run API、Retail | 复用 Run、预算、验证、停止、临时查数 | 2026-12-06 | 现有代码 |

## 关键发现

- 当前 Agent 主库 head 为 0003，课程方案引用的 0006/0007 与 tools/harness 架构不在本仓库。
- 现有 Agent 无 JS runner、工作流资产表、RunWaiting 或执行节点事件。
- Web 分析 Chat 已有预设、Run 状态机、BFF 与保存卡可复用的组件基础。
