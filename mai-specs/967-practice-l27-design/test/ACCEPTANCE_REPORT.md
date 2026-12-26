# 967 业务验收记录

[简报](../BRIEF.md) · [PRD](../spec/PRD.md) · [测试计划](TEST_PLAN.md) · [实现](../IMPLEMENTATION.md) · [评测](TOOL_EVAL.md) · [评审](../review/code_review.md)

2026-12-26 在个人 `practice/L27` 验证，起点为 `practice/L26@3286004`。按 PRD 的 12 条 AC 判定。验收使用本机 PostgreSQL、Redis、隔离沙箱、合成数据和受控模型请求。浏览器使用真实页面、测试登录及受控 API 回执，Agent 通过独立集成测试核对实际持久化。未将两段测试计为一次线上端到端运行。

## 逐项结论

| 用例 | 判定 | 观察与依据 |
| --- | --- | --- |
| TC-01 / AC-01 | 通过 | [契约测试](../../../apps/agent/tests/test_l27_assembly.py)逐一检查 20 项工具的参数描述、治理和禁止结构。主目录 19 项紧凑 JSON 共 14,985 B。允许 0 至 3 个示例，第四个被拒。另启用 [PostgreSQL 发布测试](../../../apps/agent/tests/test_prompt_assets_postgres.py)，核对历史升级、描述与示例发布、改名、篡改类型与必填项、非法示例等 8 个用例。独立探针确认描述 1,201 字符时返回 `tool_contract_readonly`。 |
| TC-02 / AC-02 | 通过 | [语义治理](../../../apps/agent/tests/test_semantic_governance.py)与[同题回放](TOOL_EVAL.json)覆盖指标引用、同环比、预注入后直接取数。两条真实只读连接按授权列合并元数据，业务查询分别得到 1050 和 73，结果 ID 与来源 ID 一致。无权表与不存在表统一拒绝。另用两个不同连接 ID 指向同一授权表，要求用户澄清。委派仅允许其中一个连接时返回 73，仅允许无权连接时拒绝。 |
| TC-03 / AC-03 | 通过 | [真实查询](../../../apps/agent/tests/test_l27_acceptance_integration.py)中 `unts` 触发列错误，仅返回授权候选 `units`，按候选重试得到 73。未泄露成本列、私有表、连接串或堆栈。单条错误不超过 4 KiB，候选最多 8 项。16 KiB 代码和 128 KiB 结果分别提示精简、聚合。B、C 组可修复样本均 5/5 成功。 |
| TC-04 / AC-04 | 通过 | 全权限静态目录的 SC-01 为 11 项、7,938 B，SC-03 为 14 项、10,125 B。场景、活动标志、手选交集与重复消除均有断言。实跑审批前的模型请求含编排、已选工作流及定时写入。 |
| TC-05 / AC-05 | 通过 | 19 个静态工具、10 个工作流和 20 个已发现的模拟 MCP 工具经真实 Registry、Journal 和 PostgreSQL 冻结。重载前后 49 个绑定相同，快查装载 11 个，38 个保留。50 项池重复 500 次组装，实测 P95 为 0.903 ms，并行验证时另一次为 1.516 ms。覆盖 128 注册边界及每步 32 项、64 KiB 限制。连接占 11 个槽位时再选 1 个工作流，页面阻止第 13 个扩展。 |
| TC-06 / AC-06 | 通过 | 非维护者伪造治理组、未授权连接 ID 不会引入可见名称，直接调用未暴露工具被拒。子任务排除写入、编排和最终交付，保留只读结果回读和上报。定时运行剔除 `schedule_write`。子任务跨进程接管分别在父进程退出前后复验，已交付证据不重复入账。 |
| TC-07 / AC-07 | 通过 | SC-03 计划、SQL、独立收口三次实际工作请求按序列化字节比较完全一致。50 项池改变注册顺序三次得到相同摘要 `1142b2cb9d75065f80684c6852b0c2c884b0208cd0b53f548a2e435f671c8289`。识别、核查、回答阶段无工具，预算收口只留 `final_answer`。另用真实沙箱验证 SQL 结果交给 Python。这里验证输入稳定性，不推断供应商缓存命中率。 |
| TC-08 / AC-08 | 通过 | 真实取数后发起计划审批。新进程从 PostgreSQL 恢复，工具声明字节、选择、绑定及元数据来源与暂停前相符，计划仅创建一次。旧阶段矩阵显式使用协议 2，覆盖 80 个样本。旧代次发布、传入旧参数、绑定变化阻断和撤权分别回归。跨进程验收主样本使用协议 3，未导入历史生产快照。 |
| TC-09 / AC-09 | 通过 | 每日、每周与五段 Cron 均经适配验证。周报实跑继承 Asia/Tokyo 和当前模型，审批前无计划，批准后版本为 1。省略语义送审键时宿主生成稳定键。同批收口延期、两段真实 Redis 增量、收口前撤权、无表格附件提示、带空白的原文及角标区间均通过。旧新标记、Markdown、CSV、看板分别验证。SC-33/37/39 与无工具模型各一次流式调用完成。 |
| TC-10 / AC-10 | 通过 | [浏览器套件](../../../apps/web/tests/e2e/tool-assembly.spec.ts)覆盖 1280、390 两种宽度，各 4 项。验证键盘、鼠标、上限、移除、提交内容、只读成员、空态、焦点、溢出、历史与零工具节点、权限计数、治理只读。保留[桌面选择器](evidence/chat-tools-1280.png)与[窄屏徽标](evidence/chat-badges-390.png)。另跑已有 PromptOps 滚动和预览布局 2 项。 |
| TC-11 / AC-11 | 通过 | 见下文命令结果。[生产隔离](../../../apps/agent/tests/test_showcase_isolation.py)与工具目录通过。检查本次构建的 `apps/agent/dist/compass_agent-0.1.0-py3-none-any.whl` 共 327 项，含组装器、交付工具与两种回答模板，无 tests、tool_eval、examples/showcases。 |
| TC-12 / AC-12 | 通过 | 同一 [28 道题](../../../apps/agent/tests/tool_eval/dataset.json)执行 A/B/C 共 84 次。[报告](TOOL_EVAL.md)与[逐题回执](TOOL_EVAL.json)给出六项主指标与四项护栏。B 相对 A 参数合法率提高 2.80 个百分点，冗余率从 25% 降到 0，自愈从 0/7 到 5/5。C 完成 28/28，非请求写尝试为 0，常规查数声明占比 39.88%，低于 A 的 74.23% 和 B 的 55.59%。 |

