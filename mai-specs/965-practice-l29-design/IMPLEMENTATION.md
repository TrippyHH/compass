# 第 29 课内置技能实现记录

[简报](BRIEF.md) · [设计复核](review/design_review.md) · [业务验收](test/ACCEPTANCE_REPORT.md) · [代码评审](review/code_review.md)

## 起点与范围

个人 `practice/L28` 的 `98f4292296be03cc7e5b4a5cc21a92edc0ed9330` 为分支起点。需求与方案来自课程版本 `5d3d557eb8d9` 的 [PRD](spec/PRD.md) 和 [设计](design/TECH_DESIGN.md)。保留设计目录中的参考基准，个人实测数字以[本次对照实验](test/SKILL_EVAL.md)为准。插件市场沿用上课的入口和权限，技能市场页继续显示未启用。

## 从发布到回答

1. [技能包解析器](../../apps/agent/src/compass_agent/skills/package.py) 负责短名归一化、保留字、YAML 字段、工具、引用图和层级预算。归因技能的 [主干规程](../../apps/agent/src/compass_agent/prompts/skills/anomaly_attribution/SKILL.md) 按需引用毛利、GMV 或履约分支。发布和回滚以 PromptOps 中的完整清单为准。
2. [快照物化](../../apps/agent/src/compass_agent/skills/bundle_sync.py) 将字节摘要和文件一并写入临时目录，原子改名后验证胜出副本。缓存遇到损坏或写入失败时读取已发布正文。后台每小时仅检查内置分区，保留最近 16 代、当前发布及非终态运行绑定代次。
3. [输入框](../../apps/web/src/components/analysis-composer.tsx) 和 [目录接口](../../apps/agent/src/compass_agent/api/sessions.py) 配合。输入 `/att` 选择技能，最多保留两项。服务端在工作入口按业务域、当前授权和数据连接重新筛选。手选在首轮注入主干，场景提示及模型自主选择通过 `load_skill` 逐层加载。快查只展示摘要。
4. [运行状态](../../apps/agent/src/compass_agent/skills/runtime.py) 记录激活顺序、已读文件和工具交集。[上下文投影](../../apps/agent/src/compass_agent/context_runtime/model_step.py) 在 Worker 更换后恢复已接受的工具顺序。提前提交结论时检查指标口径、拆解与文档检索。有预算时最多要求补证一次，材料不足时保留缺口。
5. [沙箱采集](../../deploy/sandbox/collector.py) 与 [宿主校验](../../apps/agent/src/compass_agent/tools/artifacts.py) 共同限制文件名、格式、链接、大小与数量。技能产物沿用 `agent_artifact` 和运行来源授权。前端[每次预览或下载](../../apps/web/src/components/skill-artifact.tsx)再次请求并校验长度及摘要。仅当前执行周期有效的临时来源不能在运行结束后重放，长期交付须使用能重新核验授权的来源。
6. [观测聚合](../../apps/agent/src/compass_agent/context_ops/queries.py) 先按租户、工作区和可见成员选取运行，再统计曝光、激活、深读、首次核验、补证和附件。管理员可按成员和场景筛选并定位异常步骤。评测的样本与目标答案位于 [tests/skill_eval](../../apps/agent/tests/skill_eval/README.md)。

## 部署与回退

- Agent 主库由 `0022` 升至 [0023](../../apps/agent/migrations/versions/0023_skill_observability_summary.py)。先备份并停止旧 Worker，再运行 `pnpm db:migrate -F agent`。离线部署可使用 [区间 SQL](../../apps/agent/db/main/sql/upgrades/0022__0023.sql)。Web 无新增业务表。
- 空库应先在 PromptOps 导入并发布初始资产。已有库先运行 `uv run --locked --package compass-agent python -m compass_agent.promptops.sync` 预览，核对本地编辑后再用 `--apply` 发布。保留旧代次供在途运行恢复。新旧进程分别使用对应的契约和执行策略。
- 启用沙箱时重新构建含本课 runner 与 collector 的计算镜像。Agent 与 NAS 使用独立的 `compass-skills-bundles` 卷。按 [卷管理脚本](../../deploy/sandbox/volume_admin.py) 创建指向 `:/skills` 的只读卷，计算侧挂载 `/mnt/skills`，清理仅作用于工作卷。无沙箱时可走本地缓存和 PromptReader。
- 仅规程有误时在 PromptOps 回滚，回滚会创建新代次。需要退回旧服务时停写并将升级前备份恢复到独立库，保留匹配的密钥及旧版本服务，核验数据库版本、凭据与会话后切换。禁止将升级前后进程混用。
