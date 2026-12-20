# 第 25 课实施与验证

## 个人版本

第 25 课的开发分支为 `practice/L25`，从个人 `practice/L24` 的本地提交 `35b4bbf` 创建。建档时的基线为 `f5b51c3`，新分支包含后续的 Windows 启动脚本修复 `e2ab92d` 和来源与重放修复 `35b4bbf`。保留个人已有修改。课程资料按设计路线复制，功能代码和测试独立编写。

- [原始输入索引](context/_INDEX.md)
- [验收标准](spec/PRD.md)
- [技术方案](design/TECH_DESIGN.md)
- [代码设计](design/CODE_DESIGN.md)
- [提示词设计](design/PROMPT_DESIGN.md)

## 阅读顺序

1. [目标工具](../../apps/agent/src/compass_agent/tools/builtin/goal/__init__.py)把提议送入已有审批通道。只有会话本人可以确认。[目标服务](../../apps/agent/src/compass_agent/goal/service.py)复核动作、租约、版本和调用幂等键。修改契约保留原证据，清除旧验收支撑关系。
2. [控制器](../../apps/agent/src/compass_agent/goal/controller.py)等待终态及待发事件全部发布，在会话锁内结算、创建下一轮。首次领取任务时计入轮数。暂停、插话、取消与提交复用持久化 Run 控制逻辑。用量只累加已接受的模型尝试。
3. [证据适配](../../apps/agent/src/compass_agent/goal/evidence.py)把个人 L24 的工具回执和来源放进加密私有记录。命中已完成查询时，在当前 Run 重新签发证据。复用仍需授权，临时来源不跨 Run。连接修订号充当可观察的数据版本。
4. [账本](../../apps/agent/src/compass_agent/goal/ledger.py)保存待办、结论、失败路径、已完成操作和交付。[恢复](../../apps/agent/src/compass_agent/goal/resume.py)按来源修订与依赖关系剔除不可见内容。[目标锚点](../../apps/agent/src/compass_agent/goal/anchor.py)进入主模型请求的固定前缀，历史摘要不能修改账本。[核验器](../../apps/agent/src/compass_agent/goal/gate.py)检查验收支撑、必需待办和冲突，打回时增加补救任务。
5. [委派包](../../apps/agent/src/compass_agent/goal/handoff.py)先核对实际工具和连接，再解析本次输入。[子进程宿主](../../apps/agent/src/compass_agent/runtime/subagent.py)限制同时运行两个分支，分别核算预算、进度和回传证据。单 prompt 调用仍保留旧工作流所需的 answer 形状。结构化回传工具由宿主按 Python 类型生成，限 tasks 模式使用。
6. [读取与控制端点](../../apps/agent/src/compass_agent/api/goals.py)校验会话所有权并使用原有可见性投影。Web 由[目标面板](../../apps/web/src/components/analysis-goal-panel.tsx)展示进度，[子任务合并](../../apps/web/src/client/child-trace.ts)按父游标与修订号接续，撤权时清除已加载详情。

## 验收证据

| 需求 | 验证路径 | 实际覆盖 |
| --- | --- | --- |
| AC-01、03、09、10 | [Agent 专项测试](../../apps/agent/tests/test_goal.py) | 并发重叠、独立预算、旧调用兼容、真实子进程接收模拟模型的进度与最终回传、越权工具及连接、部分完成、重复交付及冲突 |
| AC-02 | [Web BFF](../../apps/web/tests/domain/analysis-run-bff.test.ts)、[游标合并](../../apps/web/tests/domain/child-trace.test.ts)、[浏览器](../../apps/web/tests/e2e/analysis-composer.spec.ts) | 父子错配拒绝、兄弟隔离、乱序修订、展开后撤权清除，另覆盖目标暂停 |
| AC-04、06 | [PostgreSQL 用例](../../apps/agent/tests/test_goal_integration.py) | 两次恢复、查询次数、重新签发证据、复用已完成的写入记录、失权及修订变化。使用真实库和加密存储，上游授权与查询回执由测试替身提供 |
| AC-05 | [离线实验](../../examples/showcases/lesson25_context_strategies/README.md)、[分段压缩测试](../../apps/agent/tests/test_context_optimization.py) | 每轮保留目标、约束、待办与失败。截断最多缩小批次重试两次，仍失败保留原交接 |
| AC-07、08 | [目标控制集成测试](../../apps/agent/tests/test_goal_integration.py)、[核验测试](../../apps/agent/tests/test_goal.py) | 本人审批与重放、并发提交、排队插话不扣轮数、重复结算、三轮无进展、预算封顶、缺失验收项补救与完成 |

