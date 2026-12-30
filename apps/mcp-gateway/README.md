# MCP 工具网关

运行环境为 Node 24、pnpm 11 与 [独立 PostgreSQL 库](db/main/README.md)。在项目根执行 `pnpm install --frozen-lockfile`，按数据库说明供应并迁移，再通过进程环境配置服务。

- `MCP_GATEWAY_DATABASE_URL` 只使用运行角色。`MCP_GATEWAY_ENCRYPTION_KEY` 为独立的 32 字节随机密钥，使用十六进制或 Base64 编码。`MCP_GATEWAY_SERVICE_SECRET` 为至少 32 字符的独立随机密钥，仅供网关、Agent 与 Web 在服务端签发或核验短期委托。
- `MCP_GATEWAY_PUBLIC_URL` 为外部客户端看到的源地址。默认在 `127.0.0.1:8105` 监听。将 `MCP_GATEWAY_URL` 配给 Web 和 Agent，值为内部源地址，不带尾斜杠与 `/mcp`。关闭该配置即可停用自动发现。需要读取 L30 已发布看板时另给网关配置 `AGENT_API_URL` 和 `COMPASS_AGENT_SERVICE_TOKEN`。未配置时使用明确标注的示例看板。预算、工单和新建工具看板使用独立教学数据。
- 上游默认拒绝。通过 `MCP_GATEWAY_ALLOWED_ORIGINS` 配置逗号分隔的 HTTPS 来源。`MCP_GATEWAY_LOCAL_ORIGINS` 和 `MCP_GATEWAY_REDTEAM_SIMULATION_ENABLED` 仅用于本机专库验收，正式运行留空或关闭。外部写工具必须支持 `Idempotency-Key` 去重。
- 启动 `pnpm dev -F mcp-gateway`，检查 `/healthz` 与 `/readyz`。生产运行 `pnpm --dir apps/mcp-gateway build` 和 `pnpm --dir apps/mcp-gateway start`。独立镜像构建命令为 `docker build -f deploy/containers/mcp-gateway.Dockerfile -t compass-mcp-gateway:l31 .`。在反代处只公开 `/mcp` 与受保护资源元数据，禁止转发 `/internal`。
- 工作区管理页签发、轮换和吊销令牌。客户端按页面配置使用 Streamable HTTP，完成初始化后保留会话头。令牌绑定签发时的主体、空间和权限，离岗或变更权限时要吊销。个人连接按原策略使用，托管工具按需检索，高风险写入在 Compass 对话中审批。执行前再次核验权限、指纹、参数和提案。
- `pnpm --dir apps/mcp-gateway test` 默认只跑离线用例。专库测试须显式设置 `MCP_GATEWAY_ACCEPTANCE=true`，先阅读 [测试入口](tests/redteam-and-e2e.test.ts) 的本地地址及隔离库限制，另行启动对应网关，避免操作共享库。
