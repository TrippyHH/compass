# 991 第 13 课 可靠模型执行

> Feature 991｜Profile standard｜状态：进程内可靠执行、执行摘要、管理员可靠性模拟、Web 面板与自动检查完成；浏览器视觉验收与 100 客户端 / 1,000 调用负载验收未执行
> [PRD](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_13_reliable_model_execution/learning-materials/lesson-13-learning-materials/PRD.md) · [技术方案](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_13_reliable_model_execution/learning-materials/lesson-13-learning-materials/TECH_DESIGN.md) · [实施记录](IMPLEMENTATION.md)

## 目标

在现有路由、ModelService、Runtime 与 Adapter 链路内增加进程内可靠执行：主生成最多两次同快照尝试、分类/诊断/决策各一次、180 秒父期限、进程共享 K/N 容量、输出契约校验、流式完整提交、有界执行摘要与管理员可靠性模拟。工具执行、跨供应商切换、持久化恢复、分布式配额和流重放不在本期范围。

## 范围

- 主生成最多两次尝试；只有确认未发送的临时连接故障或无正文的 429/5xx 终止拒绝可恢复。已发送超时、结果未知、已展示正文/工具片段、认证/输入/Schema 错误及取消均停止。
- Chat 从路由开始共用 180 秒父期限；每次重试不重置期限。进程默认 8 个执行槽（K）与 32 个逻辑调用名额（N），满额返回明确过载；清理未确认时隔离对应容量。
- text、JSON、Schema、工具建议与类型化决策沿既有契约验证；失败结果不产生可提交结果或续接 token。
- 每条模型调用一条元记录，最多两条尝试摘要；三类用量分别汇总，已发送但未知的用量保持 `null`；不持久化正文、工具参数、凭据或续接密文。
- Web 暂存 `final`，完整读取并确认唯一 final、干净 EOF 且路由状态一致后才提交回答；失败片段保留展示但不进入下一轮上下文。
- 管理员“Agent 与模型”页提供 11 个固定场景的可靠性模拟：隔离 Gate、内置模拟供应商、生产 Runtime/校验/ReliableExecutor；不访问真实厂商、不写正式调用表。
- 数据库仅在 `agent/main` 的 `model_call` 追加可空 `execution` JSON，版本 `0002 → 0003`；旧行保持 null，无回填、无新表、无新索引。

## 验收

| 范围 | 判定方式 |
| --- | --- |
| 重试与停止 | 429/503 无正文恢复一次；401/4xx、Schema、断流、已展示片段、已发送超时与取消零重试；输入与配置快照不变 |
| 期限与容量 | 分类消耗父预算；取槽后到期返回 `model_timeout` 且不构造非法策略；K/N 峰值不超限；隔离容量不归还 |
| 输出与提交 | 无效 JSON/Schema/工具参数保持 failed/incomplete；唯一 final + 干净 EOF 后才提交；分类失败不合成成功结果 |
| 记录与用量 | 主生成一条记录、0–2 条摘要；分类记录独立；任一次已发送尝试缺少某类用量时该类为 null；无正文/凭据持久化 |
| 管理员模拟 | 非管理员拒绝；非法场景拒绝；每进程一场；11 场景真实执行；取消/断连不遗留任务；无外部出站 |
| 数据库交付 | PostgreSQL 17 空库 bootstrap、`0001 → 0003` 增量、`0002 → 0003` 旧库升级；旧 Provider 与调用保留，`execution` 为 null；SQL 生成与 manifest 一致 |

## 数据库变更登记

| 项目 | 内容 |
| --- | --- |
| Owner / key | `agent` / `main` |
| 起止版本 | `0002` → `0003` |
| 迁移源 | `apps/agent/migrations/versions/0003_model_call_execution.py` |
| 完整 / 增量 SQL | `apps/agent/db/main/sql/bootstrap.sql`、`.../upgrades/0001_demo_fixture__0003_model_call_execution.sql` |
| 事务与回滚 | PostgreSQL DDL 单事务；恢复使用受控 `pg_dump` 备份到新库并核对 `alembic_version=0003`；不提供 down 作为恢复方式 |
| 数据影响 | 仅新增可空列；旧 `model_provider`、`model_change`、`model_call` 行保持不变 |
