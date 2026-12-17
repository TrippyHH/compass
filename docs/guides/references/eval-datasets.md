# 评测集构建与复验

先用第 36 课的一条候选样本建集，体验从「待确认」到冻结 v1 的完整流程。再用第 37 课的七道公开题练习装包，观察同一道销售额问题如何在两个集合里得到不同的判据。

[返回第 37 课手册](../lessons/lesson-37.md) · [逐课联调配置](integration.md) · [借助 AI 构建评测集](../../../mai-specs/958-lesson-37-eval-dataset-construction/design/AI_DATASET_GUIDE.md)

## 准备个人工程

连续跟课沿用个人工程，单课选练从 `lesson-36-checkpoint-20261217` 起步。两种方式首次准备都从老师 `main` 固定本课规格。先在起点跑已有测试，完成第 37 课开发后再运行本页新增命令。

按[数据库隔离说明](database-isolation.md)核对个人练习库，备份原库并记下候选数。首次搭建先完成[本地开发准备](../../local-development.md)。已有环境暂停评测集写入，从 Compass 根目录执行下面的命令。

```sh
pnpm db:up
pnpm db:migrate -F web
pnpm db:sql:check -F web
pnpm start
```

本课将 `web/main` 从 `0013_workspace_permissions` 升级到 `0014_evalops_sets`。锁等待超时先排查并发写入，确认版本后重试。需要固定 SQL 或恢复旧库时见 [Web 迁移说明](../../../apps/web/db/main/README.md#第-37-课-评测集与金标准)。

请平台管理员在「组织设置 → 成员与组 → 配置权限」为练习账号授予目标工作区的「EvalOps 管理」。沿用 Web 与 Agent 的内部服务凭证，核对旧运行样本数量及来源回查结果。

## 用一条已有候选冻结 v1

从「管理与治理 → EvalOps → 候选样本库」选一条自己有权查看的业务运行。没有候选时，按[第 36 课取样步骤](evalops.md)发起「上周销售额是多少？」并等任务结算后入库。通用集合可以直接使用这条运行样本，无需安装离线题包。

1. 切到「评测集 → 新建评测集」，名称填「销售额口径回归」，用途选「回归评测」，加入分组选「验证集」，候选来源选「业务运行」。勾选刚才的题，点击「创建草稿」。
2. 在「操作 → 标注」核对主场景、指标与来源。题面出现销售额且未指定口径时，标明指标来自提问，记录歧义。保存后点击对应的业务场景或难度，列表和匹配数应同步变化，再次点击取消筛选。
3. 先点「发布预检 → 开始预检」，查看未确认预期的提示。回到题目，点「独立作答」，写下你认为合格回答必须满足的条件，先暂存、刷新，再提交独立稿。
4. 以这道题为例，若可见指标包含支付 GMV 和确认收入，且前文没有限定口径，可把「先询问用户使用哪种口径，确认后再按相应日期字段统计」列为必备要点。按实际题面填写成稿说明，保存判定稿，填写复核说明并「确认预期」。
5. 再次预检，通过后「确认发布」。点「新建下一版 → 创建草稿」，从「查看版本」切回 v1，核对原题和已确认的金标准仍可查看，冻结版没有修订入口。

## 用公开题复建首包

在含本课完整 `spec/`、`design/` 和 Web 依赖的工程里执行。下面使用老师工程中的目录名。个人需求编号不同，替换第一行路径。X 路线只带入了需求，可在完成自测与首次评审后，另用参考工程做这次对照。

```sh
production=mai-specs/958-lesson-37-eval-dataset-construction/design/production
node "$production/pack.mjs" A01
node "$production/pack.mjs" A01 --check
node --test "$production/pack.test.mjs" "$production/validation.test.mjs"
FILE=work/lesson37/production/A01/package.json
```

装包读取已保存的生成结果，无需模型或数据库。首次生成后，再次校验应逐字节一致。若同版内容变化，保留已有输出，修订题源或题包后使用新版本。独立核验人先看同目录的 `questions.json` 和获准资料，锁定判断后再打开含建议的 `package.json`。

| 验收点        | 在空练习工作区的预期                                                             |
| ------------- | -------------------------------------------------------------------------------- |
| 题源与成员    | 7 道题、6 个母题族、8 个成员，8 份建议待复核                                     |
| 四个集合      | JEV 意图分流 2 条、Memory Search 2 条、Agentic Search 1 条、端到端回答 3 条      |
| C080 同题跨集 | 搜索集检查澄清顺序和取数时机，回答集检查所选口径、时间窗和金额。两份判据分别复核 |

## 有授权材料时导入草稿

**先核算，再挂载材料。** 参照[首批独立核验](../../../mai-specs/958-lesson-37-eval-dataset-construction/design/production/verify-first.md)，使用[零售教学快照](retail-data.md)的隔离副本、营销角色的实际成本查询拒绝回执和路由目录，生成 `work/lesson37/verification/materials.json`。首批应有 15 条材料。缺少授权或材料时，保留装包结果，先完成前面的通用集合练习。

请材料维护人按[导入说明](../../../apps/web/db/main/README.md#导入草稿)准备工作区 JSON 清单。`tenantId`、`workspaceId` 填目标 UUID，`readers` 包含导入人和复核人的用户 UUID，`expiresAt` 设置有效截止时间，首次挂载可将 `materials` 设为空数组。需要 Gold 的题还需在 `roster` 登记获准复核人的 `actor`、`methods` 和 `revision`。`BASE` 指向原清单，`NEXT` 指向尚未创建的新文件，均用受控目录的绝对路径。

```sh
node "$production/register-materials.mjs" A01 "$BASE" "$NEXT"
```

核对清单后，让 Web 进程和导入终端的 `COMPASS_EVALOPS_MATERIALS` 指向同一份新文件。修改启动环境后重启 Web。导入终端另行注入 `WEB_DATABASE_URL`（Web 运行账号）和 `COMPASS_EVALOPS_SESSION`（本人的有效会话令牌）。`TENANT`、`WORKSPACE` 使用上述 UUID。保密配置只留在本机，避免写进命令参数、日志或题包。

```sh
node apps/web/scripts/evalops-import.mjs --dry-run \
  --file "$FILE" --tenant "$TENANT" --workspace "$WORKSPACE"
```

预检后刷新页面，集合数应保持不变。按上表核对 `added`、`reused`、`pending` 及 `draft_coverage` 的缺口。确认目标工作区后，将本次返回的 `content_digest`、`plan_digest` 分别赋给 `CONTENT`、`PLAN`，再提交。

```sh
node apps/web/scripts/evalops-import.mjs --apply \
  --file "$FILE" --tenant "$TENANT" --workspace "$WORKSPACE" \
  --expect-digest "$CONTENT" --expect-plan "$PLAN"
```

重复提交原包与原摘要应返回 `replayed=true`，批次和映射保持不变。回执中的新增数沿用首次结果。题包、清单、权限或草稿变化时，重新预检并核对差异。

## 复核与对账

- **核对一条金额。** C080 在上海时间 2025 年 11 月 24 日 09:00 回看行野华东 11 月 17 日至 23 日。用户选定「确认收入」后，快照 `diagnostic-v3-20261019` 中 386 笔交付共 82,372.15 元，扣除 17 笔冲减共 2,861.80 元，净额为 79,510.35 元。搜索判据还要求选定口径前业务取数为零。
- **修正一条建议。** 验证集直接显示 AI 金标准和「待复核」。打开「复核」再取消，确认数应保持不变。C076 选择「修订预期」，按实际权限回执把拒绝理由限定为采购成本和依赖成本的毛利超出权限。保存判定稿，由获准人员点「复核通过」并确认后再检查进度。材料过期、撤销或缺失时，先核对授权与版本，再复核受影响的题。
- **验证访问范围。** 使用另一工作区的账号确认看不到本集。撤销测试成员的 EvalOps 权限后刷新，列表和详情应拒绝访问。已有封存测试组时，切到「测试集」只能看汇总分布和进度，题面、金标准与操作入口均隐藏。
- **扩充验证组。** 四集逐一复核并冻结 v1 后，各建下一版，再按[分批复建说明](../../../mai-specs/958-lesson-37-eval-dataset-construction/design/production/README.md)处理 B 包。它新增 149 道题、160 个成员。两批合计 156 道去重题、168 个验证成员。私有测试题、核验回执与本地追加的长对话另行管理，公开包的验收以这两批为准。

在个人验收记录中分别写下已完成的建集、装包、导入、复核和冻结步骤，记录样本数、成员数、版本及未通过原因。教学演练和正式专家签认分开记录。

要验证 5、10、20 轮历史对话及测试组隔离，可按[第 37 课浏览器验收](../../../apps/web/README.md#第-37-课浏览器验收)启用公开测试夹具。只在专用测试库使用合成占位题。
