# 第 15 课 Agent Run 课堂复现

本说明对应 [Feature 989](../mai-specs/989-lesson-15-agent-execution-kernel/BRIEF.md)。课堂入口仍是现有分析 Chat；一次发送创建一个 Agent Run，并在页面内展示模型路由、Step、通用查询调用、最终回答和可用产物。

## 前置条件

1. 按根 [README](../README.md)完成 Web、Agent 与两套应用数据库初始化，并创建具备 `module.analysis` 与 `models.invoke` 的课堂账号。
2. 在平台模型管理中启用一个支持 Tools 的生成模型。自动选模还需要现有路由所需的分类模型。
3. 使用仓库内置的 `pnpm data:seed`（`compass-retail-3`）在本机发布独立 Retail PostgreSQL 库，自动创建 `core` / `ops` / `sec` schema、强制行级安全（RLS）及五种受限只读身份（含 `a_east`，绑定 Retail tenant `101` / region `1`）。仓库 Git LFS 中的 `data/retail/compass-retail.sql.gz` 属于面向 SQL 练习的扁平 `retail_course` 单文件导出，不包含 `core` schema 与受限只读角色，不要用应用数据库账号、迁移账号或扁平 `retail_course` 导入代替受限身份。早期课堂文档曾记录过历史本机快照 `retail-dev-20261022b`（`compass-retail-1`），该私有旧包未入库；当前统一使用仓库内 `compass-retail-3`（推荐 `diagnostic-v3-20261019`，快速验证也可用 `--profile dev`）本地发布，不需要还原旧包。
4. 运行 Agent 的 libpq 必须支持有界 `cancel_safe`；运行时预检不满足时不会开放数据库查询工具。

