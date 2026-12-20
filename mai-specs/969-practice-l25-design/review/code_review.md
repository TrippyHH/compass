# L25 代码评审与复验

**建议合并。** 2026-12-20 在 Windows 上复验，`pnpm check` 的 16 个任务和 `pnpm build` 的 6 个任务全部成功。此前的格式阻塞已解除。L25 的 10 项业务用例在约定范围内通过，累计五项 P1 已关闭，包括无权复用时可能重复生成报告的问题。生产发布另行评估。

## 审查基线

| 对象 | 版本与范围 |
| --- | --- |
| 个人 L24 基线与分叉点 | `35b4bbf8f678f5df64b13d3a1c30731c2aa31848` |
| L25 实现 | `972031cc5618e2c4ad41f1a3a235a595622508a0`，Git tree `a240ea1764d0ff0b14324803677efb9bbe392a12` |
| 比较口径 | 开始时两条分支指向同一提交，暂存区为空。单独检查未暂存和未跟踪文件，包含新增的目标模块、迁移、测试及实验。收敛后以 `git diff 35b4bbf 972031c` 固定 109 个源码、测试、契约与交付文件。归档文档另行提交。 |
| 补验比较基线 | `c8e2aac` 至 `2f89f0bc7e719650c5412fa676f579f7f94e94fe`，Git tree `20cc818afe37978f097d2e7f736ed9789f0de31e`。其中 `0bfb3dd` 修复重复写入并新增集成和浏览器用例，`2f89f0b` 仅补充父子归属与代批反例。 |
| 业务补验范围 | 分别核对暂存、未暂存与新增文件。审查 7 个文件，涵盖 `goal/ledger.py`、Agent 测试入口与四个目标测试文件、Web 浏览器用例。新文件 `test_goal_sources_integration.py` 和 `test_goal_takeover_integration.py` 已纳入指纹。 |
| 全仓复验范围 | 相对 `b6f538a`，`57249bc` 纳入根 README、Next 环境声明、学习资料和 L24 评审等 38 个文件，`40af088` 修复格式检查与数据工具的 Windows 兼容性。归档前 Git tree 为 `6a8e8a0ff5161f8c50d48a6b17798208907406db`。 |
| 依据 | [需求](../spec/PRD.md)、[设计评审](design_review.md)、[测试计划](../test/TEST_PLAN.md)。学习笔记与 L24 评审随分支交付，L25 验收依据以本课文档为准。 |

## 已修复的发现

C-01 至 C-04 来自首轮评审。C-05 是本次补验发现的 L25 缺陷。以下链接指向修复后的实现与测试。

