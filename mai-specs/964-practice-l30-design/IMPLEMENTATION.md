# 第 30 课实现说明

[简报](BRIEF.md) · [设计评审](review/design_review.md) · [测试计划](test/TEST_PLAN.md) · [业务验收](test/ACCEPTANCE_REPORT.md) · [代码评审](review/code_review.md)

## 起点和使用方式

从个人 `practice/L29` 的 `e846bae` 新建 `practice/L30`。第 30 课只导入课程版本 `5d3d557eb8d9` 的 [PRD](spec/PRD.md) 和[设计](design/TECH_DESIGN.md)及随附原型。代码、迁移、样本和测试均在个人基线上编写。

分析师在有权限的工作区发起“按渠道生成经营看板和复盘报告”，让 Agent 取得有日期、渠道与可加总指标的授权结果。净 ROI 还需要净利润和投放额两列。核对预览后，选择标题、分类、保存报告和每日更新，再发布。读者在看板侧栏切换实例，在报告空间检索、打开数值引用、导出或回到来源会话。需同时具备模块和数据读取权限。仅有查看者角色不会补授数据访问权。

## 从一次分析到可复用的看板

1. [技能包](../../apps/agent/src/compass_agent/prompts/skills/executive_dashboard_and_report/SKILL.md)沿用 L29 的按需加载。只在本轮激活后开放 [run_skill_script](../../apps/agent/src/compass_agent/tools/builtin/run_skill_script/__init__.py)。脚本只能使用当前 Run 同一所有者的、可再次验证且未截断的持久查询结果。沙箱以只读方式挂载已发布代次，执行和收集分离。脚本输入与输出上限分别为 2 MiB 和 1 MiB。
2. 组装脚本生成规格、数值、锚点和数据集。校验脚本按同代构建逻辑复算并定位错误。首次校验失败后最多修正两次。成功回执绑定规格、报告和数据来源。服务端保存加密查询计划，向 Web 只返回按当前权限投影的卡片。修改草稿时使旧回执失效，Run 完成之后才开放预览。未发布草稿七天后过期。
3. [发布和查询](../../apps/agent/src/compass_agent/dashboards/assets.py)用行锁串行化重复提交。日粒度数据按日期和维度落库，默认保留 90 天。比率用分子、分母分别求和后重算。截面榜单保留最新批次。发布时的报告保留原文，刷新后清除旧批注，历史报告不随筛选重写。
4. [BFF](../../apps/web/src/server/http/assets-handler.ts)限定路径和请求类型，检查同源、CSRF 及当前成员范围。[Agent](../../apps/agent/src/compass_agent/api/dashboards.py)在打开、导出和刷新时检查绑定及底层权限。筛选只读主库授权与预计算数据。源库独立修改 ACL 时应同步更新连接修订号，使已打开页面的后续筛选立即感知。浏览器采用原生对话框、受控 Markdown 和 ECharts SVG。
5. [每日任务](../../apps/agent/src/compass_agent/dashboards/refresh.py)由 Agent 进程领取，按上海自然日处理 T-1。计划随看板保存，用行锁跳过已被领取的记录。沿用原有通用 Run 调度结构，数据刷新不调用模型。查询重用加密保存的只读 SQL，指定区间限制落库范围。每个数据集使用独立保存点，失败保留旧结果。

## 经验版本与恢复

[经验服务](../../apps/agent/src/compass_agent/dashboards/evolution.py)在已完成 Run 上处理用户修订、脚本自愈和标杆信号。仅持久化受控候选项。过滤临时要求、扫描危险指令、检查格式与容量、执行规则往返验证后，才可切换版本。每个文件最多 30 条，以 UTF-8 字节数保守估算 1500 Token 上限。净 ROI、双轴和剔除测试渠道各归一个文件。工作区之间独立加锁。

通过受鉴权的 Agent 管理接口 `/v1/skills/executive_dashboard_and_report` 查询 `/scripts` 和 `/learned`。管理员 PUT `/learned` 时提交文件名、内容和预期版本。冲突返回 409。POST `/learned/rollback` 按文件和目标版本切换生效指针，保留审计与分支历史。下一次会话读取已提交的版本。此次按 FR-08 交付后端治理。

## 升级与回退

- 先备份 Agent 库、发布清单与工作区配置，停止旧 Worker。按[数据库说明](../../apps/agent/db/main/README.md)用 `pnpm db:migrate -F agent` 从 0023 升至 [0024](../../apps/agent/migrations/versions/0024_dashboard_assets_and_skill_evolution.py)。离线交付可改用[区间 SQL](../../apps/agent/db/main/sql/upgrades/0023__0024.sql)。Web 不新增业务表。
- 重建含本次 runner 与 collector 的沙箱镜像，启用只读技能卷。本次改动包含 PromptOps 策略文件，旧指纹会触发 `runtime_policy_mismatch`。确认服务已停、无有效租约且连接指向目标库，先运行 `uv run --locked --package compass-agent python -m compass_agent.promptops.sync` 预览，再追加 `--apply --reset-runtime-policy` 备份并同步。核对清单、代次和挂载内容一致后启动配套 Agent 和 Web，检查 `/readyz` 及登录后的技能、看板和报告列表。遇到原代次内容不符时停止发布，使用新代次，禁止就地覆盖旧文件。
- 仅经验偏差可回滚目标文件。整个版本回退时先停止新任务和写入，保留新增资产备份，在独立库恢复升级前快照，切回配套的旧代码、镜像和技能代次，检查历史会话后切换流量。禁止用旧 Worker 继续写入新库。
