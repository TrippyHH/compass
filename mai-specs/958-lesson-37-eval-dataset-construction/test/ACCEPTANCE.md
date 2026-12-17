# 第 37 课工程验收

2026-12-18 · [联调步骤](../../../docs/guides/references/eval-datasets.md) · [数据生产与入库记录](../design/production/IMPLEMENTATION.md) · [AI 构建指南](../design/AI_DATASET_GUIDE.md)

## 交付范围

选练起点为 `lesson-36-checkpoint-20261217`，本课完成标签为 `lesson-37-checkpoint-20261218`。先从老师主线固定规格。学员可用一条业务候选验证建集、复核和版本冻结，再从公开输入重建两批验证题。

| 检查                      | 本次结果                                                                                                                                                   |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Web                       | Lint、类型检查、生产构建与 235 项单元测试通过。                                                                                                            |
| PostgreSQL 17 和 pgvector | 独立测试库 72 项集成测试通过。覆盖 `0013_workspace_permissions` 升级、空库安装、SQL 回放、权限、回滚与恢复。完整和增量 SQL 检查通过。                      |
| 浏览器                    | `sets37.spec.ts` 3 项通过。验证新建集合、标注、独立作答、冻结、重开、历史轮数筛选、取消复核、测试组隔离和 390 px 布局。                                    |
| 制题与核验                | 两组装包测试共 20 项通过。公开题位按 27 批、260 个题位、239 个母题和 280 个成员核对。离线包及金标准校验器分别拒绝 36 和 15 个反例。                        |
| Home 与离线阅读           | 跟课目录、工具包、资料清单与单课分发测试通过。在 1440 px 和 390 px 下切换 AX、AY、BX、BY，验证专题、原型、文档检索与提示词复制。离线打开两份阅读页和原型。 |

## 复验命令

在 Compass 根目录执行。装包脚本读取保存的模型输出，保留已有同版题包。数据库和浏览器脚本需要单独配置测试环境，按[浏览器验收说明](../../../apps/web/README.md#第-37-课浏览器验收)使用空的本地专用库。

```bash
lesson=mai-specs/958-lesson-37-eval-dataset-construction
node "$lesson/design/document/check-package.mjs"
node "$lesson/design/document/check-gold.mjs"
node --test "$lesson/design/production/pack.test.mjs" "$lesson/design/production/validation.test.mjs"
pnpm db:sql:check -F web
pnpm test -F web
pnpm test:integration -F web
```

## 如何解读数量

- **公开复建**。A01 共 7 题、8 个成员。B 新增 149 题、160 个成员。合计 156 道验证题、168 个成员，四集依次为 90、30、18、30。C080 复用一份题面，分流、搜索、回答各自复核。
- **课堂演练**。首批 8 个成员完成自动化教学签认，四个集合各有一个教学冻结版本。真实项目的专家复核、盲测资格和全量签认另行管理。
- **浏览器测试**。从公开题包选 90 道分流题，追加 3 条合成长对话和 60 道占位题。用它们检查筛选和封存。私有测试题、核验材料、授权记录和实际环境的长对话增补均留在受控环境。
