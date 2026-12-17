# Agent 工具

正式静态工具统一登记在 [catalog.py](catalog.py)，每个工具目录导出 `SPEC: ToolSpec`。定义、参数、执行适配和专属校验集中在同一个目录。

## 工具声明与 PromptOps

后台在 `prompts/tools/<tool_name>.json` 展示完整工具声明，包括函数名称、描述、参数 Schema 和调用示例。参数名称、类型、必填项、约束及执行绑定以注册代码为权威来源；随包导入从 `ToolSpec.definition()` 生成参数结构。在线允许编辑工具描述、参数说明及符合 Schema 的示例，保存、导入和发布都会在服务端核对代码契约。模型使用发布版本中的描述与示例，授权、审批和实际执行继续使用同一注册对象。

新增工具使用 `prompt_assets.tool_text(name)` 读取描述，参数说明可用 `tool_text(name, parameter)`。参数结构在定义代码中维护，执行 `python -m compass_agent.promptops.sync --write-sources` 可重新导出源码 JSON 并预览数据库差异；从根目录执行时按资产升级说明注入根 `.env`。新声明的描述与示例合计最多 1200 字符，示例为 0–3 条，所有参数都有说明。冻结的旧代次沿用 2000 字符与 10 条示例上限。示例同时满足 Runtime 的 JSON 大小、深度与格式约束。

场景说明集中到 `prompts/support/routing/scenes.json`，阶段、技能、公共规则和前端示例按用途组成 JSON 资产。旧版本清单保留；旧文件名通过显式成员定位读取所属资产，不重新生成旧版本。数据同步入口与验收见 [资产粒度修订](../../../../../mai-specs/975-lesson-21-context-runtime-promptops/design/ASSET_MODEL_UPDATE.md)。

| 位置                                       | 职责                                                 |
| ------------------------------------------ | ---------------------------------------------------- |
| `builtin/<tool_name>/`                     | 通用工具，含查询、计划、Python、工作流与子 Agent     |
| `business/<tool_name>/`                    | 按工作区启用的正式业务工具，包含语义发现、查询与治理 |
| `catalog.py`、`catalog_contracts.py`       | 静态清单、能力组、可用条件与注册契约                 |
| `registry.py`、`dispatcher.py`、`batch.py` | 每轮冻结清单、统一执行与批次调度                     |
| `mcp/`、`sandbox/`、`artifacts.py`         | 用户远端工具、隔离执行后端与产物管理                 |

目录名与模型可见工具名完全一致。新增正式工具需导出 SPEC 并加入 catalog.TOOLS，预检、模型声明与实际注册共用条件；禁止在 Runtime 散落追加工具分支。按 Run 提供的授权绑定通过 tools_provider 注入 RegisteredTool，声明与执行使用同一对象。共享连接仓储位于 [data_connections](../data_connections/)，工具调用它提供的通用绑定。

## 经营语义工具

启用 Registry 的工作区按使用者权限装配 `search_semantics`、`get_metric_definition`、`resolve_semantics` 和 `query_metric`。查询使用 Run 固定的发布版本和私有参数引用。模型可按问题先查获准的明细。用户已指明指标或算法时直接使用；口径有歧义时可选择候选，或选择“都不合适”填写本次算法，继续原轮分析。缺少发布绑定只影响对应指标的正式查询。工具把可见定义、缺少的参数和失败原因返回模型，明细查询和交付各自校验权限。

语义检索的下一页游标绑定原 Run、发布清单和搜索条件。下钻使用已解析的子分组与父级筛选，从整体下钻可显式指定 `parent_group="total"`。对比使用同一指标、单位、分组、筛选及数据可见截止。对照期按用户要求显式传入。解析结果提供前一等长窗口供参考。

`discover_semantic_candidates`、`review_semantic_change` 和 `submit_semantic_change` 使用同一 Web 授权边界。主动建议使用 `trigger=suggest` 提交本轮查询回执、业务名称、口径、公式、单位、业务域和复用理由。模型先比较相关目录定义，服务按当前权限复核等价定义，每轮最多留存三个建议。用户勾选后才写入个人草稿。明确请求保存上一轮计算时使用 `requested`。修改已有指标时，向 `discover_semantic_candidates` 提供 `revise_metric` 和要修改的 `fields`。维护者在原会话核对逐字段差异，确认后写入同一资产的新草稿版本。预览和保存均复核维护权限及版本摘要。

## 资料检索

