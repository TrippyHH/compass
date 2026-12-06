# 第 15 课 · 分析 Chat 的 Agent Run

本文对应第 15 课“从 LLM Runtime 到 Agent Runtime”。它说明当前实现怎么跑、怎么配、怎么核对，以及课堂范围外仍需环境的部分。需求和验收以 [PRD](../../mai-specs/989-lesson-15-agent-runtime/spec/PRD.md) 为准，取舍见 [ADR 0002](adr/0002-agent-execution-kernel.md)。

## 1. 一次发送发生了什么

```mermaid
flowchart LR
    W["分析 Chat"] -->|"POST /api/web/v1/analysis/runs"| B["Web BFF · 会话/工作区授权"]
    B -->|"可信主体 + POST /v1/analysis/runs"| A["Agent Run API"]
    A --> R["RunRegistry / RunControl"]
    R --> E["AgentExecutor · 顺序 ReAct"]
    E --> M["ModelService · 既有模型层"]
    R --> Q["retail_sales · 固定只读查询"]
    Q --> D["Retail PostgreSQL · RLS"]
    E -->|"run.started / step / tool / run.finished"| A
    A -->|"SSE compass.run v1"| B
    B -->|"校验后转发"| W
    W -->|"POST /analysis/runs/{id}/cancel"| B
```

- 一次发送只创建一个 Run。Run 由 Agent 生成 ID，首帧 `run.started` 在分类、推理和工具派发之前发出。
- 执行器最多推进 6 个 Step。每个 Step 一次逻辑模型调用；同一批工具调用顺序执行，结果按原调用 ID 回填，再进入下一轮。
- 只有正常结束、正文非空的最终回答才形成 `completed`。文件只从本 Run 最近一次成功商品查询生成。
- 用户终止走独立 POST；原 SSE 继续等待清理后的唯一终态，浏览器区分“正在终止 / 已终止 / 清理未确认”。

## 2. 入口与配置

| 层     | 入口                                         | 说明                                                      |
| ------ | -------------------------------------------- | --------------------------------------------------------- |
| 浏览器 | `POST /api/web/v1/analysis/runs`             | 浏览器只传租户/工作区、`request_id`、问题、历史与模型选择 |
| 浏览器 | `POST /api/web/v1/analysis/runs/{id}/cancel` | 只传租户/工作区；回执 202 或 200                          |
| BFF    | `POST /v1/analysis/runs`                     | 剥离范围参数，携服务令牌与 `X-Compass-Context`            |
| Agent  | `GET /v1/models/calls/{id}`                  | 旧调用记录读取保留；`POST /v1/models/calls` 已返回 404    |

Retail 绑定必须成对配置，缺一或校验失败时 Chat 正常但零工具：

```dotenv
# Web tenant/workspace UUID、发布 release/摘要、受限角色与 schema，以及零售侧租户号。
COMPASS_RETAIL_RUN_SCOPE={"tenant_id":"<web-tenant-uuid>","workspace_id":"<web-workspace-uuid>","retail_tenant_id":101,"release":"retail-dev-20261022b","digest":"<64-hex>","role":"<release-prefix>_a_east","schema":"core"}
# 只连接该发布源的受限只读账号；不要使用应用库、迁移账号或装载账号。
COMPASS_RETAIL_RUN_READONLY_DSN=postgresql://<role>:<password>@127.0.0.1:55432/<retail-db>
```

发布包与账号从 `pnpm data:seed` 的私有运行记录取得；课堂绑定必须使用发布清单中的受限只读角色，不能用扁平 `retail_course` 或通用应用数据库替代。切换样本时先 Drain 活动 Run，再替换绑定和 DSN。

## 3. 课堂主路径

推荐问题：

> 比较 2025-11-17 至 11-23 和 11-24 至 11-30 两周，哪个渠道的实付金额变化最大？变化主要来自哪些商品？

预期：