### 评审后复验

- [设计评审](review/design_review.md)与[代码评审](review/code_review.md)首轮覆盖四项修复。目标审批保留手动暂停，受保护待办和失败不因列表变长而丢失，显式空授权不再扩大委派，子任务卡片保留可见摘要。
- [业务测试计划](test/TEST_PLAN.md)与[逐项验收结果](test/ACCEPTANCE_REPORT.md)列出真实依赖和替身范围。新增 HTTP 跨租户和工作区拒绝、执行中插话后续轮、受理回执超额归集、临时报告文件两次恢复不重复写入等场景。首轮版本为 `972031c`。
- `0bfb3dd` 修正失权报告被再次派发的分支，新增 SSE 断线、真实数据库撤权和沙箱、三轮实模与进程接管测试。`2f89f0b` 补充同工作区代批与错配父任务反例。专项与集成 67 项、浏览器 4 项通过，补充反例后复跑对应 4 项通过。完整证据见[验收记录](test/ACCEPTANCE_REPORT.md)。

### 本地验证结果

- 首轮评审中 Agent 常规测试 577 项通过，10 条警告。完成卡片摘要修正后复跑 Agent 专项与集成 59 项通过。Web 单元测试 172 项、Web PostgreSQL 集成测试 31 项、数据库迁移与恢复 35 项、Playwright 浏览器用例 3 项通过。各套测试存在重叠，分别计数。
- 在隔离测试库连续执行迁移和播种，运行 pnpm smoke 验证 Web、BFF、Agent API 和数据库的连通性。pnpm build 的 6 个任务通过，契约一致性检查、两端 lint 和类型检查通过。
- 实施阶段另跑提示词、工具目录与目标相关测试 40 项，并用工具目录探针确认普通对话按条件暴露 goal、定时任务不暴露 goal，父代理不直接暴露 report_to_parent。
- 首轮格式检查曾报告 40 个文件，补验时剩余 21 项。`57249bc` 和 `40af088` 完成资料归档、格式修复及数据工具的 Windows 兼容处理。重新执行 `pnpm check` 和 `pnpm build`，分别有 16/16、6/6 个任务成功，详见[全仓复验记录](review/code_review.md#全仓复验与修复)。
- 本轮 Agent 常规测试 572 项通过、8 项跳过、10 条警告。Web 单元测试 172 项通过。Agent 和 Web 的 lint 与类型检查均通过。

## 三种保留策略

在工程根运行以下命令，在本地生成 `work/lesson25/comparison.md`。

~~~powershell
uv run --locked python examples/showcases/lesson25_context_strategies/runner.py
~~~

| 策略 | 阶段完成 | 关键事实保留 | 模拟补查 | Token 估算上界 |
| --- | ---: | ---: | ---: | ---: |
| 滑动窗口 | 1/4 | 4/10 | 6 | 4140 |
| 阶段摘要 | 4/4 | 9/10 | 1 | 10878 |
| 目标与账本 | 4/4 | 10/10 | 0 | 8962 |

四阶段合成任务使用固定摘要器和 1600 字节窗口。统计模型材料的 UTF-8 字节上界，含摘要调用和固定前缀。结果只用于观察保留行为，不能推断真实模型完成率和账单。

## 部署与验证边界

- [迁移 0019](../../apps/agent/db/main/README.md)在独立 PostgreSQL 库验证。个人开发库未执行迁移或重新播种。启用时需迁移数据库、同步发布新提示词并启用上下文运行时、自主预算与调度消费。旧代次沿用原能力。
- Windows 上的异步 PostgreSQL 查询在独立 Selector 循环中完成，主事件循环保留子进程支持。回执发布与取消之间区分已关闭的只读连接和清理状态未知的操作。
- Web 浏览器用例采用真实 Web 登录与模拟 Agent 事件。另用隔离的 Agent、Web 和数据库运行合成数据冒烟。补验通过本机模型和一次 DeepSeek Flash 收尾核对三轮用量，审批、插话和时钟由测试控制。跨时段模拟间隔 3 小时，实际混合运行 16.57 秒。超额计费由固定回执验算。另在隔离业务库真实撤销权限，用 OpenSandbox 与 NAS 验证报告只生成一次。
