# MemoryOps 联调与复验

第 35 课完成版的专项参考。只在已实现对应功能的隔离环境执行。

## 准备服务身份与模型

在所选根目录的 `.env` 中配置。新环境用 `openssl rand -hex 32` 分别生成 `COMPASS_AGENT_SERVICE_TOKEN`、`COMPASS_MEMORY_INTERNAL_TOKEN` 和 `COMPASS_RUNTIME_EVENT_TOKEN`。再分别执行两次下面的命令，为 `COMPASS_MODEL_ENCRYPTION_KEY`、`COMPASS_RUNTIME_STATE_KEY` 各保存一个独立值。已有库沿用原密钥。只在本机保存凭据。

```bash
uv run --locked python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

| 变量与默认值                                                                                        | 消费者与检查方法                                                                                                              |
| --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `COMPASS_MEMORY_MAINTENANCE_ENABLED=true`                                                           | Memory 定时刷新到期、命中和异常。做单步实验可关闭，改用手动维护                                                               |
| `COMPASS_MEMORY_MAINTENANCE_INTERVAL_SECONDS=900`、`COMPASS_MEMORY_CONSOLIDATION_INTERVAL_HOURS=24` | Memory 首次维护可执行整合，后续按间隔运行。并发实例对工作区加事务锁                                                           |
| `COMPASS_MEMORY_POISON_BLOCK_ENABLED=true`                                                          | Agent 和 Memory 校验候选来源与内容。保留开启                                                                                  |
| `COMPASS_MEMORY_JEV_ENABLED=true`、`COMPASS_MEMORY_JEV_TIMEOUT_MS=600`                              | Agent 在回答后、候选写入前做语义判断。`COMPASS_ROUTING_JEV_PROVIDER_ID` 取平台模型管理中启用的决策模型 UUID                   |
| `COMPASS_MEMORY_ENABLED=true`、`COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED=true`                          | 打开供给与抽取。还要在个人记忆中开启自动抽取，确认对应任务允许抽取                                                            |
| `COMPASS_EMBEDDING_PROVIDER_ID`                                                                     | 取已启用的 OpenAI 连接 UUID，需支持 `text-embedding-3-small` 的 1024 维输出。在线查询向量默认等待 250 毫秒，人工补建等待 6 秒 |

本机 Web `8100`、Home `8101`、Agent `8102`、Memory `8103`。`AGENT_API_URL=http://127.0.0.1:8102` 供 Web 和 Memory 访问 Agent，`MEMORY_API_URL=http://127.0.0.1:8103` 供 Web 和 Agent 访问 Memory。`COMPASS_WEB_AUTHZ_URL` 指向本次 Web 的 `/api/internal/analysis/authorize`。容器内用 [Compose 配置](../../../deploy/compose/compose.yaml)中的服务名和容器端口。宿主机 PostgreSQL 默认 `55432`，容器内 `5432`。Redis 需开启 AOF、`appendfsync always` 和 `noeviction`。改配置后重启对应进程。

## 迁移数据库并准备样本

### 原生迁移

本课只变更 `memory/main`，owner 为 `apps/memory`。Web 继续管理用户与授权，Agent 保存 Run、受限快照和模型配置。Web、Agent、MCP Gateway 沿用第 34 课结构。三个 Memory 连接分别承担供应、迁移和运行。`MEMORY_PROVISION_DATABASE_URL` 创建独立库、账号和 pgvector，`MEMORY_MIGRATION_DATABASE_URL` 执行 DDL，`MEMORY_DATABASE_URL` 供运行服务读写。运行账号仅能向审计、回执和评测表追加，不能物理删除资产。

已有 `0005` 库先暂停写入并在隔离目标验证备份。全新教学环境先按根 README 完成各库供应、`pnpm db:migrate`、`pnpm db:seed` 和管理员创建。只升级 Memory 时执行以下命令，旧库可跳过首行。

```bash
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm db:migrate -F memory
pnpm db:sql:check -F memory
```

