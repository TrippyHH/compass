# 985 代码评审

> 对象：本次持久化/HITL 工作区变更｜日期：2026-12-06

## 结论

**有条件合并**。持久 Session/Message/Run/Wait 与 API 路径可运行；不得把决定记录描述为审批后接续。

## 发现

| 优先级 | 发现 | 证据 | 处理 |
| --- | --- | --- | --- |
| P1 | 无 Redis Streams/Outbox | `run_api.py` 仅终态写库 | 断线/运行中刷新未交付 |
| P1 | 无 Checkpoint/Resume | `runtime/store.py` | 重启不能接续 |
| P1 | 决定只收口，不执行实际动作 | `decide` | 写 completed/助手消息，不写业务副作用 |
| P2 | 同 requestId 冲突而非重放 | `DurableRuns.start` | 不产生第二个 Run，但没有重放 |
| P2 | Web 历史列表未浏览器验收 | `analysis-composer.tsx` | 构建/路由测试通过 |

## 核对

- 表约束/租户 owner 查询/等待幂等/冲突测试通过。
- 真服务动态 Run 与预算等待记录通过；Session 列表/详情 200。
- 持久化启动失败不阻断 SSE，但该 Run 不进入历史；需日志监控。

## 未验证

Redis、重启恢复、旧库升级、浏览器 390px、实际动作执行/效果幂等。