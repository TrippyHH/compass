# 记忆搜索与应用优化文档

[技术方案](TECH_DESIGN.md) 是需求、决策和验收条款的维护入口。[离线阅读版](TECH_DESIGN.html) 供讲解与审阅，使用 [阅读文稿](document/guide.md) 和 [生成配置](document/edition.json)。工具与提示词 Diff、架构图、时序图和 Python 设计片段直接引用主方案中的代码块。数据或行为调整时同步阅读文稿和技术方案。

[本地生成入口](document/render.mjs) 调用项目离线阅读器，再内嵌[差异样式](document/diff.css)。删除行和新增行保留原始符号，长文案自动换行。Diff 的单一维护源是主方案第 2.4、2.5 节。JSON 差异按解码后的字段阅读，行号相对该字段，不可直接用作仓库补丁。

从 Compass 根目录运行以下命令。需要本机已安装项目离线阅读器及其 Chromium 依赖。

```sh
node mai-specs/960-memory-search-application/design/document/render.mjs
node .agents/skills/my-create-feature/scripts/validate-feature.mjs --feature mai-specs/960-memory-search-application --artifact design
```

离线打开生成的单文件，核对顶栏与正文搜索、键盘目录、图表放大与导出、代码复制和窄屏滚动。此需求独立于课程资源发布流程。
