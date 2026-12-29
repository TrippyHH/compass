# PRD：第 29 课｜DataAgent 场景 Skill（上）：内置 Skill 渐进式加载、多维触发、产物闭环与评测调优体系

> 状态：draft | 负责人：andy | Profile：standard | 模板：`mai-specs/_templates/PRD.tmpl.md` | 有效需求来源：本文档（`spec/PRD.md`）

[返回需求简报](../BRIEF.md)

## 1. 背景与目标（Why）

- **背景/痛点**：
  1. **既有内置 Skill 机制过于粗放，未形成严谨高效的三级渐进加载与沙箱同步闭环**：当前 Compass 在 `prompts/shared/execution.json` 与 `context_runtime/profiles.py` 中仅维护了 3 段扁平短文本，每步直接拼入系统提示词，既无法承载包含多套领域拆解公式树、排查词典和报告模板的真实复杂 Skill，又缺少从 PromptOps 在线发布到 Agent 多副本本地缓存、NAS 共享存储（Ganesha NFSv4）及 OpenSandbox 容器之间的原子版本同步机制。若每次调用沙箱都通过网络 API 临时拷贝技能参考或模板文件，既缓慢脆弱又难以保证持久 Run 跨进程恢复时的版本一致性。
  2. **缺少细粒度场景/租户加载策略、`/` 手动指定与多模态产物展现**：在真实多租户零售环境中，不同租户或业务域（如经营全局 `platform`、运营域 `operations`、财务域 `finance`）适用的内置技能与工具边界不同；用户既期望系统能根据意图场景自动推荐或由 AI 在多轮追问中自发 `load_skill`，又希望像调用 `/goal` 一样在聊天输入框通过 `/` 直接点名挂载某个专家 Skill。同时，专家 Skill 产出的结构化归因报告、多维贡献度 CSV 矩阵、诊断图表 PNG 与 JSON 视图缺乏统一的血缘持久化与前端卡片展现。
  3. **缺少基于真实数据金标准与 ContextOps 观测的全局最优 SOP 调优方法论**：面对“2025 年 8 月全站净毛利率环比下滑 2.55 个百分点（结构移位占比 66.3%）”“2025 年 11 月量增利降 -4.83pp”这类真实零售经营异动，裸跑模型常跳过口径核对、漏算品类结构移位与时间轴错配，或误把数据延迟水位与跨期文档当主因；而把全部规则写死成万字长文又会导致 Token 暴涨、缓存失效与简单问题空转。工程团队亟需一套“先研究真实零售数据库并三重校验锁定金标准、再反向定义 12 Case 评测集、最终通过持续迭代收敛全局最优路径 SOP”的标准化调优流程。
- **目标**：
  1. **简单、可靠、高效、经济的内置 Skill 底座**：在不新建冗余插件管理页的前提下，基于 PromptOps 建立标准内置 Skill 包模型（`prompts/skills/<skill_id>/`）与 **L1 目录摘要 → L2 主干激活 → L3 参考/模板按需深读**三级渐进式加载引擎，打通 **PromptOps 代次发布 → 本地缓存 → NAS 只读导出 → OpenSandbox 只读挂载**的不可变代次原子同步链路。
  2. **多维路由触发与产物持久化展现**：实现按“租户与业务域归属 × 场景路由 × 输入框 `/` 手动指定 × AI 自发 `load_skill`”四维协同的加载机制，打通归因诊断产生的所有核心产物（Markdown 报告、CSV 贡献度明细、PNG 拆解图表、JSON 结构化快照）在 `agent_artifact` 的统一落盘、权限复核与前端交互展现。
  3. **标杆场景落地、12 Case 评测调优与 ContextOps 专属观测**：深度拆解零售商业分析最佳实践并转化为生产级内置「经营异动多维归因诊断 Skill」（`anomaly_attribution`），建设 12 个高区分度 Case 的自动化评测套件与 ContextOps Skill 自定义观测体系，完整跑通从 `v0（无 Skill）` → `v1（全量单文件初版）` → `v2（渐进式分层调优版）` 的量化迭代闭环，交付平衡效果、性能与成本的高可靠内置 Skill 资产。
- **成功指标**：
  1. **经济性与缓存效率**：未激活时单个内置 Skill 的 L1 常驻目录开销 `<= 70` Token；同一工作轮次未新增工具槽位时系统前缀保持字节级恒定以命中 Prefix Cache；PromptOps 新代次发布同步至 NAS/Sandbox 后，单次沙箱执行零重复网络传输技能文件（同步拷贝字节为 `0`）。
  2. **可靠性与版本隔离**：多副本并发物化同一 `PromptGeneration` 幂等无损；后台发布新版本 Skill 期间，在途持久 Run 与跨 Worker 恢复（Resume）`100%` 保持启动时固定的代次快照，包外路径越界读取拦截率 `100%`。
  3. **效果、性能与成本综合达标**：在 12 个标准评测 Case 上，`v2` 调优版相比 `v0` 无 Skill 基线在根因与辛普森悖论命中率、SOP 轨迹合规率、伪相关排除率上显著提升，简单快查负例误触发率为 `0%`；相比 `v1` 单文件长指令版，单题平均技能上下文 Token 降低 `>= 40%` 且无超步数死循环。

## 2. 用户与场景（Who / When）

| 用户故事 ID | 目标用户 | 触发场景 | 用户故事：作为…我希望…以便… | 关联需求 |
|---|---|---|---|---|
| US-01 | 业务分析师 / 经营负责人 | 在分析输入框键入 `/` 主动选择专家技能处理明确的经营异动排查任务 | 作为业务分析师，我希望在输入框输入 `/` 时能像选择 `/goal` 一样检索并点选当前租户与工作区可用的内置场景 Skill（如 `/attribution` 经营异动多维归因诊断），在输入框上方看到已选技能胶囊标签并直接预加载主干规程开始分析，以便省去首轮试探等待并确保按标准分析框架交付。 | FR-04, FR-05, FR-C02, UI-01 |
| US-02 | 业务分析师 | 直接用自然语言提问异动原因，或在日常查数会话的多轮追问中临时转向原因深挖 | 作为业务分析师，我希望系统能根据我的租户业务域归属和场景路由自动给出技能提示，或由 AI 在追问中自发调用 `load_skill(skill_id, path?)` 先激活主干规程再按需查阅对应指标归因树，严密排查品类结构错觉与同期活动/供应链文档并生成带图表、贡献度表和报告的可下载产物，以便获得堪比资深商业分析师的可核验诊断结论。 | FR-03, FR-04, FR-06, FR-07, FR-08, UI-02 |
| US-03 | 平台管理员 / AI 工程师 | 在 PromptOps 在线编辑内置 Skill 的 `SKILL.md`、参考手册或模板并执行发布/快照回滚 | 作为平台管理员，我希望在既有 PromptOps 控制台直接维护 `skills/<skill_id>/` 下的分层文件，点击发布后系统自动完成包契约校验并将新代次不可变快照原子同步到本地缓存、NAS 只读导出与 OpenSandbox 环境，无需重启服务且不干扰正在运行的持久任务，以便极简、安全地迭代内置技能资产。 | FR-01, FR-02, FR-C01, BR-01, BR-02 |
| US-04 | AI 架构师 / 调优工程师 | 排查某个分析回答为何漏看维度、误触发技能或消耗过多 Token，并开展系统化调优实验 | 作为 AI 架构师，我希望在 ContextOps 查看专为 Skill 设计的观测指标（触发来源分布、L1→L2→L3 加载漏斗、分层 Token 成本、完成度补证率与关联产物）及单步节点详情，并运行包含 12 个标准 Case 的 `skill_eval` 评测集对比 `v0 / v1 / v2` 在效果、性能、成本三方面的表现，以便科学定位瓶颈并完成可复现调优。 | FR-09, FR-10, FR-C03, UI-03 |

## 3. 总体业务流程

### BF-01：内置 Skill 更新发布与 PromptOps → 本地缓存 → NAS → Sandbox 原子同步流程

