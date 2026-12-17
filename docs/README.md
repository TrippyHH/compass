# 工程文档

## 学员跟随开发

[课程作业目录](assignments/README.md)按篇章列出任务、起点和提交方式。

[总入口](guides/README.md) · [公共环境](guides/setup/README.md) · [逐课目录](guides/lessons/README.md) · [工具包](guides/follow-along/README.md)

连续跟课沿用个人代码，独立选练从该课指定的前置标签创建工程。两种方式都从老师 main 固定本课规格，开发后再用完成标签对照。

[模型接入](guides/references/model-providers.md) · [按课联调](guides/references/integration.md) · [第 36 课取样与复验](guides/references/evalops.md) · [第 37 课评测集构建与复验](guides/references/eval-datasets.md) · [故障排查](guides/references/troubleshooting.md)

## 工程规范与架构文档

- [主干开发与运行指南](local-development.md)，涵盖首次安装、日常启停、端口、测试和部署。
- [0001：M0 workspace 与工程边界](adr/0001-workspace.md)
- [数据所有权与 SQL 迁移管理规范](database-migrations.md)：跨 app 数据归属、完整/增量 SQL、版本、SDD 交付与验收。
- [项目协作规则](../AGENTS.md)
- [Compass UI 样式规范](ui-style-guide.md)
- [验证记录](verification.md)
- [编码规范与格式化](coding-style.md)：TypeScript / React、Python、EditorConfig 和编辑器保存动作。
- [提示词格式约定](prompt-format.md)

产品与架构源统一维护在 [Feature 999 需求目录](../mai-specs/999-compass-product-course-landing-app/README.md)。本目录只补充 Compass 实施决策、学员指南和可复现证据。

## 业务数据与单课运行说明

- [data-seeding.md](data-seeding.md)：Feature 998 合成零售数据包、候选库发布、源权限与回切操作。
- [lesson-15-agent-run.md](lesson-15-agent-run.md)：第 15 课 Agent Run 与 Retail 查询课堂复现。
- [lesson-16-controlled-autonomy.md](lesson-16-controlled-autonomy.md)：第 16 课受控自主执行、Todo 与预算档案配置。
- [lesson-18-tool-runtime.md](lesson-18-tool-runtime.md)：第 18 课统一工具、MCP、OpenSandbox/NFS 启动和验收。
- [lesson-19-durable-runtime.md](lesson-19-durable-runtime.md)：第 19 课持久运行、Checkpoint 恢复与 HITL 审批。
- [lesson-20-production-runtime.md](lesson-20-production-runtime.md)：第 20 课多副本 Agent 队列、Scheduler 与定时任务。
- [lesson-21-context-runtime.md](lesson-21-context-runtime.md)：第 21 课 Context Runtime 与 PromptOps 演示操作。
