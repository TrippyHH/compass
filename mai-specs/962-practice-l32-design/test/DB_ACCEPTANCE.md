# Memory 数据库验收

2026-12-30 在隔离的 PostgreSQL 17.10、pgvector 0.8.2 上复验。运行批次 `3a46fe68`，从供应到破坏后恢复共 114.7 秒。操作只涉及一次性测试库。连接和角色定义见[专库说明](../../../apps/memory/db/main/README.md)。

## TC-01 安装与回退

| 路径         | 操作                                                                                               | 实测                                                                |
| ------------ | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| 原生         | `pnpm db:provision -F memory` 和 `pnpm db:migrate -F memory` 各两次                                | 四次均退出 0，版本仅一行 `0001_memory_foundation`                   |
| 完整安装     | 新库回放 `bootstrap.sql`，随后运行原生迁移                                                         | 结构与原生一致，迁移无新增对象                                      |
| 增量安装     | `pnpm db:apply-sql -F memory -- --from 0000 --to 0001_memory_foundation` 连续两次                  | 均退出 0。起点改为 0002、目标改为 0002 分别退出 1，正确区间随后可用 |
| 回退与再升级 | 演练库执行 `uv run --locked python apps/memory/scripts/database.py downgrade --to base` 后重新迁移 | 降级期间就绪探针 503，重新迁移后结构一致                            |
| 恢复         | 自定义格式备份到另一个已供应空库，复核记录和授权                                                   | 备份 10258 字节，39 条记录恢复，服务就绪 200                        |

库中仅有 `memory_items` 和 `alembic_version`。快照覆盖 2 张表、17 列、17 项表授权、3 个索引、12 个约束和 1 条版本记录。上述各个已升级库的结构摘要均为 `cc3439447f7d3564c9ec38ce8c39029a71349893de2a1f7c39dba7fbc950e56f`。首次恢复时发现隐式 varchar 转换会改变约束反解析结果，已在迁移源对枚举列显式转 text，重新生成并重做新库演练。

`pnpm db:sql:check -F memory` 成功。首版完整 SQL 与增量的 SHA-256 均为 `90bc2bbc0f406b00a1c75ce1cc0fd4682924556075c82869d4fa0b4f6c7aaa68`。运行角色尝试创建表、创建模式、修改表、创建临时表、写版本表、清空业务表，六次均获 SQLSTATE `42501`。业务写读、标记删除由真实 HTTP 测试验证。

本课首次供应 Memory，无旧版业务表可升级。Agent 没有新增迁移。已有消息兼容性通过从个人 Agent 既有消息结构读取合成历史验证，未对个人日常数据库做迁移演练。

## TC-02 真实就绪

| 条件                                                          | healthz | readyz          |
| ------------------------------------------------------------- | ------- | --------------- |
| 正常、备份恢复完成、修复版本或扩展或表之后                    | 200     | 200，foundation |
| 未迁移、连接不可达、版本超前、缺少 vector、缺少业务表、已降级 | 200     | 503             |

实际 Compose 项目 `compass-l32-962` 使用独立卷和本机端口 58332、18333。执行带端口覆盖的 `docker compose --profile memory up --build -d --wait memory`，供应迁移容器正常退出，数据库与 Memory 均健康。容器的 `/readyz` 返回 `{"status":"ok","service":"compass-memory","stage":"foundation"}`。
