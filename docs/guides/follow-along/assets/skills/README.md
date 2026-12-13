# Compass 跟课 Skills

《企业级Agent工程架构实战营》

在 Codex 桌面端打开练习父目录。输入 `@`，搜索并选中下面的 Skill，再补充任务。第一次使用新电脑时，可先用 `@compass-bootstrap` 完成第 10 课的公共软件、应用库与零售库准备。已有环境直接从第一步开始。

## 第一步　准备当课工程

```text
@compass-prepare 准备第 24 课
```

[当课准备](compass-prepare/SKILL.md) 自动识别练习工程，核对起点，按固定版本把课程背景、原始输入、需求目录和可用的设计目录复制到 `course-context/L24/提交短号/`。已有代码与个人规格保持原样。只有工程归属不清时才需要指明目标。

| 你的情况 | 操作示例 |
| --- | --- |
| 从初始脚手架连续跟课 | `@compass-prepare 第 11 课` |
| 接着个人进度 | `@compass-prepare 继续第 12 课` |
| 只挑一节练习 | `@compass-prepare 选练第 24 课` |

连续跟课沿用 `compass-mine` 或已有的 `compass-mind`。选练第 24 课在 `compass-l24` 从指定的第 23 课检查点开始。参考仓库 `compass-ref` 与练习工程分开。

## 第二步　任选一种方式创建个人需求

| 选一种 | 发给 AI | 自动完成 |
| --- | --- | --- |
| [自主设计](compass-from-prd/SKILL.md) | `@compass-from-prd 第 24 课` | 建立个人 Feature，带入课程 BRIEF、上下文和完整的 `spec/`，保留原型与配图。 |
| [适配老师的方案](compass-from-design/SKILL.md) | `@compass-from-design 第 24 课` | 带入相同的前期资料与 `spec/`，再复制整个 `design/`，包括专项设计、阅读页和嵌套附件。 |

同一会话能确定课次时，直接输入 Skill 名即可。两个入口都在内部调用 My AI Infra 的 `my-create-feature`，完成编号和登记，再由跟课脚本按阶段同步目录。重复调用会沿用同课同路线的个人需求，保留已编辑的副本。换路线使用独立的个人 Feature。资料就绪后，课程 Skill 到此结束。

个人 `BRIEF.md` 和 `context/_INDEX.md` 保留个人编号与记录，并附上对应课程原文。个人 `context/` 保存前期资料，PRD 只放在 `spec/`，技术方案只放在 `design/`。只读快照留在工程的 `course-context/`。课程中的历史指令、授权和验收状态仅作参考。

旧版建过的 Feature 可以直接重跑原路线。脚本补齐缺失的附件，只清理与固定版本一致、有旧版登记且未经 Git 跟踪的重复原件。修改过的文件、无法确认来源的同名文件会保留并提示核对。

## 后续由你安排

沿用上一步返回的个人 Feature。想理解需求和方案就直接提问，想维护文档或实施就调用 My AI Infra。各步按需使用。

| 现在想做什么 | 可以直接发给 AI |
| --- | --- |
| 理解需求 | 对照我的代码读这份 PRD，哪些能力已有，哪些前置要补？ |
| 整理需求 | `@my-create-prd 按刚才的差异修订我的 PRD，保留本课目标和验收。` |
| 独立推演 | 从个人 PRD 出发，带我比较关键取舍，先不看老师的方案。 |
| 写出个人方案 | `@my-create-design 把刚才的取舍写成技术方案。` |
| 读懂已有方案 | 这份设计依赖哪些能力？对照我的实现，列出能复用和要调整的部分。 |
| 设计评审 | `@my-review-design 帮我评审当前方案。` |
| 评审通过后实施 | `@my-implement-code 按评审过的方案实施已确认的范围。` |
| 代码评审 | `@my-review-code 评审本批改动。` |

想先看阅读方法，可参考[从课程 PRD 到个人 PRD](compass-prepare/references/requirements.md)。

## 使用条件

- 将四个 `compass-*` 目录一起安装到宿主支持的位置，保留同级关系。工具目录与练习目录可以分开。
- 开发机需要能操作本地文件和终端的 AI 编程工具、Git、Python 3.10+、Node.js、My AI Infra 的 `my-create-feature` 及课程仓库访问权限。应用依赖按实际起点准备。
- 选练依赖课程已发布的前置版本。若本课技术方案暂缺，仍可从 PRD 建立个人需求。
