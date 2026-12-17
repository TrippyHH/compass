# 第六篇作业：诊断并优化 Compass Context Engineering 效果

《企业级Agent工程架构实战营》｜第六篇：Agent Context Engineering 篇

## 一、作业内容

基于 Compass 第六篇完结基线（标签 `lesson-26-checkpoint-20261126`），在本地运行项目并体验当前的多场景问答与分析链路。发现当前 Context Engineering 在效果、准确性或成本效率上的真实问题，使用 `my-ai-infra` SDD 流程管理优化设计与交付，用固定测试题完成优化前后的量化对比，并通过自己 Fork 的 Compass 仓库 GitHub Pages 发布完整设计资产与静态 HTML 报告。重点在于通过 Trace 精准归因、规范推进优化并验证收益，无需重写整套 Context Runtime。

### 1. 准备基线环境与 `my-ai-infra`

Fork 并克隆 [Compass 仓库](https://github.com/shanggqm/compass)，切换到第六篇完结标签并创建自己的作业分支：

```bash
git checkout -b homework/chapter-06 lesson-26-checkpoint-20261126
```

按照 Compass 根目录 `README.md` 启动服务，完成平台管理员初始化、PromptOps 首个快照发布以及零售演示数据与语义包导入。

在仓库根目录确认已安装并初始化 [my-ai-infra](https://github.com/shanggqm/my-ai-infra)（需要 Node.js 22+）：

```bash
npm install --global @easyuseai/my-ai-infra
mai init
mai doctor
```

### 2. 发现当前 Context Engineering 的问题

结合第六篇的六个核心环节，在 Compass 中实际运行多类经营问题，并查看 Context Trace，定位 **2～3 个具体的上下文工程问题**，记录对应的 Badcase 与根因归类：

| 排查切入点                | 常见问题示例                                                         |
| ------------------------- | -------------------------------------------------------------------- |
| PromptOps 与多场景装配    | 不同场景指令冲突、阶段约束过重或缺失、变量装配不完整导致行为偏离     |
| 企业经营语义治理          | 同名指标口径歧义、维度/时间语义解析不准、字段映射错误                |
| 语义查询与 Agentic Search | 证据召回不全、漏查关键非结构化文档、重复或无效查询过多               |
| 上下文选择与压缩          | 冗余历史或大表结果挤占窗口、压缩后关键数值或口径丢失、Token 消耗过高 |
| 长任务 Goal 与 SubAgent   | 跨窗推进时目标漂移或重复查数、子任务摘要信息不足                     |
| 上下文安全与边界          | 外部内容越权干扰指令、敏感或跨租户上下文边界未收紧                   |

### 3. 按 `my-ai-infra` SDD 流程实施优化并完成前后对比

针对定位出的问题，严格使用 `my-ai-infra` 的 SDD 流程完成问题规格定义、优化技术方案、评审、实施（调整 Prompt Profile、补齐或修正语义定义、优化检索与上下文装配/压缩策略，或修改相关代码）及验收，将完整的 SDD 过程产物保存在 `mai-specs/` 对应的 Feature 目录中。

准备一组 **6～10 道测试题**（涵盖你发现的 Badcase 与常规回归题），在优化前（`lesson-26-checkpoint-20261126` 基线）与优化后使用相同条件运行，输出前后对比结果，至少包含：

- 任务回答准确率 / 关键事实或口径命中率；
- 上下文 Token 消耗与端到端耗时；
- 典型 Badcase 的优化前后效果对比与 Trace 截图。

### 4. 发布到个人 Compass Fork 的 GitHub Pages

将本篇作业的展示内容生成静态页面并部署到自己 Fork 仓库的 GitHub Pages，确保评审者打开一个 URL 即可完整浏览：

- **完整的 SDD 设计资产**：来自 `mai-specs/` 的需求说明、技术方案、评审记录、测试计划与验收记录；
- **最终静态 HTML 设计方案与对比报告**：包含 Badcase 清单、Context Trace 根因归类、优化方案设计、测试集说明以及优化前后量化对比表与关键截图；
- **代码与复现入口**：页面中附上对应作业分支与配置/代码改动说明，以及本地复现步骤。

## 二、作业质量要求

1. **严格使用 `my-ai-infra` 管理研发流程**：`mai-specs/` 下保留完整且符合规范的 SDD 过程产物，并与最终优化改动保持一致。
2. **问题定位与优化对比真实可复现**：每个问题均附可复现 Badcase 与 Context Trace 证据；前后对比涵盖 Badcase 与常规回归题，确保优化不引入明显副作用。
3. **GitHub Pages 页面完整可访问**：评审者通过提交的单个 URL 可直接阅读静态 HTML 设计方案、优化对比报告及完整 SDD 设计资产，无死链或缺失图片。

## 三、作业提交方式

**提交自己 Fork 的 Compass 仓库 GitHub Pages 可访问 URL 即可。** 优化改动、测试集、`mai-specs/` 过程资产及静态 HTML 报告均需推送至个人仓库并成功发布到 GitHub Pages。

评审重点是 `my-ai-infra` SDD 设计资产完整度、上下文问题诊断与优化方案质量，以及静态 HTML 报告中的前后量化对比证据。

提交示例：

```text
https://你的账号.github.io/compass/assignments/chapter-06/
```
