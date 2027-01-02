# memory/main

本库归 Memory 所有。唯一迁移源位于 [migrations/versions](migrations/versions)，当前版本为 `0004_memoryops_governance`，首版为 `0001_memory_foundation`。`memory_items` 只存中长期记忆，来源 Run 使用逻辑标识。第三版改用可空的 `vector(1024)`，仅为有向量的活跃条目建立余弦 HNSW 索引。没有向量的条目仍能按正文或标签查找。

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

## 由第二版升级

先摘流并暂停写入，备份后在独立库恢复验证。通过迁移身份核对 `SELECT count(*) FROM public.memory_items WHERE embedding IS NOT NULL`。若结果非零，应先确认向量来源和重建方案。迁移会加锁复查并拒绝转换非空向量，不能直接截断或在业务库清空数据。原生迁移和[第三版增量](sql/upgrades/0002__0003_hybrid_search_indexes.sql)二选一，后者运行 `pnpm db:apply-sql -F memory -- --from 0002_write_pipeline_evolution --to 0003_hybrid_search_indexes`。发布前核对[版本与摘要](sql/manifest.json)。新 Memory 就绪并通过旧客户端读写后再启动新 Agent。

## 回退与恢复

停止新建 v2 Run，保留兼容 worker 处理完在途请求。先切旧 Agent，再摘流 Memory。优先切换到经过核验并已对齐增量写入的旧库备份。若在可丢弃副本演练降级，先单独备份新库和派生向量，确认可重建、列已空，再执行 `uv run --locked python apps/memory/scripts/database.py downgrade --to 0002_write_pipeline_evolution`。旧服务要求版本精确一致，恢复后检查就绪和读写。

升级前暂停写入，用 `pg_dump -Fc` 备份。先向同实例另一个已供应的空库执行 `pg_restore`，用运行角色核对行数、作用域、状态、有效期、版本和权限，再切换服务连接并检查 `/readyz`。从第二版降级到首版会丢失设置、版本链和引入的字段，不能用于恢复业务数据。首版降级会删除整张业务表。仅在可丢弃的演练库使用 `uv run --locked python apps/memory/scripts/database.py downgrade --to base`，重新升级只能恢复结构。

## 第四版治理表与清零保护

从第三版停写备份后执行 `pnpm db:migrate -F memory`，或仅执行[第四版增量 SQL](sql/upgrades/0003__0004_memoryops_governance.sql)。核对 `pnpm db:sql:check -F memory`、运行角色权限和 `/readyz`。本版增加观测、异常、评测、整合与删除回执，更新资产治理字段。运行账号不能物理删除或截断数据，也不能改写审计和回执。

只有尚未产生治理数据的可丢弃副本才能降回 `0003_hybrid_search_indexes`。出现治理数据后迁移会拒绝有损降级。恢复时使用包含最新清零记录的备份，在隔离库核验被删版本正文、标签、向量、前驱状态和回执，再恢复流量。禁止直接将删除前的快照重新上线。
