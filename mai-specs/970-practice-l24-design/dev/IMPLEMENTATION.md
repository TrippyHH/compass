# 第 24 课跟练记录

## 本次目标

按[技术方案](../design/TECH_DESIGN.md)实现 [AC-01 至 AC-06](../spec/PRD.md) 的代码路径。下文区分自动化验证与真实业务待验项。课程基线为 `lesson-23-checkpoint-20261122`（`98bda8b`），个人分支为 `practice/L24`。第 24 课的 `588ee4f5db62` 仅提供需求和设计资料。

一条授权查询返回 10,000 行时，模型先看到数量、字段、前 5 行和引用。下一轮要核对第 8,001 行，可以使用第一次返回的 `ref`。请求示意如下，实际调用时替换引用。

```json
{ "ref": "<上次回执中的 ref>", "offset": 8000, "limit": 1 }
```

`offset` 从零开始，第 8,001 行的范围是 `[8000, 8001)`。此时页的 `complete` 为假，表明文件后面还有行。查询本身可能已完整返回，此时 `sourceComplete` 为真。续页时沿用 `ref`，将上页的 `nextCursor` 作为 `cursor` 传入。单行过长时，先按顺序拼接所有片段，再解析该行的 JSON。

## 代码阅读顺序

| 入口 | 跟读重点 |
| --- | --- |
| [数据库查询](../../../apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py) | 在 `_stream_result` 观察同一条只读 SQL 如何流式返回行与权限依据。先保留前缀，超过阈值后继续写入同一份原件。 |
| [文件与分页](../../../apps/agent/src/compass_agent/tools/result_store.py) | `Spool` 校验摘要并原子发布。观察 `preview` 如何给引用留出空间，再看 `page` 如何处理多字节字符和跨页长行。 |
| [运行索引](../../../apps/agent/src/compass_agent/runtime/result_index.py) | 原件在私有目录，索引复用加密的运行消息。读前按当前主体、会话、历史起点与来源重新授权，读后登记本轮依赖。 |
| [回读工具](../../../apps/agent/src/compass_agent/tools/builtin/read_tool_result/__init__.py) | 严格校验引用和定位参数。工具只读已登记的内容，不执行原 SQL。 |
| [调度](../../../apps/agent/src/compass_agent/tools/dispatcher.py)与[模型消息](../../../apps/agent/src/compass_agent/runtime/tool_bindings.py) | 跟踪同一 `tool_call_id`。看 MCP 如何先验证远端 Schema、再对成功结果生成回执，以及模型最终收到的载荷。 |
| [专项测试](../../../apps/agent/tests/test_tool_results.py) | 从 `test_ten_thousand_rows_next_turn_and_revocation` 开始。第一轮结束后重建存储对象，再验证下一轮读取、撤权、摘要不符及删除会话。 |
| [历史分组](../../../apps/agent/src/compass_agent/context_runtime/history.py) | 读取本会话重置点以来的授权原文。每个主路径工具批按实际发生位置保存一次，保证同样内容的不同轮不会误合并。 |
| [历史选择](../../../apps/agent/src/compass_agent/context_runtime/selection.py) | 活跃任务与最近三轮受保护。达到八轮或七成水位时触发。所有候选在同一背景中分批判定，未判断的组继续保留。 |
| [模型调用与预算](../../../apps/agent/src/compass_agent/context_runtime/optimization_calls.py) | 选择用 JEV，交接用当前主模型。两类调用分别记录物理尝试、上游 usage、耗时和预算。未知费用按预算上界记账。 |
| [剪枝和回填](../../../apps/agent/src/compass_agent/context_runtime/compaction.py) | 摘要仅覆盖已选择的闭合材料。按覆盖范围和内容摘要判断能否增量处理，最后按实际开销从最新轮向前连续回填。 |
| [装配](../../../apps/agent/src/compass_agent/context_runtime/optimizer.py)和[冻结](../../../apps/agent/src/compass_agent/context_runtime/model_step.py) | 跟踪预装配、事务外整理和提交前复测。重建工具前缀时清除旧 continuation，最新未消费批和用户追问仍完整保留。 |
| [上下文测试](../../../apps/agent/tests/test_context_optimization.py) | 从阈值测试开始，再看 21 轮分批、模型重放和两次连续交接。对照 `summary` 和 `tailGroupIds` 区分摘要覆盖与原文回填。 |

## 两张题卡

[课堂操作说明](../../../examples/showcases/lesson-24-context-selection/README.md)包含先看预览再跨轮查证、退款换题、修订金额和失效授权的操作。Web 沿用 PromptOps 发布后的普通问题预填，执行节点增加历史选择、压缩前后估算、摘要覆盖与回填信息。Home 提供第 24 课技术方案 HTML 和 Markdown 两种阅读格式。

## 复现与验证

在仓库根目录使用锁定依赖。Windows 终端采用 UTF-8。工作流运行器有独立的 npm 锁文件。若新建工作区尚未安装依赖，先执行 `uv sync --locked --all-packages`、`pnpm install --frozen-lockfile` 和 `npm ci --prefix apps/agent/workflow-runner`。

