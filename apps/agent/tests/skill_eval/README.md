# 经营归因 Skill 评测

从仓库根目录运行。默认读合成零售库的聚合快照 [retail.json](retail.json)，离线执行三组各 12 题，无模型费用。检查项未通过时返回非零退出码。逐题回执、生产技能轨迹、输入指纹、指标和交付文件写入未跟踪的 `work/l29/eval/`，可用 `--out` 切换目录。

```shell
uv run --locked --package compass-agent pytest -q apps/agent/tests/skill_eval
uv run --locked --package compass-agent python -m apps.agent.tests.skill_eval.runner
```

## 实库核对

按[合成数据导入说明](../../../../data/retail/README.md)在独立 PostgreSQL 数据库导入 `diagnostic-v3-20261019`。只给测试进程设置指向该合成库的 `SKILL_EVAL_RETAIL_URL`，不要将连接串写入仓库。下面的命令以只读事务执行 [extract.sql](extract.sql)，逐字段比对快照后复跑。默认快照只含合成业务聚合、口径和公开演练材料，不包含原始订单或身份标识。

```shell
uv run --locked --package compass-agent python -m apps.agent.tests.skill_eval.runner --live
```

实库核对固定租户 101 和上海时区。先按单汇总支付及退款，避免一单多次支付导致重复；以确认时间汇总带符号的收入和成本，按品类回算毛利并与原始分录对账。归因拆解和补数窗口详见 [analysis.py](analysis.py)。快照漂移时先核实导入包、时区、业务范围和查询差异，不能用新的观察值自动覆盖 [dataset.json](dataset.json) 的预期。

## 实验口径

- `v0` 不提供 Skill。`v1` 将同一资产包连同声明与所有子文件合并为每题必发的长指令。`v2` 通过生产 `parse_packages`、`SkillSession.freeze/load/trace` 真实加载，并在需要的题目上读取一份匹配的子手册。
- [离线客户端](harness.py)只接收题目、权限、手动选择和当前指令。规则策略依据可见指令选择是否拆分结构、检查水位、对齐队列和复核事件。回放业务工具基于同一批实库聚合值进行计算。题号仅隔离写盘目录。独立[评分器](metrics.py)持有预期路径与数值，按两位小数允许 0.011 的差异，布尔和文本精确匹配。
- 触发定义为获得 L2 主干，轨迹达标要求依次核口径、只读匹配分支、量化和验真。全量预置会消耗全部正文，但没有选择性 L3 记录。根因按每题命中字段比例等权平均。评分器会重新计算成绩，忽略旧记录里已有的得分。文件完整性检查本地落盘、格式、摘要和数值一致性，数据库回读和授权另由集成验收检查。
- 延迟为预载实库快照后，从接收到完成离线题目的本机墙钟耗时，含技能装配及文件读写。工具和轮次统计的是客户端回放操作。Token 以 UTF-8 字节数除以 3 上取整，技能内容按首次注入计一次，模型输入按每次发送的完整上下文累计。L1 单独计可见目录项，XML 外框计入总输入。前缀复用按前次请求逐字匹配的令牌估计，未调用计费模型。示例单价为百万输入、缓存、输出各 1、0.1、3 美元，可用 `--input-usd`、`--cached-usd`、`--output-usd` 覆盖。
- 这套对照能检测加载、内容、算术、越权输出、交付和指令成本退化。规则策略无法评估真实模型自主选工具的正确率，也无法预测供应商延迟或实际缓存账单。
