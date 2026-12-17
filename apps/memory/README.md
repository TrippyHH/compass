# Memory

Compass 独立记忆服务采用 FastAPI 与 PostgreSQL 17 + pgvector。当前版本在 `memory/main` 保存用户偏好、经营例外、行动追踪、决策结论、分析捷径与实体别名。Agent 负责短期近期提问、上下文拼装和工具调用。

从 Compass 根目录运行：

```bash
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm dev -F memory        # http://127.0.0.1:8103/docs
pnpm lint -F memory
pnpm typecheck -F memory
pnpm test -F memory
pnpm build -F memory
```

`/healthz` 返回进程状态，`/readyz` 读取 pgvector、业务表及 Alembic 版本。运行连接为 `MEMORY_DATABASE_URL`，服务令牌为两端相同的 `COMPASS_MEMORY_INTERNAL_TOKEN`。供应、SQL 回放与恢复见[数据库操作说明](db/main/README.md)。

## 内部记忆接口

内部接口使用前缀 `/internal/v1/memory`。请求携带 `X-Compass-Internal-Token` 和 `X-Compass-Tenant-Id`、`X-Compass-Workspace-Id`、`X-Compass-User-Id`。服务按租户、工作区和当前用户处理个人写入。旧工作区条目沿用原读取范围。令牌无效返回 401，缺少范围或操作他人的条目返回 403。

| 方法及路径                       | 行为                                                                                                                                                                       |
| -------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /preload`                   | 返回至多一条当前个人档案、最多 8 条生效偏好和 8 条中期经营背景。`profile_only=true` 仅读取当前用户的档案。                                                                 |
| `POST /search`                   | 按权限、类型和有效期过滤，缺省按精确正文、关键词或标签、最近条目依次匹配。显式传入 `mode="hybrid"` 时分别按词法、标签和向量选取前 30 名，经 RRF 和时效、来源、作用域重排。 |
| `GET /recall/{id}`               | 返回当前可见条目的正文、证据摘录、来源 Run 和可见的一跳版本。隐藏或不存在返回 404。                                                                                        |
| `POST /items`                    | 校验、归一化、幂等检查和冲突裁决。相同正文可去重。替代原记录时指定 `replaces_id`。同一标签下可保留多条独立记忆。回执包含操作、版本和被替代条目。中期类型缺省 60 天。       |
| `GET /items`、`GET /items/{id}`  | 查看个人条目及来源。列表支持状态、类型、来源、标签和关键词过滤，返回不限于当前页的个人标签。用 `next_cursor` 作为后续请求的 `cursor` 翻页。                                |
| `PATCH /items/{id}`              | 编辑或续期时生成新版本，来源升格为手动维护，返回新版本的 ID。                                                                                                              |
| `DELETE /items/{id}`             | 普通遗忘清零整条版本链并生成回执。显式写入的误操作使用 `?undo=true` 撤回最新版本并恢复直接前驱。                                                                           |
| `GET /settings`、`PUT /settings` | 读取或更新当前用户在本工作区的自动提炼开关，缺省开启。                                                                                                                     |

同一用户的写入在 PostgreSQL 事务内串行裁决。隐式来源受置信度、类型和 Run 配额限制，遇到显式或手动维护的冲突条目时保留原项。删除后的 90 天内，相同内容的后台候选会被跳过，用户可以主动重记。

### 主动检索

`POST /search` 的混合模式接受 `query`、`memory_types`、`limit`（1–10）和可选的 `embedding`。向量来自调用方，必须含 1024 个有限 float32 分量且至少一项非零。存储沿用相同约束。调用方未提供向量时，词法和标签继续参与召回；未命中时返回空列表。内部调用方可用 `include_trace=true` 获取当前作用域内的候选名次、打分因子和最终选择。

`/search` 与 `/recall/{id}` 接受 UTC 零点的历史 `as_of`，如 `2025-09-15T00:00:00Z`。历史记录需要同时满足版本创建时间、业务有效期和替代时间。已删除的条目始终隐藏。管理端编辑时，相同正文的新版本可以沿用向量；改写正文后，新版本的向量留空。

## 第 35 课 MemoryOps

管理员可在「管理与治理 → MemoryOps」维护工作区及个人资产，查看六阶段审计、整合批次、异常修复和评测。服务端通过 `/internal/v1/memory/ops` 提供对应接口。周期维护默认每 15 分钟聚合命中、处理到期与诊断，每 24 小时执行保守整合。投毒拦截与主动遗忘写入工作区审计，删除回执记录受影响版本与零残留检查结果。

普通遗忘与按来源隔离同事务清空版本正文、依据、标签和向量。用户主动重新添加条目时创建新版本，自动提炼仍受 90 天撤销指纹约束。数据库发布与备份流程见[数据库说明](db/main/README.md)。

离线评测写入 `POST /internal/v1/memory/ops/evals`，使用内部令牌和 `evaluation_writer` 角色。固定基准、近 30 天抽样与三组对照分别指定批次类型并登记实际分母。经人工标注的必要别名漏召可随批次传入 `missed_alias_ids`，服务校验每项归属后生成修复提案。历史删除回执可在总览的资产明细中重新打开。

[第 35 课跟练与验收](../../docs/guides/references/memoryops.md)包含 0005 → 0006 迁移、独立测试库对账、资产回放和删除回执检查。
