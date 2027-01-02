# 第 35 课实现说明

[简报](BRIEF.md) · [设计评审](review/design_review.md) · [业务验收](test/ACCEPTANCE.md) · [模型验证](test/VERIFICATION.md) · [代码评审](review/code_review.md)

本分支从个人 `practice/L34` 的 `4cca44a` 开发。课程输入限于[来源索引](context/_INDEX.md)中列出的 PRD、原型和设计。个人库已有第三版混合检索迁移和 v2 记忆供给。本次沿个人迁移链新增第四版，沿用原有 Run、权限委派和后台任务。

## 从一次提问追到异常闭环

1. [Agent 模型输入](../../apps/agent/src/compass_agent/context_runtime/model_step.py)把预加载选择放入模型帧回执。任务持租接管时从已受理帧读取，保留实际供给的 ID。没有执行的环节标为跳过。工具回执携带检索命中、延时及降级原因。
2. [运行服务](../../apps/agent/src/compass_agent/runtime/durable_service.py)先发布任务终态，再启动[后台判别和审计](../../apps/agent/src/compass_agent/memory/ops.py)。对已有记忆重新检查可见性，判别超时、低置信或协议异常时采用保守规则。审计请求只传结构化指标，禁止上传问答正文。近期提问只返回窗口统计。
3. [Memory 接口](../../apps/memory/src/compass_memory/ops_routes.py)检查服务身份及角色。按工作区读取[资产、阶段统计、趋势、异常和评测](../../apps/memory/src/compass_memory/ops_queries.py)。单独授权 Agent 投递和评测写入。明细有上限，聚合按完整时间窗计算。
4. [维护任务](../../apps/memory/src/compass_memory/maintenance.py)执行到期、命中同步、保守整合与诊断。显式修订使旧版本和派生摘要失效。整合回滚要核对后继，存在新版本时保留人工修改。
5. [异常状态机](../../apps/memory/src/compass_memory/incidents.py)分开审查、授权、验证和关闭。关联原任务时由 [Agent 内部接口](../../apps/agent/src/compass_agent/api/memory_ops.py)定位已完成的原会话，使用原问题重建供给。补建向量需可用的嵌入服务。身份变化、指纹变化、候选已过期或缺少任一回放不得关闭。
6. [清零事务](../../apps/memory/src/compass_memory/governance.py)按范围锁定目标、遍历版本及派生关系，清掉可恢复正文、标签、依据、索引和相关提案。探针与回执在同一事务完成。误写撤销单独使用 `undo=true`，主动遗忘不恢复旧版。

## 管理台和运行边界

- 在工作区进入「记忆管理」的总览与资产、全链路观测、异常与改进。[界面](../../apps/web/src/features/memoryops/)使用[独立类型及运行时校验](../../apps/web/src/contracts/memory-ops.ts)。[服务端转发](../../apps/web/src/server/http/memory-ops-handler.ts)验证会话、权限、来源与 CSRF，另从服务端请求近期窗口。浏览器不能选取内部身份或直接写入评测。
- 运行前按 [Memory 说明](../../apps/memory/README.md)配置 Agent 回调地址、Memory 地址和内部令牌，按[迁移说明](../../apps/memory/db/main/README.md)备份升级。内部回放依赖当前 Agent 服务。容器使用网关服务名，宿主默认端口为 8102。新增端点仅在内部使用，公共 OpenAPI 校验没有差异。
- 不自动改变召回权重，不自动批准修复，不将原会话改写为记忆墓碑。离线评测按[固定集复现说明](test/VERIFICATION.md)独立执行。样本、测量边界与局限见[测试目录](test/ACCEPTANCE.md)。
