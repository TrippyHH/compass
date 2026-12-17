# 960 · 验收与复算

[四层报告](EVAL_REPORT.html)包含完整图表，支持离线打开。[Markdown 版](EVAL_REPORT.md)供课件引用。[配对数据](retail-960-paired.json)保存脱敏后的题库、回答、操作记录、评分和固定查询候选。复现实验请使用[新批次规程](replay/README.md)。

## 先读数据

每道题独立创建会话。O 和 N 分别标识旧版与新版，A 到 D 依次为关闭、预加载、完整配置和直接给定背景。Q 为回归，H 为新意图，V 为在 D 组施加的干扰或条件变化。主任务按意图配对，V 不参与总分或推断。

- `cases`、`controls` 和 `seeds` 给出原问题、金标准、要查的背景、替换关系和标签。金额来自本次核对的唯一授权数据源。工作区隔离用的探针内容不进入公开结果。
- `rows.NCQ05` 等键对应单次运行。`ref` 为脱敏运行标识，`inputHash` 为用户问题摘要。配置用代次和清单摘要共同识别。`firstTools` 为首个有通用工作工具的模型请求。`available` 要求搜索和详情同时出现。`searchAvailable` 只看搜索。两项均与纯回答轮区分。
- `recall` 保留工具类型、检索词、时点、条目代号和受限快照中可公开的统计项。逻辑工作步按带工具调用的助手消息计序，检索轮次按其中含搜索的消息计序。详情不额外消耗轮次。无快照时不填写候选、降级原因或耗时。候选中的 `noise` 表示存档干扰。
- `review` 为两次独立隐藏组别的内容判断。分歧时保留原始判词并复核。`answerOk` 是内容判定，`ledger_reads` 为成功取数回执数，`ok` 是结合执行约束后的完整交付判定。自然语言语义判定作为已冻结输入保存，统计程序不重新调用模型。费率按实际生成记录，未计费与零费用分开处理。
- `probes` 的每一行由规模、版本、检索方式和查询唯一定位。前 K 指标使用截断列表。服务异常保留在主实验分母中。10 条规模原探针的解析缺失标为 `lost`，未重跑，辅助组 `extra` 只含该规模下先前未执行的五个查询。预计算查询和现场查询不能混用。
- `rank` 为同候选、不同标签权重的离线回放。调优和留出按业务意图区分。标签匹配比例在脱敏前计算，候选按 Memory 原始次序保存。在线排序逻辑保持原样。
- `audit` 给出预检时间、版本摘要、激活策略、组别执行与计费核对。两版共用冻结业务快照与预置内容，运行库、会话和请求独立。原第 34 课报告只作为阅读时的历史参照。

## 离线复算

从 Compass 根目录执行。运行环境使用仓库锁定的 Python 和 ECharts 6.1.0。生成器使用安装在 pnpm 虚拟存储中的浏览器分发文件，把图表库、样式和图表数据嵌入 HTML。

```sh
report=mai-specs/960-memory-search-application/test
export PYTHONPATH=apps/agent
.venv/bin/python -B "$report/verify_report.py"
.venv/bin/python -B "$report/statistics960.py" "$report/retail-960-paired.json" work/960-summary.json
.venv/bin/python -B "$report/render.py" "$report/retail-960-paired.json" work/960-rendered
.venv/bin/python -B -m pytest -p no:cacheprovider "$report" apps/agent/tests/memory_eval/test_rank_replay.py -q
```

`render.py` 不指定参数时就地重新生成两种阅读版和 JSON。候选重放与指标由 [rank_replay.py](../../../apps/agent/tests/memory_eval/rank_replay.py) 提供。配对置信区间用意图为抽样单位，按新增、退化、持平的经验分布精确枚举自助重抽样，不依赖伪随机种子。显著性采用双侧精确 McNemar 检验。

## 发布和回退

新 Agent 节点具备兼容能力后才发布完整策略代次。实际本轮只在隔离的评测环境发布。启用前验证 PromptOps 发布预览和七份变更资产，包括路由说明。向量等待采用 1,500 毫秒的评测配置，项目兼容默认值仍为 250 毫秒。

回退先把等待值调回 250 毫秒以内并重载，再通过 PromptOps 选择引入应用片段前的完整快照，核对发布预览和确认哈希，执行恢复。新请求按原代次绑定。已绑定新策略的请求由兼容节点运行到结束。恢复新策略时选择对应的完整快照。不得用源文件同步覆盖手工修订。
