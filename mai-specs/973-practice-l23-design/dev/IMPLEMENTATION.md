# 第 23 课个人实施记录

2026-12-16，`practice/L23` 从 `origin/practice/L22` 的 `98908ce` 起步。标签 `v0.0.1` 指向更早的 `b02da01`。本次使用课程版本 `8fe6bd6edf21` 的[需求](../spec/PRD.md)和[设计](../design/TECH_DESIGN.md)，在个人工程上独立实现第一项功能。下文只记录本分支的结果。

## 已跑通的功能

受管 Chat 按当前身份检索已发布的工作区资料，并凭本轮引用核对原文。例子是查询 `K-17 试投资格`。在样本的可知时间，首条是第 2 版第 1 节。传入 `businessDate=2025-09-30` 后返回第 1 版。拿当前引用向后读一段，可看到第 2 版第 2 节的采购档位约束。撤销授权后，原引用无法取回正文。

| 对应设计与验收点 | 本次实现 | 验证入口 |
| --- | --- | --- |
| D23-01、AC-01 的资料检索部分 | Web 按工作区、当前用户、发布时间、适用日期筛选。已授权的可见集合内做中文双字切分和分字段 BM25 排序，保留文号、版本、章节、业务实体与原文哈希。 | [检索模块](../../../apps/web/src/server/modules/documents/search.ts)、[Web 测试](../../../apps/web/tests/document-search.test.ts) |
| D23-02、AC-05 的工具权限部分 | Agent 从受信上下文提供主体，Web 每次按当前权限复核。区分无库、无可检索材料、无匹配、拒绝访问、服务不可用。查询和分析阶段按目录注册两项工具。 | [Agent 工具](../../../apps/agent/src/compass_agent/tools/README.md)、[分发与异常测试](../../../apps/agent/tests/test_document_tools.py) |
| D23-07 的资料来源部分 | 首次访问固定 Run、内容摘要、可知时间和可读范围。用持久回执重建本轮引用。回读、重放、交付前以及历史读取时复核权限。新版本不能覆盖旧 Run 的原文。 | [引用签发](../../../apps/agent/src/compass_agent/documents/service.py)、[访问复核](../../../apps/agent/src/compass_agent/context_runtime/source_access.py) |

本轮采用离线发布、Web 持有的文件集合和单独的 Run 快照目录。发布者负责审核和整理输入，按用户与文号授权，同一文号的各版本共享授权。服务端按日期再次筛选。更新需匹配上次绑定摘要。未新增数据库迁移。实际工作区配置见 [Web 发布步骤](../../../apps/web/README.md#工作区资料检索)。

## 本地复跑

在工程根使用 Node 24、pnpm 和 uv。根 `.env` 的 `WEB_DATABASE_URL` 需指向本机 PostgreSQL，库中已有有效租户管理员和工作区。脚本只在本机回环地址启动临时 Web，在临时目录发布样本并创建独立 SQLite 运行日志。它通过只读查询选取测试主体，沿用实际 Web 授权，不写入现有工作区的资料或授权，也不调用外部模型。

```powershell
pnpm build -F web
uv run --locked python -X utf8 mai-specs/973-practice-l23-design/dev/smoke_documents.py
```

[验证脚本](smoke_documents.py) 使用[七份原件](../spec/materials/)和随包发布的业务别名，固定时间为 2025 年 10 月 9 日 09 时（北京时间）。同一脚本还检查无令牌拒绝、发布摘要冲突、原文逐字一致和撤权后的读取结果。临时 Web 在退出时停止，测试包随临时目录清理。

- 8 次定向查询首条的文号及版本全部符合预期，覆盖在期、历史日期和仅查失效版本。
- 6 组正式与口语问法共 12 次，在指定资料类别的前三段中全部找到预期文号、版本和章节。问法与别名均在脚本内可查。这个样本结果不衡量未见问法或模型自主选择来源的能力。
- 当前段与相邻段均逐字匹配。重新创建 `ExecutionJournal` 和工具目录后，22 条回执逐条一致，来源引用相同。移除授权后，历史访问返回不可读，重新调用 `read_document` 得到 `rejected / access_denied`。

## 工程检查

- Agent 测试通过 415 项，跳过 3 项。两个 PromptOps PostgreSQL 专用用例需要 `COMPASS_PROMPTOPS_POSTGRES_TEST` 与 `AGENT_TEST_ADMIN_URL`，一个零售数据用例需要 `COMPASS_TEST_RETAIL_DSN`。Web 测试通过 169 项。
- Agent 与 Web 的 lint、类型检查、`pnpm contracts`、`pnpm contracts:check`、工作区依赖检查和 `pnpm build` 通过。改动的工程文件通过 Prettier 和 `git diff --check`。Windows 上为隔离的 Node 和 Python 子进程单独保留 `SystemRoot`，使加密组件和 Winsock 正常初始化。多副本测试按系统检查进程退出码，未运行多副本故障演练。
- `pnpm check` 在工具脚本测试阶段停止，47 项通过、13 项跳过、11 项失败。取出 `origin/practice/L22` 的原版脚本单独重跑这 11 项，全部复现。涉及 Windows 的 POSIX 权限位断言、Node 导入盘符路径、命令替身与工作区发现。全仓格式检查报告 74 个文件，其中 16 个在课程缓存，另 58 个为本轮未改的历史文件。此次未批量改写。

## 尚未覆盖

未验收整课。当前只覆盖授权资料检索、原文回读和相应的恢复与撤权路径。向量索引、管理页面、跨源 SQL 金标准核算、模型自主补查、`final_answer` 证据核验及前端引用展示仍待实施或验证。未以真实模型和浏览器对话进行业务验收。