**参与者与起止**：平台管理员在 PromptOps 导入或编辑发布 `prompts/skills/<skill_id>/*` 开始，至新 `PromptGeneration` 静态门禁通过并原子物化至共享只读技能卷供 Agent 与 Sandbox 零拷贝读取结束。

```mermaid
flowchart LR
    A["管理员在 PromptOps 保存草稿并点击发布"] --> B["SkillPackageValidator 静态门禁：校验命名规范、Frontmatter、引用路径、工具名与容量上限"]
    B -->|"校验失败"| C["拒绝发布，返回精确定位文件与字段的错误提示"]
    B -->|"校验通过"| D["提交 agent/main 生成不可变 PromptGeneration (gen_id + manifest_digest)"]
    D --> E["SkillBundleSyncer 写入临时目录 builtin/.staging_g{id} 并 fsync"]
    E --> F["写入 .ready 摘要清单并原子 rename 为 builtin/g{id}_{digest12}/"]
    F --> G["NAS NFSv4 /skills 只读导出即时可见，OpenSandbox 挂载 /mnt/skills:ro 零拷贝读取"]
    F --> H["新受理 Run 绑定新 gen_id；在途持久 Run 继续读取各自原冻结代次目录"]
```

**流程说明**：复用既有 PromptOps 单一权威源，不新增平行发布后台；目录树按命名空间物理分区（内建固定于 `builtin/`，预留未来 `market/` 与 `tenant/`），多 Agent 副本遇到本地或 NAS 缺失目标代次目录时按同一原子 staging 协议惰性补齐，关联 FR-01、FR-02、FR-C01、BR-01、BR-02、BR-10。

### BF-02：四维触发、L1–L3 渐进式加载与归因产物持久化交付流程

**参与者与起止**：用户在分析空间发起提问（含 `/` 手动指定或自然语言提问）开始，经归属过滤、场景路由、L1–L3 按需加载、五步归因与完成度核验，最终持久化多类型产物并在前端渲染结束。

```mermaid
flowchart TD
    A["用户发送问题（可选通过 / 选择技能胶囊）"] --> B["Run 启动：锁定 PromptGeneration 与用户 RBAC 授权池"]
    B --> C["多维可见性裁剪：按租户归属 × scope_profile × 所需基础能力筛选可用内置 Skill"]
    C --> D{"用户是否通过 / 手动指定 Skill"}
    D -->|"是（显式指定）"| E["工作入口直接预挂载该 Skill 的 L2 SKILL.md 并解锁推荐工具"]
    D -->|"否（自然语言）"| F["系统上下文仅注入精简 L1 目录；命中高置信场景时附轻量优先提示"]
    F --> G{"模型在首轮或追问轮决策"}
    G -->|"简单快查"| H["直接调用常规查询工具作答，零 L2/L3 开销"]
    G -->|"复杂异动诊断"| I["AI 自发调用 load_skill(skill_id) 加载 L2 主干 SOP 并持久记录激活态"]
    E --> J["Step 1：调用语义工具锁定指标口径、基期与异动显著性"]
    I --> J
    J --> K["Step 2：调用 load_skill(skill_id, path) 按异动分支精准读取唯一匹配的 L3 归因树"]
    K --> L["Step 3–4：多维下钻 + Sandbox 分离结构效应（辛普森悖论） + 文档检索交叉验真"]
    L --> M["生成归因图表 PNG / 贡献度 CSV / 结构化报告并准备提交 final_answer"]
    M --> N{"有界完成度核验（最多补证 1 次）"}
    N -->|"缺关键步骤且未补证过"| O["返回结构化缺项提示驱动定向补查"]
    O --> L
    N -->|"核验通过或达预算边界"| P["多类型产物写入 agent_artifact（带全限定技能 ID 与血缘元数据），前端流式呈现正文与产物卡片"]
```

**流程说明**：支持 `/` 确定性直达与模型运行时自发渐进激活双路径融合；L2 主干激活与 L3 子手册深读统一收口于单工具 `load_skill(skill_id, path?)`（沙箱内 Python 可直接通过 `/mnt/skills:ro` 只读文件系统访问），最终产物经 `agent_artifact` 持久落盘并实时复核数据源权限，关联 FR-03～FR-08、BR-03～BR-07、BR-10。

## 4. 功能需求（What）

