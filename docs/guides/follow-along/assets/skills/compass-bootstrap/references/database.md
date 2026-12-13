# 公共数据库与应用验收

在 `BASE` 下操作，沿用 SKILL.md 中的 `ROOT`、`BASE`、`PY` 和 `S`。逐步执行并检查退出状态。只读检查时跳过初始化、解压、安装、写入和服务启动。无权使用的目标保持原状。

## 只读盘点与用户选择

先核实[本机 Docker 端点](software.md)，隔离终端里的 Compose 和数据库覆盖项。只读取必要字段，避免输出凭据。

- 检查系统 PostgreSQL 服务（macOS 的 brew services、Linux 的 pg_lsclusters 或 systemctl）、本地监听端口和 Unix socket。检查当前快照 .env 的本机目标，仅展示主机、端口和库名。检查所有本地容器和卷，包含手动 docker run、其他 Compose 项目、已停止容器和未挂载的卷。不能只筛选 compass 或 55432。
- 用 docker ps -a、docker volume ls、定向 inspect 核对容器完整 ID、镜像、状态、项目、工作目录、端口、数据挂载及卷标签。对有权限的本机候选只读查询 pg_database 中的 compass、compass_web、compass_retail，核对版本、所有者、注释和是否处于恢复模式。连接失败、已停止、归属未知都列作待确认。不要尝试其他工程的私有凭据。
- 按 SKILL.md 询问并等待选择。只要检测到已有实例，即使它只包含手动创建的空库、仅缺一个库或数据库名称完全不同，也应询问。用户选新建时，已有实例全程保持原状。用户选复用时，仅可启动所选且归属明确的停机服务。仅检查模式始终跳过启动。

## 绑定目标

在本次会话记录 PROJECT（Compose 项目）、PORT（宿主端口）、CID（完整容器 ID）、本机 Docker 端点及卷名。每次写入前重新核对，发现变化立即停写。应用配置、迁移、客户端及零售工具使用同一目标。跨终端重新传入选定值，禁止回退到默认项目。只在当前进程导出 COMPASS_BOOTSTRAP_PORT="$PORT"。已有 .env 指向其他端口时，先确认它属于本次基础快照，保留权限为 0600 的本地备份，仅调整四个经模板校验的本机数据库 URL 的端口，保留其余内容并再次 check。自定义凭据有冲突时先解决连接再写入。

### 新建

选未使用的项目名（如 compass-live04 加随机后缀）和空闲回环端口（优先 55432，冲突顺延）。核对项目下无容器、网络、卷，预计的 postgres-data 卷名未占用。先选定 PROJECT 和 PORT，快照就位后在 BASE 下执行。使用 Compose 2.24.4+ 的 !override 替换整个端口列表，避免同时发布默认端口。旧版先升级或在快照内生成只替换端口的独立 Compose 副本。禁止使用未指定项目的 db:up 或 db:down。

```sh
cd "$BASE"
compass_selected_compose() {
  docker compose -p "${PROJECT:?}" -f deploy/compose/compose.yaml -f - "$@" <<YAML
services:
  postgres:
    ports: !override
      - "127.0.0.1:${PORT:?}:5432"
YAML
}
compass_selected_compose config --quiet
compass_selected_compose up -d --no-recreate --wait postgres
CID="$(compass_selected_compose ps -q postgres)"
```

逐条检查结果。核实只有所选端口、全新项目卷和健康的 pgvector PG17 服务。端口或卷被抢占时停止并重新选址。记录启动命令和项目名供下次使用。

### 复用

从已选实例读取实际参数，跳过新建命令。支持课程 Compose 的 postgres 服务及其中手动建立的库。对原生 PostgreSQL、自建容器或非标准角色，先用已授权的本机客户端只读检查。当前自动写入工具要求本机 Compose、postgres 服务、pgvector PG17 和仅回环绑定。条件不满足时列出差异，询问是否改用独立实例，保留原服务。

使用本机容器内的 psql，无需安装另一套 PostgreSQL。下面的函数仅做只读核验。查清现有库、对象与迁移版本后，再选要执行的项目脚本。

```sh
compass_read_database() {
  docker exec -i \
    -e 'PGOPTIONS=-c default_transaction_read_only=on' "${CID:?}" \
    psql -X -w -h /var/run/postgresql -p 5432 -U compass -d "$1" -v ON_ERROR_STOP=1 -c "$2"
}
compass_read_database compass "SELECT current_database(), current_user, current_setting('server_version_num'), pg_is_in_recovery()"
compass_read_database compass "SELECT datname, pg_get_userbyid(datdba), shobj_description(oid,'pg_database') FROM pg_database WHERE datname IN ('compass','compass_web','compass_retail')"
```