1. 第一轮模型调用 `retail_sales` 的渠道汇总；页面出现“渠道汇总”工具卡。
2. 模型读取观察结果，选择变化最大的 POS，第二轮查询 POS 商品拆分；同一调用卡片更新为完成。
3. 最终回答给出时段、渠道、金额变化和商品贡献；过程中默认展开，收到完整成功终态后自动折叠一次。
4. 本轮文件卡显示 `retail-products-<runId>.csv`，可下载；CSV 为 3 条 POS 商品记录。

对照结果（发布摘要一致时）：POS 基准 1,410,889 分，比较 543,596 分，变化 −867,293 分；SPU3、SPU1、SPU2 分别变化 −511,199、−259,344、−96,750 分。

对照 SQL（只读连接执行；schema 按实际发布绑定替换）：

```sql
WITH latest AS (
  SELECT report_date, channel_id, sku_id, paid_amount_cent
  FROM (
    SELECT report_date, channel_id, sku_id, paid_amount_cent,
           row_number() OVER (
             PARTITION BY tenant_id, report_date, channel_id, sku_id, region_id
             ORDER BY report_version DESC) AS rn
    FROM core.channel_product_daily
    WHERE tenant_id = 101
      AND report_date >= DATE '2025-11-17' AND report_date < DATE '2025-12-01'
  ) ranked
  WHERE rn = 1
)
SELECT c.channel_code,
       SUM(paid_amount_cent) FILTER (
         WHERE report_date >= DATE '2025-11-17' AND report_date < DATE '2025-11-24') AS base_cent,
       SUM(paid_amount_cent) FILTER (
         WHERE report_date >= DATE '2025-11-24' AND report_date < DATE '2025-12-01') AS compare_cent
FROM latest l
JOIN core.channel c ON c.tenant_id = 101 AND c.channel_id = l.channel_id
GROUP BY c.channel_code
ORDER BY ABS(compare_cent - base_cent) DESC;
```

## 4. 演示步骤

1. 按根 [README](../../README.md) 准备 `.env`、数据库与模型 Provider；为 Agent 配置上面的 Retail 绑定。
2. 启动 `pnpm dev -F agent -F web`，登录有 `module.analysis` 与 `models.invoke` 的账号，打开分析页。
3. 发送主路径问题，核对两张工具卡、回答与 CSV；展开/折叠“分析过程”，检查键盘 Enter/空格。
4. 发送一个需要较久生成的问题，点击“停止任务”：页面先显示“正在终止”，收到服务器终态后显示“已终止”，已收到的工具卡保留，本次回答与文件不提交。
5. 受控故障：
   - 让上游模型返回 5xx，页面显示失败终态并保留过程；
   - 让模型请求未定义工具，工具卡显示失败，执行器按原调用 ID 回填观察，模型可解释资料不足；
   - 关闭浏览器标签页，BFF 中止上游，Agent 走同一终止与清理路径。

## 5. 证据与边界

2026-12-06 本地验证：

- Agent 全量 pytest 通过；新增 `test_analysis_runtime.py` 覆盖两轮/同批多调用、参数拒绝、模型失败、终止竞态、容量、终态摘要、端点与旧 POST 404。
- Web vitest、lint、typecheck 通过；新增 `analysis-run.test.ts` 覆盖信封/顺序/EOF、取消回执与状态归并。
- 使用受控 OpenAI 兼容上游与独立 Retail 测试库（仅用于验证，不是发布源）实测：两轮渠道→POS 商品查询、单段渠道/商品 SQL、金额与对照一致、CSV 3 行、终止 202→canceled 且工具卡保留、未知工具零查询、模型失败 failed、旧 POST 404。
- 浏览器实测：登录、工具卡顺序、自动折叠、键盘展开、Markdown 回答、CSV 下载、终止状态与截图；控制台仅有 favicon 404 与开发服务器 HMR 断连噪声。

尚未验证：

- 真实发布库与 `a_east` 绑定的课堂验收；当前自动测试以伪连接/独立测试库覆盖 SQL、RLS 与身份检查。
- 真实模型是否稳定产出两轮依赖调用；受控上游已覆盖协议分支。
- Compose 五应用、真实 Langfuse Trace 与本课终止的断线续流；这些属于部署或后续课次验收。
