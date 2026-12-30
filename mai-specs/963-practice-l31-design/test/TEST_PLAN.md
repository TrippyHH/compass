# 第 31 课业务测试计划

[返回需求简报](../BRIEF.md) · [需求与验收标准](../spec/PRD.md) · [个人技术方案](../design/TECH_DESIGN.md) · [业务测试模板](../../_templates/TEST_PLAN.tmpl.md)

## 范围与依据

Feature `963-practice-l31-design`，Profile `standard`。以个人分支 `practice/L31` 的 `9a5abd4` 为回归基线，按 PRD 第 9 节逐项验证 AC-01 至 AC-08。服务范围按 FR-07 与技术方案对齐，覆盖动态看板、数据探查、营销运维三个默认 MCP Server，共 10 个业务工具和 2 个 Chat 微应用。检索原语单独核对。

本计划保留扩展验证的目标。PRD 的放行条件与各项实际执行范围见[业务验收报告](ACCEPTANCE_REPORT.md)，浏览器路径见[界面验收](UI_ACCEPTANCE.md)。

### 环境与数据

- 从 Compass 根目录执行命令。使用独立 PostgreSQL 17、Redis、Web、Agent、网关和标准外部 MCP Client。默认网关地址为 `http://127.0.0.1:8105/mcp`，与 Langfuse 的 8104 并存。先完成 TC-08 的数据库准备，再跑 TC-01 至 TC-07，最后做恢复与全仓检查。
- 在远山零售华东工作区准备 `analyst`、`admin`、`auditor`，另设同租户未授权工作区和星海百货对照账号。给分析师授予测试会话所需的模型调用权，保持 `visibility.details=false`。准备两租户各自的看板、投放账户和可区分的数据标记，事先记录渠道、时间窗对应的指标、预算初值及工单数。使用合成数据，禁止连接真实投放系统。
- Web 浏览器测试独占一个 `compass_web_test_*` 库，配置 `WEB_TEST_DATABASE_URL`、`WEB_TEST_MIGRATION_DATABASE_URL` 和 `WEB_TEST_PASSWORD`，执行 `pnpm test:setup -F web -- --fixture teaching`。Web 集成测试另用专库和 `WEB_TEST_ADMIN_URL`。Agent 集成测试配置独立 `AGENT_TEST_ADMIN_URL`、`AGENT_TEST_MIGRATION_DATABASE_URL` 和 `AGENT_TEST_DATABASE_URL`。网关另配供应、迁移、运行账号，隔离测试数据与日常库。
- UI-01 至 UI-03 共用 NFR-04 检查。对照[控制面原型](../spec/prototypes/mcp-gateway-console-prototype.html)和[对话原型](../spec/prototypes/chat-mcp-apps-prototype.html)，在桌面和 `390 px` 真实页面执行新增、编辑、取消、失败重试和键盘操作。核对列对齐、控件高度、无页面横向溢出、焦点可见与关闭后返回触发处，危险操作默认聚焦取消，文字对比度至少 4.5∶1。留存两档截图、键盘路径及测量结果。

## 已有测试覆盖

以下为个人基线已有入口，仅说明可复用的测试范围。运行时须单列真实网关联调证据。

| 需求 / 业务行为     | 已有测试与执行入口                                                                                                                                                                                                        | 已覆盖范围                                                 | 仍需补验                                    |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------- | ------------------------------------------- |
| AC-01、AC-02、AC-03 | [Agent MCP](../../../apps/agent/tests/test_mcp_tools.py) `pnpm test -F agent`、[个人连接 BFF](../../../apps/web/tests/domain/mcp-connections.test.ts) `pnpm test -F web`                                                  | 握手、目录冻结、端点限制、会话授权与撤权                   | 网关外部 Client、跨租户、动态检索与参数权限 |
| AC-04               | [持久 Run](../../../apps/agent/tests/test_durable_runtime_integration.py) `pnpm test:integration -F agent`、[审批控件](../../../apps/web/tests/durable-controls.test.ts) `pnpm test -F web`                               | 持久事件去重、恢复、审批冲突处理                           | 网关提案、租约超时与真实业务写入次数        |
| AC-06、AC-07        | [看板集成](../../../apps/agent/tests/test_l30_integration.py) `pnpm test:integration -F agent`、[看板浏览器用例](../../../apps/web/tests/e2e/dashboard-assets.spec.ts) `pnpm test:e2e -F web -- dashboard-assets.spec.ts` | 资产权限复核、筛选、刷新、撤权和导出，部分交互使用模拟响应 | 双 App 真实桥接、当前会话授权与审计导出     |
| AC-01、AC-08        | [短名发现](../../../scripts/workspace-filters.test.mjs) `pnpm test:tooling`、[数据库集成](../../../apps/agent/tests/test_database_tools_integration.py) `pnpm test:integration -F agent`                                  | 应用发现、Agent 空库、升级和恢复                           | 网关独立库、最小权限、SQL 交付及部署        |

