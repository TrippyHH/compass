# 989 技术方案评审

> 评审对象：[PRD](../spec/PRD.md)、[技术方案](../design/TECH_DESIGN.md)｜基线：`f1e1d60`（第 14 课交付）｜评审日期：2026-12-06
> 结论：**有条件通过**。方案的问题定义与验收链路和 PRD 的 FR/BR/AC 对齐，执行内核、Run 控制、Retail 工具和文件交付都有明确的所有权与失败路径；下列 P1 条件在实施中一并落实，不需要改写需求。P0：无。

## 1. 结论依据

- 方案沿用第四篇模型层（`models/service.py`、`llm/runtime.py`、`llm/litellm_chat.py`），新增代码集中在 `apps/agent/src/compass_agent/runtime/` 与 `run_api.py`，没有第二条推理链路，符合 BR-05/NFR-03。
- 一次 Run 一个所有者、一个事件循环内裁决终态，终止接口只回执，原流返回终态，能对应 AC-11～AC-15 的竞态要求。
- Retail 使用专用 `COMPASS_RETAIL_*` 只读连接、固定参数化 SQL 与 RLS，CSV 由服务端从查询结果生成，符合 BR-03/BR-06/BR-08。
- 无数据库迁移，符合“当前 Run 与原 HTTP 请求同生命周期”的范围；第 19 课再引入持久化。

## 2. 关键发现

### P1-1 内部工具校验模式的边界（建议实施时固化）

**证据**：`llm/contracts.py` 的 `CapabilityMode = Literal["verified","diagnostic"]`，`llm/litellm_chat.py:_ToolAccumulator.finalize()` 在适配器内拒绝未声明工具、非法 JSON 和 Schema 不符参数，`llm/capabilities.py:_require` 只对 `verified` 拒绝 unknown 能力。

**影响**：方案要求“仅 Agent 生成阶段延后名称与参数语义校验”，否则 AC-03 的“未知工具/无效参数按原调用 ID 回填观察”无法实现；若把 `verified` 全局放宽，会同时弱化管理端诊断。

**要求**：新增 `agent_dispatch` 模式，只允许 Run 的主生成使用；适配器仍拒绝空/重复调用 ID、空工具名、超过 4 条批次和 `finish_reason` 矛盾；`strict/verified` 行为不变。验证：单测覆盖“原接口拒绝、Run 回填”及零数据库调用。

### P1-2 终止、终态与断流的所有权

**证据**：现有 `model_api.py:_stream()` 用出站队列 + 生产任务，`_wait_disconnect()` 仅轮询客户端断开；模型取消会经 `ModelService.execute` 记录为 canceled 后重新抛出 `CancelledError`。

**影响**：若把 Run 终态交给 HTTP 生成器写，客户端断开或取消接口并发时可能出现两个终态或丢失清理结果，直接违反 BR-11/AC-14。

**要求**：`RunControl` 在无 `await` 区间完成 `running→stopping→finished` 与唯一终态提交；取消只回执，终态只由 Run 主任务写；断流监听必须调用同一个 `request_stop`，不能只取消流任务；清理超界进入 `cleanup_unconfirmed`。验证：单测覆盖“先终止后完成”“先完成后终止”“重复取消”“断流”。

### P1-3 旧入口下线顺序与回归

**证据**：`apps/agent/src/compass_agent/model_api.py:632` 仍有 `POST /v1/models/calls`；`apps/web/src/server/http/model-routes.ts:98` 与 `analysis-composer.tsx:269` 仍调用它；`apps/agent/tests/test_routing.py`、`test_model_api.py`、`test_observability_api.py` 多个用例依赖该入口。

**影响**：先删入口会让 Chat 在 T4/T5 完成前不可用；不删则不满足 AC-06。

**要求**：T3 的新 Run 路由与 T4 的 BFF 转发先行，T4/T5 切换到 `analysis/runs` 后删除两层旧 POST；GET 调用记录保留。路由分类回归改为直接调用 `RoutingService.run`（或新 Run 路径），并在 Web/Agent 明确断言旧 POST 为 404。

### P1-4 Retail 能力门与不可用降级