发布、活动清单和受限身份的生成方法见 [业务数据操作说明](data-seeding.md#从生成到发布)。只读 DSN 属私密部署材料，不写入仓库、日志或浏览器配置。

## 初始化课堂数据连接

### 1. 发布带 `core` 与 `*_a_east` 受限身份的独立 Retail 库

确保 `pnpm db:up` 已启动本地 PostgreSQL 17（`127.0.0.1:55432`），在根 `.env` 中设置本地管理连接（沿用 `deploy/compose/compose.yaml` 的本地账号，不要复用应用 `DATABASE_URL`）：

```dotenv
COMPASS_RETAIL_ADMIN_URL=postgresql://compass:compass_local_only@127.0.0.1:55432/postgres
```

在 Compass 根目录依次生成、校验并发布（推荐直接使用 `diagnostic` + `20261019`，后续第 22–30 课可复用同一套数据；若希望先用 1 万单小样本快速跑通，可将 `--profile diagnostic --seed 20261019` 替换为 `--profile dev`，`--release` 改为 `retail-dev-local`）：

```bash
cp deploy/retail-local.example.json work/data-seed/local-config.json

pnpm data:seed generate --profile diagnostic --seed 20261019 \
  --output work/data-seed/diagnostic-full --release diagnostic-v3-20261019

pnpm data:seed validate work/data-seed/diagnostic-full

pnpm data:seed publish work/data-seed/diagnostic-full \
  --config work/data-seed/local-config.json --state work/data-seed/local-state
```

发布完成后，从本地状态目录读取真实连接参数：

- `work/data-seed/local-state/active.json`：读取 `release_id`、`content_hash` 与新库名 `sources[0].database`（形如 `compass_retail_local_<12位hash>`）。
- `work/data-seed/local-state/candidates/<database>.json`（权限 `0600`）：读取 `accounts.a_east.role`（形如 `compass_retail_local_<12位hash>_a_east`）与 `accounts.a_east.password`。

### 2. 配置 Agent 默认连接

准备好 Retail 发布库和 Web 工作区后，在根 `.env`（宿主开发）或 Compose 初始化环境中成对设置：

```dotenv
COMPASS_RETAIL_RUN_SCOPE={"tenantId":"<Web tenant UUID>","workspaceId":"<Web workspace UUID>","release":"diagnostic-v3-20261019","contentHash":"<active.json 中的 64 位 content_hash>","role":"<candidates 中 accounts.a_east.role>","retailTenantId":101,"schema":"core"}
COMPASS_RETAIL_RUN_READONLY_DSN=postgresql://<a_east role>:<a_east password>@<retail host>:<port>/<active.json 中的 database>
```

> 若按[第 15 课手册](guides/lessons/lesson-15.md)从 `compass/L14-complete-r2` 起步选练，配置解析应参照 `main` 分支 `apps/agent/src/compass_agent/settings.py` 的 `RetailRunScopeConfig`：`release` 校验为通用非空字符串，`contentHash` 校验为通用 64 位十六进制 SHA-256，保留 `role`（`*_a_east`）、`schema`（`core`）、只读事务与 RLS 强校验，不要硬编码历史快照 `retail-dev-20261022b`。

`tenantId` 和 `workspaceId` 来自课堂 Web 范围，`role` 填发布私有记录中的实际 `a_east` 角色名。Compose 内的 DSN 使用容器可达的主机和端口，同一编排内通常是 `postgres:5432`。其他目标通过 `COMPASS_RETAIL_ALLOWED_ENDPOINTS` 按主机与端口放行。

配置 `COMPASS_MODEL_ENCRYPTION_KEY` 后执行 `pnpm db:migrate -F agent` 与 `pnpm db:seed -F agent`。Compose 部署的初始化服务执行这两步。seed 将默认连接登记到 Agent 库，保留已有配置。两项均空时跳过导入，只填一项会提示初始化错误。Agent 从数据库读取每个工作区的连接；升级完成后可在「数据与语义 → 数据连接」编辑并测试。

启动前用发布侧活动清单核对 release、内容摘要、数据库和 `a_east` 账号。以只读 DSN 连接后至少确认：

```sql
SELECT session_user, current_user, current_setting('transaction_read_only');
SELECT row_security_active('core.channel_product_daily'::regclass);
```

预期登录角色和当前角色均精确等于课堂绑定中的发布角色（对应 `a_east` profile），事务只读为 `on`，事实表 RLS 为 `true`。

## 正常演示

从仓库根启动基础链路：

```bash
pnpm dev -F web -F agent
```

登录 Web，进入绑定的工作区分析页。使用教学账号时，本课示例绑定「远山零售 / 经营总部」。输入框默认选择 Auto，也可手动选择支持 Tools 的主模型。发送以下问题。

> 比较 2025-11-17 至 11-23 和 11-24 至 11-30 两周，哪个渠道的实付金额变化最大？变化主要来自哪些商品？

正常路径应满足：

1. 页面先得到 Run ID，再展示模型实际发起的查询和分析过程。
2. 模型自行发现表和字段，按问题选择渠道及商品汇总；允许不同的查询序列。
3. 页面收到完整成功终态后自动折叠分析过程一次，用户可重新展开。
4. 回答按真实查询结果核对金额、差额与缺口；产物按本次工具结果发布。
5. 完整成功的问题和 finalAnswer 进入下一次追问历史，内部观察和文件字节留在执行侧。

验收时，使用你当前发布库生成的 `*_a_east` 账号执行下方「对照 SQL」得到实时基准数字，再与 Agent 的回答和 CSV 产物逐项核对。（早期课程录制曾使用 `compass-retail-1` 私有快照演示，该旧包数值仅作历史示例，当前以实际发布库查询结果为准。）

## 对照 SQL

下面的查询使用与运行时相同的“每个事实粒度取最新 report_version”口径。务必以 `a_east` 只读身份执行。

```sql
WITH latest AS (
    SELECT DISTINCT ON (
        d.tenant_id, d.report_date, d.channel_id, d.sku_id, d.region_id
    )
        d.tenant_id,
        d.report_date,
        d.channel_id,
        d.sku_id,
        d.region_id,
        d.paid_amount_cent
    FROM core.channel_product_daily AS d
    WHERE d.tenant_id = 101
      AND d.report_date >= DATE '2025-11-17'
      AND d.report_date < DATE '2025-12-01'
    ORDER BY
        d.tenant_id,
        d.report_date,
        d.channel_id,
        d.sku_id,
        d.region_id,
        d.report_version DESC
)
SELECT
    ch.channel_code,
    COALESCE(SUM(d.paid_amount_cent) FILTER (
        WHERE d.report_date >= DATE '2025-11-17'
          AND d.report_date < DATE '2025-11-24'
    ), 0) AS paid_cent,
    COALESCE(SUM(d.paid_amount_cent) FILTER (
        WHERE d.report_date >= DATE '2025-11-24'
          AND d.report_date < DATE '2025-12-01'
    ), 0) AS compare_paid_cent,
    COALESCE(SUM(d.paid_amount_cent) FILTER (
        WHERE d.report_date >= DATE '2025-11-24'
          AND d.report_date < DATE '2025-12-01'
    ), 0) - COALESCE(SUM(d.paid_amount_cent) FILTER (
        WHERE d.report_date >= DATE '2025-11-17'
          AND d.report_date < DATE '2025-11-24'
    ), 0) AS delta_cent
FROM latest AS d
JOIN core.channel AS ch USING (tenant_id, channel_id)
GROUP BY ch.channel_code
ORDER BY ABS(
    COALESCE(SUM(d.paid_amount_cent) FILTER (
        WHERE d.report_date >= DATE '2025-11-24'
          AND d.report_date < DATE '2025-12-01'
    ), 0) - COALESCE(SUM(d.paid_amount_cent) FILTER (
        WHERE d.report_date >= DATE '2025-11-17'
          AND d.report_date < DATE '2025-11-24'
    ), 0)
) DESC, ch.channel_code COLLATE "C";
```

商品对照使用相同 `latest` CTE，增加 `channel_code = 'POS'` 过滤，并通过同租户 `core.sku → core.spu` 聚合。旧固定 SQL 参考位于 `examples/showcases/retail/reference/tools/business/retail_sales/sql.py`。当前产品通过 database_query 自主生成并执行查询，口径由数据字典与表、字段注释提供。

## 停止与故障演示

- 模型生成期间点击“停止任务”：页面先显示“正在终止”，原流确认模型退出及容量归还后显示“已终止”。后续模型、工具和重试计数不得增加。
- Retail 查询期间点击停止：用独立观察账号在 `pg_stat_activity` 确认该查询退出；Run 只在事务回滚、游标和连接清理确认后显示已终止。停止 Run 不发布未完成产物。
- 连续点击停止：清理只执行一次，重复请求复用相同结果。
- 查询失败：工具卡保留原 ToolCall ID 并显示安全错误，模型可以说明资料不足或继续；连接错误文本不进入页面。
- 断开原进度连接：BFF 中止上游，Agent 沿相同停止路径清理。页面保留已收到的安全工具过程，但不提交回答、历史或文件。
- 清理超时：终态为 `cleanup_unconfirmed`，故障专属连接不再复用。随后发起一次正常任务，确认新资源仍可用。

## 验证入口

真实 Retail 专项需要显式提供发布侧 `a_east` 只读凭据和同库管理凭据；两个 URL 必须指向同一个 `compass_retail_test_*` 专用库，且使用不同角色：

```dotenv
AGENT_RETAIL_TEST_DATABASE_URL=postgresql://<published ..._a_east login>:<password>@<host>:<port>/compass_retail_test_<id>
AGENT_RETAIL_TEST_ADMIN_URL=postgresql://<management login>:<password>@<host>:<port>/compass_retail_test_<id>
```

Agent 的完整 `test:integration` 还沿用既有 `AGENT_TEST_*` 与模型加密密钥配置；Retail 专项可单独执行 `cd apps/agent && uv run --locked pytest tests/test_agent_run_integration.py`（测试夹具可通过 `apps/agent/tests/workflow_fixture.py` 的 `setup_legacy_readonly_retail` 自动构建专用 `compass_retail_test_*` 库，也可以指向自行克隆的专用测试库）。缺少显式凭据、库名不符合专用前缀、角色未以 `_a_east` 结尾或未满足受限只读身份校验时都会明确失败，不会跳过或改用本机默认库。

```bash
pnpm contracts
pnpm contracts:check
pnpm check
pnpm build
pnpm test:integration -F agent
pnpm test:e2e -F web
pnpm smoke
```

单元与受控链路覆盖协议、竞态和清理分支；上述 Retail 专项覆盖专用发布库的固定查询、数据库端取消、清理和后续查询。真实模型配置、浏览器交互及课堂活动库仍需按 [Feature 989 AC](../mai-specs/989-lesson-15-agent-execution-kernel/spec/PRD.md#9-验收标准)逐项验收。
