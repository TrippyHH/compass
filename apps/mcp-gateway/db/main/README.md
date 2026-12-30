# mcp-gateway/main

PostgreSQL 上使用名称包含 `gateway` 的独立数据库。管理员、迁移和运行连接分别取自 `MCP_GATEWAY_PROVISION_DATABASE_URL`、`MCP_GATEWAY_MIGRATION_DATABASE_URL` 和 `MCP_GATEWAY_DATABASE_URL`，后两者指向同一主机与库的不同账号。除供应步骤外无需管理员连接。

1. 仓库根目录执行 `pnpm db:provision -F mcp-gateway`，建立缺少的角色及数据库。新库的注释为 `compass:mcp-gateway/main`，迁移前复核库名、所有者及注释，拒绝接管其他库。已有角色的密码保持不变。
2. 原生方案执行 `pnpm db:migrate -F mcp-gateway`。迁移在事务锁内核对 `gateway_meta.gateway_revision`，逐个应用缺少的迁移，按目标版本发放运行权限。版本 0001 提供目录与令牌，0002 增加治理与审计。
3. SQL 交付由同一组迁移产生。执行 `pnpm db:sql -F mcp-gateway` 后运行 `pnpm db:sql:check -F mcp-gateway`。新库执行 `pnpm db:apply-sql -F mcp-gateway -- --from empty --to 0002`。已有 0001 的库改用 `--from 0001`。版本或摘要不一致时停止，禁止直接改历史脚本。
4. 首次授权握手或控制面请求按租户幂等初始化三套内置服务。运行账号对 `gateway.tool_audit_log` 与 `gateway.versions` 只有读和追加权限。

升级前用 `pg_dump -Fc` 备份整个专库，另行保管加密密钥和数据库角色。恢复到独立同所有权的库后核对版本、权限、工具和审计，再切换连接。回滚应用时关闭新入口即可，保留原库和审计。
