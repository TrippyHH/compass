# 第 28 课代码评审

[简报](../BRIEF.md) · [设计评审](design_review.md) · [测试计划](../test/TEST_PLAN.md) · [验收报告](../test/ACCEPTANCE_REPORT.md)

## 结论与范围

2026-12-28 复评通过，建议合并到个人练习分支。AC-01 至 AC-06 均有对应执行证据，无未关闭的 P0 或 P1 问题。

比较基线为个人 `practice/L27` 和本次提交前的 `practice/L28` 共同指向的 `7706ed1e96e602be90e496c1a7b43ccae7c1adcd`。核对了暂存区、未暂存差异和未跟踪文件。评审覆盖 Agent、Web、契约、迁移及生成 SQL、演练程序和本课档案。排除本地 L27 笔记、笔记索引及 Next.js 构建生成的声明路径变动。

使用独立工作树检验待提交内容，验证时的 Git 树为 `0029bfff9e7846cdcfaaff33caaef09f1b3c5c23`。验证后仅更新本课文档与路线图。下文行号相对于复验版本。

## 发现与修复复核

| 优先级与状态 | 触发路径与影响                                                                                                      | 修复与证据                                                                                                                                                                                                                                                                                                                   |
| ------------ | ------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| P1 已关闭    | AC-03、06。首次运行检索成功但总览命中统计为零。新增的进程内检索路径缺少持久回执和工具绑定，恢复也无法按原顺序重放。 | [分发器](../../../apps/agent/src/compass_agent/tools/dispatcher.py#L390)记录检索回执，[执行日志](../../../apps/agent/src/compass_agent/runtime/journal.py#L664)写入绑定。恢复后顺序、提示和声明一致。[总览](../../../apps/agent/src/compass_agent/context_ops/queries.py#L386)复核 1 个 Run、3 次检索、2 次命中。            |
| P1 已关闭    | AC-02、04。首次全仓测试暴露旧分析页管理权限回归，以及冲突响应丢失错误码和版本。旧客户端可能无法操作或无法提示刷新。 | [授权分支](../../../apps/web/src/server/modules/models/application/authorize.ts#L58)保留原入口的分析权限，插件使用和审核分别检查插件权限与管理员角色。运行时独立复核授权。[错误映射](../../../apps/web/src/server/model-agent-client.ts#L33)保留已知错误码与版本。Web 单测通过，实际旧版本 PATCH 返回 409，DELETE 返回 204。 |
| P1 已关闭    | AC-05。新增目录使用 PostgreSQL 的正则约束，SQLite 建表不支持同一表达式。无条件创建会阻断原有测试数据库初始化。      | [目录实体](../../../apps/agent/src/compass_agent/plugins/entities.py#L29)限定该约束只在 PostgreSQL 生成，两个方言均保留分域唯一索引。Agent 回归及 PostgreSQL 17 迁移、权限与恢复验证通过。                                                                                                                                   |
| P1 已关闭    | AC-06。个人列表继承通用表格 560 px 最小宽度，390 px 视口出现 592 px 页面，键盘操作需要横向滚动。                    | [插件样式](../../../apps/web/src/features/plugins/plugins.css#L184)在插件范围内解除最小宽度。桌面与 390 px 的 Playwright 共 8 项通过，检查页面宽度、焦点与键盘操作。                                                                                                                                                         |

## 关键路径复核

- **AC-01、02** 从[运行入口](../../../apps/agent/src/compass_agent/runtime/service.py#L416)核对默认装配、手选集合和直出条件。真实公网与个人零售服务在同一 Run 交付结果。关停、撤权后新 Run 无外部声明。SC-39 仅发起一次流式请求。
- **AC-03** [检索实现](../../../apps/agent/src/compass_agent/tools/tool_search_engine.py#L123)以当前可见声明计算余量。测试覆盖注册边界、空结果、重复激活、槽位及字节耗尽和跨宿主审批恢复。52 个外部工具时首轮估算从 16,613 降至 1,020 Token。
- **AC-04** [个人连接](../../../apps/agent/src/compass_agent/plugins/catalog_service.py#L107)和[目录状态变更](../../../apps/agent/src/compass_agent/plugins/catalog_service.py#L284)共用[工具检查](../../../apps/agent/src/compass_agent/plugins/admission.py#L41)。核对跨主体拒绝、同址留空保留密文、改址不转送旧凭据、上架不复制密钥和版本冲突。[在途监视](../../../apps/agent/src/compass_agent/tools/mcp/service.py#L223)在下架后中止调用并阻止交付。
- **AC-05** [出站客户端](../../../apps/agent/src/compass_agent/tools/mcp/client.py#L65)检查解析结果并固定拨号。地址拒绝、302、单点故障和三种协议握手均有回归。个人 L27 没有共享沙箱迁移，以无 DDL 的 [0021](../../../apps/agent/migrations/versions/0021_personal_bridge.py) 衔接 [0022](../../../apps/agent/migrations/versions/0022_plugin_marketplace_lite.py)。升级须核对个人迁移历史。
- **AC-06** 对照模型请求、加密回执、ContextOps 与 OTel 内存导出。授权页面展示脱敏摘要。公开进度和 Span 未出现测试查询原词及凭据。浏览器用例另覆盖市场操作和时间线。

## 验证边界

在验证工作树根目录执行 `pnpm check`，退出码为 0，16 项任务全部成功。生产构建 `pnpm build` 及服务联调 `pnpm smoke` 退出码均为 0。数据库、浏览器、专项回归与条件跳过明细见[验收报告](../test/ACCEPTANCE_REPORT.md)。

本次以模型回放控制检索和审批顺序，未测真实模型自主选工具的成功率。浏览器对接口状态使用受控响应，另用真实 HTTP、数据库和 MCP 验证操作链。开发服务器对基线依赖 Next.js 16.4.1 发出安全升级提示。本课未更改依赖版本，生产部署前应单独核对并复测升级。
