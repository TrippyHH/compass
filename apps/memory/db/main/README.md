# memory/main

本库归 Memory 所有。唯一迁移源位于 [migrations/versions](migrations/versions)，当前版本为 `0002_write_pipeline_evolution`，首版为 `0001_memory_foundation`。`memory_items` 只存中长期记忆，来源 Run 使用逻辑标识。预留的 `vector(1536)` 允许空值，本期检索使用文本和标签。

## 供应和升级

从根目录执行，连接配置见 [Memory 运行说明](../../README.md)。

```sh
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm db:sql -F memory
pnpm db:sql:check -F memory
```

供应账号创建角色、逻辑库和扩展。`compass_memory_migrator` 持有数据库并执行迁移。`compass_memory_runtime` 只能读取版本、读写记忆和执行软删除。已有库需满足所有者和用途标识校验。重复供应不会重置已有角色密码。

[完整 SQL](sql/bootstrap.sql) 用于已供应的空库。已运行首版的环境可用[第二版增量](sql/upgrades/0001_memory_foundation__0002_write_pipeline_evolution.sql)执行 `pnpm db:apply-sql -F memory -- --from 0001_memory_foundation --to 0002_write_pipeline_evolution`。首版增量仍保留。命令在事务锁内检查起始版本，已达目标时跳过。第二版新增用户开关、版本和来源字段，按历史正文回填哈希。运行账号不能修改归属字段或物理删除。

## 回退与恢复

升级前暂停写入，用 `pg_dump -Fc` 备份。先向同实例另一个已供应的空库执行 `pg_restore`，用运行角色核对行数、作用域、状态、有效期、版本和权限，再切换服务连接并检查 `/readyz`。从第二版降级到首版会丢失设置、版本链和引入的字段，不能用于恢复业务数据。首版降级会删除整张业务表。仅在可丢弃的演练库使用 `uv run --locked python apps/memory/scripts/database.py downgrade --to base`，重新升级只能恢复结构。