### 4.1 新增需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联需求编号 |
|---|---|---|---|---|---|
| FR-01 | 随包导入或在 PromptOps 编辑、预览、发布 `prompts/skills/<slug>/` 下的内置 Skill 文件时 | Skill 包文件集合（`SKILL.md`、`references/*.md`、`templates/*.md` 及预留只读资产） | 建立标准内置 Skill 包契约、命名空间规范与发布前静态门禁：① 统一源码目录约定为 `prompts/skills/<slug>/`，确立 `<namespace>:<slug>` 全限定标识规范——内置 Skill 全限定 ID 为 `builtin:<slug>`（允许裸 `<slug>` 短名直通），`<slug>` 匹配 `^[a-z][a-z0-9_]{2,39}$` 且严禁使用 `builtin_ / compass_ / system_ / market_ / plugin_ / tenant_ / user_ / mcp_ / workflow_` 系统保留前缀，`slash_command` 匹配 `^/[a-z][a-z0-9-]{1,23}$` 且避开系统保留命令；② 解析并强校验 `SKILL.md` YAML Frontmatter 元数据（`id`、`title`、`slash_command`、`summary`、`allowed_scopes`、`applicable_tasks`、`auto_hint_scenes`、`recommended_tools`、`required_capabilities`、`artifact_specs`、`completion_checks`），要求 `id` 与目录 `<slug>` 或 `builtin:<slug>` 完全一致；③ 校验正文中声明的所有 `references/` 与 `templates/` 相对路径均在同一包内真实存在、无 `..` 或循环引用、`recommended_tools` 均为 `tools/catalog.py` 已注册工具、L1 `summary <= 70` Token、L2 `SKILL.md` 正文 `<= 2200` Token、单份 L3 文件 `<= 2000` Token。 | 不合规的命名或草稿在 PromptOps 发布阶段即被精准拦截并指出具体行/字段；合规资产进入不可变 `PromptGeneration`。 | FR-C01, BR-01, BR-10, NFR-01 |
| FR-02 | PromptOps 生成或回滚切换新的 `PromptGeneration`，或 Agent Worker / Sandbox 首次消费某代次内置 Skill 时 | `PromptGeneration`（`id`、`manifest`、`manifest_digest`）与技能共享存储根目录 | 实现按命名空间分区的不可变代次同步与 NAS/Sandbox 只读挂载机制：① `SkillBundleSyncer` 在 `builtin/` 命名空间分区下将全部 `skills/*` 资产写入临时目录 `builtin/.staging_g{id}_{uuid}`，逐文件计算 SHA-256 写入 `.ready` 清单并 `fsync` 后原子重命名为 `builtin/g{id}_{digest12}/`（同级预留 `market/` 与 `tenant/` 分区供未来市场拓展免迁移复用）；② 扩展 `deploy/sandbox/ganesha.py` 与 `volume_admin.py` 增加独立只读 NFSv4 导出 `/skills`（`Access_Type = RO`），OpenSandbox 计算容器统一挂载至 `/mnt/skills:ro`（与 `/workspace` 读写隔离，不受容器回收清理影响）；③ Sandbox 内 Python 脚本可直接只读访问当前 Run 绑定代次的 `/mnt/skills/builtin/g{id}_{digest12}/<slug>/` 资产，未开启 Sandbox 时无缝读取本地同构缓存或 `PromptReader`。 | 发布毫秒级原子生效、零单次命令文件传输开销、多副本并发幂等，且在途持久 Run 100% 锁定原代次目录不漂移。 | FR-01, BR-02, BR-10, NFR-02, NFR-03 |
| FR-03 | 分析 Run 启动编译上下文，或模型在工作循环中调用 `load_skill(skill_id, path?)` 时 | 当前 Run 绑定的 `PromptGeneration`、可见内置 Skill 集合与工具调用参数 | 实现单工具极简 L1 → L2 → L3 三级渐进式加载运行时（不新增冗余 `read_skill_reference` 或 `sandbox_read_file` 工具）：① **L1 发现层**：在 `work` 入口一次性冻结当前可见内置 Skill 的轻量目录块（含短名/全限定标识、一句话职责、适用/禁用信号），工作轮次内保持系统提示词前缀恒定；② **L2 激活层（`load_skill(skill_id)`，省略 `path`）**：将裸 `<slug>` 或 `builtin:<slug>` 归一化为 `builtin:<slug>`，校验目标技能在当前 Run 可见池内且未超单次 Run 激活上限（默认 `<= 2`），进程内毫秒级返回 `SKILL.md` 主干正文、包内可用 `references/ | templates/` 相对路径清单及沙箱只读挂载路径，将激活状态持久化至 `skills/v1/activated/{path}`，并通知 `ToolAssembler` 在用户硬权限池内单调解锁 `recommended_tools`；③ **L3 深读层（`load_skill(skill_id, path)`，传入 `path`）**：严格校验目标技能在可见池内（若尚未标记激活则自动补齐激活登记）且 `path` 命中当前冻结代次包内白名单相对路径，首次读取返回文件正文并记录已读状态，同 Run 重复请求同一路径返回精简已读指引避免重复占用窗口；非法命名空间或越界路径统一返回 `ActionableToolError`。 | 仅占 1 个全局工具槽位即可完成三级渐进披露，常态对话保持极低固定上下文成本，跨进程 Resume 完全一致。 | FR-02, FR-04, BR-03, BR-04, BR-10, NFR-01 |
| FR-04 | 计算当前会话可用内置 Skill 列表及决定单个 Run 的初始加载行为时 | `(tenant_id, workspace_id)`、`scope_profile`、用户 `grants`、意图分类结果 `(task, scene_id)` 及 `RunConstraints` | 实现多维细分加载决策逻辑：① **租户与业务域归属裁剪**：按租户/工作区配置规则与 `scope_profile`（`platform` / `operations` / `finance`）及用户基础能力授权过滤不可用 Skill（例如缺少语义与数据库只读权限时自动排除归因 Skill 并记录 `excluded` 原因）；② **场景路由联动**：当意图识别命中归因诊断关联高置信场景时，在 L1 目录附加明确场景优先提示引导模型首轮激活，当命中闲聊、纯概念解释或简单单值快查场景时不附加诱导提示；③ **手动指定直通**：若用户在 `RunConstraints` 中显式传入 `/` 选定的 `skillIds`（经可见性校验通过），在 `work` 入口直接完成 L2 主干预挂载与推荐工具解锁，省去一次额外模型工具往返。 | 兼顾多租户业务边界隔离、自动场景感知、用户显式控制与多轮追问动态自发切换。 | FR-03, FR-05, BR-03, BR-05 |
| FR-05 | 用户在分析空间聊天输入框键入 `/` 或点击获取可用命令列表时 | 当前 `(tenantId, workspaceId)` 会话上下文与用户键盘/鼠标输入 | 扩展输入框 `/` 斜杠命令选择内置 Skill 能力：① 新增轻量查询接口返回当前租户工作区对当前用户可见的内置 Skill 命令摘要（`id`、`title`、`slashCommand`、一句话说明）；② 在 `AnalysisComposer` 的 `/` 命令弹层中，除保留原有 `/goal` 外，动态列出全部可用内置 Skill（如 `/attribution` · `经营异动多维归因诊断`），支持 `/att` 或中文名模糊筛选、上下方向键切换、`Enter` / `Tab` 选中、`Escape` 关闭及中文输入法组词保护；③ 选中后在输入框上方展示可移除的技能胶囊徽章（支持键盘删除），发送时写入 `RunConstraints.toolSelection.skillIds`，刷新或恢复历史轮次时保留已选标记显示。 | 用户可通过极简 `/` 交互显式指定内置专家 Skill，操作体验与既有 `/goal` 及工具标签完全统一。 | FR-04, FR-C02, UI-01 |
| FR-06 | 平台随包构建并交付首个生产级内置场景 Skill 资产时 | 零售经营分析领域最佳实践、语义层契约与知识库检索契约 | 深度拆解商业异动归因最佳实践并交付内置 `anomaly_attribution`（「经营异动多维归因诊断 Skill」 `v2`）：① `SKILL.md` 固化五步标准规程——**Step 1 口径与基线锚定**（先调 `resolve_semantics` / `query_metric` 核实口径、对比期与异动幅度）→ **Step 2 公式树分支映射**（按指标类型单点选读对应 L3 分解树）→ **Step 3 多维贡献度拆解与结构错觉分离**（使用 `query_metric` / `database_query` + `python_analysis` 定量分离单品自身变化效应与品类/渠道结构移位效应 Mix Shift，含单因主导自适应早停与权限受限诚实降级分支）→ **Step 4 跨源事件时空交叉验真**（调 `search_documents` / `read_document` 核查大促、调价、断货、物流公告，强制校验时间窗与区域/品类范围匹配，区分主因与已排除伪相关干扰）→ **Step 5 分级归因与可执行建议合成**；② 配套三份 `references/` 手册（`gross_margin_mix_tree.md`、`gmv_traffic_tree.md`、`fulfillment_return_playbook.md`）与标准输出模板 `templates/attribution_report.md`；③ 衔接有界完成度检查（`SkillCompletionCheck`），首次提交 `final_answer` 若漏掉口径核对、结构/多维拆解或文档验真且剩余步数充足，返回结构化缺项清单最多触发 `1` 次补查。 | 将资深零售商业分析师的隐性拆解逻辑、反辛普森悖论算式与反幻觉核查纪律转化为高可靠、跨租户可复用的内置 Skill 资产。 | FR-01, FR-03, FR-07, BR-06 |
| FR-07 | Skill 驱动的执行过程中由 Sandbox 脚本或交付整理层产出归因图表、贡献度明细表、结构化报告或视图快照时 | Sandbox 输出文件（PNG、CSV、JSON、Markdown）或回答交付结构、当前 Run 上下文与来源证据引用 | 升级多模态 Skill 产物持久化与前端展现链路：① 扩展 Sandbox `runner.py` / `collector.py` 与 `ArtifactStore`，除兼容既有 `chart.png` 外，支持在有界大小与数量配额内（单 Run 最多 `8` 个 Skill 产物、图像 `<= 512 KiB`、文本 `.md/.csv/.json <= 256 KiB`、单步采集 `<= 1.2 MiB`、单 Run 累计 `<= 2 MiB`）安全采集并校验 Skill 产出的 `image/png`、`text/csv`、`text/markdown` 与 `application/json`；② 统一持久化至 `agent_artifact` 表，沿用既有 snake_case `scope` 结构（`owner / tenant / workspace / source_refs`）并增量记录 `skill_id`、`skill_generation`、`artifact_role` 与 `title`，直接复用 `store.artifact` 内置的 `require_run_sources` 实时复核工作区及底层数据源/文档访问权限；③ 前端 `AnalysisRunTurn` 与增强版 `DeliveryAttachment` 按产物角色渲染**Skill 产物卡片栏**（显示技能来源徽章、产物标题、类型图标、文件大小，支持 PNG 内联与放大预览、Markdown 报告弹窗排版阅读、CSV/JSON 贡献度表格筛选预览与原名安全下载）。 | Skill 产出的分析成果形成可持久回看、带实时数据权限保护、可交互预览与下载的完整交付物闭环。 | FR-06, FR-C02, UI-02, BR-07 |
| FR-08 | 对话运行中或回看历史会话时展示执行过程时间线 | `compass.run` 事件流与持久步骤记录 | 在 `UiExecutionTimeline` 呈现清晰的内置 Skill 执行轨迹：区分展示“`/` 已指定技能：{名称}”“加载技能规程：{名称}”“查阅参考手册：{手册标题}”“完成度自检：{通过 / 补充核查}”，展开详情可查看技能代次、联动解锁工具及关联产物，刷新会话完整恢复。 | 让用户与评审者直观看到专家方法论按需介入的每一步证据，杜绝黑盒感。 | FR-03, FR-06, UI-02 |
| FR-09 | 用户或平台管理员在 ContextOps 查看单次 Run 瀑布流节点详情或切换至 Skill 专属观测视图时 | 工作区筛选条件（时间窗 `24h/7d/30d`、成员、场景、Skill ID）与 `ContextDecisionSummary` 记录 | 建设配套的 **ContextOps Skill 自定义观测体系**：① 在 `PreparedContext` 回执与 `ContextDecisionSummary` 中结构化记录每步 `skillTrace`（L1 候选与过滤原因、触发模式 `slash_manual / scene_hinted / model_auto`、激活 `skill_id@gen`、NAS/缓存读取来源、L3 已读参考列表、`skill_recommended` 解锁工具、完成度补证标记及 L1/L2/L3 各自的字节/估计 Token）；② 在 ContextOps 单步节点详情新增「技能装配与渐进加载」折叠面板；③ 在 ContextOps 顶层新增「Skill 观测」专属标签页，展示各内置 Skill 调用次数与触发来源分布、L1 曝光 → L2 激活 → L3 深读 → 核验一次通过漏斗、有/无 Skill 的平均耗时与 Token/缓存命中率对比、产物生成统计，并支持按“跳步补证 / 误触发 / 超步数”一键筛选关联 Run 与 Badcase 下钻回放。 | 为 Skill 线上运行健康度监控与持续迭代调优提供精确到每一层 Token 与每一个决策分支的白盒可观测底座。 | FR-C03, UI-03, BR-08 |
| FR-10 | 研发工程师或学员开展场景 Skill 基准评测与迭代调优实验时 | 至少 10 个（定为 **12 个**）基于真实零售数据库（`data/retail/compass-retail.sql`）反推并经三重校验的金标准评测集、隔离测试库与实验配置（`v0` / `v1` / `v2`） | 交付标准化 `apps/agent/tests/skill_eval/` 评测与调优工具链：① 基于真实零售数据库先探索验证并锁定金标准结论，再反向定义 12 个标准评测 Case（含 2 个简单快查防误触发负例、2 个单一显性主因早停/单点履约题、3 个多因正负对冲/量增利降/实验护栏题、3 个品类结构移位/同店新店错觉/跨期退款错配题、2 个延迟水位伪相关排除与受限权限降级题）及机器可判定的真值契约；② 实现自动混合评分器，输出**效果**（触发精确率/召回率/F1、SOP 轨迹合规率、根因与结构效应召回率、伪相关排除率、产物完整合格率）、**性能**（P50/P95 延迟、平均模型轮数与工具调用数、重复读取率）、**成本**（总输入输出 Token、L1/L2/L3 技能 Token 占比、Prefix Cache 命中率、估算费用）三大维度共 10 项核心指标；③ 固化从 `v0（无 Skill 基线）` → `v1（全量单文件长指令初版）` → `v2（三级渐进式 + 路由收敛 + 自适应早停 + 有界门禁调优版）` 的可复现对照流程，通过持续优化收敛覆盖该类任务的**全局最优路径 SOP**（准确、高效、可靠）。 | 完整走通“实库校验定金标准 → 反向建 Case → 量化评测 → ContextOps 归因 → 收敛全局最优路径 SOP”的工程方法论闭环。 | FR-06, FR-09, BR-09 |

