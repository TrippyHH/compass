# Agent / main 数据库

Owner 为 `agent/main`，PostgreSQL 17。迁移唯一源为 [Alembic revisions](../../migrations/versions/)，受管工具为 [database.py](../../scripts/database.py)。当前版本 `0009`：保留 `0001` 的演示数据，0002 增加 `model_provider`、`model_change`、`model_call`，0003 将已有 `aliyun_decision` 绑定迁移为通用 `systemone_decision`，保持 ID、型号、凭据、配置版本和历史记录。0004 为调用表追加可空 `execution` JSON，记录至多两次尝试的安全摘要；旧行保持 null。0005 新增每个工作区一行的 `retail_connection`，配置密码加密，更新按 revision 比较。0006 将旧 Retail 记录复制为工作区默认连接，保留密码密文和 revision，再移除原表。新 `data_connection` 同时支持普通 PostgreSQL 与 MySQL。0007 追加 `workflow_asset`，保存工作区个人的 JS 源码、摘要与运行契约。0008 增加 MCP 配置和 Sandbox 租约。0009 增加持久运行实体及物理模型尝试，扩展调用表的加密输入/输出。Provider 凭据与 Runtime 内容使用不同用途的密文。

## 配置与执行

- `DATABASE_URL`：`compass_agent_runtime`，仅运行与 seed 使用。
- `AGENT_MIGRATION_DATABASE_URL`：`compass_agent_migrator`，通过 `SET ROLE compass_agent_owner` 迁移。
- `AGENT_PROVISION_DATABASE_URL`：本地供应管理员，只在 provision 使用。数据库限 `compass_agent` / `compass_agent_*`；既有 `compass` 演示库可显式接管。

从 Compass 根目录执行：

```bash
pnpm db:provision -F agent
pnpm db:migrate -F agent
pnpm db:seed -F agent
pnpm db:sql -F agent
pnpm db:sql:check -F agent
```

供应仅支持本机教学部署，拒绝未知角色与数据库对象；不会重设已有角色密码。新库 owner 为无登录角色，migrator 获得 owner 成员资格；runtime 无 DDL、删除审计或改写版本表权限。已有 `0001` 库须符合原表/约束，供应工具才会接管并登记迁移源摘要。接管前停止写入并备份；将两条 Agent URL 显式指向旧库，供应管理员指向同一实例。

原生迁移与 SQL 执行均核验数据库所有者、版本和迁移源 SHA-256，通过事务 advisory lock 串行化；失败回滚本次事务。版本摘要登记在 `alembic_version` 表注释，历史 revision 保持不可变。API 启动和契约生成不执行迁移。

## SQL 交付

[manifest.json](sql/manifest.json) 登记工具版本、源路径、SHA-256 和固定区间。清单 sources 相对本目录，files 相对 sql/。[bootstrap.sql](sql/bootstrap.sql) 从空库安装 0009，受管增量覆盖 0001～0008。已有历史增量保留原字节。使用受管入口安装：

```bash
pnpm db:apply-sql -F agent -- --from empty --to 0009
# 旧库按当前版本使用 --from 0001 至 --from 0008；已达目标时安全返回 already_applied。
```

先完成供应与备份，停止模型写入，迁移 Agent 到 0009。按部署需要使用运行账号执行 seed 导入默认 Retail 连接，再发布两端应用。准备服务令牌、加密密钥与端点允许列表。数据库各自独立事务；任一步失败保留实际版本并停止功能开放。

恢复方式为：停止模型写入，使用 PostgreSQL 17 `pg_dump` 保存原库，将备份恢复到新供应的 Agent 空库（`pg_restore --no-owner --role=compass_agent_owner`），配置原加密密钥，核验版本与受保护凭据可解密，再切换运行连接。保留旧库；本期不通过 downgrade 删除模型历史。生产备份还须采用部署方的受控存储与账号策略。

## 验证

`pnpm test:integration -F agent` 必须显式提供 `AGENT_TEST_DATABASE_URL`、`AGENT_TEST_MIGRATION_DATABASE_URL`、`AGENT_TEST_ADMIN_URL`，库名限定 `compass_agent_test_*`。运行与迁移使用上述独立角色；已有角色应使用其原凭据。测试创建并清理专用临时库，覆盖空库、旧库、SQL 一致性、权限、并发与恢复。`AGENT_TEST_PG_CONTAINER` 可指定同一实例的容器使用 PostgreSQL 17 备份工具，否则使用本机工具。不得对日常库运行测试。

## 0007 发布与应用回退

停止新 Run 和配置写入，等待在途请求结束，备份库及加密密钥。执行受管 0007 迁移，再发布 Agent/Web 与生成契约。`readyz` 核对 0007。运行角色可读取、插入资产，只更新名称、启停状态、元数据版本和更新时间。回退到要求 0006 的构建时，将已验证的升级前备份恢复到独立应用库，核对连接配置与密钥后切换，保留 0007 库以便恢复源码资产。

## 0008 工具执行配置与租约

Feature 986，owner `agent/main`，起点 0007、终点 0008。唯一迁移源是 `migrations/versions/0008_tool_runtime.py`。新增 `mcp_connection` 与 `sandbox_allocation`，个人配置按 tenant/workspace/actor 隔离，工作卷按 host/slot 建立存活唯一约束。运行角色对连接具有 CRUD，对分配记录只有 SELECT/INSERT/UPDATE，保留审计和核对记录。

先停止新 Run 和 MCP 写入、等待在途计算收口，备份数据库与加密密钥，再执行迁移并发布 Agent/Web 和生成契约。`readyz` 核对 0008。应用回退保留新表；切回要求 0007 的构建时，恢复升级前备份到独立应用库后切换连接，保留 0008 库与 NAS 租约供核对。严禁把未核实的未知租约或 NAS 目录直接释放给其他用户。

## 0009 持久运行与人工确认

Feature 985，owner `agent/main`，起点 0008、终点 0009。迁移真源为 `migrations/versions/0009_durable_runs.py`，派生 SQL 及摘要登记在本目录 manifest。新增会话、Run、消息、Step/Attempt、Checkpoint、Outbox、Command、ToolBinding、Artifact、WorkflowDraft、Wait、Action、DemoEffect 和 ModelAttempt；运行角色仅可 SELECT/INSERT/UPDATE。旧 model_call.execution 的尝试摘要标记 `legacy_summary`，缺失原始内容保持空值。

发布前停止新 Run，收口或记录在途状态，备份数据库、两类加密密钥与 Redis AOF，再执行受管迁移；启动配置正确的 Redis，发布 Agent 和 Web。readyz 全部通过后恢复入口。回退使用升级前备份恢复到独立库并切换连接，保留升级后的库、AOF 和 NAS，供原任务及效果核对。详细运行与恢复约束见 [第 19 课](../../../../docs/lesson-19-durable-runtime.md)。