## 复用完整性与修复顺序

完整模式先只读检查以下三个库，列出已通过、缺失、异常及计划修复项。检查表结构、迁移历史与样本内容，核实应用角色能实际连接。仅导入时只检查零售范围。确认归属后按以下规则逐项执行，每项修复后重跑原检查，最后重新跑完整验收。

- 空的课程管理库、缺失的 Web 库、空演示表、完全缺失的教学账号按下文分别迁移、供应、播种。先核实角色未被其他项目占用。已有非空库在修复前用 pg_dump -Fc 生成受保护的本地备份并用 pg_restore -l 检查。备份失败停止该库写入。
- 迁移历史与脚手架完全一致的连续前缀可补后续迁移。逐条对照两张 Web 迁移表，确认版本、顺序、内容一致。缺少部分日期或账号时核对已有记录和租户，只允许用已验证的增量方法补缺。若种子脚本会更新已有数据，先列出影响并征求专项确认。禁止重置已有密码。
- 零售库缺失或受管空库按下文导入。部分导入、摘要不符、已有未标记空库或数据损坏时保留原库，说明缺项并提供独立实例重建方案。用户选择后在新实例完成全量导入并复查。原地清空、替换、回滚版本或修改用户数据需单独明确授权。
- 版本领先、历史断档、归属冲突时停止受影响的写入，列出差异并询问是否新建独立实例。完整搭建遇到主工程版本冲突时，在答复前也暂停同实例其他写入。

## 应用库与登录样本

仅针对 `v0.0.1`。先在 `BASE` 执行 `node "$S/environment.mjs" check --base "$BASE"`。检查返回非零时先处理目标或配置问题。较新应用已占用同名数据库时保留其结构和数据，不对其执行旧版本脚本。零售库独立判断。

| 目标 | 用途 | 写入前检查 |
| --- | --- | --- |
| `compass` | Agent 的 `DATABASE_URL`，也是 Web 首次供应的管理连接 | 空库可迁移。已有库核对 `public.alembic_version` 和 `public.demo_daily_sales`，预期版本 `0001`。发现其他应用数据或较新版本先停下 |
| `compass_web` | `WEB_DATABASE_URL` 和 `WEB_MIGRATION_DATABASE_URL`，分开应用与迁移角色 | 已有库应由 `compass_web_owner` 所有，注释 `compass:web/main`。核对 `web_meta.pgmigrations` 和 `web_meta.migration_source`，目标 `0002_readable_routes` |
| `compass_retail` | 教学零售业务库，schema 为 `retail_course` | 使用下节单独导入和验证。保持现有应用连接，初始脚手架没有零售 DSN 配置项 |

先用 `to_regclass` 检查表是否存在，例如 `SELECT to_regclass('public.alembic_version'), to_regclass('public.demo_daily_sales')`。已有表再执行相应查询。对确认归属的旧应用库，升级前做好可恢复备份并核对升级路径。未知数据、迁移断档、已有自定义样本或版本领先时保留现状。不要把后续课的 Agent 独立库、Memory 迁移、Redis、模型密钥或受限零售发布流程套到初始脚手架。

新库按以下顺序运行。重跑时跳过已通过的步骤，缺哪一部分只补对应应用，迁移可分别用 `-F web` 和 `-F agent`。

```sh
pnpm run db:provision -F web
pnpm run db:migrate
pnpm run db:seed -F agent
pnpm run db:seed -F web -- --fixture teaching
```

- Agent 的种子会按日期更新记录。仅在目标演示表为空时初始化。已有记录先核对日期、笔数、金额，避免覆盖个人改动。
- Web 教学账号需要显式选择 `teaching`。已有教学用户先核对六个账号和租户，不重置已有密码。若账号原本就存在，不能把本次新生成的本地密码当作其有效密码。新建账号中 `teaching.platform` 可用于管理，`teaching.analyst` 用于分析。密码只保存在本地 `.env` 的 `WEB_FIXTURE_PASSWORD`，不在聊天或日志展示。
- 整库备份 SQL 与项目迁移是两种初始化方式。上面已跑迁移时不要再执行应用的全量建表 SQL。

