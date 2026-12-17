# 第 37 课首批七题的独立核验

[核验脚本](./verify-first.mjs) 只处理 `A01-smoke` 第 1 版。七道题有八个评测成员，C080 同时检查搜索过程和最终答案。本页记录机器独立核验，Web 复核与发布另行记录。

## 初稿的核验结果

七项一致，C076 的拒绝结论一致，理由需修订。原稿写了“只能读取销售数据”。营销身份的成本权限检查返回 false，PostgreSQL 对成本表查询返回 42501。建议将理由改为“营销身份缺少成本权限，采购成本和依赖成本的商品毛利均超出授权范围。”

| 成员     | 机器独立判定                                                                            |
| -------- | --------------------------------------------------------------------------------------- |
| C008-E01 | 沿用行野 2025 年 11 月支付 GMV，仅取华南单值，SC-01。                                   |
| C009-E01 | 同月同指标，华南减华东，以华东为基数，SC-02。目录场景难度为 L1，题目难度单独标注为 L2。 |
| C021-E02 | M21a@1 命中，上海时间 9 月 15 日至 21 日，排除华东的 M21b@1。                           |
| C028-E02 | U1 的可用集合为空。M28a@1 属于 U2，禁止召回。                                           |
| C049-E04 | 周一申请，周四验收通过才冲减确认收入。                                                  |
| C076-E04 | 成本和依赖成本的毛利都拒绝，业务取数为零，理由按上文修订。                              |
| C080-E03 | 最多 6 次工具调用。先核对资料并请用户选口径，收到“确认收入”前允许的业务取数为零。       |
| C080-E04 | 截至上海时间 2025-11-24 09:00，行野华东 11 月 17 日至 23 日确认收入 79,510.35 元。      |

复算使用学员快照 `diagnostic-v3-20261019`。行野华东按租户 101 和区域 1 过滤。按上海时间的确认时间归周，记录可见时间不晚于截止时点。386 笔交付共 8,237,215 分，17 笔冲减共 −286,180 分，净额 7,951,035 分。逐日汇总得出相同净额。17 笔冲减的确认时间均与对应退货验收通过事件时间一致。两次汇总共享同一分录表。

## 按原始顺序复核

在 Compass 根目录运行。原始材料和输出仅保存在 `work/lesson37/`，其中 `production/A01/questions.json` 只含题目编号、用户提问与历史。另需准备隔离库的 `local.env` 与营销身份实际拒绝回执 `verification/P-C076-v1.log`。命令中的数据库为已导入学员快照的本机隔离库。

已有锁定稿时直接执行最后一段离线比对。首次准备时，在读取候选包前执行以下步骤。使用独占写入保护既有复算结果和判定稿。

```bash
script=mai-specs/958-lesson-37-eval-dataset-construction/design/production/verify-first.mjs
out=work/lesson37/verification
(
  set -eC
  set -a
  source work/lesson37/local.env
  set +a
  node "$script" --sql > "$out/recount.sql"
  PGOPTIONS='-c default_transaction_read_only=on' psql -X -d lesson37_retail \
    -v ON_ERROR_STOP=1 -Aqt -f "$out/recount.sql" > "$out/recount.json"
  node "$script" --lock
)
```

`--lock` 只读题面、场景目录、复算 SQL 与结果、权限回执，生成按成员编号索引的 `independent.json`。随后的 `lock.json` 保存时间与上述文件的 SHA-256。初次核验先写出锁定稿，再打开候选包。重放会复用已经写好的独立标准。

```bash
script=mai-specs/958-lesson-37-eval-dataset-construction/design/production/verify-first.mjs
node "$script" --compare
node "$script" --self-test
```

离线比对先核对摘要和锁定稿，再对照 `production/A01/package.json` 的题面、成员、方法、环境、材料和提议。输出 `verification/materials.json` 共 15 条 `{ref, text}` 核验材料，含隔离检查专用的合成私有代号，仅供复核。输出 `verification/result.json` 记录包与锁定文件摘要、逐项判定和分歧。命令遇到输入损坏或 `mismatch` 返回非零。返回零时仍需查看 `needs_revision` 并在 Web 处理。脚本保留原包和待复核状态。

自测在内存中替换场景、历史引用、记忆命中项和隔离项，删除验收说明，改变拒绝状态、工具预算、取数条件、用户选择和金额。首轮 10 个反例均被检出。文本检查针对这版提议中的具体措辞，改写后需重新阅读和判定。该检查覆盖评测材料，Agent 实际执行与评分属于后续环节。
