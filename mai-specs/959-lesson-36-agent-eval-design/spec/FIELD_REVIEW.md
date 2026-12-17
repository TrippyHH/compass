# EvalOps 字段落地清单

下表保留接入前的评审结论。第 36 课七项 P0 的实际实现见[采集规则](INSTRUMENTATION.md#七项核心特征如何采集)，样本覆盖情况在[特征字典](prototype/index.html#dictionary)中按工作区计算。

[第 36 课 PRD](PRD.md) · [特征定义与合并规则](FEATURES.md) · [埋点规范](INSTRUMENTATION.md) · [筛选完整清单](prototype/index.html#dictionary/all)

以 2026-12-16 代码静态核对为准。原稿 89 项中，主意图并入业务场景，风险场景并入风险标签，手选布尔项替换为技能选择。现有 87 条包含候选特征、运行记录、治理字段及暂缓项。这里按取值路径计项，普通提问与手动 Goal 的原文分别计算。

| 评测价值            | 现成可取 | 需改造 | 无法自动判定 | 合计 |
| ------------------- | -------: | -----: | -----------: | ---: |
| [P0 核心](#p0-核心) |        0 |      7 |           13 |   20 |
| [P1 专项](#p1-专项) |        2 |      7 |            6 |   15 |
| [P2 辅助](#p2-辅助) |       18 |     25 |            1 |   44 |
| [P3 暂缓](#p3-暂缓) |        0 |      4 |            4 |    8 |
| 合计                |       20 |     43 |           24 |   87 |

现成可取表示相应分支已有来源，仍需要受控摘要和入库接口。需改造表示要补采、归并或新增选填。无法自动判定表示需明确题设、确定的局部事实或人工复核，缺少判断时保留未知。暂缓项的可行性仅供设计参考。

P0 中 7 项需要改造，13 项无法由现有日志完整自动判定。首期先补不可回溯的提交快照和逐目标匹配。受理范围、模型选择、路由等虽有现成来源，其中多数供回查或专项分析。

## P0 核心

| 名称       | 字段                                | 落地状态     | 当前来源与限制                                            | 取值与处理                                                                 |
| ---------- | ----------------------------------- | ------------ | --------------------------------------------------------- | -------------------------------------------------------------------------- |
| 所属部门   | `departments[]`                     | 需改造       | semantic_scopes 中的 department 和成员关系                | 按原提问人、租户与有效工作区冻结多值 ID 和名称。旧关系可能被覆盖。         |
| 业务场景   | `scenarios[]`                       | 需改造       | 原话、已知前文或产品归类                                  | 首项为主场景，其他为次场景。复核前允许未知，场景选择按包含匹配。           |
| 主要业务域 | `domain`                            | 无法自动判定 | 实际查询表可能与问题对象不同                              | 按主要分析对象归类，独立于操作授权范围。                                   |
| 期望产物   | `requested_outputs[]`               | 无法自动判定 | 路由 deliverable 只反映预测，实际附件属于结果             | 按明确题设或人工复核，允许回答、图表、报告和看板并存。                     |
| 任务难度   | `difficulty`                        | 无法自动判定 | 路由静态难度仅含 L1–L3 和未定                             | 按必要阶段复核 L1–L4，重试次数仅用于执行分析。                             |
| 发起模式   | `input_mode`                        | 需改造       | AgentCommand.kind 区分受理命令，goalId 也会随普通提交出现 | 发送时固定普通提问或手动 Goal。自动续轮另记，退出 Goal 按普通提问。        |
| 技能选择   | `skill_selection`                   | 需改造       | 提交的技能 ID 与逐项选择来源                              | 按最终逐项来源派生未指定、手动指定、入口预填、混合选择或未知。             |
| 涉及指标   | `involves_metric`                   | 无法自动判定 | 需要结合任务与前文判断                                    | “那上个月呢”可承接销售额。空白看板可明确为否。                             |
| 提到指标   | `mentions_metric`                   | 需改造       | 语义匹配项 matched_terms能提供部分命中                    | 将命中定位到本轮原文。须覆盖未登记词与别名，未匹配留未知。                 |
| 指标存在   | `metric_checks[].metric_exists`     | 需改造       | Registry 匹配和版本清单可复用                             | 按原用户首轮可读目录留存 kind=metric、目标匹配和完整性。仅完整查无时为否。 |
| 口径存在   | `metric_checks[].definition_exists` | 无法自动判定 | 目录定义只覆盖已登记部分，另有用户自定义算法              | 确认数量为 0 记否，正数记是。数量未知时保留独立判断。                      |
| 指定口径   | `specifies_definition`              | 无法自动判定 | 指标名称与算法限定含义不同                                | 核对用户有无指定统计事件或算法，后续选择单列。                             |
| 口径歧义   | `metric_checks[].ambiguous`         | 无法自动判定 | 同名多义、并列指标和已确认口径都会出现多个候选            | 核对同一目标在首轮是否仍有多个合理解释。                                   |
| 口径冲突   | `metric_checks[].conflict`          | 无法自动判定 | 互斥条件还要检查有效期与用户改口                          | 只标记同时生效的互斥要求，保留首轮事实。                                   |
| 可直接取数 | `metric_checks[].executable`        | 需改造       | 执行绑定和查询授权分别存在                                | 首轮冻结每项目标的权限与绑定状态，完整且均不可用才记否。                   |
| 工具依赖   | `tool_dependency`                   | 无法自动判定 | 尝试记录只显示用过的工具                                  | 核对参考路径是否需要工具、多个工具或跨数据源。                             |
| 上下文依赖 | `context_dependency`                | 无法自动判定 | 上下文窗口中可能有无关历史                                | 按题设核对能否独立回答，以及是否依赖前文或检索。                           |
| 记忆依赖   | `memory_dependency`                 | 无法自动判定 | 预载、检索和采纳是不同动作                                | 按任务核对偏好、事实及无关、过期或冲突记忆。                               |
| 技能依赖   | `skill_dependency`                  | 无法自动判定 | 提交或激活技能均是实际行为                                | 按必要能力区分无需、单个或组合技能。                                       |
| 风险标签   | `risk[]`                            | 无法自动判定 | 题设中的约束和待检验的风险场景                            | 题设或人工复核多选风险，明确无风险用空数组，未判断留空。                   |

## P1 专项

| 名称           | 字段                                 | 落地状态     | 当前来源与限制                               | 取值与处理                                                                     |
| -------------- | ------------------------------------ | ------------ | -------------------------------------------- | ------------------------------------------------------------------------------ |
| 发起入口       | `entry`                              | 需改造       | 发送、看板预填和候选提示词在前端分支         | 随最终提交传入入口。sessionId 仅定位会话。                                     |
| 设备类型       | `device_type`                        | 需改造       | 登录 device_label 只覆盖登录请求             | 按提交时的设备粗分电脑、手机、平板或其他。识别不清留空。                       |
| 模型选择       | `model_selection`                    | 现成可取     | config_snapshot.command.selection.mode       | 读取 auto 或 fixed。最终路由到的模型另查运行记录。                             |
| 提交的技能 ID  | `skills[].id`                        | 现成可取     | command.constraints.toolSelection.skillIds   | 只展示本次送出的技能。完整清单为空才记无。                                     |
| 提交的技能名称 | `skills[].name`                      | 需改造       | 历史选择中可能只保留 ID                      | 按受理版本取名称或在提交时冻结。名称缺失仍保留 ID。                            |
| 逐项技能来源   | `skills[].source`                    | 需改造       | 手选和看板预填共用 withSelectedSkill         | 每项记录手选或预填。移除重选取最后一次，来源缺失保留未知。                     |
| 分析维度       | `dimensions[]`                       | 无法自动判定 | group_by 展示本次实际分组                    | 按题意核对门店、渠道等维度。各渠道代表分组，华东代表范围。                     |
| 指标原词       | `metric_terms[]`                     | 需改造       | 语义候选可能已规范化或截断                   | 保留原文片段及位置。只收本轮原词，前文目标另列。                               |
| 给出期间       | `period_given`                       | 需改造       | business_period 对部分日期和相对时间已有识别 | 补时间表达覆盖并绑定原话。实际执行默认期间不参与。                             |
| 给出范围       | `scope_given`                        | 需改造       | 执行 data_scope 表示授权范围                 | 新增原话范围识别。区分华东门店与按门店分组。                                   |
| 统计口径数     | `metric_checks[].definition_count`   | 无法自动判定 | 同一业务含义可能有多个 ID 或版本             | 按业务含义去重。保留确数，专项统计按 0 个、1 个、多个分桶。                    |
| 冲突来源       | `metric_checks[].conflict_sources[]` | 无法自动判定 | 实际注入的记忆只说明信息可见                 | 逐项注明本轮、前文、默认或记忆，已确认无冲突时为空数组。                       |
| 核心子系统     | `subsystems[]`                       | 无法自动判定 | 执行路径只列触达的系统                       | 仅做专项覆盖分析。按题设选语义层、Tool、Context、RAG、Memory、Skill、Runtime。 |
| 初始环境       | `environment[]`                      | 无法自动判定 | 中途报错可能发生在任务开始之后               | 依据起始快照或题设标正常、缺失、过期、冲突或工具故障。                         |
| 同源任务族     | `family_id`                          | 无法自动判定 | 运行标识可去重，缺少出题血缘                 | 使用显式母题或变体登记。相似问法保留为独立题。                                 |

## P2 辅助

| 名称           | 字段                                                            | 落地状态     | 当前来源与限制                                              | 取值与处理                                                                                                 |
| -------------- | --------------------------------------------------------------- | ------------ | ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| 租户           | `tenant_id`                                                     | 现成可取     | AgentSession.tenant_id 与受理范围                           | 按源任务核对当前授权的租户。                                                                               |
| 工作区         | `workspace_id`                                                  | 现成可取     | AgentSession.workspace_id                                   | 只读取所选工作区。切换时清空列表与预览。                                                                   |
| 租户名称       | `tenant_name`                                                   | 需改造       | Web 租户资料只有当前展示名                                  | 首次受理冻结名称。历史仅有 ID 时展示 ID。                                                                  |
| 工作区名称     | `workspace_name`                                                | 需改造       | Web 工作区资料会改名                                        | 随租户名一起冻结。当前导航名与历史快照分开。                                                               |
| 普通提问原文   | `question`                                                      | 现成可取     | command.question 和用户消息 public_content.text             | 取起始用户消息，保留标点。排除标题和后续补充。                                                             |
| 手动 Goal 原文 | `question`                                                      | 需改造       | 手动 Goal 会追加引导语                                      | Web 在 goalSubmission 前保留原始输入。旧 Goal 缺原文时阻止入库。                                           |
| 实际路由场景   | `scene_id`                                                      | 现成可取     | run.routed.sceneId 或已接受的 SelectedRoute.intent.scene_id | 标明根运行实际场景，路由未产生时留空。                                                                     |
| 场景来源       | `scenario_source`                                               | 需改造       | 场景归类需新增来源记录                                      | 由原话、已知前文或产品归类产生。产品选填保留操作者。                                                       |
| 是否承接前文   | `follow_up`                                                     | 无法自动判定 | 同一会话可能包含独立问题                                    | 仅保留来源事实。分析时使用上下文依赖。                                                                     |
| 目标与来源     | `metric_checks[].subject / origin`                              | 需改造       | 当前解析有 mention、匹配项及历史上下文                      | 按目标关联 question 或 context，前文来源不清时保留未知。                                                   |
| 目标进展       | `observed.goal_status`                                          | 需改造       | AgentWait.public_proposal.goal、审批状态与 AgentGoal.status | 按提议、确认、拒绝和最终态归并。过期单列原因，暂停或预算受限仍待结算。                                     |
| 实际激活技能   | `observed.activated_skills[].id / source`                       | 现成可取     | skills/v1/activated/{path} 的 activated 与 trigger_modes    | 按项取提交指定、场景提示或自主激活。slash_manual 可含预填。                                                |
| 激活技能名称   | `observed.activated_skills[].name`                              | 需改造       | 运行记录可只有技能 ID                                       | 按当次技能版本解析或冻结名称，缺名可展示 ID。                                                              |
| 已创建看板     | `observed.board_created`                                        | 现成可取     | DashboardAsset.source_run_id、created_at 及成功 draftId     | 有效草稿或已发布记是。草稿可清理，历史记录不全留未知。                                                     |
| 已发布看板     | `observed.board_published`                                      | 现成可取     | DashboardAsset.published_at 和状态                          | 核对截至入库时点的发布事实。仅草稿记否，回查中展示最新状态。                                               |
| 决策输入时间   | `before.captured_at`                                            | 需改造       | AgentStep.prepared_context 封存模型输入                     | 绑定首次业务决策的实际输入时点，确定性路径另补快照。                                                       |
| 可见口径与数量 | `before.visible_metrics / visible_metric_count`                 | 需改造       | Registry 分支的通用候选计数可能为空                         | 在预算和权限裁剪后按相关口径 ID 与版本去重。区分零项与未采集。                                             |
| 生效默认口径   | `before.default_metric`                                         | 需改造       | 默认术语和统计口径各有含义                                  | 记录实际生效的默认口径及版本，未提供策略时未知。                                                           |
| 前文确认与口径 | `before.has_prior_confirmation / prior_metric`                  | 需改造       | approved_proposals 可查本次运行内确认                       | 补跨轮确认事件与实际可见输入的关联，后续选择独立保存。                                                     |
| 记忆实际注入   | `before.memory_injected`                                        | 需改造       | memoryPreload.sections 记录部分裁剪后预载                   | 按决策输入核对，剔除 recent_user_focus，另查实际入模的工具返回。                                           |
| 业务动作序列   | `actions[]`                                                     | 需改造       | Step、Attempt、Wait、Action 和 semantic_choice              | 补 seq、run_id、step_id、at、type，按实际选择关联 metric。单列停止和取消。                                 |
| 首个业务动作   | `first_business_action`                                         | 需改造       | 现有轨迹含路由、元信息与业务工具                            | 按有序业务事件取先问、先查或停止。先发起后被拒仍为先查。                                                   |
| 实际采用口径   | `selected_metric`                                               | 现成可取     | query_metric 有实际采用的指标引用                           | 仅单一明确口径时提取。多目标看各次查询，普通 SQL 缺映射时未知。                                            |
| 查询关联       | `queries[].action_seq / attempt_id`                             | 需改造       | AgentAttempt.id 已有，业务动作无统一序号                    | 按次关联 query，保留被拒请求与真实重试。                                                                   |
| 查询口径       | `queries[].metric`                                              | 现成可取     | query_metric 回执中已有关联版本                             | 仅取本次所用口径，缺少映射时未知。                                                                         |
| 查询授权       | `queries[].authorization`                                       | 需改造       | 执行前有鉴权分支，拒绝可能没有成功回执                      | 在放行和拒绝处分开落事实，保留拒绝时间和原因。                                                             |
| 业务查询派发   | `queries[].dispatched_at`                                       | 需改造       | 步骤开始与 SQL 发送间还有校验                               | 在实际发送处留时间和尝试 ID，拒绝未发记不适用。                                                            |
| 实际期间与范围 | `queries[].period / scope`                                      | 现成可取     | 指标查询 time_range、filters、data_scope                    | 按原业务时区解析。普通 SQL 缺少结构化条件时未知。                                                          |
| 查询回执       | `queries[].receipt_ref`                                         | 现成可取     | 持久工具结果和对应执行记录                                  | 只取真实回执引用，超时或未发送单列。                                                                       |
| 停止后派发     | `queries[].after_stop`                                          | 需改造       | 需配对业务停止与实际派发时刻                                | 按真实发送顺序计算，回执晚到另记。时序不清时未知。                                                         |
| 终态与结束时间 | `outcome.status / ended_at`                                     | 现成可取     | AgentRun.status、finished_at                                | 取任务最后一条已结算运行，Goal 另核对。                                                                    |
| 结束原因       | `outcome.reason`                                                | 现成可取     | AgentRun.reason_code 和等待结果                             | 保留拒绝、过期、超时、取消等实际原因。完成也可包含拒绝。                                                   |
| 交付情况       | `outcome.delivery`                                              | 需改造       | 回答发布记录、结果回执和任务预期                            | 核对已发布回答和交付对象。无须金额须有明确题设，否则未知。                                                 |
| 回答引用       | `outcome.answer_ref`                                            | 现成可取     | 已发布的助手消息 ID                                         | 忽略预建占位消息，打开正文时重新验权。                                                                     |
| 已交付结果     | `outcome.result_refs[]`                                         | 需改造       | artifactIds、结果引用和工具回执各自留存                     | 按最终发布修订关联已交付项，排除未交付的中间结果。                                                         |
| 实际模型调用   | `observability.model_calls`                                     | 现成可取     | ModelCall.run_id 和 ModelAttempt.call_id                    | 按已发出的 live 尝试 ID 去重，重试另计。发送状态不全留空。                                                 |
| 含等待耗时     | `observability.elapsed_ms`                                      | 现成可取     | 末次 finished_at 减根运行 created_at                        | 按已确认的任务边界计算，计入等待，区别于 active_ms。                                                       |
| 观测引用       | `observability.links[]`                                         | 现成可取     | 运行步骤、PromptOps、ContextOps 和可选 Trace                | 按 run_id、step_id 关联 model、prompt_generation、semantic_version、trace_id 和 snapshot_ref，缺失可入库。 |
| 根运行与原用户 | `source_ref.run_ids[0]`                                         | 现成可取     | AgentRun.id、会话和 context.actor_user_id                   | 按原提问人解析范围，个人身份留在受信来源。                                                                 |
| 任务与运行清单 | `source_ref.task_id / run_ids`                                  | 需改造       | 普通提交、goal_submit、schedule_submit 与 goal.round        | 根 Run 作锚，仅显式自动续跑归并。关联不清阻止入库。                                                        |
| 来源修订       | `source_ref.revision`                                           | 需改造       | Run.version 只有单条运行的版本                              | 增加任务级修订，覆盖续跑、关键快照和产物变更，确认时重验。                                                 |
| 样本身份与来源 | `dataset_id / case_id / case_version / state / source_ref.kind` | 需改造       | Web 已有工作区和身份，尚无候选样本记录                      | 保存时记录工作区样本库、版本及业务运行来源（run）。按任务去重。                                            |
| 契约与缺失     | `schema_version / dictionary_version / missing`                 | 需改造       | Web 需增加版本字典与逐字段缺失记录                          | 按字段路径给原因，金标和后续标注位独立于采集完整率。                                                       |
| 入库记录与金标 | `created_by / created_at / gold`                                | 需改造       | 复用 Web 会话与审计                                         | 写入操作者和时间，gold 固定为空，源提问人单独解析。                                                        |

## P3 暂缓

| 名称         | 字段                    | 落地状态     | 当前来源与限制                     | 取值与处理                         |
| ------------ | ----------------------- | ------------ | ---------------------------------- | ---------------------------------- |
| 岗位         | `jobs[]`                | 需改造       | 成员岗位只反映当时的组织关系       | 岗位粒度不一，优先按所属部门比较。 |
| 操作系统     | `os_family`             | 需改造       | Run 缺少本次提交的终端明细         | 系统兼容性由客户端专项分析。       |
| 浏览器       | `browser_family`        | 需改造       | Run 缺少本次提交的终端明细         | 浏览器兼容性由前端专项分析。       |
| 其他手动能力 | `manual_capabilities[]` | 需改造       | 可选能力组、工作流和个人 MCP       | 组合稀疏，按需查原始选择。         |
| 跨域标签     | `secondary_domains[]`   | 无法自动判定 | 多表查询未必涉及多个业务域         | 首期只比较主要业务域。             |
| 业务角色     | `persona`               | 无法自动判定 | 权限角色和岗位缺少统一业务角色映射 | 缺少统一映射，保留原部门事实。     |
| 认知复杂度   | `cognition`             | 无法自动判定 | 日志记录了已走的推理流程           | 意图理解与推理要求纳入任务难度。   |
| 执行复杂度   | `execution`             | 无法自动判定 | 一次运行步数包含绕路和重试         | 所需步骤与阶段纳入任务难度。       |
