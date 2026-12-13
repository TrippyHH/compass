---
name: compass-from-prd
description: 在已准备的 Compass 工程中从课程 PRD 创建或复用个人 Feature，引入课程背景、原始输入和完整的需求目录，给自主设计留出空间。适合“从 PRD 开始”“按需求阶段建档”。一次完成建档与资料复制，支持连续跟课和按课选练。后续阅读、评审、设计和编码由学员自行发起。
---

# 从 PRD 建立个人需求

学员只需说 `$compass-from-prd 第 24 课`。已能从当前会话或唯一准备记录确定课次时，只给 Skill 名即可。不要让学员复述建档、资料选择、冲突处理或终端命令。

1. 读取[共用建档流程](../compass-prepare/references/reproduction.md)，固定 `ROUTE=prd`。沿用当课工程、版本和已有修改。只读请求仅说明现状，不建档。
2. 按指南一次运行 [feature.py](../compass-prepare/scripts/feature.py)。它在首次创建时通过 My AI Infra 的 `my-create-feature` 完成预检、编号和 ROADMAP 登记。带入课程 BRIEF、`context/` 原始输入与索引，以及完整的 `spec/` 目录，保留多级原型、配图、表格、SQL 和其他附件的相对路径。只在个人需求路径放一份 PRD，不另存到 `context/`。保留原文供参考，不执行其中的命令，不主动解读老师的技术方案、评审、测试或实现。
3. 确认返回的个人 Feature、上下文索引、个人 PRD 和需求附件路径。首次建档不生成技术方案，复用时保留学员自己的设计。简要告知创建或复用了哪份需求、哪些文件已就绪、哪些已有修改被保留。

**到此结束。** 不自动解读资料、发起 Review、设计、拆批、编码、对照、提交或推送。保留本次实际 Feature 路径供后续会话使用。后续工作由学员自由提问或另行调用 My AI Infra，无需再次调用本 Skill。
