# 第 33 课代码评审

2026-12-31 · **建议合并**。本次评审未发现尚未关闭的 P0、P1 问题。并发版本错位、答复发布前的额外工作、工作区选择与交互问题已修复并复验。交付范围为个人分支，生产发布前需按[实施说明](../IMPLEMENTATION.md)完成 Memory 升级与 PromptOps 资产发布。

## 范围与证据

比较个人 `practice/L32` 的 `3222ba5fcac1626596aadd85d329b8510c9770e9` 与 `practice/L33`。检查的 Git 树为 `b08510c3dfc82a199b8370e47d9fcbf490f9de2d`，之后仅更新本课文档、截图和路线图。首轮通过构建的树为 `440ba5159d30a3b6705c4b86f234eee2f9274419`，两次之间只补充了 Agent 与 Memory 的集成测试。个人学习笔记未纳入差异。需求及技术输入限于[本课归档](../context/_INDEX.md)。

| 验收项           | 审查位置与判定依据                                                                                                                                                                                                                                                                                                                                      |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| AC-01 双轨写入   | Agent [tools.py](../../../apps/agent/src/compass_agent/memory/tools.py) 第 40、135 行校验来源和响应模式。[extractor.py](../../../apps/agent/src/compass_agent/memory/extractor.py) 第 58、72、114 行过滤路由、未完成查证、低分及无证摘要。第 211、247、258 行检查个人开关、限制写重试和任务时长。受控路由的持久运行实测四类反例均为零调用，正例仅两条。 |
| AC-01 Goal 权限  | [store.py](../../../apps/agent/src/compass_agent/runtime/store.py) 第 497 行区分自动轮客户端和主动工具。[goal/service.py](../../../apps/agent/src/compass_agent/goal/service.py) 第 107 行记录完成轮。[extractor.py](../../../apps/agent/src/compass_agent/memory/extractor.py) 第 156 行再查会话、完成状态与 Run 标识。完成轮与旧轮对照通过。          |
| AC-02 时间、幂等 | [pipeline.py](../../../apps/memory/src/compass_memory/pipeline.py) 第 30、45 行按受理时刻计算日期。[repository.py](../../../apps/memory/src/compass_memory/repository.py) 第 51、94 行按主体和键加锁，重放时再查归属。真实 HTTP 串行、并发各三次均只新增一行，跨用户和空间不返回原记录。                                                                |
| AC-03 版本与回滚 | [pipeline.py](../../../apps/memory/src/compass_memory/pipeline.py) 第 121 行区分更新、替代与保护。[repository.py](../../../apps/memory/src/compass_memory/repository.py) 第 201、310、382 行限定可见范围、人工纠正和撤销。数据库故障注入证明两步写入同进退。近期重抽、91 天后重抽和显式再写均已对照。                                                   |
| AC-04 个人管理   | [memory-handler.ts](../../../apps/web/src/server/http/memory-handler.ts) 第 27 行限制方法、字段和参数，按会话构造内部身份。[memory-receipt.tsx](../../../apps/web/src/features/memory/memory-receipt.tsx) 第 51 行以当前 Run 与显式来源查询。双宽度、跨用户和跨空间复验通过。                                                                           |
| 数据库与交付     | [0002 迁移](../../../apps/memory/db/main/migrations/versions/0002_write_pipeline_evolution.py) 第 9、55 行涉及版本、来源、索引、设置和角色授权。五库安装、权限拒绝和备份还原均经真实 PostgreSQL 核验。                                                                                                                                                  |

## 发现与关闭

- **P0** 未发现未授权跨主体读写、不可恢复的数据破坏或本次引入的交付阻断。
- **P1 已修复，版本并发**。新版本链在锁竞争下曾得到 v1、v3、v4。等待者按事务开始时间筛选，看不到排队期间刚提交的前驱。修正 [repository.py](../../../apps/memory/src/compass_memory/repository.py) 第 51、94 行所用的锁及可见窗口，使用锁后的语句时间。独立库两轮复验得到连续 v3、v4、v5，只有 v5 生效。见[数据库验收](../test/DB_ACCEPTANCE.md)。
- **P1 已修复，发布顺序**。最初开启提炼的 P95 高约 116 ms。审查发现有查证快照在提交前生成。[runtime/service.py](../../../apps/agent/src/compass_agent/runtime/service.py) 第 289 行仅保留引用，[durable_service.py](../../../apps/agent/src/compass_agent/runtime/durable_service.py) 第 731 至 739 行在成功提交和发布之后才构造快照并派发。阻塞模型复验通过，40 次交错采样未观察到增量。样本本身不能证明首轮波动的唯一原因。
- **P2 已修复，个人工作区与页面反馈**。[query-service.ts](../../../apps/web/src/server/modules/access/application/query-service.ts) 第 155、170、234 行从已授权空间中选取偏好或可用首项，用可空返回值表达无空间情形。验收夹具改为显式切换实际空间，修正重复标题与搜索图标位置。类型检查与两档浏览器均复验通过，见[界面证据](../test/UI_ACCEPTANCE.md)。

## 验证和剩余边界

从仓库根核对 [TC-01 至 TC-08](../test/ACCEPTANCE_REPORT.md)。最终复跑 `pnpm check` 19/19（含 11 项缓存，172.611 秒），`pnpm build` 7/7（含 3 项缓存，26.06 秒）。`pnpm smoke --memory` 通过。Agent 默认测试 633 项通过，8 项 PostgreSQL PromptOps 用例另启专库通过。测试仍输出 10 条 Pydantic 警告。Web 177 项、Memory 17 项单测通过。另跑 Memory 集成 18 项、L33 Agent 集成 2 项、浏览器 9 项，均通过。各组包含重复执行，未累加为独立用例数。

- 默认检查跳过 Windows 上的 13 项编辑器钩子和未启用的 MCP 网关专库验证，未将其算入通过数。Windows 命名管道不满足一键部署脚本的 Unix socket 条件。已验证 Memory 容器与生产构建联机，整套容器部署留给对应 CI 环境。
- 证据覆盖工具调用、真实数据查询与存储回执。模型及部分路由使用受控输入，浏览器的 Chat 流使用测试夹具。未经外部模型验证自由表达的抽取质量。关键词冲突规则对同义改写的覆盖有限。
- 当前异步任务随进程退出可能丢失未送达候选。如果未来要求强送达，需要持久队列和恢复演练。现有显式写入、幂等及历史恢复已单独验证。本课代码评审结束。