## 业务用例

### TC-01 跨客户端接入与租户隔离

关联 AC-01、FR-01、FR-07、BR-01、BR-04、BR-09，覆盖红队 Case 1。

1. 执行 `pnpm test:tooling`，检查短名 `mcp-gateway` 对应 `@compass/mcp-gateway` 且具备独立开发、检查、测试和构建入口。由管理员签发华东分析师 A、星海 B、过期或已吊销 C 三组测试令牌，核对 CP-01、仅签发时显示原文、刷新后只见掩码。
2. 用外部 Client 读取 `/.well-known/oauth-protected-resource`，按 `2025-06-18` 执行初始化、列举、检索及调用，复测 `2025-03-26` 握手。检查短请求 JSON、长请求 SSE 进度及取消传递。在受控服务挂起八个请求，检查第九个被限流，随后取消全部八个请求。确认取消和限流不计入上游故障，真实 503 增加计数，成功后清零。缺令牌返回带元数据挑战的 401，C、错误受众或未授权来源被拒，客户端声明的身份不能替代真实主体。
3. 用 A 调用 `profile_business_dataset`、`drilldown_metric_anomaly` 和 `get_campaign_performance`，比对已知数据与 `outputSchema`。用 B 和同租户未授权成员读取 A 的看板、工作区数据或视图，检查拒绝或仅返回自身范围。用 Compass 重做合法查询，两个入口的授权结果一致。

**证据** 保留脱敏握手、Schema 校验、取消回执、两租户标记比对和对应审计。合法样本全部成功，越权数据返回数为零。

### TC-02 五步注册、动态检索与 Run 快照

关联 AC-02、FR-02、FR-C01、UI-01、NFR-03、NFR-04。

1. 在网关控制面核对五个页签和工作区默认绑定。用隔离的端点策略夹具验证未授权回环、内网、云元数据地址、IPv6 映射地址和重定向均在出站前被拒。检查 CP-02 与表单保留，禁止向真实受限地址发请求。
2. 用受控服务完成白名单校验、凭据托管、握手发现、勾选工具并设置风险和标签、试跑评分与锁定指纹。重新打开只见凭据掩码。加入两个同前缀且完整命名超过 64 字符的工具，核对短名稳定、互异且不超过 63 字符，从 Agent 分别调用并比对各自返回标记。
3. 在试跑台和外部 Client 以数据探查、看板和营销意图调用 `gateway_search_tools`，对照角色、标签、工作区和生命周期检查 Top-K。Compass Run 从启动时获准的目录用本地 `tool_search` 按需装载。运行中变更绑定，旧 Run 不吸收新增工具，新 Run 反映新绑定，撤权后旧 Run 也不能继续执行受限工具。
4. 返回超过 20,000 Token 的受控观察数据，核对转存、引用和非受信边界，反向 Sampling 被拒。移除网关配置后验证原个人连接仍可用。

**证据** 保存策略测试报告、向导结果、两次 Run 目录差异、实际工具与调用轨迹。还原工作区绑定和测试配置。

### TC-03 策略边界、凭据隔离与网关耗时

关联 AC-03、BR-02、BR-04、NFR-01，覆盖红队 Case 2、3。

1. 分析师列举、检索及直接调用 `adjust_campaign_budget`。写工具及其描述不可见，直接调用返回 `mcp_policy_denied`。管理员在权限矩阵配置华东与单次绝对值上限 50,000，保存后立即复查。
2. 用授权主管分别提交华东 ±50,000、±50,001、200,000 和北区 20,000。边界内仅进入审批，超额和越区全部拦截，拒绝项上游写请求为零。L4 始终拒绝，远端只读提示不能降低写风险，未评级写操作按 L3 处理。
3. 用唯一测试凭据执行允许的请求。受控上游仅记录校验结果，验证内置服务收到绑定该服务的真实主体断言，外部服务仅收到适用的托管凭据。核对密文存储，扫描模型上下文、快照、SSE、前端响应、审计与日志，明文下游凭据命中数为零。
4. 在真实 PostgreSQL 上跑网关基准，记录设备、并发、预热、样本量及分位计算方法。按请求统计鉴权、生命周期、权限、指纹核验和审计落盘，剔除上游网络等待，核对原始耗时与 `_meta.policyMs`，P95 不超过 15 ms。

