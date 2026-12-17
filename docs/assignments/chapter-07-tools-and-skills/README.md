# 第七篇作业：为 Compass 独立开发一个业务 Skill 并完成评测

《企业级Agent工程架构实战营》｜第七篇：Agent 工具、插件与技能治理篇

## 一、作业内容

基于 Compass 第七篇 Skill 能力基线（标签 `lesson-30-checkpoint-20261202`），使用 `my-ai-infra` SDD 流程独立设计、开发并接入一个全新的业务 Skill，完成一次开启前后的效果评测，并通过自己 Fork 的 Compass 仓库 GitHub Pages 发布完整设计资产与静态 HTML 报告。选题自由，避开课堂已实现的「经营异动多维归因诊断」与「高管经营看板与深度复盘报告」，重点体验渐进式 Skill 设计、规范 SDD 交付与数据驱动的效果验证。

### 1. 准备基线环境与 `my-ai-infra`

Fork 并克隆 [Compass 仓库](https://github.com/shanggqm/compass)，切换到第七篇基线标签并创建自己的作业分支：

```bash
git checkout -b homework/chapter-07 lesson-30-checkpoint-20261202
```

按照 Compass 根目录 `README.md` 启动服务，先熟悉已有内置 Skill 的目录组织与加载机制（参考 `apps/agent/src/compass_agent/prompts/skills/` 下的示例）。

在仓库根目录确认已安装并初始化 [my-ai-infra](https://github.com/shanggqm/my-ai-infra)（需要 Node.js 22+）：

```bash
npm install --global @easyuseai/my-ai-infra
mai init
mai doctor
```

### 2. 按 `my-ai-infra` SDD 流程独立设计并开发一个新 Skill

选择一个具体的业务场景，使用 `my-ai-infra` SDD 流程完成需求规格、Skill 架构设计、评审、开发接入与验收（完整过程产物保存在 `mai-specs/` 对应的 Feature 目录中），并按 Compass 渐进式 Skill 规范组织资产：

- **核心结构**：包含主控指令文件 `SKILL.md`（明确使命边界、触发条件、分步 SOP、护栏与完成检查项）及按需读取的 `references/` 参考手册；
- **可选增强**：如场景涉及精确计算、格式组装或硬规则校验，可按需加入确定性 `scripts/` 脚本，或演示一轮 `learned/` 经验沉淀；
- **正常运行**：能在 Compass 中被正常发现、加载，并配合现有语义查询、SQL、文档检索或沙箱工具跑通目标任务。

### 3. 选题参考

你可以自由发挥，也可以从以下零售经营场景中选择一个切入：

| 参考方向                          | 核心能力设想                                                         |
| --------------------------------- | -------------------------------------------------------------------- |
| 大促备货与库存周转预警 Skill      | 结合历史销量、当前库存与滞销/断货风险，输出分级补货与清仓建议        |
| 营销投放 ROI 诊断与预算分配 Skill | 拆解各渠道花费、转化与退货后净 ROI，定位低效投放并给出调优建议       |
| 售后高退货商品品控复盘 Skill      | 定位高退货品类与 SKU，结合订单特征与业务文档排查质量或履约问题       |
| 会员复购与流失挽回分析 Skill      | 按客群分层分析复购周期与流失拐点，输出重点挽回人群与运营动作         |
| 自选业务场景 Skill                | 结合你自身行业或日常工作场景，在现有数据结构上定义一个专用分析 Skill |

### 4. 完成一次 Skill 效果评测

为自己开发的 Skill 准备 **5～8 个测试 Case**（包含典型命中任务，以及 1～2 个不应误触发的干扰任务或边界任务），对比**未开启该 Skill（基线裸跑）**与**开启该 Skill 后**的表现：

- **触发准确性**：目标任务是否稳定加载该 Skill，非目标任务是否避免误触发；
- **执行轨迹与输出质量**：关键分析步骤、指标口径、证据覆盖度与结论完整度是否有明确提升；
- **效率与成本**：工具调用步数、Token 消耗与耗时变化；
- **调优记录（加分）**：记录至少 1 次根据评测结果对 `SKILL.md` 或 `references/` 的迭代改进。

### 5. 发布到个人 Compass Fork 的 GitHub Pages

将本篇作业的展示内容生成静态页面并部署到自己 Fork 仓库的 GitHub Pages，确保评审者打开一个 URL 即可完整浏览：

- **完整的 SDD 设计资产**：来自 `mai-specs/` 的需求说明、技术方案、评审记录、测试计划与验收记录；
- **最终静态 HTML 设计方案与评测报告**：包含场景定义、Skill 目录与渐进式设计方案、测试用例与评分标准、开启前后量化对比数据及关键运行输出 / Trace 截图；
- **代码与体验入口**：页面中附上对应作业分支、Skill 源码目录链接及本地启动与体验步骤。

## 二、作业质量要求

1. **严格使用 `my-ai-infra` 管理研发流程**：`mai-specs/` 下保留完整且符合规范的 SDD 过程产物，并与最终 Skill 实现保持一致。
2. **Skill 结构规范且可实际运行**：`SKILL.md` 边界清楚、步骤可执行，细节规范合理下沉至 `references/`（或 `scripts/`）；按说明启动 Compass 后可正常触发并完成任务。
3. **GitHub Pages 页面完整可访问**：评审者通过提交的单个 URL 可直接阅读静态 HTML 设计方案、Skill 评测报告及完整 SDD 设计资产，无死链或缺失图片。

## 三、作业提交方式

**提交自己 Fork 的 Compass 仓库 GitHub Pages 可访问 URL 即可。** 新开发的 Skill 源码、评测集、`mai-specs/` 过程资产及静态 HTML 报告均需推送至个人仓库并成功发布到 GitHub Pages。

评审重点是 `my-ai-infra` SDD 设计资产完整度、Skill 的工程设计质量，以及静态 HTML 报告中的开启前后评测结果。

提交示例：

```text
https://你的账号.github.io/compass/assignments/chapter-07/
```