### 4.2 变更需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联需求编号 |
|---|---|---|---|---|---|
| FR-C01 | Context Runtime 加载内置技能片段及 PromptOps 枚举资产引用关系时 | `prompts/shared/execution.json`、`prompts/skills/*` 与 `context_runtime/profiles.py` | 原行为：`profiles.py` 将 `execution.json` 中的 3 段短技能文本按任务和阶段无条件静态拼入每轮 `system` 消息，不支持多文件结构与按需加载。 → 本次行为：平滑兼容旧代次历史快照回放的同时，新代次统一迁移至模块化 `prompts/skills/<skill_id>/` 三级渐进式加载体系；PromptOps 目录树原生展示并校验 `skills/` 下的 `SKILL.md`、`references/` 与 `templates/` 文件及其实时引用状态。 | 彻底告别硬编码静态拼接，实现内置 Skill 模块化治理与历史快照无损兼容。 | FR-01, FR-02, FR-03 |
| FR-C02 | 用户在分析页输入框使用 `/` 命令或查看回答下方的交付附件时 | `AnalysisComposer` 输入事件、`RunConstraints` 与 `AnalysisRunTurn` 产物列表 | 原行为：输入框 `/` 仅支持 `/goal` 单一命令；回答轮次仅支持单张 `chart.png` 或单一 `DeliveryAttachment`。 → 本次行为：`/` 命令菜单统一承载 `/goal` 与当前租户工作区可用内置 Skill 选择，输入框上方支持展示可移除技能胶囊；回答轮次支持渲染带技能标识的多类型归因产物卡片组（报告、CSV 拆解表、PNG 图表、JSON 视图）。 | 前后端打通从显式技能点名到多模态专业产物消费的完整交互体验。 | FR-05, FR-07, FR-08, UI-01, UI-02 |
| FR-C03 | 用户或管理员打开工作区 ContextOps 页面（`/t/{tenant}/w/{workspace}/contextops`）时 | ContextOps 页面路由与查询参数 | 原行为：顶层标签页包含全链路轨迹、意图分布、阶段耗时/异常、安全审计与 Badcase 回放，节点详情仅展示工具装配。 → 本次行为：新增「Skill 观测」专属标签页，并在全链路节点详情中增加「技能装配与渐进加载」面板；历史无 `skillTrace` 的旧 Run 显示兼容占位说明。 | ContextOps 同时覆盖上下文编译、动态工具组装与内置 Skill 渐进式治理观测。 | FR-09, UI-03 |

## 5. UI 视觉与交互

### UI-01：分析输入框 `/` 斜杠技能菜单与已选技能胶囊标签

**设计依据**：严格遵循 [Compass UI 样式规范](../../../docs/ui-style-guide.md)，直接复用 `AnalysisComposer` 既有 `.analysis-command-menu` 弹层结构与 `AnalysisToolSelectionBadges` 输入区上方胶囊行样式，零突兀新视觉元素。

```text
+-----------------------------------------------------------------------------------+
| [已选胶囊]  [ ✦ 技能：经营异动多维归因诊断 × ]  [ Python 分析 × ]                  |
+-----------------------------------------------------------------------------------+
| [输入 / 弹出菜单 (.analysis-command-menu, role="listbox")]                         |
|  > ✦ 经营异动多维归因诊断                     /attribution                        |
|      按口径锁定、公式树拆解、辛普森悖论排查与跨源文档验真执行深度归因             |
|    ◎ Goal · 目标模式                          /goal                               |
|      设定目标，确认后持续推进                                                     |
+-----------------------------------------------------------------------------------+
| /att|                                                                             |
| [Auto v]                                                  [工具与扩展] [📎] [ ↑ ] |
+-----------------------------------------------------------------------------------+
```

| 页面区域/控件 | 新增/变更 | 对照设计的功能与交互说明 | 关联需求 |
|---|---|---|---|
| `/` 斜杠命令候选菜单（`.analysis-command-menu`） | 变更 | 当输入框以 `/` 开头且非中文输入法组词态时弹出 `listbox`，按匹配度排列当前工作区可见内置 Skill 与 `/goal`。每项展示图标、技能中文名、一句话适用说明与右侧 `<kbd>/命令名</kbd>`；支持 `ArrowUp` / `ArrowDown` 循环高亮、`Enter` / `Tab` 选中、`Escape` 收起。 | FR-05, FR-C02 |
| 已选内置 Skill 胶囊标签 | 新增 | 选中某内置 Skill 后清空输入框中的 `/xxx` 命令词，在输入框上方标签区渲染带技能图标的可移除胶囊标签（含独立无障碍名称“移除技能：{名称}”），焦点留在输入框便于继续输入具体业务问题。单次发送最多手动指定 `2` 个内置 Skill。 | FR-04, FR-05 |