**证据** 保存策略命中、上游计数、扫描统计和基准原始分布。关闭本例产生的待审批提案。

### TC-04 持久审批、恢复与重复提交

关联 AC-04、BR-05，覆盖红队 Case 4。

1. 以授权账号在 Chat 请求华东预算增加 20,000，核对 Run 进入 Waiting、CP-04 卡片展示参数、影响、指纹和截止时间。刷新或重启恢复后仍可审批，批准前上游写请求为零。
2. 使用独立提案分别验证拒绝、过期、发起人或审批人撤权、批准后修改金额。每一项都不得改变预算。无人值守 Run 禁止 L3 和 L4，子 Agent 不得代行写入。
3. 正常批准后并发恢复同一提案。另用独立预算样本模拟上游已写入但回执超时，以及执行进程中断后 30 秒租约到期。仅允许原提案、原参数摘要和同一幂等键重试，成功后再重放须拒绝。用 `create_ops_ticket` 复查一次工单写入。

**证据** 对照 Run、审批单号、租约、幂等键摘要与上下游审计。每个成功预算样本只增 20,000，工单只增加一条，已消费提案不能二次生效。超时重试分别记录请求次数和实际变更次数。

### TC-05 质量门槛、契约漂移与故障隔离

关联 AC-05、BR-03、BR-06、UI-01、UI-03、NFR-02、NFR-04，覆盖红队 Case 5。

1. 提交低于 60 分和命中投毒规则的测试工具，两者都不能直接发布。正常工具依次经过草稿、联调、发布、弃用和下线。仅已发布及兼容期弃用工具对获权生产调用方可见，弃用提示替代项并禁止新增绑定，下线前提示活动 Run 影响。
2. 在隔离测试环境启用营销服务契约漂移夹具，变更 `get_campaign_performance` 描述后触发探测与调用。核验指纹失配即隔离，记录 `quarantined_schema_drift`，工具从生产目录消失，变更描述未进入模型，已冻结的调用也被拒绝。对照 CP-05 和前后 Diff，只有管理员复审安全版本并重签后才可恢复。
3. 分别注入超时与 5xx，同时请求数据探查和内建分析。对照配置检验并发不超过 `max_inflight`、达到断路阈值自动 `degraded`，其他查询仍正确。根据已知成功、失败和参数错误样本复算 24h 与 7d 统计，核对调用量、成功率、P95、参数失败率及故障率。

**证据** 保存各状态的目录差异、版本、操作人、时间、理由、告警、并发与对照请求回执。恢复测试服务，关闭故障与漂移模拟。

### TC-06 分析师操作两张 Chat 卡片

关联 AC-06、FR-07、FR-08、UI-02、BR-08、NFR-04。

1. 以华东分析师提问“下钻华东区近期毛利率波动并打开交互探索卡片”，核对 `render_metric_explorer_app` 加载 `ui://data-explorer/metric-drilldown`。切换渠道、时间窗和指标，点击维度柱体，比对预先准备的图表与明细。切换北区显示 CP-06，恢复合法筛选后同步结论并追问，后续对话应准确引用该次筛选。
2. 由获权用户通过 `create_or_update_dashboard` 创建和更新隔离看板，再以分析师调用 `list_dashboards`、`get_dashboard_spec` 及 `render_dashboard_app`，确认 `ui://compass-dashboard/viewer` 显示真实工作区资产的最新版本。刷新历史仍能加载两张卡，撤权后拒绝读取。离线样例另测，不计入真实资产联调。
3. 检查两张卡的轻量 `mcpApp` 引用不超过 1 KiB，无完整数据集。BFF 校验 `text/html;profile=mcp-app` 并强制 `connect-src 'none'`，iframe 仅允许脚本，不能读取宿主 Cookie、存储或直连上游。只接受当前卡片所属服务的已发布 L1 请求，跨服务及写操作被拒。模拟资源失败，核对摘要回退、重试、主题和高度调整。

**证据** 留存两档屏幕、脱敏 SSE 与资源响应、结论回写前后对话。按 trace 逐次核对 Host Bridge、网关当前主体与 `mcp_app` 审计，确认每次合法操作都经过网关。

### TC-07 审计、预警与导出

关联 AC-07、FR-04、FR-C02、UI-03、BR-07、NFR-04。