```powershell
$env:PYTHONUTF8 = "1"
uv run --locked pytest apps/agent/tests/test_tool_results.py apps/agent/tests/test_context_optimization.py -q
pnpm --dir apps/agent lint
pnpm --dir apps/agent typecheck
pnpm --dir apps/agent test
pnpm --dir apps/agent build
pnpm --dir apps/web lint
pnpm --dir apps/web typecheck
pnpm --dir apps/web test
pnpm --dir apps/web build
pnpm --dir apps/home lint
pnpm --dir apps/home typecheck
node apps/home/scripts/lesson-resources.mjs --lesson 24
node --test --test-name-pattern='lesson 24|course resources list|distribution preserves' apps/home/tests/lesson-resources.test.mjs
docker compose -f deploy/compose/compose.yaml --profile app config --quiet
```

- 专项用例覆盖小结果原样返回、跨轮回读、授权变更、长行和游标、截断、文件故障、清理、阶段准入及 MCP 原始结构校验。使用临时 SQLite 运行库，模拟零售游标和权限变化。新装配只从获准且入选的历史中获取引用，预览和引用不充当已核验的指标。
- 另在本机 PostgreSQL 的只读事务中，用两组 0 至 99 的 `VALUES` 交叉连接，按 `a.i * 100 + b.i + 1` 排序生成 10,000 行。真实游标返回前 5 行预览，当前 Run 回读第 8,001 行得到 `8001`。另用 `rpad` 生成一个包含 5,000 个中文字符的单元格，经 9 页拼接后逐字比对通过。未访问业务表。合成数据缺少持久授权依据，跨轮授权另由上述测试覆盖。
- 采用 Agent 包内命令，绕开该 checkpoint 在 Windows 下的根任务入口发现问题。为隔离的 Node 与 Python 子进程保留 Windows 必需的 `SystemRoot`，Python 显式使用 UTF-8。副本测试按平台核对终止退出码。
- Agent 包测试通过 552 项，其中本课工具专项 6 项、上下文专项 17 项。默认命令跳过 8 项 PromptOps PostgreSQL 测试，另有 10 条依赖库警告。
- 单独启动临时 PostgreSQL 17（含 pgvector）和 Redis 后，补跑上述 8 项 PromptOps 测试以及 3 项 Context Runtime 集成测试，全部通过。两项持久化用例初次运行时 Redis 未启用 AOF，触发就绪校验。按运行时要求使用 `appendonly yes`、`appendfsync always`、`maxmemory-policy noeviction` 后，这两项与[新增实例重启测试](../../../apps/agent/tests/test_durable_runtime_integration.py)均通过。重启前写入 13 轮，重启后主模型可用 13 轮，分类器只取 12 轮，重置后历史为空。临时容器已清理。
- 上下文用例覆盖 7 与 8 轮、精确水位前后、21 轮共享判定背景、超窗和缺失答案、超时扣账、重放、来源变化、整轮回填 0／3／4 轮、巨型单元分片、金额变更和连续多批工具交接。采用本地可控模型响应，金额用例从当前摘要请求提取材料，覆盖 314.80 元和 327.15 元两组输入。
- Web 静态检查、类型检查、169 项测试及构建通过。首次构建遇到 Next.js 依赖安全提示，原命令复跑通过，本次未升级依赖。Home 静态和类型检查通过，按本课生成双格式阅读资源，3 项定向测试通过。按项目 Feature 访问范围未执行会读取其他需求原文的 Home 全量资源构建。
- 用 Chromium 加载真实输入组件、构建后的样式与本课题卡文本，模拟会话和模型接口。在 1440 和 390 像素宽度上，分别用键盘预填两题，确认不自动发送，修改、清空并手动提交，核对普通 Chat 请求和横向边界。执行摘要回放另由 Web 测试验证。
- Compose 配置校验通过。用两个禁止联网的临时 Python 容器，以 UID 10001 先后挂载同一私有测试卷。第一个原子写入一万行，第二个校验 SHA-256 并读出第 8,001 行。测试后已移除临时卷。
- 静态检查与构建通过，已逐字节比对 wheel 内的 15 个代码和提示词文件，确认没有打入演示目录。PRD 和方案目录共 6 个文件与课程材料摘要一致。

## 实现取舍与待验项

- 预算沿用运行时按序列化 UTF-8 字节保守估算的方式。原文阈值 2,048，回执上限 512，读页上限 2,048。为控制单次练习的资源消耗，SQL 上限为 100,000 行，多探测一行判断完整性。原件上限为 32 MiB，超限或磁盘故障返回 `result_unavailable`，不生成不可用引用。
- 同一会话跨 Run 读取要求来源可重新授权。临时来源仅在原执行租约内使用。文件是私有目录内的原始数据，索引经过加密。多 Worker 要把 `COMPASS_TOOL_RESULT_DIR` 配置为同一私有共享卷。已运行的环境需在 PromptOps 发布当前随包资产后开启新会话验证。
- 未修改数据库结构或公开 DTO，未向用户环境发布提示词。业务验收仍需授权零售数据、实际 JEV 与主模型、真实用户界面和双 Worker 部署，核对真实 RLS 撤权、模型交接正确性、整任务用量及耗时、运行中接管和浏览器刷新回看。暂保留待验状态。