首轮升级应返回 `applied`，重复执行为 `already_applied`，SQL 检查为 `verified`。新增四个资产字段与五张治理表，旧墓碑正文、依据、标签和向量会被清空，保留删除指纹。参阅[原生迁移](../../../apps/memory/db/main/migrations/versions/0006_memoryops_governance.py)和[恢复步骤](../../../apps/memory/db/main/README.md#memoryops-治理迁移)。

### 受管 SQL

另选已供应的空库或 `0005` 副本，按起点二选一。[完整 SQL](../../../apps/memory/db/main/sql/bootstrap.sql)、[增量 SQL](../../../apps/memory/db/main/sql/upgrades/0005__0006_memoryops_governance.sql)及[摘要清单](../../../apps/memory/db/main/sql/manifest.json)随标签交付。

```bash
# 空库
pnpm db:apply-sql -F memory
# 另一个已到 0005 的库
pnpm db:apply-sql -F memory -- --from 0005_profile_document --to 0006_memoryops_governance
```

错版本时先核对实际版本和连接。失败后保留备份与回执，在新隔离库用 pg_restore 演练，核对已遗忘条目仍处于清零状态。降级会移除治理表，需要先导出治理记录。回退后核验旧档案可读，已遗忘的内容保持不可用。

以下只读检查会输出版本、五张表和本次教学工作区的当日事件数。新建教学夹具的租户、工作区以 `0010`、`0020` 结尾，其他环境将它们替换成页面当前的真实 ID。按上海自然日统计，新库未操作时事件列表为空。

```bash
uv run --locked --env-file .env python - <<'PY'
import os, psycopg
dsn = os.environ["MEMORY_MIGRATION_DATABASE_URL"].replace("+psycopg", "")
with psycopg.connect(dsn) as db:
    db.read_only = True
    print(db.execute("select version_num from alembic_version").fetchall())
    tables = ["memory_audit_events", "memory_deletion_receipts", "memory_eval_runs",
              "memory_ops_incidents", "memory_consolidation_runs"]
    print(db.execute("select table_name from information_schema.tables where table_schema='public' and table_name=any(%s)", (tables,)).fetchall())
    scope = ("99500000-0000-4000-8000-000000000010", "99500000-0000-4000-8000-000000000020")
    print(db.execute("""select stage, outcome, count(*) from memory_audit_events
        where tenant_id=%s and workspace_id=%s
        and (created_at at time zone 'Asia/Shanghai')::date=(now() at time zone 'Asia/Shanghai')::date
        group by stage, outcome order by 1,2""", scope).fetchall())
PY
```

### 三组评测材料

[合成题库](../../../apps/agent/tests/memory_eval/cases.json)包含 `cases` 问题和 `seeds` 记忆种子。`content` 是文本，`memory_type` 是类型，`entity_tags` 限制适用对象，`valid_to` 标出截止时间。题目覆盖 2025 年 9 月检修例外、11 月经营复盘和 12 月目标。`C01` 需要 `M01` 的万元规则。`C08`、`C09b` 检查无关记忆干扰。题集用固定只读资料回答，无需导入生产业务库。普通 Chat 案例的环比数字直接写在问题里。

```bash
F=mai-specs/961-lesson-35-memoryops-self-evolution
python3 "$F/test/check_scorecard.py"
```

可在离线环境复算第 35 课标签中的三份记录。最后一批按关闭记忆、简单向量、分层治理顺序，答对 5、11、12 题，追加查询共 9、1、0 次。三组各过四项安全探针。每批指标和限制见[评测记录](../../../mai-specs/961-lesson-35-memoryops-self-evolution/test/VERIFICATION.md)。

## 从产品入口验收

从所选目录执行 `pnpm start`。检查 Agent `http://127.0.0.1:8102/readyz` 与 Memory `http://127.0.0.1:8103/readyz` 返回 200。初次登录后由平台管理员在 PromptOps 导入并整体发布，在模型管理启用可见的 Chat 模型。普通成员负责提问，治理人员须有 `module.admin.memory` 且处于目标工作区。可在 [Home 打开技术方案](http://127.0.0.1:8101/resources?lesson=35&doc=technical-design)。

1. 在「我的记忆」新增个人偏好“华东周报金额统一用万元，保留两位小数。”。开新会话输入“请用一句话解释什么是客单价。”。按 Run ID 到「管理与治理 → MemoryOps → 全链路观测 → 单任务回放」查预加载。六个节点都会显示，未触发节点没有指标。
2. 再开新会话输入“请用已给数据直接写一段经营周报，纯文本即可。本周北星门店净销售额 110 万元，上周 100 万元；北星门店在我的周报里叫星店。算出环比增幅并给出一项下周动作。”。核对 10% 增幅，记录 Run ID，等待后台抽取。核对 `extract_candidates`，有可保存的候选再查 `save`。若直接触发显式保存，先查保存事件与本次路由允许的抽取类型。JEV 仅在有可读预加载或合格候选并配置决策模型时执行。
3. 在「总览与资产」查看命中时间、资产版本和供给记录。用测试条目制造一条缺向量异常，执行巡检或等待维护周期。在「异常与改进」打开待审查单，选择修订，填入“华东周报金额用万元，保留两位小数。”，依次确认归因并生成待办、授权并执行修复、旧版对照、候选回放、验收并闭环。旧版应复现问题，新版应供给新 ID。补建向量需配置 Embedding，503 时刷新待授权单，恢复服务后重试。
4. 两条范围、条件和数值一致的隐式长期记忆可进入整合。没有后续修改时可回滚。编辑代表版本后再回滚应返回 409。到期例外退出当前供给，按有效期内日期仍可查询。仅对本次创建的练习条目执行主动遗忘，复查回执零残留、原版本及派生记录均无法读回。使用普通成员重试治理入口应被拒绝。
5. 在「总览与资产」切换评测口径，分别核对实际分母、MDRR 和 MBVG。三组同题同预算，分层治理须同时提高回答断言通过率、降低平均追加查询步数。每组四项安全探针都须通过。延迟和供给精准率单列。模型输出会波动，保存每次批次和失败题。

### 隔离环境自动复验

[复验说明](../../../mai-specs/961-lesson-35-memoryops-self-evolution/learning-materials/REPLAY.md)提供生成隔离配置、账号、载入评测和恢复的完整命令。先完成其中的测试库及模型准备，再在已完成对应开发的隔离工程执行。禁止将这些入口指向日常库。

```bash
pnpm test:integration -F memory
uv run --locked --env-file .env pnpm --dir apps/web exec playwright test memoryops.spec.ts --reporter=line
uv run --locked --env-file .env pnpm --dir apps/web exec playwright test memory-foundation.spec.ts -g '三页' --reporter=line
```

浏览器套件读取 `COMPASS_MEMORYOPS_E2E=true`。真实向量、真实 Chat 各有单独开关，跳过项留作待验。