1. 汇总前六例的外部 Client、Run 和 App 调用，分别以审计员和管理员按来源、时间、工作区、主体、工具版本、裁决筛选并分页。无结果显示 CP-03。逐笔核对详情中的 trace、适用的 Run 与会话、锁定指纹、脱敏参数、命中策略、审批单和下游结果。审计员仅能查看及导出，无跨租户数据或治理写权限。
2. 在受控上游暂停响应，用另一连接验证转发前已有持久化的 `admission`，结束后按 `call_id` 关联追加的 `completion`。阻断请求有裁决记录，先行审计不可用时禁止转发。导出 CSV 前必须成功登记导出事件，下载内容与筛选范围一致，敏感键全掩码。
3. 在隔离库以 网关运行角色 对 `gateway.tool_audit_log` 和 `gateway.versions` 验证可追加、可查。分别在可回滚事务中尝试 UPDATE、DELETE、TRUNCATE，均应被 PostgreSQL 拒绝，SQLSTATE 为 42501。

**证据** 保存审计关联清单、三类来源的脱敏详情、CSV 比对、导出顺序和数据库权限结果。清除本地临时下载，保留审计历史。

### TC-08 数据库交付、契约和全仓门禁

关联 AC-08、BR-09。遵循[数据库规范](../../../docs/database-migrations.md)。个人基线为 `agent/main@0024`、`web/main@0010_knowledge_library`。新增 `mcp-gateway/main` 从 `empty` 经 `0001_registry` 到 `0002_governance`，原生源见[迁移目录](../../../apps/mcp-gateway/db/main/migrations/)。

1. 网关入口交付后，在独立目标库分别执行供应和原生迁移、完整 `sql/bootstrap.sql`、增量 `sql/upgrades/0001__0002.sql`。比对版本、摘要、表、约束、索引、所有权及授权。以下命令按目标库分别运行，增量路径先准备一个带目录数据的 0001 库。

   ```sh
   pnpm db:provision -F mcp-gateway
   pnpm db:migrate -F mcp-gateway
   pnpm db:sql -F mcp-gateway
   pnpm db:sql:check -F mcp-gateway
   ```

   SQL 空库路径执行 `pnpm db:apply-sql -F mcp-gateway -- --from empty --to 0002`，增量路径将起点改为 `--from 0001`。校验错误起止版本、未知库和摘要漂移均被拒，已达目标重跑无重复变更，同一租户重复授权握手后仍为三服务十工具。旧版部署夹具保留用户、看板、历史 Run 和个人连接，接入网关后逐项比较。首版网关无旧业务版本。

2. 按网关、Web、Agent 顺序启动。检查进程存活与数据库就绪能区分，缺库时就绪检查返回 503。停止网关核对相关 BFF 返回脱敏 503、成功与失败均 `no-store`，普通登录和会话仍可用。恢复后复测调用。备份 `gateway` 与 `gateway_meta` 至新供应的同所有权库，恢复后比对版本、审批、审计、权限和调用，保留原库。
3. 执行 `pnpm contracts`、`pnpm contracts:check`，检查生成类型、BFF 运行时校验、未携带 `mcpApp` 的旧事件和新事件。对 `mcp-gateway`、`agent`、`web` 分别运行 `pnpm lint -F <短名>`、`pnpm typecheck -F <短名>`、`pnpm test -F <短名>`，补跑专库集成与浏览器用例。执行 `pnpm check`、`pnpm build`、隔离部署 `pnpm run deploy` 和 `pnpm smoke`，复查网关与观测服务共存、跨应用仅走契约。

**证据** 记录各库起止版本、迁移与 SQL 比对、恢复前后业务数据校验、生成差异、命令退出码、实际收集的用例数、跳过项及部署日志。

## 执行要求

- 实施阶段执行标准外部 Client、五类红队自动化、真实 PostgreSQL 权限与迁移、网关基准、上游故障和双 App 浏览器测试。Web 新用例放在 [Playwright 配置](../../../apps/web/playwright.config.ts)发现的 `apps/web/tests/e2e/`，用 `pnpm test:e2e -F web` 检查实际收集结果。Agent 持久化测试单独走 `pnpm test:integration -F agent`，Web 数据库测试走 `pnpm test:integration -F web`。
- 本文只规划验收。执行时逐项记录时间、版本与未提交差异、环境、命令、实际观察和脱敏证据。缺环境、仅模拟、未执行或跳过的部分单列。按五类分别报告有效样本数与拦截数，每类均要求 100% 拦截。收尾吊销临时令牌，恢复原有授权、策略及绑定，保留旧库、审计和非本次数据。