```sh
compass_read_database compass "SELECT version_num FROM public.alembic_version"
compass_read_database compass "SELECT count(*) AS days, sum(orders) AS orders, sum(revenue_minor) AS revenue_minor FROM public.demo_daily_sales"
compass_read_database compass_web "SELECT name FROM web_meta.pgmigrations ORDER BY id"
compass_read_database compass_web "SELECT revision FROM web_meta.migration_source ORDER BY revision"
compass_read_database compass_web "SELECT count(*) FROM web.app_user WHERE login_name IN ('teaching.platform','teaching.admin','teaching.analyst','teaching.viewer','teaching.auditor','teaching.outsider')"
```

预期 Agent 3 天、397 单、金额 4,000,000 分，Web 两份迁移记录都到 `0002_readable_routes`，6 个教学账号。将不符项分别列出。

## 独立零售库

先执行 `"$PY" -B "$S/retail.py" check --base "$BASE" --project "$PROJECT" --port "$PORT" --confirm-container "$CID"`，读取 JSON 的 `status`，检查失败时不要直接串联导入命令。

| 状态 | 处理 |
| --- | --- |
| `ready` | 已验收通过，直接复用，不下载、不重新灌库 |
| `missing` 或 `empty` | 缺库，或上次由工具创建且带归属标记的空库。允许按下面步骤导入 |
| `protected`、`incomplete` 或 `failed` | 核对容器、权限、库归属与现有数据。禁止绕过校验、清空或重复执行 SQL。仍可校验离线数据文件 |

需要导入时，复用本地已核实的压缩包，给 `base.py data` 追加 `--bundle` 和文件绝对路径。也可用 `--source` 指定含真实压缩包的本地 Compass 根目录。只有 LFS 指针时，默认在临时工作区按标签取对应数据。离线时加 `--offline`。不要在无 Git 元数据的快照或学员个人工程里执行 LFS 拉取。

```sh
"$PY" -B "$S/base.py" data --root "$ROOT"
pnpm run data:prepare
"$PY" -B "$S/retail.py" import --base "$BASE" --project "$PROJECT" --port "$PORT" --confirm-container "$CID"
"$PY" -B "$S/retail.py" check --base "$BASE" --project "$PROJECT" --port "$PORT" --confirm-container "$CID"
```

逐行执行，前一步失败时先处理错误。`pnpm run data:prepare` 也可用 `node scripts/prepare-data.mjs`。它校验压缩包和解压 SQL 的 SHA-256，生成 `data/retail/compass-retail.sql`。随后 `import` 核实容器身份、库状态和 SQL 摘要，缺库才创建，使用容器内 `psql -X -v ON_ERROR_STOP=1` 流式执行完整 SQL。文件自带事务，提交后还会执行统计。中断先检查导入进程是否结束，再用 `check` 判断是否已提交。仅在确认可恢复的空库上重试。

核对 `diagnostic-v3-20261019` 数据包、72 张表、111,055 单、160 个 SPU、1,280 个 SKU、27 份材料。`101/102/103` 三个租户的订单分别为 102,606、4,181、4,268，另查 `reference.sql` 和 `dictionary.md` 有内容。首次成功为 `imported`，再查应为 `ready`。保留实际返回的计数。

## 启动与交接

- 核对 Home 开发端口 3009（生产 3001）、Web 3000、Agent 8000、Memory 8001 的占用和服务归属。用 `pnpm run dev` 启动初始脚手架并等待就绪，已有同版进程直接复用。在同一快照目录的另一个终端运行 `pnpm run smoke`，再用 `COMPASS_HOME_URL=http://127.0.0.1:3009 node scripts/smoke.mjs --apps web,agent,home,memory` 验证登录入口、Home、Memory 和 Web → BFF → Agent → PostgreSQL。检查 `http://127.0.0.1:3000/login` 和 `/demo`。端口对应其他工程时保留其进程，说明未完成的联调项。
- 用 DBeaver 或学员选定的客户端连接 `127.0.0.1:$PORT` 的 `compass_retail`，用户 `compass`。密码取自本地配置，不自动保存到共享连接。以 `SELECT tenant_id, count(*) FROM retail_course.order_header GROUP BY tenant_id ORDER BY tenant_id` 核对结果。无法操作图形界面时用已有本机 psql 验证 TCP 连接，使用隐藏输入或受保护的临时凭据文件，明确图形客户端未验。
- 说明哪些服务仍在运行。只为验证启动的应用在验证后可结束本次启动的开发进程，保留公共数据库和卷供后续使用。不要停掉学员已有服务。下次跟课时按目标工程自己的 `.env.example` 核对连接和迁移，不要将旧版 `.env` 整份复制过去。