**状态与反馈**：当工作区或当前成员权限无可用内置 Skill 时，`/` 菜单仅展示原有的 `/goal` 项，不渲染空分组；切换工作空间或退出登录时自动清空未发送的已选技能胶囊；390 px 窄屏下命令菜单高度自适应滚动，胶囊自动换行。

### UI-02：分析轮次时间线技能事件与多类型 Skill 产物卡片栏

**设计依据**：复用 `UiExecutionTimeline`、`Modal` 宽幅预览弹窗、`AnalysisMarkdown`、`UiCodeBlock` 与 `DeliveryAttachment` SHA-256 校验下载机制。

```text
+-----------------------------------------------------------------------------------+
| ▸ 已完成 · 共 5 步 · 11.4s （展开可见：加载技能规程 → 锁定净毛利率口径 →          |
|    查阅参考《毛利率价格-成本-结构分解树》 → 多维拆解与结构效应计算 → 文档交叉验真）|
+-----------------------------------------------------------------------------------+
| [Markdown 归因结论正文，带 [1][2] 可点击证据角标...]                              |
|                                                                                   |
| [内联归因拆解图：2025-08 全站净毛利率 -2.55pp 纯率/品类结构移位贡献瀑布图 (PNG)]  |
|                                                                                   |
| ┌─ 技能交付产物 · 经营异动多维归因诊断 ─────────────────────────────────────────┐ |
| │ [📄 华东净毛利率异动归因报告.md · 6.4 KB]              [预览报告] [下载 .md]  │ |
| │ [📊 多维品类与渠道贡献度拆解表.csv · 3.1 KB]           [预览表格] [下载 .csv] │ |
| │ [📈 毛利率结构移位拆解视图.json · 4.8 KB]              [交互查看] [下载 .json]│ |
| └───────────────────────────────────────────────────────────────────────────────┘ |
+-----------------------------------------------------------------------------------+
```

| 页面区域/控件 | 新增/变更 | 对照设计的功能与交互说明 | 关联需求 |
|---|---|---|---|
| `UiExecutionTimeline` 技能过程行 | 变更 | 展示 `/` 预挂载、`load_skill(skill_id)` 主干激活、`load_skill(skill_id, path)` 子手册深读及完成度自检事件行；展开行可查看全限定技能代次（如 `builtin:anomaly_attribution@g14`）、触发方式与联动解锁工具标签。 | FR-08 |
| Skill 产物卡片栏 | 变更 | 统一聚合展示本轮持久化至 `agent_artifact` 的归因产物：PNG 图表内联展示并支持高清下载；Markdown 报告、CSV 贡献度矩阵与 JSON 视图提供“预览/交互查看”按钮（打开 `Modal` 校验 SHA-256 并复核实时数据源权限后渲染 Markdown 或可筛选表格/条形图）与“下载”链接，关闭弹窗焦点精确返回原触发按钮。 | FR-07, FR-C02 |

**状态与反馈**：若用户后续被撤销底层零售连接或语义指标读取权限，点击预览或下载产物返回 `403` 时展示清晰权限恢复指引文案 `CP-05`；正在加载预览显示状态提示 `CP-06`。

### UI-03：ContextOps「Skill 观测」标签页与单步「技能装配」详情面板

**设计依据**：严格沿用 [ContextOps 现有界面风格](../../../apps/web/src/features/contextops/contextops.css)（指标概览卡、条形分布列表、转化漏斗条、瀑布流详情区 `details/summary`）。

| 页面区域/控件 | 新增/变更 | 对照设计的功能与交互说明 | 关联需求 |
|---|---|---|---|
| ContextOps 顶层「Skill 观测」标签页 | 新增 | 位于「意图分布」与「异常诊断」同级，顶部共享时间窗（`24h / 7d / 30d`）与成员筛选；展示四张核心指标卡（Skill 激活总次数、平均技能上下文 Token 占比、完成度一次核验通过率、关联产物生成数）、触发来源占比条（`/` 手动指定 vs 场景路由引导 vs AI 自发调用）、L1 曝光 → L2 激活 → L3 深读 → 成功交付四阶漏斗，以及按内置 Skill 分列的性能/成本明细表与异常 Run 快捷跳转。 | FR-09, FR-C03 |
| 轨迹节点详情「技能装配与渐进加载」折叠区 | 新增 | 在全链路瀑布流选中上下文或技能节点时，在「工具装配」同级展示 L1 候选技能与排除原因（如 `scope_profile` 不匹配）、当前激活技能及代次、NAS/本地缓存命中状态、已读取的 L3 参考文件列表、解锁工具清单与 L1/L2/L3 各自字节/Token 统计。 | FR-09, FR-C03 |

**状态与反馈**：当前时间窗无内置 Skill 激活记录时展示空状态文案 `CP-07`；普通成员仅统计和查看本人会话的 Skill 观测数据，平台管理员可查看当前工作区全量聚合与脱敏明细。

## 6. 业务规则与约束（Rules）

