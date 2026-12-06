# 素材索引 — 989

| 文件 | 类型 | 来源与原名 | 关键内容摘要 | 收集日期 | 派生自 |
|---|---|---|---|---|---|
| [PRD](../spec/PRD.md) | 需求 | 第 15 课学员版 `lesson-15-learning-materials/PRD.md` | 12 条功能需求、12 条业务规则、15 条验收标准，覆盖多轮 Retail、BFF 授权、Chat 展示、文件与终止清理 | 2026-12-06 | 原文归档 |
| [TECH_DESIGN](../design/TECH_DESIGN.md) | 方案 | 第 15 课学员版 `lesson-15-learning-materials/TECH_DESIGN.md` | 执行内核类图、Run 状态、Retail SQL/授权、SSE 契约、终止清理、T1～T7 任务 | 2026-12-06 | 原文归档 |

## 关键发现

- 现有 `/v1/models/calls` 与 `/api/web/v1/models/calls` 是 Chat 唯一推理入口，旧入口下线需要与新 Run 链路同时切换。
- 现有适配器在工具语义上先行拒绝未知工具/参数，需新增仅 Run 使用的内部模式。
- 工作区没有 `react-markdown`/`remark-gfm`，方案 §2.6 的渲染依赖需在实施时加入或记录偏差。

## 开放问题

- 真实 Retail 发布库与 `a_east` 凭据未在本机配置，AC-01/AC-13 的真实库验收待环境。
- 真实模型是否稳定产生两轮 `retail_sales` 调用，需模型联调后确认。