新 Run 默认装配文档工具，通过 `search_documents` 检索制度、历史产物和外部材料，通过 `read_document` 打开本轮已取得的段落及同版本相邻段。启用向量的资料包用现有 OpenAI Provider 的 text-embedding-3-small 生成查询向量，再与词法排名融合。可用 COMPASS_EMBEDDING_PROVIDER_ID 指定连接。搜索结果中的 retrievalMode 表示实际用到的 hybrid 或 lexical。搜索摘要与原文均登记来源。Web 在候选排名、取原文、继续执行和历史读取时按当前成员、工作区和发布方政策重新授权。来源包、时点与连接配置见 [Web 资料来源](../../../../../apps/web/README.md#第-23-课资料与回答引用)。

文档工具在首次调用时固定当前获准资料，无库或无索引文档返回空状态，空库跳过 Embedding。模型可继续选择其他工具。新 Run 的交付校验使用通用来源、取值、计算和同主模型审阅；零售包核验仅保留在旧协议恢复路径。

## 跨会话记忆

普通主对话在 `memoryWritePolicy=1` 时，根据本轮显式意图和冻结的 `required_tools` 提供 `memory_save` 或 `memory_forget`。技能建议和运行中激活均无法补开写入口。新写入保存在个人作用域，中期例外缺省有效期为 60 天。修订时向保存工具传入原条目的 `replaces_id`，遗忘使用条目 ID 或唯一精确匹配的关键词。显式保存与异步抽取由 Agent 计算 1024 维向量，凭据查询与网络调用共用 2 秒期限，失败时继续保存正文。

普通主对话在 `memoryReadPolicy=1` 时，工作步常驻两项只读工具，按需调用。核心声明超出单步预算时返回 `tool_catalog_limit`。`memory_search` 支持类型筛选和历史业务日期，查询向量默认等 250 毫秒，最多配置为 1,500 毫秒，优先为 Memory 读取预留时间。向量不可用或预算不足时由 Memory 以词法和标签召回。`memory_get` 返回当前身份可读的条目、来源摘录和可见一跳版本。结果以 XML 和按类型生成的使用提示交给模型。排名、分数和分段耗时保存在按调用去重的受限 ContextOps 加密快照，通过原 Run 与调用身份复核后读取。工具使用 `MEMORY_API_URL` 和 `COMPASS_MEMORY_INTERNAL_TOKEN`，每次 Memory HTTP 请求总时限 1.5 秒。

完整发布包含 `memory-application.md` 的提示词代次后，启用记忆的普通主对话在受理时校验同代资产并冻结 `memoryVersion=2` 和读写策略。子任务沿用父级授权与只读范围。定时运行和未绑定新策略的 v2 Run 沿用原场景路由与身份限制，旧主对话保留常驻写工具。v1 Run 沿用其 PromptOps 代次的三个声明、原关键词搜索和回执。

首次升级已有 PromptOps 发布库时，从根目录加载根环境，执行 `uv run --env-file .env --package compass-agent python -m compass_agent.promptops.sync` 预览，再加 `--apply` 发布。已开始的 Run 继续使用其冻结清单。

## 默认装配

Runtime 默认工具集为空。产品入口 compass_definition() 装配 todo、database、python、workflow 及经授权的定时任务工具：

- final_answer：新 Run 传入 `mode=plain|evidence` 与可选 `artifactFormat`，触发无工具的独立流式回答。混批先执行工作工具，再返回延期回执；交付前后复核来源，最终保存正文、引用与附件。工作阶段先核对完成度，单独调用成功即进入回答阶段；`completion=partial` 保留未完成状态。旧 Run 沿冻结协议处理候选和审阅。
- todo_write：模型登记和维护任务计划。
- database_query：模型只传 `sql`，通过 `information_schema` 探查获准表列，再按完整 `schema.table` 路由到唯一授权连接。多连接元信息按一次模型调用展示进度，每条连接独立复核权限并保存查询回执。列名错误返回授权候选，SAVEPOINT 保持事务可继续。结果同时返回 `resultId` / `sourceQueryId`。账号权限与 RLS 继续约束数据，MySQL 当前提供连接配置与探测。
- python_analysis：沙箱可用时执行通用分析代码；输入必须是当前 owner、租户和 Run 授权的数据引用。当前产物通道保留 PNG。同用户、租户与工作区复用一个 Sandbox，默认并行 2 个独立进程；每次调用的当前目录、`output_dir`、`chart_path` 独立，`shared_dir=/workspace/shared` 共享文件。图表写 `chart_path` 或相对 `chart.png`，共享同名文件由调用者协调。空闲 600 秒且无活动命令后回收容器和工作卷；已交付产物沿 ArtifactStore 保留。跨 Run 复用会复核全部输入来源权限，命令按独立 ID 取消和恢复。可变共享文件使代码/input 指纹不足以复用结果，因此 Python 调用不参与 Goal 结果去重。
- run_skill_script 接受已激活的 skill_name、清单中的 script_name、params_json 和本轮授权查询的 source_query_ids。固定脚本代次通过只读挂载提供给沙箱。构建回执返回 bundle_ref，校验通过后返回资产草稿和非阻断提示。普通 Chat 仅手选该 Skill 时，校验脚本可用清单的 `completion_message` 声明交付正文，宿主在该次单工具调用落库并复核授权后结束会话本轮。多步任务可传 `params_json.continue_after_save=true` 继续工作。原始行、查询绑定和工作区规范保存在服务端。本工具默认输入上限 2 MiB、输出上限 1 MiB。
- create_workflow：用本次参数试跑模型生成的编排，成功后提出保存邀请。脚本入口支持异步函数体及 `async function (args) { … }` 包装，编译失败返回 `invalid_workflow_script`。
- goal：propose 经本人审批创建或修订会话目标；record 写入进度账本，complete 执行完成核验，block 停止自动推进并说明所需决定。仅主任务、受控自主模式和调度消费者可用。
- sub_agent：接收 tasks 委派契约（最多 4 项、并行 2 项），也兼容 prompt。每项使用独立进程与 3–8 步预算，按父任务工具、连接和输入范围运行；report_to_parent 以 summary、evidenceIds、gaps、status 回传并按 childRunId 单次持久交付；旧协议保留 progress/final。新答案协议按注册元数据继承当前可见只读能力；变更、固定审批、递归编排和完成能力留给父级，动态确认事项交回父级。父子共享预算，子级只返回内部结果与证据，父级统一交付。旧 Run 保留原数据库委派边界。
- schedule_read 读取当前工作区内本人计划和触发历史。schedule_write 生成一次所有者确认，摘要包含计划变更和按计划时区显示的预计触发时间，分析内容保留 Markdown 换行。工具使用已批准的计划版本、Run 租约与持久 Action 同事务完成更新和 Checkpoint。定时 Run 只装配读取工具。
- 个人工作流：按用户及工作区冻结启用的动态资产，按本轮选择挂载，执行时再次复验。自动化场景无显式选择时最多回退装载四项。
- 用户配置的 MCP：新 Run 仅探测显式选择的本人连接，恢复按冻结绑定还原。未选连接跳过联网；沿用统一授权、预算、审批、取消和恢复机制。

数据库注册由 data_connections.tools.provider() 按可信运行上下文加载连接，使用 database_query 自己的声明和工厂。查询结果在工具适配内登记 AuthorizedInput，供 Python 使用；Runtime 不解析业务字段。

子 Agent 的 Token 与费用按每次调用从父 Run 共用余额预留，并发调用合计受同一上限约束；步数与工具次数仍各自分配。预算拒绝会结束对应模型节点，回执保留停止原因供恢复使用；旧预算拒绝回执也恢复为相同的子任务失败交付。检查点一致性错误由调度器停入待处理状态，避免重复回放。

## 教学扩展

临时工具和 Skill 放在 [examples/showcases](../../../../../examples/showcases/README.md)，由独立入口显式装配。案例优先提供普通问题、样本和检查点。产品 Runtime、Harness、公开 Run 请求和默认清单不加入课程 case ID、日期分支或固定调用序列。旧零售工具与固定周报实现已退出生产；既有工作流资产保留查看、改名、启停和导出。

## 验证

从仓库根运行 pnpm lint -F agent、pnpm typecheck -F agent、pnpm test -F agent 和 pnpm build -F agent。test_tool_catalog.py 检查目录和注册一致性；test_showcase_isolation.py 检查默认清单、请求边界和实际构建的 wheel；test_generic_database_integration.py 使用独立 PostgreSQL、真实 Sandbox 和 Redis 验证查询、授权输入及审批恢复。

## 通用结果与交付接入

工具结果直接返回模型的默认预算为 20,000 token，由 [result_store.py](result_store.py) 的 `INLINE_TOKENS` 统一定义；`database_query` 的内联结果和 `read_tool_result` 的默认分页共用该预算。当前使用 UTF-8 字节数保守估算 token。超过预算时保存完整原件并返回引用和预览，后续按需分页读取；原件回执的预览预算为 512。`originalComplete` / `truncated` 描述原件完整性，`previewTruncated` 描述预览；原件回执与授权分页均登记为最终回答材料，分页保留原件总行数。

ToolSpec / RegisteredTool 的 evidence_adapter 负责把已授权回执适配为可引用来源；completion 标记受信完成能力，public_projection 控制公开过程详情。无适配器的工具仍可正常执行。after_tool_batch 登记结果，协议 3 的 Answer Prompt 使用排序且有界的来源预览；协议 2 沿用 before_delivery 与 verify。原有权限、审批、预算、取消与恢复继续复用。授权注册池上限为 128，单步声明上限为 32 项 / 64 KiB，手选扩展的实际工具总数上限为 12。

## 大结果与渐进读取

`read_tool_result` 是通用只读工具，按不透明 ref、零起始 offset / limit 或 nextCursor 读取既有结果。工具原文先通过生产者的输出校验，再保存私有原件；公开回执保留状态、实际规模、完整性、有限样本及引用。大单行、宽字段与长文本使用片段游标，页大小保持有界。

具有来源授权信息的生产者在 `ExecutionReceipt.source_deps` 声明本次操作的依赖；数据库使用查询或元信息 witness。未声明的通用结果包含当前 Run / epoch 的 transient 依赖。授权依赖与原件 manifest 经 Journal 接受后才能回读，恢复时复核内容摘要；原件故障不重复执行已接受的外部动作。

## 第 27 课装配与恢复

Agent Worker 启动时一起加载工具目录、治理契约和装配逻辑。变更这些模块后需重启所有 Agent Worker。旧治理对象缺少 `requires_explicit_intent` 时沿用原有加载策略。显式标记该字段的工具仍须通过本轮意图检查。

`ToolSpec` 分离模型声明、Runtime 适配与 `ToolGovernance`。`assembler.py` 先做权限交集，再按 `always_on`、`user_selected`、`scene_routed` 合流。底座工具常驻；深度分析补充 Todo、Python 与子任务；长任务、工作流、语义治理与个人扩展按选择和场景启用。治理能力要求 `semantic_maintainer`，子任务仅继承只读且无审批的父级可见工具，定时 Run 剔除 `schedule_write`。子任务保留可选 `maxSteps`（3–8）供模型按调查与汇报所需步骤分配，仍受父级总预算约束。工作流子任务参数错误返回具体字段和修正方式。缺少指标执行绑定时返回使用获准明细即时计算的指引，权限拒绝维持原行为。

`RunConstraints.toolSelection` 持久保存并由 Goal 后续轮次继承。意图识别独立输出所需静态工具，装配仍受权限、角色与声明预算约束；工作入口冻结该需求以及计划、目标及草稿标志；工作步骤保持工具序列不变，预算收口只保留 `final_answer`，回答阶段清空工具。阶段转换决定随 Run 保存，换 Worker 后沿原决定恢复。旧 Run 从冻结声明恢复并继续原输入和答案协议。上下文编译改变已封存的消息前缀时，先核对原输入仍匹配续接摘要，再移除续接令牌、使用安全处理后的完整历史；原输入不匹配时仍由模型协议拒绝。

SQL 预检拒绝通过 `ActionableToolRejected` 返回 `invalid_parameters / fix_arguments`，保留 `not_started` 状态，不进入资源状态未知的回收流程。外部后端的明确准入拒绝也先形成同类回执，再进入 Journal 接受与重放，避免已知拒绝占住 Worker。

沙箱派发前将本次命令 ID 或独占分配 ID 绑定到对应工具尝试。清理回执晚到时，调度器只核对同一 Run 的执行记录。共享容器按命令确认退出，保留其他任务的命令。资源停止后，结果仍不确定的操作保留在[隔离任务](../../../../../docs/lesson-20-production-runtime.md#回收阻塞任务)中，禁止自动重放。

同步输入适配统一在线程中执行，保留当前执行上下文；适配内的来源复核和事务完成后才进入工具准入，取消时等待读取收尾。模型直调和工作流子任务使用相同边界。用户已确认的指标含义随每轮固定 Registry 上下文进入模型输入，原始问题保持不变，避免历史优化覆盖新确认。确认摘要变化时重建一次模型上下文；回执保存摘要，后续步骤及跨 Worker 恢复可继续原生续接。

`ActionableToolError` 返回 `code/category/field/candidates/nextAction`，限制在 4 KiB。诊断集与真实模型 runner 放在 `tests/tool_eval/`；运行说明见其 README。`test_lesson27_integration.py` 纳入 `pnpm test:integration -F agent`，覆盖真实 PostgreSQL、流式、恢复、旧契约和确认流程。