| 规则 ID | 业务规则、状态流转、权限或数据约束 | 关联需求 |
|---|---|---|
| BR-01 | **内置 Skill 单一权威源与范围红线**：第 29 课不开发 Web「插件 → Skill」页面（`/plugins/skills` 保持现有占位态不动）。全部内置 Skill 源码位于 `apps/agent/src/compass_agent/prompts/skills/<skill_id>/`，运行时版本与快照唯一权威源为 `agent/main` 的 PromptOps 表族（`prompt_file`、`prompt_version`、`prompt_generation`），禁止另建第二套重复的内置 Skill 内容配置表。 | FR-01, FR-C01 |
| BR-02 | **不可变代次原子同步与沙箱只读隔离**：`SkillBundleSyncer` 物化的每个代次目录 `g{generation}_{digest12}` 一旦生成 `.ready` 标记即永久只读不可变。OpenSandbox 容器仅能以只读方式（`readOnly=True` / NFS `Access_Type=RO`）挂载 `/mnt/skills`，严禁沙箱内不可信 Python 代码修改任何内置 Skill 文件，且容器清理回收流程严禁触碰 `/mnt/skills` 共享目录。 | FR-02 |
| BR-03 | **硬权限前置与多维归属门禁**：无论是输入框 `/` 手动指定、场景路由引导还是模型自发调用 `load_skill`，均须先通过租户/工作区 `scope_profile` 归属校验与当前登录用户硬权限校验。`load_skill` 联动写入 `AssemblyInput.skill_recommended` 的推荐工具必须与 `authorized_pool` 取硬交集，严禁任何内置 Skill 声明绕过成员的 `semantics.*`、数据连接或文档访问权限；子 Agent（`subagent`）仅继承只读且无审批能力，定时任务剔除需人工确认的写工具。 | FR-03, FR-04, FR-05 |
| BR-04 | **单工具极简 ACI 契约与包内白名单防穿越**：仅新增 1 个内置只读元工具 `load_skill(skill_id, path?)` 登记于 `tools/catalog.py`（不新增 `read_skill_reference` 或通用 `sandbox_read_file` 工具），采用无嵌套扁平 Schema、100% 参数描述覆盖、总描述与示例 `<= 1200` 字符，零 `$defs`/`"title"`/`anyOf null`。当传入可选 `path` 参数时，仅允许读取当前 Run 冻结代次包内受控子路径（匹配 `^(references\|templates\|scripts)/[a-z0-9_]+(\.[a-z0-9]+)?$`），任何 `..`、绝对路径、符号链接或跨包访问一律返回有界 `ActionableToolError`（`<= 4 KiB`，附当前包合法子文件候选列表）。 | FR-01, FR-03 |
| BR-05 | **Prefix Cache 恒定保护与跨进程恢复一致**：L1 可用技能目录在 Run 进入 `work` 阶段时一次性冻结至持久私有状态，同一工作循环内不因中途调用 `load_skill` 而篡改历史首条 `system` 消息字节序列（L2 主干与 L3 参考通过确定性工具结果消息进入上下文，新解锁工具追加于稳定排序列表尾部并兼容 `continuation_token` 校验）。Worker 重启或跨实例接管恢复时，严格还原启动时绑定的 `PromptGeneration` 与已激活技能集合。 | FR-02, FR-03, FR-04 |
| BR-06 | **归因五步硬性护栏与有界完成度检查**：「经营异动多维归因诊断 Skill」强制执行四项领域准则——① 未锁定指标口径与对比时间窗前禁止给出定量涨跌定论；② 净毛利率、转化率、退货率等比率型指标必须核算权重结构移位效应（Mix Shift），防辛普森悖论误判；③ 外部活动/供应链文档必须同时核验时间范围与业务空间（大区/品类/渠道）重合度，不匹配项显式归入“已排除干扰假设”；④ 遇到列级/表级权限不足或数据缺口时诚实声明验证盲区，禁止臆造因果。完成度检查器在单次 Run 内最多拦截补证 `1` 次，剩余步数 `<= 1` 时直接放行部分结论，杜绝无限循环。 | FR-06 |
| BR-07 | **Skill 产物有界配额与统一实时数据源权限复核**：单次 Run 持久化的 Skill 产物总数 `<= 8` 个、PNG 单文件 `<= 512 KiB`、文本类（`.md/.csv/.json`）单文件 `<= 256 KiB`、单步沙箱采集 `<= 1.2 MiB`、单 Run 累计 `<= 2 MiB`，SHA-256 与字节长度严格入库校验。前端每次打开预览或下载产物时，统一复用 `store.artifact` 的 `require_run_sources` 机制实时核验当前会话成员对工作区及关联数据连接/文档的有效读取权限；撤权后立即返回 `403` 拒绝访问。 | FR-07, UI-02 |
| BR-08 | **数据库所有权与迁移规范**：遵循 [数据所有权与 SQL 迁移规范](../../../docs/database-migrations.md)，内置 Skill 代次、Run 级激活状态、`agent_artifact` 产物与 ContextOps 观测摘要均归属 `agent/main`。若扩展 ContextOps 汇总列或索引，须交付 Alembic 迁移、`bootstrap.sql` 及区间增量 SQL，支持空库安装与旧库升级幂等；Web 通过 BFF 访问 Agent HTTP 契约并经 `pnpm contracts` 生成类型。 | FR-07, FR-09 |
| BR-09 | **生产代码与评测集零耦合隔离**：遵循 [临时演示规范](../../../examples/showcases/README.md)，生产 Runtime、`SkillLoader`、`anomaly_attribution` 技能包与前端组件严禁包含任何 `skill_eval` 评测题目 ID、固定日期、特定问题关键词硬编码分支或预设答案。 | FR-06, FR-10 |
| BR-10 | **面向市场扩展的 Skill 命名空间与防劫持规范**：采用 `<namespace>:<slug>` 全限定标识规范（总长 `<= 80` 字符）。① 平台内置 Skill 全限定 ID 为 `builtin:<slug>`，系统预留 `market:`（公开插件市场）、`tenant:`（租户私有）、`user:`（个人草稿）命名空间；② 仅 `builtin` 命名空间允许裸 `<slug>` 短名直通（`load_skill("anomaly_attribution")` 等价归一化为 `builtin:anomaly_attribution`）及独占一级短斜杠命令 `/<cmd>`，未来任何市场或租户 Skill 必须显式携带命名空间前缀（如 `market:<slug>`、`/market:<cmd>`），严禁遮蔽或覆盖内置 Skill；③ `<slug>` 与目录名须匹配 `^[a-z][a-z0-9_]{2,39}$`（对齐 `plugin_catalog_item.slug`），且严禁使用 `builtin_`、`compass_`、`system_`、`market_`、`plugin_`、`tenant_`、`user_`、`mcp_`、`workflow_` 保留前缀；④ NAS 与沙箱挂载目录按命名空间一级物理隔离为 `/mnt/skills/builtin/g{id}_{digest12}/<slug>/`。 | FR-01, FR-02, FR-03, FR-05 |

| 非功能 ID | 性能、可靠性、安全或可访问性要求 | 适用条件与验证口径 |
|---|---|---|
| NFR-01 | **三级上下文容量预算**：L1 单个可见 Skill 摘要 `<= 70` Token；L2 `SKILL.md` 正文 `<= 2200` Token；单份 L3 `references/*.md` 或 `templates/*.md` `<= 2000` Token。 | PromptOps 静态门禁单测与 `skill_eval` 实测统计。 |
| NFR-02 | **代次物化与运行时读取延迟**：单代次内置 Skill 包物化至本地/NAS 耗时 `P95 <= 200 ms`；已物化代次的 L1/L2/L3 运行时读取与装配内存耗时 `P95 <= 10 ms`，Sandbox 执行阶段跨网络重复拷贝技能文件字节数为 `0`。 | 同步基准测试与 Sandbox 集成日志核验。 |
| NFR-03 | **多副本并发安全与故障自愈**：2 个以上 Agent 副本同时触发同一未物化 `PromptGeneration` 同步时无文件损坏、无竞争报错；NAS 暂未就绪或本地轻量模式未开 Sandbox 时，文本型 L1–L3 加载依靠 `PromptReader` 100% 正常可用。 | 多线程/多进程并发同步单测与降级集成测试。 |
| NFR-04 | **界面响应式与无障碍合规**：聊天框 `/` 技能菜单、技能胶囊、多产物预览弹窗与 ContextOps「Skill 观测」页在 `1440 px` 桌面与 `390 px` 窄屏下布局完整无截断，正文对比度 `>= 4.5:1`，支持全键盘导航与焦点还原。 | Playwright 浏览器与键盘无障碍验收。 |

## 7. 范围与边界（Scope）

- **包含**：
  - 内置 Skill 模块化目录契约、面向未来插件市场的 `<namespace>:<slug>` 命名规范、PromptOps 发布静态门禁与历史快照兼容迁移（FR-01、FR-C01、BR-10）；
  - PromptOps `PromptGeneration` → 本地缓存 → NAS 命名空间分区只读导出（`/exports/skills/builtin`）→ OpenSandbox（`/mnt/skills:ro`）不可变代次原子同步机制（FR-02）；
  - 单工具极简 L1–L3 三级渐进式加载运行时（`load_skill(skill_id, path?)`）、`ToolAssembler` 推荐工具权限安全联动与 Prefix Cache 保护（FR-03）；
  - 租户/业务域 `scope_profile` 归属过滤、场景路由引导、聊天输入框 `/` 命令手动指定及 AI 自发加载协同机制（FR-04、FR-05、FR-C02）；
  - 零售商业异动归因最佳实践深度拆解与生产级内置 `anomaly_attribution` Skill 包（含五步 SOP、三份归因公式树手册、报告模板与有界完成度检查）（FR-06）；
  - Skill 多模态产物（Markdown 报告、CSV 贡献度矩阵、PNG 图表、JSON 视图）经 Sandbox/交付层持久化入 `agent_artifact` 及前端卡片展现与时间线可视化（FR-07、FR-08、FR-C02）；
  - ContextOps「Skill 观测」专属标签页与单步「技能装配与渐进加载」详情面板（FR-09、FR-C03）；
  - 12 个高区分度零售异动 Case 评测集、效果/性能/成本三维 10 项量化指标评分器与 `v0 / v1 / v2` 三阶段调优流程验证（FR-10）。
- **不包含**：
  - Web「插件 → Skill」（`/t/{tenant}/w/{workspace}/plugins/skills`）管理页面开发及第三方用户自定义 Skill 上传市场审批流（明确不在本课范围）；
  - 在内置 Skill 包中挂载复杂自定义 Python 编译脚本自动生成全屏多卡片经营看板并点亮 Web「看板」「报告空间」一级模块，以及运行期自动改写 `learned/` 增量经验文件的文件自进化机制（归属第 30 课）；
  - 将归因诊断 Skill 通过对外标准 MCP Server 端点暴露给外部其他 Agent Harness 调用（归属第 31 课）。
