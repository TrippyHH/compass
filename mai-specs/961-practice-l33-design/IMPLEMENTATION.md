# 第 33 课实施说明

沿用个人 `practice/L32` 的持久 Run、Goal、PromptOps 和独立 Memory 服务。课程输入限于[需求及分类](spec/PRD.md)与[技术设计及原型](design/TECH_DESIGN.md)。个人分支的适配决定见[设计评审](review/design_review.md)。

## 一条记忆的生命周期

1. **主动交代**。原始问题决定是否允许调用 [memory_save](../../apps/agent/src/compass_agent/memory/tools.py)。运行日志提供会话、受理时间和 Run 标识。Memory 返回实际操作、条目 ID、版本和到期时间。Chat 只按当前 Run 查询本人有效的显式记录，撤销后显示恢复结果。工具正文无需进入公开事件流。
2. **后台提炼**。主答复提交并发布后，[持久运行服务](../../apps/agent/src/compass_agent/runtime/durable_service.py)才提取查证快照。先检查意图、全局开关、终态和个人设置，再使用当次绑定的提示词。[提炼器](../../apps/agent/src/compass_agent/memory/extractor.py)核对原话、结论、日期和查数凭据。普适偏好或别名合计最多一条，有证归因最多一条。Goal 还须命中本会话的最终完成轮。自动轮没有主动写入工具。
3. **写入与演化**。[归一化与冲突规则](../../apps/memory/src/compass_memory/pipeline.py)以会话时间解释相对日期，中期记录缺省 60 天。个人写事务先锁定主体，校验幂等键的归属，核对身份、负反馈和已有版本，再决定 ADD、UPDATE、SUPERSEDE 或 NOOP。[存储层](../../apps/memory/src/compass_memory/repository.py)将前驱失效与新版本写入放在同一事务。撤销只恢复直接前驱，90 天内阻止相同内容被后台重新写回，用户仍能主动保存。
4. **查看和修正**。[Web BFF](../../apps/web/src/server/http/memory-handler.ts)根据登录会话与已授权工作区构造内部请求，校验来源和 CSRF。[我的记忆](../../apps/web/src/features/memory/memory-list-page.tsx)支持筛选、增删、编辑、续期和个人开关。人工修改提升为 `manual_ui`。历史归因支持按需检索，不进入预加载。消费时以当前请求和当期证据为准，偏好不限制查数范围。

## 升级与运行

- 备份独立 Memory 库，按 [Memory 部署说明](../../apps/memory/README.md)配置受限角色，执行 `pnpm db:provision -F memory`、`pnpm db:migrate -F memory`，确认版本为 `0002_write_pipeline_evolution` 且就绪。离线部署使用[对应 SQL](../../apps/memory/db/main/README.md)。旧工作区级数据保留，个人接口不暴露。
- Memory、Web 服务端与 Agent 统一配置内部令牌，调用端指定 `MEMORY_API_URL`。按 Memory、Agent、Web 顺序更新。已有 PromptOps 环境需导入并发布本次资产，使新提示词与四个首页问题可用。主流程绑定发布版本，回放沿用原绑定。
- Agent 默认开启 `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED`，默认最低置信度 `0.85`、最多两条，见[配置样例](../../.env.example)。可先关闭全局开关停止新提炼，显式工具和个人管理仍可用。回滚数据库须使用备份，直接降级会丢失新增字段和个人设置。
- 后台任务在 Agent 进程内执行，单次任务限时 30 秒。写入暂不可用时对同一请求最多重试三次。进程异常退出可能丢失尚未送达的候选。主题匹配依赖关键词和标签，本课不含向量融合与批量治理。

## 验证记录

[测试计划](test/TEST_PLAN.md) · [业务验收](test/ACCEPTANCE_REPORT.md) · [数据库迁移与恢复](test/DB_ACCEPTANCE.md) · [浏览器与截图](test/UI_ACCEPTANCE.md) · [代码评审](review/code_review.md)
