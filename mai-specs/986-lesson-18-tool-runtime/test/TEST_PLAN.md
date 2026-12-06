# 986 测试与验收计划

## 已执行

| 场景 | 用例 | 结果 |
| --- | --- | --- |
| 未知工具/缺参不触发 handler | `test_unknown_and_invalid_calls_never_reach_handler` | 通过 |
| 审批先于执行、整批零派发、预算未扣 | `test_approval_precedes_execution_and_batch_preflight_is_zero_dispatch` | 通过 |
| serial/parallel 顺序与并发上限 | `test_serial_and_parallel_preserve_call_order` | 通过 |
| Python 计算、PNG 登记、清理后读取 | `test_python_analysis_registers_png_and_artifact_can_be_read` | 通过 |
| 真实 OpenSandbox Docker 执行/PNG/销毁 | `test_sandbox.py`（`COMPASS_SANDBOX_TEST=1`） | 通过 |
| Python 异常/超时分类 | `test_python_analysis_error_is_classified`、`test_python_analysis_timeout_is_rejected` | 通过 |
| 执行器 apply_budget 等待且零 Retail 调用 | `test_apply_budget_through_executor_returns_waiting_without_side_effect` | 通过 |
| 执行器 python 工具与终态 Artifact | `test_python_tool_registers_artifact_through_executor` | 通过 |
| Web 审批等待/Artifact 契约 | `analysis-run.test.ts` | 通过 |
| 运行策略默认/按范围保存 | `runtime-policy.test.ts` | 通过 |
| 分析过程/治理页 UI | Web build + lint/typecheck | 通过（无浏览器截图验收） |

## AC 状态

| AC | 状态 | 说明 |
| --- | --- | --- |
| AC-01 | 部分 | 新工具 Registry；Retail 旧路径未迁移 |
| AC-02 | 未验证 | 需真实 Retail PostgreSQL |
| AC-03 | 部分 | OpenSandbox Docker + 内存 Artifact；无 NFS/真实 Retail |
| AC-04 | 部分 | 批次单测；未接主循环/超大结果 |
| AC-05 | 部分 | Python 超时；无取消与 SQL 超时新证据 |
| AC-06 | 部分 | 文件类型/大小/异常；无 CPU、内存、网络、跨租户隔离 |
| AC-07 | 部分 | 零派发等待；无批准恢复、三种绑定 |
| AC-08 | 部分 | Docker runtime 执行；无 NFS/完整环境说明 |
| AC-09/10/11 | 未交付 | 无 MCP |
| AC-12 | 部分 | Dispatcher 单测，主循环串行 |
| AC-13 | 未交付 | 无 NFS 工作卷 |

## 服务验收

启动 Agent/Web，健康检查通过；直接调用 @@showcase=dynamic_workflow@@ 完成 4 个节点，终态 completed；随后停止服务并确认 3000/8000 端口释放。

## 待验

1. 真实 Retail 查询经统一路径与 M1 结果一致。
2. Docker/OpenSandbox + NFS 的隔离、清理、重挂载、配额。
3. MCP 双用户配置、发现、同名映射、取消与未知结局。
4. 浏览器审批卡/Artifact 图、390 px 与键盘。