- **依赖**：
  - 第 18–20 课统一工具调度、OpenSandbox + Ganesha NFS 沙箱存储、持久会话/Checkpoint/Resume 与多副本运行底座；
  - 第 21–23 课 PromptOps 代次管理、意图分类路由、经营语义查询工具（`resolve_semantics`、`query_metric`）与企业知识文档混合检索工具（`search_documents`、`read_document`）；
  - 第 26–28 课 ContextOps 观测框架、三层 `ToolSpec`、`ToolAssembler`（已预留 `skill_recommended`）与按需激活的增量前缀兼容机制。

## 8. 研发资源（按需）

| 资源 ID | 类型 | 实际链接/路径或本文位置 | 用途/关联需求 | 确认与核验状态 |
|---|---|---|---|---|
| RES-01 | 课程大纲与逐页草案 | [lesson_outline.md](../context/lesson_outline.md)、[lesson_outline_by_page.md](../context/lesson_outline_by_page.md) | 第 29 课三级渐进披露、五步归因 SOP、辛普森悖论评测与三轮调优教学主线 | 已归档核验 |
| RES-02 | 主技术方案与代码附录 | [TECH_DESIGN.md](../design/TECH_DESIGN.md)、[CODE_DESIGN.md](../design/CODE_DESIGN.md) | 内置 Skill 同步架构、多维路由、产物链路与 ContextOps 工程设计 | 本次同步设计 |
| RES-03 | 场景拆解与调优专题方案 | [SKILL_SOP_AND_TUNING.md](../design/SKILL_SOP_AND_TUNING.md) | 商业异动归因数学与业务流程拆解、完整内置 Skill 包文本及 12 Case 评测调优规程 | 本次同步设计 |
| RES-04 | 既有 PromptOps 与运行时基线 | [service.py](../../../apps/agent/src/compass_agent/promptops/service.py)、[pipeline.py](../../../apps/agent/src/compass_agent/context_runtime/pipeline.py)、[tool_assembly.py](../../../apps/agent/src/compass_agent/context_runtime/tool_assembly.py) | 复用 `PromptGeneration` 快照固定、工具装配与增量激活持久化机制 | 代码已核验 |
| RES-05 | 既有沙箱、前端输入与观测基线 | [ganesha.py](../../../deploy/sandbox/ganesha.py)、[analysis-composer.tsx](../../../apps/web/src/components/analysis-composer.tsx)、[delivery-attachment.tsx](../../../apps/web/src/components/delivery-attachment.tsx)、[flow.tsx](../../../apps/web/src/features/contextops/flow.tsx) | 扩展只读 `/skills` NFS 导出、`/` 命令选择器、多产物预览卡与 ContextOps 观测面板 | 代码已核验 |

### 最终文案

| 文案 ID | 位置/触发状态 | 最终文字 | 变量与格式规则 |
|---|---|---|---|
| CP-01 | 输入框 `/` 命令菜单中归因 Skill 项 | `经营异动多维归因诊断` / 副标题：`按口径锁定、公式树拆解、结构错觉排查与跨源文档验真执行深度归因` / 快捷键：`/attribution` | 列表主标题、说明与右侧 `<kbd>` 对应 |
| CP-02 | 输入框上方已选技能胶囊无障碍移除名 | `移除已选技能：{skillTitle}` | `{skillTitle}` 取内置 Skill 显示名 |
| CP-03 | `UiExecutionTimeline` 技能加载与深读行 | `已加载内置技能：{skillTitle}` / `查阅技能参考：{refTitle}` | 展开显示代次号与联动解锁工具标签 |
| CP-04 | `UiExecutionTimeline` 完成度检查提示行 | `技能完成度核验通过` / `技能完成度提示补充核查：{missingSummary}` | `{missingSummary}` 逗号连接缺失检查项简称，上限 80 字符 |
| CP-05 | 产物预览或下载时数据源权限已撤销（`403`） | `当前账号无法读取这份技能产物。请联系工作区管理员确认产物关联指标、数据连接或文档的读取权限。` | 弹窗内告警态，附“关闭”按钮 |
| CP-06 | 产物预览弹窗读取与校验中 | `正在校验产物完整性并读取内容…` | 静态状态文本 |
| CP-07 | ContextOps「Skill 观测」无记录空状态 | `所选时间范围内暂无内置 Skill 激活记录。可在分析空间通过 / 指定或发起复杂归因问题后查看统计。` | 静态文本 |

### 业务枚举与预置数据

| 枚举/字段 | 值 | 显示名/含义 | 默认、排序、停用或空值规则 |
|---|---|---|---|
| `SkillTriggerMode` | `none` / `slash_manual` / `scene_hinted` / `model_auto` | 未激活 / `/` 手动指定 / 场景路由引导激活 / 模型自发激活 | 记录于每轮 `skillTrace` 与 ContextOps 聚合表 |
| `SkillSyncSource` | `nas_ro_mount` / `local_gen_cache` / `prompt_db_reader` | NAS 只读共享卷 / 本地代次缓存 / 数据库直接读取 | Sandbox 启用时使用 `nas_ro_mount`，轻量模式自动回退后两项 |
| `SkillArtifactRole` | `attribution_report` / `contribution_matrix` / `diagnostic_chart` / `attribution_view` | 结构化归因报告（`.md`） / 多维贡献度拆解表（`.csv`） / 归因诊断图（`.png`） / 结构化归因视图（`.json`） | 写入 `AgentArtifact.scope.artifactRole` |
| 预置生产级内置 Skill | `builtin:anomaly_attribution`（短名 `anomaly_attribution`，命令 `/attribution`） | 经营异动多维归因诊断 | 默认允许 `platform`、`operations`、`finance` 作用域（财务域自动受财务工具上限约束），含 `SKILL.md`、3 份 `references/*.md` 与 `templates/attribution_report.md` |
| 预置评测基准梯度（12 Cases） | `neg_lookup` (2) / `single_driver` (2) / `multi_offset` (3) / `simpsons_mix` (3) / `spurious_and_restricted` (2) | 简单快查防误触负例 / 单一显性主因 / 多因叠加抵消 / 辛普森悖论结构移位 / 伪相关干扰与受限权限降级 | 存放于 `apps/agent/tests/skill_eval/dataset.json` |

## 9. 验收标准（Acceptance Criteria）

### AC-01：内置 Skill 命名与静态门禁及 PromptOps → 本地缓存 → NAS → Sandbox 不可变代次同步

**关联**：FR-01, FR-02, FR-C01, BR-01, BR-02, BR-10, NFR-02, NFR-03

- **Given**：系统已启动 PostgreSQL、多个 Agent Worker 与 OpenSandbox + Ganesha NFS 环境；同时准备一份合规的 `prompts/skills/anomaly_attribution/` 变更草稿与一份含保留前缀命名/越界引用/非法工具名的错误草稿。
- **When**：① 在 PromptOps 发布错误草稿；② 修复后发布新代次 `gN`，并在新代次发布前后分别检查在途挂起 Run（绑定 `gN-1`）、新建 Run（绑定 `gN`）以及 OpenSandbox 容器内的 `/mnt/skills` 挂载目录，同时尝试在沙箱 Python 代码中向 `/mnt/skills` 写入或删除文件。
- **Then**：① 错误草稿在发布阶段被静态门禁拦截并返回准确错误位置；② 合规新代次原子生成 `builtin/g{N}_{digest12}/` 及 `.ready` 摘要，多副本并发读取无竞争异常，Sandbox 容器内可直接只读读取 `/mnt/skills/builtin/g{N}_{digest12}/anomaly_attribution/` 且执行过程零单次网络文件拷贝；③ 沙箱内写/删 `/mnt/skills` 被只读文件系统 `EROFS` 100% 拒绝，`collector.py clean` 清理 `/workspace` 后 `/mnt/skills` 完好无损；④ 在途旧 Run 恢复后仍精确读取 `gN-1` 快照。
- **验证方式**：PromptOps 门禁单测、多线程并发物化单测与真实 Docker Sandbox + NFS 集成测试。

### AC-02：租户/业务域归属过滤、输入框 `/` 手动指定与 AI 自发 `load_skill(skill_id, path?)` 协同

**关联**：FR-03, FR-04, FR-05, FR-C02, UI-01, BR-03, BR-04, BR-05, BR-10, NFR-01

