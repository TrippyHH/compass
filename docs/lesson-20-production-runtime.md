# 第 20 课 · 多副本 Agent 与定时任务

Web 和 Chat 共用计划、触发及执行历史。Agent 各副本通过 PostgreSQL 队列领取 Run，经 Redis Streams 发布进度。单实例 Scheduler 扫描到期任务，通过内部 HTTP 调用与即时 Run 相同的受理服务。Scheduler 停机时，Agent 仍可接单、执行和续流。

## 启动与容量

在根目录按 `.env.example` 更新本地配置，保留原 Runtime 和模型密钥。设置 `COMPASS_SCHEDULER_DATABASE_URL` 和专用 `COMPASS_SCHEDULER_TOKEN`。数据库连接使用同库的 `compass_agent_scheduler`，令牌至少 16 字符，独立于 Web 与 Agent 间的服务令牌。

```bash
pnpm start
pnpm run deploy agent
pnpm deploy:status agent
pnpm deploy:logs agent
```

`pnpm start` 加载根环境，供应 Agent 账号并执行迁移，在 8102 上启动默认两个 Agent 进程，应用就绪后启动 Scheduler。Scheduler 独立监督。Docker 部署使用进程环境，默认在 `agent-gateway` 后启动两个 Agent 容器和一个 Scheduler 容器。已有独立 Web 环境通过 8102 调用。指定 `COMPASS_AGENT_REPLICAS` 调整本地副本数。只调试单个 Agent 可运行 `pnpm dev -F agent`，单独启动 Scheduler 可用下面的命令。

```bash
uv run --locked --env-file .env --package compass-agent python -m compass_agent.scheduler.main
uv run --locked --env-file .env --package compass-agent python -m compass_agent.scheduler.main --check
```

| 容量                   | 集群 | 每租户 |
| ---------------------- | ---: | -----: |
| 有效执行租约及回收占用 | 1000 |    200 |
| 已受理积压             | 3000 |     20 |

每个副本默认一个后台消费槽，由 `COMPASS_RUNTIME_CONSUMER_SLOTS` 控制。实际并行还取决于模型、工具与 Sandbox 配额。正在执行、等待确认和可继续的暂停计入积压。已阻塞并停放的 Run 退出积压，未确认资源的回收状态继续占执行槽。配置 `COMPASS_RUNTIME_TENANT_OVERRIDES` 时按可信租户 UUID 指定 `active` 或 `backlog`，积压覆盖最多 20 且只可收紧默认限制。

所有 Agent 副本共享同一策略指纹。首次启动写入指纹，失配副本的 `/readyz` 返回 503。计划变更集群策略时先停止所有 Agent 和 Scheduler，再由迁移所有者将 `agent_runtime_control` 中 `key='execution'` 的 `policy_sha256` 置空，按统一配置重启。Run 优先使用受理时的预算快照和既有消耗记录。单、双副本对比用相同的全局和租户配额及上游依赖。

## 回收阻塞任务

回收时先核实执行资源，再处理业务结果。模型连接尚未关闭、独占沙箱尚未释放、共享沙箱内本次 Run 的命令仍在执行或缺少停止回执时，任务保留在 `reclaiming`。共享沙箱按命令 ID 回收，其他 Run 的命令继续执行。后台按原有命令期限和回收期限中较早的时间开始核查、尝试中断。回收期限默认 60 秒，由 `COMPASS_RUNTIME_RECLAIM_STOP_SECONDS` 控制。

清理回执晚到后，调度器重新核对本次执行。已核实停止且没有未决结果的取消任务进入 `done`。工具结果或外部动作仍待核对时任务进入 `parked`，恢复状态为 `blocked`，释放执行和积压名额，保留历史及预算预留，禁止自动重放。正常暂停仍保留积压名额。

取消完成时若旧事件流已丢失，历史页从最后确认的游标读取取消状态。确认资源停止且取消状态可见后，可以在原会话继续提问。新问题使用独立事件流，旧事件留在原记录中。

执行租约到期后仍未确认清理，默认 300 秒触发 `runtime.cleanup_overdue` 日志告警，阈值由 `COMPASS_RUNTIME_RECLAIM_ALERT_SECONDS` 控制。超时只触发核查。运维人员在受信任的 Agent 环境中先按租户列出待核查任务。

