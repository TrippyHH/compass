# Feature 984 故障验证记录

| 场景 | 注入点 | 核对的不变量 | 实际结果 |
| --- | --- | --- | --- |
| 请求与执行分离 | 受理返回 Run ID 后关闭 SSE，再启动 Worker | 已受理 Run 可查询且可被领取 | 真实 HTTP 和 PostgreSQL 样本验证通过 |
| Worker 强杀 | 首轮 Checkpoint 提交且第二轮模型调用在途时强杀 Worker A | 同一 Run 由新 Lease 接管，旧 Lease 不能续租或提交，已完成查询不重跑 | Worker B 自然等到 Lease 过期后完成，旧请求均返回 409，游标之后从第二步继续。模型和 Retail 使用固定夹具 |
| 重复投递 | 并发领取、同 Checkpoint 版本重复提交 | 同一 Job 只有一个有效 Lease，重复推进不新增事件 | PostgreSQL 并发领取探针和 Worker API 回归通过。外部动作去重仍待验证 |
| 超时与结果未知 | Python 工具超时及外部动作结果未知 | 区分执行超时与未知效果，并禁止未核对的动作重放 | 工具超时有独立回归。真实外部动作超时与结果核对仍待验证 |
| 取消竞态 | PostgreSQL 中并发提交取消意图与成功终态 | 只产生一个终态，取消先提交时不发布答案 | 12 轮事务探针通过。在途模型取消有 HTTP 回归。外部动作竞态仍待验证 |

## 强杀样本

2026-12-10，在独立 PostgreSQL schema 运行 `test_unconfirmed_cleanup_keeps_tenant_slot`。租户并发上限设为 1，清理待确认时，同租户第二条任务无法领取，另一租户可正常领取。把首个 Attempt 的结束时间设为两小时前，最近一小时用量仍记录 1 个占槽和 3,600 槽秒。此样本验证隔离与统计，远端回执核对另行验收。

Run ID 为 `eb52c7dc-12da-4338-a515-13c3dadb7cb4`。从受理写入至首次合法领取耗时 **0.893 秒**，从强杀至查询到成功终态耗时 **15.006 秒**。本次需恢复 **1** 条，成功恢复 **1** 条。受理至执行结束的窗口为 **15.988 秒**，工作区用量接口记录 **15.095 槽秒**。两个 Worker 先后运行，各配置一个槽，窗口内的占槽率为 **94.41%**，包含等待失联租约接管的占用。模型使用夹具，本次未测真实模型费用。

从仓库根目录配置专用 PostgreSQL 连接环境变量 `COMPASS_WORKER_RECOVERY_TEST_DATABASE_URL` 后执行以下命令。连接账号需能创建和删除测试创建的临时 schema。测试不使用现有业务表。

```bash
uv run --locked pytest apps/agent/tests/test_worker_recovery_process.py -q -o junit_family=xunit1 --junitxml=work/worker-recovery.xml
```

失败时 pytest 会附加本次 Agent 和 Worker 子进程的日志。部署选型参见 [ADR 0007](../../../docs/adr/0007-async-runtime-topology.md)。