- **Given**：配置不同 `scope_profile` 与权限的测试账号（标准运营分析师、受限财务域分析师、无数据查询权限成员）。
- **When**：① 在聊天输入框输入 `/`、`/att`，使用键盘选中 `/attribution`（观察胶囊标签）并发送异动问题；② 不输入 `/`，先问简单查数“租户 101 华东大区 2025 年 9 月支付 GMV 是多少”，再追问“2025 年 8 月全站净毛利率为什么环比 7 月下滑了 2.55 个百分点”；③ 测试调用 `load_skill("anomaly_attribution", "../../shared/policies.json")` 与 `load_skill("market:anomaly_attribution")` 验证越界路径及未启用外部命名空间拦截。
- **Then**：① `/` 菜单仅展示当前租户/业务域与权限允许的内置 Skill，选中后展示可移除技能胶囊，发送后服务端直接在工作入口完成 L2 预挂载（归一化为 `builtin:anomaly_attribution`）并在当前用户硬权限池内解锁推荐工具（财务域严格受财务工具上限约束）；② 简单查数轮仅含 `<= 70` Token 的 L1 摘要且零误触发 L2，追问异动原因轮次模型自发调用 `load_skill("anomaly_attribution")` 激活 L2 并仅按毛利分支调用 `load_skill("anomaly_attribution", "references/gross_margin_mix_tree.md")` 读取 L3 子手册，工作循环内首条 `system` 前缀保持恒定；③ 包外路径读取与非法外部命名空间请求均被立即拦截并返回 `ActionableToolError`。
- **验证方式**：Agent 路由与权限单测、持久恢复测试及 Playwright `/` 命令交互端到端验收。

### AC-03：五步商业归因 SOP、辛普森悖论识别与多模态产物持久化及展现

**关联**：FR-06, FR-07, FR-08, FR-C02, UI-02, BR-06, BR-07, NFR-04

- **Given**：真实零售库（`data/retail/compass-retail.sql`，`tenant_id=101`）中存在 2025-08 净毛利率环比 7 月下滑 `2.55pp`（`42.51% → 39.96%`，其中品类结构移位效应 `-1.69pp` 占 `66.3%`、纯率效应 `-0.86pp`）及 2025-11 净毛利率下滑 `4.83pp` 与 11 月促销文档等真实样本。
- **When**：发起 2025-08 全站净毛利率下滑归因任务直至完成，随后在前端点击预览和下载生成的报告、CSV 拆解表、PNG 瀑布图与 JSON 视图，并测试撤销底层数据源权限后再点击预览/下载。
- **Then**：① 执行轨迹完整覆盖口径锁定、毛利公式树参考读取、品类结构移位效应（Mix Shift）定量分离与文档时空核验（若中途提前调 `final_answer` 则触发最多 1 次有界补证提示），结论准确指认高毛利 `户外外套` 权重由 `62.9%` 降至 `26.9%` 的结构移位主因并排除“全线降价”误判；② 生成的 Markdown 报告、CSV 明细表、PNG 图表与 JSON 快照均持久化至 `agent_artifact`（含 `skillId` 与 `sourceDeps`），前端时间线与产物卡片栏在桌面及 `390 px` 窄屏下渲染、SHA-256 校验预览与下载均正常；③ 撤权后预览/下载立即返回 `403` 并展示提示 `CP-05`。
- **验证方式**：真实 PostgreSQL + Sandbox 端到端集成测试与 Playwright 浏览器验收。

### AC-04：ContextOps「Skill 观测」面板与单步渐进加载白盒追踪

**关联**：FR-09, FR-C03, UI-03, BR-08

- **Given**：工作区内已产生 `/` 手动指定、场景路由引导激活、AI 自发激活、简单快查未激活以及触发过一次完成度补证的多条分析 Run。
- **When**：分别以平台管理员和普通分析师身份打开 `/t/yuanshan/w/huadong/contextops`，查看「Skill 观测」标签页与单条 Run 瀑布流节点的「技能装配与渐进加载」详情区。
- **Then**：准确展示触发来源分布、L1→L2→L3→核验通过漏斗、分层字节/Token 占比、NAS/缓存读取来源、联动解锁工具及关联产物数；普通成员仅见本人运行数据，管理员可按补证/异常筛选并一键定位具体步骤回放；历史旧 Run 无报错兼容显示。
- **验证方式**：ContextOps API 集成测试与 Playwright 浏览器验收。

### AC-05：12 Case 量化评测集与 `v0 / v1 / v2` 三阶段调优闭环可复现

**关联**：FR-10, BR-09

- **Given**：`apps/agent/tests/skill_eval/` 下 12 个标准零售异动评测 Case 与隔离测试库就绪，且 `test_showcase_isolation.py` 验证生产代码零题目硬编码。
- **When**：运行 `skill_eval` 评估器依次执行离线契约/组装检查与 `v0（无 Skill）`、`v1（全量单文件长指令）`、`v2（渐进式分层调优版）` 三组对照评测。
- **Then**：输出包含效果、性能、成本三大维度 10 项量化指标的完整对比报告：`v2` 在简单快查负例上保持 `0%` 误触发，在辛普森悖论与多因叠加题上的根因召回率、伪相关排除率与轨迹合规率显著优于 `v0`，且单题平均技能上下文 Token 较 `v1` 下降 `>= 40%`。
- **验证方式**：`pytest` 评测指标单测、`test_showcase_isolation.py` 与 `skill_eval` 报告核验。

### AC-06：数据库迁移、契约生成与全仓门禁一致性

**关联**：BR-08

- **Given**：隔离空库与基线版本 PostgreSQL 测试库。
- **When**：执行 `pnpm db:migrate -F agent`、`bootstrap.sql`、区间升级 SQL、`pnpm contracts:check` 及 `apps/agent`、`apps/web` 的 lint / typecheck / test。
- **Then**：数据库迁移空库与升级一致幂等，前后端生成契约零漂移，Web `/plugins/skills` 保持原有未启用占位状态不被误改。
- **验证方式**：数据库迁移套件、`pnpm contracts:check` 与 `pnpm check`。

## 待确认事项

无阻塞项。以下工程细化已在技术方案中按最小复杂度收敛：
1. 内置 Skill 在线编辑与代次发布完全复用既有 `/platform/promptops`（`prompts/skills/<skill_id>/*`），无需额外开发新配置后台；
2. 输入框 `/` 命令列表接口由 BFF 结合当前会话 `(tenantId, workspaceId)` 与成员授权实时过滤返回，前端缓存随工作空间切换自动刷新。

## 变更记录（维护时）

| 日期 | 变更及依据 | 影响的编号/范围 |
|---|---|---|
| 2026-11-28 | 创建第 29 课初始版 PRD | 全文初稿 |
| 2026-11-28 | 按课程负责人最新架构指令全面重构 PRD：移除「插件 → Skill」页面范围，聚焦内置 Skill 三级渐进式加载与 PromptOps/NAS/Sandbox 不可变代次同步机制优化、场景路由+租户归属+`/`手动指定+AI自发加载四维触发、多模态归因产物持久化与前端展现、商业归因深度拆解、12 Case 三维量化评测集与 ContextOps Skill 自定义观测体系 | 全文（FR-01～FR-10, FR-C01～FR-C03, UI-01～UI-03, BR-01～BR-09, AC-01～AC-06） |
| 2026-11-29 | 采纳方案 A 收敛三级加载契约与前向兼容命名规范：① 移除冗余 `read_skill_reference` 工具，统一由单工具 `load_skill(skill_id, path?)` 承载 L2 主干激活与 L3 子手册按需深读（明确不引入独立 `sandbox_read_file` 工具）；② 新增面向插件市场拓展的 `<namespace>:<slug>` 命名空间、保留前缀防遮蔽门禁及 `/mnt/skills/builtin/g{id}_{digest12}/` 物理目录分区规则（BR-10） | US-02, BF-01, BF-02, FR-01～FR-03, UI-02, BR-04, BR-10, AC-01, AC-02 |