| 编号 | 触发与影响 | 最小修复与复验 |
| --- | --- | --- |
| C-01 · P1 · 已关闭 | [目标服务](../../../apps/agent/src/compass_agent/goal/service.py#L73)在任何提议获批后激活目标。手动暂停后确认修改，无显式恢复就可继续消耗预算。PostgreSQL 复现修改后版本为 3、状态为 active。 | 保留暂停原因，插话由用户轮结算恢复，主动暂停只能手动恢复。[审批测试](../../../apps/agent/tests/test_goal_integration.py#L123)覆盖首次、主动暂停和第二轮插话三个分支。重放不重复升版，主动暂停后仍为 paused，恢复才准入。对应 D-02。 |
| C-02 · P1 · 已关闭 | [锚点](../../../apps/agent/src/compass_agent/goal/anchor.py#L80)统一取末尾 N 项。30 条待办加 2 条系统补救任务和 11 条失败时，最早项缺失，可能导致漏做或重试已失败路径。 | 受保护项全部保留键、标题、必需标记与证据。普通完成历史仍按上限取最近记录。[容量回归](../../../apps/agent/tests/test_goal.py#L161)修复前断言失败、修复后通过。对应 D-03。 |
| C-03 · P1 · 已关闭 | [子任务工具](../../../apps/agent/src/compass_agent/runtime/subagent.py#L59)及[连接范围](../../../apps/agent/src/compass_agent/goal/handoff.py#L107)曾按列表真假选择默认值。显式空列表会继承父任务的只读范围，超过本次委派意图。 | 按输入字段是否存在区分省略与显式传空。工具与连接均保留空集。检查[并发任务](../../../apps/agent/tests/test_goal.py#L246)和[父连接限制](../../../apps/agent/tests/test_goal.py#L422)，未授权连接仍被拒绝。 |
| C-04 · P1 · 已关闭 | [时间线](../../../apps/web/src/components/ui/execution-timeline.tsx#L189)有标题时只显示标题，子任务详情分支又绕过通用摘要。成功结论、失败解释无法按 UI-01 在卡片中查看。 | 只显示父流的授权摘要。宿主对预算、达步数上限、执行失败使用[固定文案](../../../apps/agent/src/compass_agent/runtime/subagent.py#L143)。[双分支浏览器用例](../../../apps/web/tests/e2e/analysis-composer.spec.ts#L1201)验证摘要、503 重试、焦点、独立终态、父回答折叠和重新展开。 |
| C-05 · P1 · 已关闭 | [账本复用](../../../apps/agent/src/compass_agent/goal/ledger.py#L234)发现写入已完成，但来源撤权、委派收窄或临时来源不可再用时仍返回空值。[证据调度](../../../apps/agent/src/compass_agent/goal/evidence.py#L81)据此重新调用工具，可能重复生成文件。 | 区分已完成写入与可补查的只读操作。旧产物不可见时拒绝重复派发，返回 `goal_effect_unavailable`，保留只读查询重新授权路径。[三组回归](../../../apps/agent/tests/test_goal.py#L66)修复前均触及禁止的执行分支，修复后均通过。[真实撤权和报告](../../../apps/agent/tests/test_goal_sources_integration.py#L125)覆盖沙箱只写一次与撤权后拒绝重放。 |

## 关键路径核查

1. **AC-01 至 03**。父 Run 先校验归属，再投影来源和子树。[HTTP 反例](../../../apps/agent/tests/test_goal_integration.py#L385)确认另一真实父任务、同工作区其他成员、其他租户与失权均无法取得轨迹。[浏览器两次断线](../../../apps/web/tests/e2e/analysis-composer.spec.ts#L1287)验证重复包、错序修订、错配响应和撤权清屏。上游由本机 HTTP 服务控制，Web 身份校验、BFF 和浏览器连接真实运行。
2. **AC-04 至 06**。[恢复用例](../../../apps/agent/tests/test_goal_integration.py#L198)验证原件回读和证据重签。独立 PostgreSQL 库在暂停时真实撤销库存授权，销售修订由 1 变 2，连续恢复只补查一次。报告保留同一标识，NAS 重新挂载后与数据库原件一致。C-05 只处理账本中已有完成记录的写入，未扩展为任意外部副作用的全局幂等承诺。
3. **AC-07、08**。[控制器](../../../apps/agent/src/compass_agent/goal/controller.py#L221)在公开终态及待发事件投递后结算，按领取计轮。[并发和重排](../../../apps/agent/tests/test_goal_integration.py#L58)验证排队取消、主动暂停和旧版本拒绝。[并发用量](../../../apps/agent/tests/test_goal_integration.py#L466)验算父、两个子任务及摘要，重复结算不增加费用。三轮实跑验证插话、审批、目标换版与收尾。完成核验只采纳可见结论，遗漏验收项产生补救待办。
4. **AC-09、10**。委派收窄后不继承父级全量授权。[交付合入](../../../apps/agent/tests/test_goal.py#L181)验证外来证据剔除、重复投递及不同值冲突。[双进程接管](../../../apps/agent/tests/test_goal_takeover_integration.py#L213)在交付合入两侧退出，按真实租约与发件箱状态重新认领，最终各有一份交付。首次探针只尝试立即认领一次，未得到租约。复验保留生产调度逻辑，允许消费者在限定时间内继续发布待发事件并重试。
5. **兼容性**。本轮没有新增迁移、公共 API 或流协议。保留首轮迁移 0019、OpenAPI 对齐与旧单 prompt 调用的验证结论。付费测试不进入默认脚本，专用数据库、沙箱、模型和 SSE 上游的启用条件见[业务验收](../test/ACCEPTANCE_REPORT.md)。

## 全仓复验与修复

1. **格式检查**。上次 Prettier 报告 21 项。L24 示例说明已排版，19 份 Git 忽略的本地课程副本已备份并格式化。剩余的 `AGENTS.md` 是 Git 模式 `120000` 的符号链接。Windows 在 `core.symlinks=false` 时将目标路径检出为纯文本，追加换行会改变链接目标。[排除规则](../../../.prettierignore)仅新增这一条路径，实际规则正文仍参与检查。Ruff 另格式化了 9 篇学习笔记中的 Python 示例。
2. **数据工具加载**。格式通过后，首次全仓复跑在收集测试时找不到 `resource`，随后还发现 `fcntl` 依赖。[峰值统计](../../../tools/data-seed/src/compass_data_seed/generator.py#L31)在 Windows 上读取进程峰值工作集，保持字节单位。其他平台沿用原计量方式。
3. **并发与写入**。[环境锁](../../../tools/data-seed/src/compass_data_seed/environment.py#L41)在 Windows 上用 `msvcrt` 非阻塞锁定同一字节，POSIX 继续使用 `flock`。状态文件先同步、再原子替换，支持目录同步的平台另行同步目录。[回归测试](../../../tools/data-seed/tests/test_data_seed.py#L21)覆盖冲突、异常释放、再次取得锁、状态更新和峰值读取。另用独立进程验证占用期间拒绝竞争、释放后接管、锁文件内容不变。

## 检查结论

以下命令均在仓库根目录执行。各套有重叠，分列结果。

| 检查 | 结果 |
| --- | --- |
| `uv run --locked --directory apps/agent pytest tests/test_goal.py -k inaccessible_effect` | 修复前退出 1，三种失权条件均触发了重复派发。修复后三项纳入 67 项回归并通过。 |
| [专项和环境验证](../test/ACCEPTANCE_REPORT.md) | Agent 67 项、补充授权反例后重跑的 4 项、Web 单元 172 项与 Playwright 4 项均通过，退出 0。 |
| `pnpm --dir apps/agent test` | 572 通过、8 跳过、10 条警告，退出 0。该入口不包含专用数据库集成测试。 |
| Agent、Web 的 `lint` 与 `typecheck` | 均退出 0。Web 类型检查与开发服务器重建并行时曾找不到临时路由类型，待浏览器结束后单独执行通过。 |
| `pnpm check` | 通过。工具测试 59 通过、13 跳过、0 失败。Prettier、Ruff 格式检查（539 个文件）、脚本 lint、契约一致性、工作区依赖与应用边界检查通过。Turbo 16/16 成功，其中 3 项命中缓存。 |
| 应用测试 | Agent 572 通过、8 跳过、10 条警告。Web 172、Home 36、数据工具 36、Memory 1 项通过。无失败。 |
| `pnpm build` | 6/6 成功，未使用任务缓存。Next.js 自动生成的路由声明在构建后已恢复为原有开发环境路径。 |
| 提交检查 | `git diff --check b6f538a 40af088` 通过。另核对暂存文件和截图清单，学习笔记中的两个历史源码链接已改指仍包含对应入口的仓库提交。 |

本轮代码评审结束。跨时段验证使用控制器时钟向前拨 3 小时和数据库重连，实际混合模型运行 16.57 秒。供应商回执可以核对 Token，余额只显示到分，无法独立核实分以下最终扣费。长期无人值守、生产授权系统全链路及生产迁移不在本次结论内。