```bash
uv run --locked --env-file .env --package compass-agent python apps/agent/scripts/review_reclamation.py --tenant "$TENANT_ID"
```

先备份 Agent 库。逐条核对旧 Worker 已退出或已停止相应执行、数据库查询连接已关闭、沙箱命令和模型请求已结束。仍有活动资源或无法核实时保持阻塞。确认停止后，指定列表中的 Run ID 和版本执行一次。未收到模型清理回执时，需独立核实每个请求已停止，并逐个追加 `--stopped-model-attempt <UUID>`。此操作保留模型原始结果和预算记录。

```bash
uv run --locked --env-file .env --package compass-agent python apps/agent/scripts/review_reclamation.py --tenant "$TENANT_ID" --run "$RUN_ID" --version "$VERSION" --confirm-stopped
```

命令只处理超过告警阈值、已撤销执行权且清理受阻的指定版本，租户、版本或模型调用集合变化时须重新核实。有未结束的沙箱资源时命令拒绝结算。核对动作记入调度时间线，后续按已确认的外部回执处理隔离任务。

模型连接或远程工具真正关闭失败时，原 Worker 还会隔离对应的进程内并发名额。若人工确认停止后该 Worker 仍在运行，等其余请求结束后逐个重启受影响的 Worker。已确认关闭的模型请求和已核实退出的沙箱命令会直接归还名额。

## 定时任务操作

1. 使用具备「定时任务入口」和分析权限的工作区成员登录。在「定时任务 → 新建定时任务」输入分析问题、模型、Cron 和 IANA 时区。使用预览核对本地时间，再保存。
2. 在 Chat 中查询同名计划，把任务改到另一个时点并确认。普通任务所有者可以批准自己的计划变更。确认后由原 Run 提交计划及工具回执。回到 Web 可查看相同计划及递增的版本。
3. 在「执行记录」检查触发、交付重试和 Run 摘要。打开关联分析会话看 Timeline 和结果。启停和删除影响尚未开始交付的触发，已开始交付或已受理的任务可从原会话处理。删除后可通过「查看已删除任务」查原历史。

五段 Cron 以 IANA 墙钟计算，夏令时跳过不存在的本地时刻，重复时刻取较早 UTC。停机漏过多次只补最近一次。已有未结束交付或 Run 时跳过新时点。Scheduler 默认扫描批量 32，最多 4 个在途请求。单触发在 30 分钟内最多交付 8 次，按 Agent 的 Retry-After 及本地退避继续；失败前核对原受理回执。定时 Run 从保存的输入快照发起新 Session，提交前复核当前计划和分析权限。

Scheduler 日志记录到期发现、Agent 受理和终态回写的延迟，并定期记录待交付数量和最老等待。`schedule.delivery` 记录各次投递的状态和原因码。计划和触发的详细状态从执行记录和授权 Timeline 查询。

## 发布与恢复

迁移归属 `agent/main`，区间 `0014 → 0015`。部署前备份主库、Redis AOF 和 Runtime 密钥，停旧消费者与执行所有者并封存旧 PostgreSQL、Redis 写凭据及连接。运行供应和迁移，先验 Agent 即时受理、旧 Run 与跨副本 SSE，再启 Scheduler。[Agent 数据库交付](../apps/agent/db/main/README.md)

Agent 和 Scheduler 的租约独立。课堂每条 Run 的租约 15 秒，心跳 3 秒，当前持租者按不超过 1 秒的间隔观察共享控制意图。进程失联后由健康副本以有效回收令牌核对 Checkpoint、未确认效果与资源后接续，故障过程保留原 Run ID。Redis 附带包身份索引和发布世代；完整流支持跨副本续接。活跃流丢失或回退时从已确认 Message 视图重载并查看恢复状态。

回退先停 Scheduler、排空或回收执行并隔离新凭据。回到 0014 时将升级前的主库、Redis 和密钥恢复到隔离环境。封存 0015 数据，核对备份之后的受理和外部效果，再开放旧消费者。以 0015 重新上线时保留定时触发关系和未发布记录。

`pnpm check`、`pnpm build`、`pnpm db:sql:check -F agent` 和真实流程见 [本课验收](../mai-specs/984-lesson-20-production-agent-runtime/test/ACCEPTANCE.md)。部署选型及回退边界见 [ADR 0005](adr/0005-production-run-scheduler.md)。
