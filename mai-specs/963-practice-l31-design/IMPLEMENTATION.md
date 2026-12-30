# 第 31 课实现记录

个人分支 `practice/L31` 从 `practice/L30@9a5abd4` 创建。仅以第 31 课的 [PRD](spec/PRD.md)、[技术设计](design/TECH_DESIGN.md) 和 [设计附录](design/CODE_DESIGN.md) 为课程输入，在个人工程上独立实现。参考资料版本为 `5d3d557eb8d9`。

## 一次工具调用如何经过网关

1. Web 用现有会话与工作区成员关系确定角色，BFF 只开放指定路径和方法。Agent 为当前 Run 构造短时委托。外部 Client 改用网关签发的可吊销令牌，握手后还要校验会话归属。见 [Web 转发](../../apps/web/src/server/http/gateway-handler.ts) 和 [网关入口](../../apps/mcp-gateway/src/index.ts)。
2. 首次授权访问按租户初始化三套服务、十个业务工具。外部 Client 可使用 `gateway_search_tools`。Compass 复用个人版 `tool_search` 和冻结目录按需装载，调用时复核当前权限、版本和指纹。关闭网关配置后保留原个人 MCP 连接。见 [Agent 桥接](../../apps/agent/src/compass_agent/tools/mcp/gateway_bridge.py)。
3. [策略](../../apps/mcp-gateway/src/policy.ts) 先过滤生命周期、角色、区域与金额，再校验参数。注册和转发分别限制上游地址，连接时复查。内置服务收到绑定目标的主体断言，外部服务只收到解封后的专用凭据。上游内容作为不可信数据返回。
4. [调用治理](../../apps/mcp-gateway/src/governance.ts) 每次转发前探测契约。指纹漂移时保留版本差异并隔离。落库准入记录后才转发，完成时以同一调用标识追加结果。取消、并发已满与上游故障分别计数。业务成功载荷遵循工具声明，错误码在 `_meta.code` 与文本中返回，避免触发第三方成功结果校验。
5. L3 写入先保存提案和等待状态。允许审批后再校验主体、工作区、参数摘要、有效期与稳定幂等键。数据库条件更新授予 30 秒执行租约。只有原请求能在租约失效后重试，已消费提案不能再用。外部系统需要独立持久化幂等键。见 [审批恢复](../../apps/agent/src/compass_agent/runtime/hitl.py)。
6. [卡片宿主](../../apps/web/src/features/mcp-gateway/card.tsx) 只从事件中读取轻量引用。加载和交互均经当前会话复核，独立沙箱无同源权限。探索结论写入输入框，由用户确认后发送。旧事件不带 `mcpApp` 时按原方式展示。

## 与个人 L30 的衔接

- 使用 Node 24、Hono、PostgreSQL 和独立端口 8105，避开观测服务。保留个人 Agent 和 Web 的数据库历史。网关专库的 0001 提供目录与授权，0002 增加治理表。SQL 从原生迁移生成，部署和回滚步骤见[专库说明](../../apps/mcp-gateway/db/main/README.md)。
- 接入 L30 已发布看板时通过 Agent HTTP 获取授权范围内的资产。未配置资产服务时使用标注的示例。网关工具创建的看板、预算与工单存放在教学库，不向真实运营平台写入。
- 将持久执行的暂停信号定义在共享执行上下文。批量工具等待任务清理完毕后继续抛出暂停信号，避免已持久化的成功事件在恢复时被合成失败占用相同序号。
- 重新生成 Python、OpenAPI、运行流和 Web 类型对应的契约产物。全仓检查使用独立工作树，隔离本机其他课程的笔记和 Next.js 临时类型输出。

## 启动与核验

按[网关运行说明](../../apps/mcp-gateway/README.md)设置专库和服务端凭据。先供应、迁移并执行 `pnpm db:sql:check -F mcp-gateway`，再启动网关、Agent 和 Web。只在隔离验收环境开启模拟开关。根目录执行 `pnpm contracts:check`、`pnpm check`、`pnpm build`。专库、UI 和容器实测见[业务验收报告](test/ACCEPTANCE_REPORT.md)。

[设计评审](review/design_review.md) · [测试计划](test/TEST_PLAN.md) · [界面验收](test/UI_ACCEPTANCE.md) · [代码评审](review/code_review.md)