**证据**：`settings.py` 尚无 `COMPASS_RETAIL_*`；`data-seed` 的受限角色为 `<prefix>_a_east`，RLS 依赖 `sec.allowed()`；方案要求 libpq ≥ 17 才能 `cancel_safe`。

**影响**：开发机默认没有发布库；若启动即失败或连接串非法，整条 Chat 不可用。方案 §2.7 已给出“全空正常无工具 Chat，部分配置禁用 Retail”的规则，实施必须严格照此，并对 `cancel_safe` 缺失按能力不足处理。

**要求**：绑定 JSON 与 DSN 成对校验（UUID、release、摘要、角色、schema、只读身份）；每次查询同一只读事务内核对 `session_user/current_user`、`transaction_read_only`、`row_security_active`；失败回填类型化错误。验证：配置矩阵单测 + 伪连接单测；真实 Retail PostgreSQL 验收留待环境齐备，不能以单测替代。

### P2-1 Markdown 渲染依赖未安装

**证据**：工作区与 `pnpm-lock.yaml` 均无 `react-markdown`/`remark-gfm`（方案 §2.6 指定）。

**处理**：实施时按锁定版本加入 Web 依赖；若安装受阻，退回项目内受控 Markdown 子集渲染并记录偏差，不引入 `dangerouslySetInnerHTML`。AC-09 只要求 Markdown 呈现与安全跳过原始 HTML。

### P2-2 文件体积与协议上限

**证据**：方案给出 CSV ≤128 KiB、≤200 行，Base64 随最终帧传输；BFF 现有单帧上限 2 MiB（`model-agent-client.ts:48`）。

**处理**：Run 协议单帧上限保持 2 MiB，CSV 编码后约 175 KiB，余量充足；BFF 必须拒绝非 `completed` 终态携带文件。

## 3. 需求—设计—验证对应

| 需求                              | 设计落点               | 实施任务      | 验证                                      |
| --------------------------------- | ---------------------- | ------------- | ----------------------------------------- |
| FR-01～FR-05、BR-01～BR-04        | §2.1、§2.2             | T1、T3        | Run/Step/工具单测、捕获的模型请求         |
| FR-06、FR-07、NFR-03              | §1、§2.2、§5           | T1、T3、T6    | 旧 POST 404、Run 单入口、文档             |
| FR-08、BR-06、BR-07、NFR-04       | §2.4                   | T3、T4        | BFF 鉴权、包校验、no-store                |
| FR-09、FR-10、BR-08、BR-09        | §2.3、§2.6             | T2、T4、T5    | 工具卡顺序、折叠、CSV 内容                |
| FR-11、FR-12、BR-10～BR-12、NFR-05 | §2.5                  | T3、T4、T5    | 取消回执、终态、清理、竞态                |
| AC-01、AC-07、AC-13、AC-15        | §2.3、§2.5、§5         | T2、T6        | 真实 Retail 环境验收（本机待环境）        |

## 4. 待验证事项

1. **真实 Retail 发布库**：本机未配置发布源与 `a_east` 凭据，AC-01/AC-03/AC-10/AC-13 的真实 SQL、RLS、取消只能以伪连接与 SQL 生成单测部分覆盖；真实库验收需部署者提供 `COMPASS_RETAIL_RUN_SCOPE`、`COMPASS_RETAIL_RUN_READONLY_DSN`。
2. **模型供应商工具调用**：受控适配器测试可覆盖多轮与同轮多调用；真实模型是否稳定给出 `retail_sales` 调用需已配置模型联调。
3. **浏览器端到端**：取消、折叠、文件下载须在真实页面验证；当前环境可先用 Playwright 入口登记，执行结果单独报告。

## 5. 实施顺序与不做范围

- 顺序：T1 模型接缝 → T2 Retail/CSV → T3 Run/契约 → T4 BFF → T5 Chat → T6 文档/配置 → T7 测试与门禁；T4/T5 完成后再删旧 POST。
- 不做：持久 Run/Checkpoint、并行工具、Sandbox、分页文件、Langfuse Trace 内容采集、数据库迁移。
