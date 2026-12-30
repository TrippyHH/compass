# 第 32 课实施记录

2026-12-30 从个人 `practice/L31` 的 `c6f269d360b876d71b34e3d5431e2905a92cb0c6` 创建 `practice/L32`。仅从课程版本 `5d3d557eb8d9` 取[需求](spec/PRD.md)和[设计](design/TECH_DESIGN.md)。在个人代码上独立编写迁移、服务、工具、界面与测试。L31 网关基线 19 项通过。

## 落地路径

1. [Memory 服务](../../apps/memory/src/compass_memory/main.py)从受信请求头提取租户、工作区和用户，拒绝重复身份头和正文覆盖身份。[仓储](../../apps/memory/src/compass_memory/repository.py)在 SQL 内先过滤可见范围、状态及生效区间，再做预加载和多级检索。遗忘限创建者本人，宽松匹配不会触发删除。
2. [运行受理](../../apps/agent/src/compass_agent/runtime/store.py)冻结新对话是否启用记忆，服务令牌留在进程配置中。[客户端](../../apps/agent/src/compass_agent/memory/client.py)为单次请求设置 1500 ms 总超时。预加载、近期关注和按需搜索并发，单路故障独立降级。
3. [近期问题](../../apps/agent/src/compass_agent/memory/recent_prompts.py)按当前主体从已有会话读取用户消息。缓存只保存最多 15 个清洗片段，TTL 600 秒。即使命中仍从数据库核对近期消息 ID 序列，避免删除期间 Redis 离线导致旧数据回流。每次装入至多 12 条。
4. [上下文组装](../../apps/agent/src/compass_agent/context_runtime/memory_provider.py)按个人 L24 的序列化字节保守估算，XML 标签、转义和分隔符一起计入。以二分裁剪正文，同时保留完整标签。系统规则与用户侧背景分离。续写保留工具声明顺序，已接受的帧沿用运行快照。
5. [三种运行时工具](../../apps/agent/src/compass_agent/memory/tools.py)使用既有调度、权限与持久回执。仅明确授权后写入，业务例外和行动默认 60 天，个人偏好默认长期。关键词遗忘要求本人、明确原话和唯一精确命中。未知写入结果返回不可自动重试的反馈。
6. [页面目录](../../apps/web/src/lib/page-catalog.ts)收敛到两个管理入口和一个个人入口，沿用原有权限和空态。未提前实现 L33 的提取与候选、L34 的向量检索和 L35 的治理。

## 数据与发布

| 项目         | 取值                                                                                                                                   |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| 所有者和版本 | `memory/main` 从空库 0000 到 `0001_memory_foundation`，Agent 和 Web 无数据库变更                                                       |
| 迁移源       | [Alembic 版本](../../apps/memory/db/main/migrations/versions/0001_memory_foundation.py)                                                |
| 派生 SQL     | [完整](../../apps/memory/db/main/sql/bootstrap.sql) 与 [增量](../../apps/memory/db/main/sql/upgrades/0000__0001_memory_foundation.sql) |
| 操作顺序     | 备份、供应、迁移、核对版本与扩展、就绪检查，随后为 Agent 接入地址和令牌，最后开放 Web                                                  |
| 回退         | 停止新写入，撤掉 Agent 的集成配置，保留专库。数据恢复先在另一个已供应库核对备份，再切换。降到 base 会丢弃业务表，仅供隔离演练          |

[运行配置](../../apps/memory/README.md)与[专库手册](../../apps/memory/db/main/README.md)给出实际命令。根启动任务只在配置本地 Memory 库后启动并等待 8103。容器编排由独立任务先迁移，应用进程不执行迁移。

## 验证索引

[设计评审](review/design_review.md) · [测试计划](test/TEST_PLAN.md) · [业务验收](test/ACCEPTANCE_REPORT.md) · [数据库](test/DB_ACCEPTANCE.md) · [浏览器](test/UI_ACCEPTANCE.md) · [代码评审](review/code_review.md)
