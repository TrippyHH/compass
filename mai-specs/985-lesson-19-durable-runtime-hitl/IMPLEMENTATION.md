# 第 19 课实施记录

日期：2026-11-12。范围以 [PRD](spec/PRD.md) AC-01～AC-19、[主方案](design/TECH_DESIGN.md)及补充设计为准；Profile 为 standard。保留工作区既有第 15～18 课实现。

## 实施状态

| 切片  | 内容                                                                  | 状态                                                 |
| ----- | --------------------------------------------------------------------- | ---------------------------------------------------- |
| T0/T1 | Redis AOF、运行实体、0008 → 0009 原生/SQL 迁移、私有状态加密          | 已实现，空库/旧库/权限/恢复及历史 Attempt 回填已验证 |
| T2    | 原子 Session submit、服务端历史、Outbox、完整批次投影与游标续流       | 已实现，事务、分页、续流与故障验收通过               |
| T3/T4 | 物理 ModelAttempt、工具/Workflow 日志恢复、Checkpoint、原始产物与草稿 | 已实现，真实进程退出及 16 类恢复矩阵通过             |
| T5    | BFF、共享 AgentResponse validator/reducer、会话列表与稳定地址         | 已实现，完整浏览器回归及失败项复验通过               |
| T6    | 审批/拒绝/过期、Pause/Resume/Cancel、权限复查与动作核对               | 已实现，重启审批、竞争及真实 Web 撤权通过            |
| T7    | 单测、PostgreSQL/Redis/Sandbox 集成、E2E、构建与容器验收              | 已完成，结果集中记录于验收文档                       |

## 主要实现

- `runtime/{store,entities,journal,durable_service,redis_stream,message_reader}.py` 管理持久事实、单实例执行权、Checkpoint、Outbox 与短期流；`api/sessions.py` 提供 Message/Run v2 入口，v1 通过适配器保留原有合同。
- `models/attempts.py` 在每次物理派发前记录输入及预算预留，保存输出、清理与未知结果；模型内容和续接权限分别按用途加密。
- `runtime/{hitl,commands,resources}.py` 管理版本化决定、唯一效果、可信外部事件、产物原字节和保存邀请。审批期限采用 PostgreSQL 时钟。
- Web BFF 保持身份/范围/CSRF 和响应运行时校验；分析页用同一 reducer 处理实时增量与完整历史，补齐会话分页、刷新、审批、恢复和原文件下载。
- 迁移真源为 `apps/agent/migrations/versions/0009_durable_runs.py`；SQL、manifest 由数据库工具生成，交付所有历史起点到 0009 的路径。部署增加持久 Redis，并将基础服务启动纳入根部署编排。
- 使用说明见 [持久运行说明](../../docs/lesson-19-durable-runtime.md)。配置、CI、应用 README 与 UI 规范已同步。

## 评审处理与验收修复

- R1：会话正文由 Message 保存；模型实际输入/输出由模型调用层保存，Agent Attempt 保存模型关联和 Harness 结果；私有续接状态由 Checkpoint 承载。
- R2：草稿复用已有 Workflow 资产与摘要去重规则，多张保存邀请允许引用同一资产。
- 实测修复首问导航和新建对话竞态、历史执行树顺序及打字动画、取消后工具卡状态、审批控制节点收口、审批到达与旧任务退出的调度竞态。
- 实测修复无调用权限时侧栏反复重载、模型切换未完成即发送、早期取消及版本投影延迟导致的取消冲突；保存卡恢复实际名称与失效状态，持久 Run 保留原 Trace 关联。
- 实测补齐 0008 → 0009 SQL 生成、实际 ModelAttempt 输入变化记录、产物摘要校验、接收命令后授权/Redis 失败时的可恢复状态，以及根模型文本增量路径。

## 本次验证

AC-01～AC-19 的实现与验收已完成，详细用例和运行记录见 [验收记录](test/ACCEPTANCE.md)。本次最终结果：

| 范围       | 结果                                                                                                                                                                    |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 单测       | Agent 340、Web 119 通过。                                                                                                                                               |
| 集成       | Agent 当前 91 项覆盖通过：全组 90 项中 89 项通过，1 项过期时间夹具修正后复验通过；另补真实并行进程退出 1 项。Web PostgreSQL 22 项通过。                                 |
| 浏览器     | 通用 57 项覆盖通过：原全组 56 项中 54 项通过，2 项导航测试修正总预算和点击位置后复验通过；另补 410 丢流重载 1 项。真实 Workflow 1 项、真实 Tool 2 项通过。              |
| 历史与恢复 | 16 类真实业务经 Runtime 重建、终态删流和完整 Message 恢复；同生产 Schema/reducer 的 Web 差分 16 项通过，另完成 AC-03 真实 HTTP 流差分。                                 |
| 综合门禁   | 最新 `pnpm check` 19/19、`pnpm build` 7/7 通过，包含格式、静态检查、契约与依赖边界。根工具测试 48 项通过、13 项因可选 formatter hook 资产缺失跳过；本课业务验收无跳过。 |
| 容器       | 最新镜像的五应用启动、迁移、重复 seed 和 smoke 通过；Worker 正常信号退出码 0。                                                                                          |

AC-03 已逐项核对：原 Run/Wait/Action 保持；Retail/Python 两条诊断 Attempt 原 ID/输出摘要/时间不变；MCP 仅一次物理写入；原 PNG 和 CSV 字节一致；原 Sandbox 计算资源已释放；全部执行节点和数据库步骤收口。运行记录及私有环境留在 `work/lesson-19/`，密钥不进入文档。

真实活跃 Run 丢失 Redis 流后，已验证 BFF 返回 410、浏览器自动重载 Message、保留已提交部分回答与原 Run、显示阻塞原因并禁用恢复；没有重复提交或持续重连。

本课无剩余实现或验收项。BRIEF Phase 与 ROADMAP 保持原值；本次未提交或推送 Git。

## 2026-11-15 独立课程节点复验

基线为 `compass/L18-complete`，Agent 主库迁移到 `0009_durable_runs.py`，保留原迁移字节和摘要。第 16 课的计划、轮次和运行时限进入持久 Run 配置，旧请求和快照沿用默认值。

- `pnpm check`、`pnpm build`、Agent SQL 一致性、Compose 配置解析和 Home 阅读页分发检查通过。
- 31 项持久运行用例分批通过，覆盖版本控制、幂等提交、进程中断、Redis AOF、Checkpoint、审批和原工具结果复用。跨课矩阵遇到一次 Redis 读取异常，在新隔离实例复跑通过。专用 PostgreSQL 迁移和权限用例 22 项通过，含 0008 原生及 SQL 升级。
- Chromium 的 14 项分析页测试通过，覆盖刷新、断线后读取历史、CSV 和 Todo。解压后的技术主方案与 HITL 增量页可互跳，并通过 375～1440 px 离线阅读检查。
