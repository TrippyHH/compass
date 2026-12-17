# 959: 第 36 课｜Agent 评测体系设计——从行业基准到全应用评测选点

| 项         | 值                   |
| ---------- | -------------------- |
| Phase      | draft                |
| Profile    | standard             |
| 优先级     | P1                   |
| 负责人     | andy                 |
| 目标日期   | 待填                 |
| 涉及子系统 | apps/web、apps/agent |

## 一句话描述

在 Compass Web「管理与治理」侧栏加入独立的 EvalOps 入口，直接打开候选样本库。工作台内可切换到特征字典。产品人员在当前工作区手动挑选一次业务任务，先核对原问题、最终回答全文和完整的推理与执行过程，再决定是否入库。无金标也能保留原始问题、提问条件和实际结果。

## 背景

用户问“上周销售额是多少”时，产品要看清提问时的部门、设备、前文与当时可用的口径。用户创建看板时，需要分清手动 Goal、技能手选与入口预填，以及最终有没有生成草稿。历史缺项应可解释。

## 关键决策

- 在 `apps/web` 扩展 EvalOps，复用登录、工作区、授权、导航、审计和 `web/main`。仅平台管理员、显式获得工作区 EvalOps 权限的产品人员可访问。Agent 通过受信 HTTP 提供团队任务摘要，原系统明细另行验权。
- 本课只做工作台架构、候选样本库和只读特征字典。手动入库、按逻辑任务去重，保留原文，不做脱敏，金标可空。使用桌面端原型。
- 首期六组 20 个 P0 分析维度。字典同时维护 P1 专项、P2 辅助、P3 暂缓和工作区实际采集状态。任务难度、必要能力与风险等依题设或人工复核，业务记录缺失时留空。候选样本与字典采用 v2。第 36 课同时实现混合存储，以 JSONB 保存快照，由数据库提取 11 个 P0 单值和 4 个运行事实。筛选、分页与分布统计在服务端完成。
- 87 项特征与固定枚举由 Web 代码统一注册，字典按字段显示数据类型、取值、含义、采集方式与当前能力。部门、提交技能和路由场景按当前授权样本取值。保留 v2 和现有样本，数据库只保存实例数据和版本。
- 第 36 课补齐部门、发起模式、技能选择、业务场景与三项指标判断。字典按可回查的冻结样本统计覆盖率和缺失原因。保留原 56 条真实样本，以新提交的任务验证。
- 评测集、标准和任务在第 36 课只留导航。第 37 课负责评测集，第 38 课负责评估标准。实际执行留待后续。素材索引保留早期讨论，范围与验收按本版 PRD。

## 设计与交付

- [技术方案](design/TECH_DESIGN.md) · [离线阅读版](design/TECH_DESIGN.html) · [多轮评审](review/design_review.md) · [实施与验收](IMPLEMENTATION.md)
- [Web 入口、授权和业务运行取样](../../apps/web/README.md#第-36-课-evalops)

## 上下文索引

- [素材索引](context/_INDEX.md) · [样本特征分布建议](context/compass_feature_distribute.md)
- [第 36 课主 PRD 与验收标准](spec/PRD.md) · [评测特征字典](spec/FEATURES.md) · [字段落地清单](spec/FIELD_REVIEW.md)
- [埋点与 Ops 复用](spec/INSTRUMENTATION.md) · [样本契约与示例](spec/CASE_SCHEMA.md)
- [候选样本库原型](spec/prototype/index.html#pool) · [入库预览](spec/prototype/index.html#pool/preview) · [可筛选特征字典](spec/prototype/index.html#dictionary)
- [第 37 课评测集](../958-lesson-37-eval-dataset-construction/spec/prototype/index.html#sets) · [第 38 课评估标准](../957-lesson-38-eval-governance-statistics/spec/prototype/index.html#rules)
