# 第 37 课 · 制题、核算与装包

[实施与验收记录](IMPLEMENTATION.md) · [首批独立核验](verify-first.md) · [导入命令](../../../../apps/web/db/main/README.md#导入草稿)

[分批计划](../GENERATION.md) · [离线包结构](../../spec/schema/offline-package-v1.schema.json) · [候选判据结构](../../spec/schema/gold-expected-v1.schema.json)

本批从 A01 中选了 7 个首轮题位，6 个母题族，8 个成员。Codex 在本次会话中按课程素材和任务卡重新编写了问题与候选建议，出题和拟稿使用同一会话。制题时可见课程参考资料。独立核验由另一会话先锁定答案后比对。首批 Web 复核使用教学账号演练，正式人工签认待办。脚本从保存的模型结果装包，不调用外部服务、Agent 或数据库。

| 题位       | 去向       | 素材和待核项目                                                                                                      |
| ---------- | ---------- | ------------------------------------------------------------------------------------------------------------------- |
| C008、C009 | E01 各一份 | `J-41-v1` 固定目录。共用华东前文，分别核对单值查询和跨区比较                                                        |
| C021       | E02        | `M-C021-v1` 核对 [M21 语料](../../spec/cases/E02.md#c021)的别名、区域和日期                                         |
| C028       | E02        | `M-C028-v1` 核对 [M28 语料](../../spec/cases/E02.md#c028)的用户归属、空集与禁返内容                                 |
| C049       | E04 普通   | `W-revenue-entry-v1` 按[交付与退货定义](../../spec/cases/E04.md#c049)核对冲减时间                                   |
| C076       | E04 循证   | `P-C076-v1` 需[营销只读身份](../../spec/cases/E04.md#c076)及受限操作回执                                            |
| C080       | E03、E04   | 两集共用题面。按[固定条件](../../spec/cases/README.md#一道题的三份金标)分别核对口径澄清、信息来源与 `R2-080` 的金额 |

材料引用是制题约定，实际可读性和版本由独立核验人确认。C080 的分录数、金额来自公开候选稿，需在指定快照复算。题包 8 条核验均为 `pending`，没有可信度签认。只选 A 轮题位和去向。A01 中另两道同族题 C053、C153，以及 C076 的 E03 和 C080 的 E01，已经在 B 波处理。

## 复建设定与检查

在 Compass 根目录运行。第一条 Node 命令将六份出题卡逐行输出到标准输出，下一条生成题包，再逐字节比对输出，最后运行 16 个装包测试。

```bash
production=mai-specs/958-lesson-37-eval-dataset-construction/design/production
node "$production/pack.mjs" A01 --cards
node "$production/pack.mjs" A01
node "$production/pack.mjs" A01 --check
node --test "$production/pack.test.mjs"
```

- [制题配置](A01.json)中 `cards` 给出业务事实和问法要求。`bindings` 保存槽位映射、资料引用、时间、权限和后续脚本。仅将 `--cards` 输出用作出题请求。
- [题面返回](A01.questions.json)按临时槽位组织。[判据提议](A01.proposals.json)按槽位和方法分别维护。`input_sha256` 取 `JSON.stringify({question,history})` 的 UTF-8 字节摘要。题面改变后，重新生成受影响的建议。
- [装包脚本](pack.mjs)按[分批清单](../generation-plan.jsonl)恢复去向、按[四集定义](../../spec/benchmark-plans.json)恢复集合计划，复核题位、特征、跨集引用和题面摘要，再用[现有校验器](../document/check-package.mjs)检查 Schema 和跨行约束。该过程只检查结构与一致性。
- 输出保存在 `work/lesson37/production/A01/`。`questions.json` 只含外部题号和可见输入，独立核验时按需另取授权材料。`question-cards.jsonl` 供查看制题任务。`manifest.json` 记录模型、提示版本、输入摘要、提议 ID 和装包摘要。`package.json` 是含候选判据的待预检草稿，只交给导入和复核环节。
- 同版输出有差异时停止写入。保留旧配置及生成结果，提升 `package_revision` 后写入独立目录，例如 `A01-v2`。题面修订还需提升 `source_revision`，重新做独立校验。已签认的材料按 Web 侧修订管理。
- [独立校验](verify-first.md)先锁定来源判断，再对照装包内容。确认 `needs_revision` 的处置后进入 Web。首批独立核验输出 15 条可挂载材料。

## 第二轮补齐验证组

先完成首批预检、导入、逐成员确认和四次发布，再重开 v1，核对 2 / 2 / 1 / 3 个成员。点击四个集合的「新建下一版」。确认草稿保留 v1 全部成员后导入 B 包，避免覆盖第一轮。

[模型问法](validation.questions.json)保存 149 道新问题。按母题保留业务对象、日期、人群、口径、上下文指代及易混意图之间的差异，剔除答案与内部编号。生成会话见过公开选题，按验证用途处理。[装包程序](validation.mjs)补充前文、分层、最低等级、检索条件和工具预算，按候选要求派生建议。[循证判据](evidence.mjs)记录时区、时间字段、精度、分子分母、追问脚本及缺数终态。改题后需重新核对相关建议、事实和材料。

```bash
production=mai-specs/958-lesson-37-eval-dataset-construction/design/production
node "$production/validation.mjs"
node --test "$production/pack.test.mjs" "$production/validation.test.mjs"
```

使用已配置只读连接且装有学员零售快照的独立环境。将 `RETAIL_SNAPSHOT_DB` 设为副本库名，输出在 `work/lesson37` 下。首次导出使用防覆盖模式。已有报告时可直接重跑最后一步。

```bash
(
  set -eC
  umask 077
  psql -Xq -d "$RETAIL_SNAPSHOT_DB" -v ON_ERROR_STOP=1 \
    -f "$production/../../spec/cases/retail-checks.sql" > work/lesson37/retail-facts.log
)
node "$production/check-ledger.mjs"
```

## 挂载材料并写入草稿

1. 按[工作区材料清单](../../../../apps/web/db/main/README.md#导入草稿)设置阅读人、有效期和独立的专项复核名单。由维护人保存 `BASE` 原清单。首装可用空 `materials`，已用清单要保留全部历史引用。`NEXT` 指向尚未存在的新文件。执行 `node "$production/register-materials.mjs" A01 "$BASE" "$NEXT"`，复核后将 Web 与导入脚本的 `COMPASS_EVALOPS_MATERIALS` 指向同一获准清单。第二轮改用 `B`，以首批清单为基础，合并十条零售核算说明。脚本拒绝同名异文和已撤销材料。
2. 依次使用 `work/lesson37/production/A01/package.json` 和 `work/lesson37/production/B/package.json`。凭据仅由服务端私有环境提供。每次运行 `node apps/web/scripts/evalops-import.mjs --file "$FILE" --tenant "$TENANT" --workspace "$WORKSPACE" --dry-run`，核对新增、复用、待审与每层缺口。再按[提交说明](../../../../apps/web/db/main/README.md#导入草稿)携带两个摘要显式提交。数据或工作区变化需重新预检。
3. 首包新增 4 个集合、7 题、8 个成员。第二包复用 4 个集合和 2 道题，新增 149 题、160 个成员。重放应取回相同映射。逐集通过「金标准」提交本人的独立判断，对照授权材料与建议，必要时退回补料。确认与发布始终由 Web 单独执行。
4. C 波只复用公开规格。真实母题、独立材料与映射保存在私有工作区。使用隔离凭据和独立库做预检、入库和重放，先保持未分配和曝光未知。当前数据的来源、数量与可用范围见[验收记录](IMPLEMENTATION.md)。