## 评测解释

B 组首轮成功率 71.43%，比 A 低 3.57 个百分点。A 有三题先做成功但多余的探查，主要调用的错误后移。按首个非冗余调用计算，A、B、C 分别为 64.29%、71.43%、82.14%。原计数完整保留。空参诱导对照下 B 的参数合法率也略低于 A，故提升结论限于报告中指定的固定样本。

诊断使用确定性客户端，Token 采用字节估算。耗时是本机回放耗时，模型费用为零，无远端流式首字样本。该结果可验证契约、装载与回执机制，不能推算真实线上模型的选择率、延迟或节省金额。MCP 批量容量使用模拟发现结果，未访问真实个人连接。

## 运行与复验

验证环境为 Windows、Python 3.13.16、pytest 9.1.1、Chromium。仓库根目录执行，下表分组存在重叠，不相加。代码和测试文件经过独立工作树校验，与暂存区的 Git 树 `e05f3478904999ff7a70394366272e9551d05963` 一致。该快照不含后补的验收、评审与状态文档。个人工作区未提交的 L26 学习笔记保持原状。

| 入口 | 实际结果 |
| --- | --- |
| `pnpm check` | 退出 0，16/16 任务成功。格式、Lint、类型、工作区边界及 `pnpm contracts:check` 通过。Agent 584 项，Web 176 项，Home 36 项，数据包 36 项，Memory 1 项通过。工具脚本 59 项通过。 |
| `pnpm build` | 退出 0，6/6 任务成功。构建后移除 Next 自动改写的本地类型路径差异。 |
| `pnpm --dir apps/agent test:integration -v -rs --tb=short` | 隔离数据库先 provision、migrate 到 0020。167 项通过、3 项按开关跳过，耗时 953.47 秒。本次收集含 7 项 L27 集成。下行另跑最终版，覆盖新增的容量与附件边界。 |
| `uv run --locked pytest apps/agent/tests/test_l27_acceptance_integration.py -q --tb=short` | 最终 9/9 通过，51.12 秒。测试数据使用隔离连接，真实审批在新 Python 进程中恢复。 |
| `uv run --locked pytest apps/agent/tests/test_l27_assembly.py apps/agent/tests/test_tool_run.py -qs --tb=short` | 12/12 通过。查询替身按真实详细错误参数更新，保留全量查询来源、并发开始顺序与模型结果顺序断言。 |
| `COMPASS_PROMPTOPS_POSTGRES_TEST=true` 单独运行发布、工具组装、目录、生产隔离与语义治理 | 69/69 通过，包含默认单测跳过的 8 项 PostgreSQL 验证。额外同名表、超长描述探针 2/2 通过。 |
| 隔离 Docker 故障环境和本地 Ollama | 默认集成按开关跳过的 3 项另行执行通过。控制服务重启与 NAS 断连 2/2，本地模型目标 3 轮共 1,008 tokens、模型调用耗时 16.45 秒，未产生供应商费用。故障实验专用容器与卷已移除。 |
| Playwright，`tool-assembly.spec.ts` 和 `promptops-layout.spec.ts` | 使用独立 Web 测试库与本地 Next 服务，分别 8/8、2/2 通过。实际页面验证使用鼠标、键盘和可视区域命中检查。 |
| `uv run --locked python -m apps.agent.tests.tool_eval.runner --group all --output mai-specs/967-practice-l27-design/test` | 退出 0，三组各 28 题，生成同版本 JSON 与 Markdown。 |

## 问题处理和剩余边界

- 既有隔离库指向开发中途的策略版本，触发 `context_policy_unavailable`。在新隔离库按当前包初始化后路由和主调用通过，保留不兼容策略拒绝逻辑。子任务接管与查询测试替身同步新接口后原回归通过。
- 共享发布租约、直答路由、交付前撤权、附件降级、窄屏遮挡的修复及证据见[代码评审](../review/code_review.md)。仓库检查曾指出测试目录可能为空，增加显式非空断言后再比较目录顺序，类型与运行验证均通过。
- 基线未提供 `scripts/format-hook.test.mjs` 需要的四个 Hook 入口，脚本按自身条件跳过 13 个可选用例。未修改跳过逻辑。Pydantic 类型注解及 SQLAlchemy 弃用警告未导致失败。Next 开发服务器提示现有版本有安全更新，未在本课变更框架版本。
