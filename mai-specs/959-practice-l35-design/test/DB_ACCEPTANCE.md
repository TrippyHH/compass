# L35 数据库业务验收

**TC-13 的六项检查通过。** 对照 [PRD 的 FR-08 和 BR-01](../spec/PRD.md)、[测试计划](TEST_PLAN.md)、[设计评审](../review/design_review.md)和[数据库规范](../../../docs/database-migrations.md)。仅覆盖 `memory/main`，此结论不包含在线遗忘、并发治理、性能或模型评测。

## 版本与环境

2027-01-01 22:13:52 至 22:14:49（UTC+8）完成全量复验。首轮 16:57:56 至 16:58:51 已通过。迁移源长行拆分后重新生成完整与增量 SQL，以下摘要采用复验文件，两轮结构及权限一致。在个人 `practice/L34@4cca44a` 上的 `practice/L35` 工作区执行。使用独立 Docker 实例、本机回环接口、一次性角色口令、临时内存盘和 7 个独立测试库。PostgreSQL 17.10、pgvector 0.8.2、Python 3.13.16、Alembic 1.20.0、SQLAlchemy 2.1.4、psycopg 3.3.6。测试后容器已停止并自动移除。未使用既有业务库或外部模型。

个人旧版本为 `0003_hybrid_search_indexes`，目标为 `0004_memoryops_governance`。取[清单](../../../apps/memory/db/main/sql/manifest.json)并独立核验 SHA-256，起止时清单相同。

| 文件                                                                                      | SHA-256                                                            |
| ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| [迁移源](../../../apps/memory/db/main/migrations/versions/0004_memoryops_governance.py)   | `7a518d9db13fc5d570972522926a5ef96e93c47aa660fee773288f72b38ca2d7` |
| [完整 SQL](../../../apps/memory/db/main/sql/bootstrap.sql)                                | `863c4bd66885b7f8661ac5c98565cf7d7ca96124731737d56048687533f751fa` |
| [增量 SQL](../../../apps/memory/db/main/sql/upgrades/0003__0004_memoryops_governance.sql) | `b71c40292e1e552e0deffa3ccf7f58f0726b9ae75c15613e3c3bfd20e3d226a3` |

## 实测矩阵

每库先用独立供应连接执行 [database.py](../../../apps/memory/scripts/database.py) 的 `provision`。运行与迁移身份分别为 `compass_memory_runtime`、`compass_memory_migrator`。以下正向命令及整套验证进程退出码均为 0，预期拒绝的命令逐条核对非零返回与拒绝原因。

1. **空库安装通过。** 三个空库分别执行 `pnpm db:migrate -F memory`、由迁移账号直接执行完整 SQL、`pnpm db:apply-sql -F memory -- --from empty --to 0004_memoryops_governance`。三者版本表均只有目标一行。逐字比较 `pg_dump -s` 的结构、索引和授权，仅跳过自动生成的随机保护标记。结构摘要均为 `c57375d1d7fc322cf48e812e5b99b93cf16f9ed988a06423ebb6eed80d862a2a`。向量列维度 1024，HNSW 余弦索引保留。主表无自定义触发器，符合个人基线由应用保留指纹的方案。
2. **旧库升级通过。** 两个测试库先用 `migrate --to 0003_hybrid_search_indexes` 安装旧版。每库写入个人偏好 v1 → v2、到期例外、共享别名、带撤销指纹的已脱敏墓碑和关闭自动提炼的用户设置。两版偏好均含 1024 维向量。分别用 `migrate` 和 `pnpm db:apply-sql -F memory -- --from 0003_hybrid_search_indexes --to 0004_memoryops_governance` 升级。两库全部原有字段逐行不变，新增命中数为 0、冲突状态为 `none`，最近命中时间与整合批次为空。结构摘要同上。通过 FastAPI TestClient 访问真实数据库，`/readyz` 从 503 变为 200，混合检索命中新版“华东周报显示万元”。
3. **执行控制通过。** 在两份旧库中把起点错报为 `0002`、把终点设为未知值均被拒绝，版本仍为 `0003`。重复原生迁移无重复变更，重复增量返回 `already_applied`。临时给运行账号增加审计表单列更新权时就绪返回 503，撤销后恢复 200。
4. **权限与数据约束通过。** 运行账号完成下表正反操作验证。超出 2 KiB 的审计内容、负命中数和未知冲突状态触发检查约束，重复事件键和未关闭的重复异常触发唯一约束。墓碑更新后保留原文指纹。
5. **生成一致性通过。** 前后分别执行 `pnpm db:sql:check -F memory` 和 `python apps/memory/scripts/database.py sql:check`，原生重生成与交付文件无差异。校验清单所有摘要，并比对 `4cca44a` 的前三个迁移源与既有增量 SQL，归一化换行后均未改写。
6. **降级与恢复通过。** 停写后对旧库执行 `pg_dump -Fc` 和 `pg_restore --exit-on-error`，另库原始行与旧版一致。尚未产生治理数据的升级库通过 `python apps/memory/scripts/database.py downgrade --to 0003_hybrid_search_indexes` 降级，结构摘要恢复为 `14c210a2f577eb8e020f7f410150b8bd711aea7e68e5287f86667d9c7cdba4db`，与升级前一致。再次升级保留原数据。新增治理数据并备份后再试降级，命中 `MemoryOps data exists`，事务回滚且版本和数据不变。将该备份恢复到另一独立库，版本 1 行、资产 6 行、设置 1 行、五张治理表各 1 行均逐行相等。已清零记录仍为 `deleted` 与 `[PURGED]`，标签为空，向量、原始依据和来源任务为空，指纹与删除回执仍在。复查就绪 200、混合检索命中新版、运行角色仍不能删除回执。再次迁移数据不变。

## 运行账号权限矩阵

| 实测操作                                                             | 结果                             |
| -------------------------------------------------------------------- | -------------------------------- |
| 建表及修改资产表结构                                                 | 2 项拒绝                         |
| 更改租户、工作区、归属人、版本表                                     | 4 项拒绝                         |
| 资产、用户设置及五张治理表分别执行物理删除和截断                     | 14 项拒绝                        |
| 审计、删除回执和评测批次分别执行更新                                 | 3 项拒绝，另查全部列均无更新授权 |
| 写入五张治理表，更新整合状态、异常审查状态、命中统计、冲突状态及墓碑 | 允许，恢复前后核对持久化内容     |

23 项权限负例均返回 PostgreSQL `42501`。本次在隔离数据库构造合成墓碑和回执以验证授权和恢复，未借此证明业务 API 完成整链清零。旧版软删原文的历史清理不在此合成墓碑测试内。
