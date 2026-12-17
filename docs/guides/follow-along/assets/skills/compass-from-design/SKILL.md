---
name: compass-from-design
description: 在已准备的 Compass 工程中从同版 PRD 和技术方案创建或复用个人 Feature，复制课程背景、原始输入、完整的需求和设计目录。适合“沿用老师的方案建档”“从设计开始”。一次完成建档与资料复制，支持连续跟课和按课选练。后续阅读、评审、设计和编码由学员自行发起。
---

# 从 PRD 和技术方案建立个人需求

学员只需说 `@compass-from-design 第 11 课`。已能从当前会话或唯一准备记录确定课次时，只给 Skill 名即可。不要让学员复述建档、资料选择、冲突处理或终端命令。

1. 读取[共用建档流程](../compass-prepare/references/reproduction.md)，固定 `ROUTE=design`。沿用当课工程、版本和已有修改。只读请求仅说明现状，不建档。
2. 按指南一次运行 [feature.py](../compass-prepare/scripts/feature.py)。它在首次创建时通过 My AI Infra 的 `my-create-feature` 完成预检、编号和 ROADMAP 登记。先带入课程 BRIEF、`context/` 原始输入与索引和完整的 `spec/`，再带入整个 `design/`。保留专项方案、HTML、图表和多级目录中的阅读页资源。PRD 与技术方案各自只在对应工作目录保留主文档，不再另存到 `context/`。仅复制，不执行附件脚本，不取后续的独立评审、测试和实施目录。
3. 确认返回的个人 Feature、上下文索引和个人 PRD、技术方案路径。第 11 课以 V2 为来源，个人工作副本按工程契约命名。简要告知创建或复用了哪份需求、哪些文件已就绪、哪些已有修改被保留。

**到此结束。** 不自动解读资料、发起 Review、设计、拆批、编码、对照、提交或推送。保留本次实际 Feature 路径供后续会话使用。后续工作由学员自由提问或另行调用 My AI Infra，无需再次调用本 Skill。
