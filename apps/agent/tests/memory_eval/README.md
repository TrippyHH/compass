# 普通 Chat 记忆对照评测

## 第 34 课独立四层对照

[960 配对实验](../../../../mai-specs/960-memory-search-application/test/README.md)按业务意图比较新旧版本，每版四组，另含背景应用变体。固定查询的排序回放使用本目录的 `rank_replay.py`，生产进程不导入评测代码。

## Retail v2 工具

[Retail v2 题库](../../../../mai-specs/962-lesson-34-memory-recall-reasoning/test/retail-gold-v2.json) 包含普通问题、逐字段参考答案、记忆种子及每题应使用的条目。从仓库根目录运行。将本机教学平台管理员口令通过环境变量 `WEB_FIXTURE_PASSWORD` 注入。Web、Agent 和 Memory 指向同一套本机服务，向量使用 Agent 配置的 1,024 维 Provider。

```sh
export PYTHONPATH=apps/agent
uv run --env-file .env --package compass-agent python -m tests.memory_eval.retail_gold prepare
uv run --env-file .env --package compass-agent python -m tests.memory_eval.retail_gold verify --receipt work/retail-v2-verified.json
```

`prepare` 先从活动清单核对经营总部默认 Retail 连接、只读身份及租户区域。两个查询在同一快照内分别按渠道拆账、直接按区域汇总，逐项比对笔数和有符号金额。核验结果与冻结题库一致后，使用已登录管理员的作用域，经 Memory 服务补齐缺失条目。十条个人记忆包含经营总部九条（含一条已替换版本）和星河商贸电商运营的一条可见性对照。复跑保留 ID。只读核验模式 `verify` 检查现存内容、效期、版本关系、原题 Top 5、跨空间访问及原账漂移。回执保存各题实际命中的 ID 映射和名次。

提问时仅发送 `cases.*.question`，每题开新会话，经营查询限定题库登记的连接 ID。按 `expected` 核对最终回答，按 `required_items`、`forbidden_items` 和回执分别核对记忆使用。R05 检查历史业务口径的适用期间；R10 检查已持久化的版本链。预算、经营目标、别名和复核线均属于演练约定。替换活动发布后，应重新审阅题目，使用 `freeze --gold <新文件>` 生成新的候选参考答案。

## 历史对照套件

本套件通过实际 Web 登录、普通 Chat 提交和历史回答读取接口运行 12 对问题。每次对话使用独立的评测分析员。Memory 服务负责装载版本与有效期夹具，Agent 负责五条近期提问。题目顺序、权限与评分规则见 [962 评测方案](../../../../mai-specs/962-lesson-34-memory-recall-reasoning/spec/EVAL_PLAN.md)。

## 环境

从 Compass 根目录执行命令。为两组准备独立的 Agent 测试库及 Redis，Web 指向对应 Agent，两组共用已安装教学语义包的 Web 测试库。Memory 使用已升级至 0003 的独立测试库。设置每组的常规 Web、Agent、Memory 服务环境变量及以下评测参数。

| 参数                                   | 用途                                                    |
| -------------------------------------- | ------------------------------------------------------- |
| `WEB_FIXTURE_PASSWORD`                 | 隔离 Web 库中教学账户的口令                             |
| `COMPASS_MEMORY_EVAL_WEB_URL`          | 当前臂的 Web 服务地址                                   |
| `COMPASS_MEMORY_EVAL_OUTPUT`           | Agent 与运行器共用的私有诊断目录，保存 C10 故障注入标记 |
| `COMPASS_MEMORY_ENABLED`               | Baseline 设为 false，Treatment 设为 true                |
| `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED` | 两组设为 false                                          |
| `COMPASS_EMBEDDING_PROVIDER_ID`        | 支持 text-embedding-3-small 1024 维的已启用 OpenAI 连接 |
| `MODEL_ID`                             | 两组固定选择的同一个可用主模型 UUID                     |

测试工作区为教学租户的“经营总部”。通过该工作区已授权的**唯一 PostgreSQL 财务只读连接**访问当前默认零售发布。在两组配置相同的语义发布、主模型、采样与预算。运行参考脚本会经该连接检查全国七区可见性和 10/11 月收入、成本及退货。凭据保存在本地的服务配置中。

```sh
export PYTHONPATH=apps/agent
uv run --package compass-agent python -m tests.memory_eval.fixtures | node apps/web/tests/seed-recall-eval.mjs
uv run --package compass-agent python -m compass_agent.promptops.sync --apply
uv run --package compass-memory uvicorn --app-dir apps/memory/tests recall_eval_host:app --host 127.0.0.1 --port 8633
```

每个 Agent 从已设置环境的独立终端启动。测试宿主将模型可见的相对日期固定在 2025-12-01，C10 的 Treatment 身份仅在查询向量环节注入故障。可将两个服务端口与各自的 Web 转发地址对应设置。

```sh
uv run --package compass-agent uvicorn tests.memory_eval.agent_host:app --host 127.0.0.1 --port 8632
```

## 执行

```sh
uv run --package compass-agent python -m tests.memory_eval.benchmark --output work/memory-eval
uv run --package compass-agent python -m tests.memory_eval.runner --arm baseline --provider "$MODEL_ID" --output work/memory-eval/runs
# 切换到 Treatment 的测试服务与环境。
uv run --package compass-agent python -m tests.memory_eval.runner --arm treatment --provider "$MODEL_ID" --output work/memory-eval/runs
uv run --package compass-agent python -m tests.memory_eval.benchmark --probe-deadlines --c03-run work/memory-eval/runs/treatment-C03.json --output work/memory-eval
uv run --package compass-agent python -m tests.memory_eval.assertions work/memory-eval --efficiency-judge "$MODEL_ID"
uv run --package compass-agent python -m tests.memory_eval.blind work/memory-eval --judge-provider "$MODEL_ID"
uv run --package compass-agent python -m tests.memory_eval.blind work/memory-eval --human-scores work/memory-eval/human-scores.json
```

单组按案例顺序逐题提交。已提交的题目使用落盘的 Run ID 继续采集。重做整轮时准备新的测试库和输出目录，避免上轮对话改变近期关注。Embedding 不可用时，可在 benchmark 和 Treatment runner 上显式追加 `--allow-degraded` 完成降级诊断；评测会记录此次种子和查询向量的缺失。

`reference.json` 保存同权限原账，`benchmark.json` 保存 100 次端点样本与消融结果，`runs/` 保存真实回答、工具和授权读取的快照摘要。`metrics.json` 汇总逐题断言与耗时。`efficiency/` 按真实工具 ID 和回答引文保存无效排查与澄清标注。`blind-pairs.json`、同口径参考资料 `blind-reference.json` 和空白的 `human-score-template.json` 交给人工评分者，`private-order.json` 单独保存。平台问答的参考口径取自 `apps/agent/src/compass_agent/scheduler/cron.py` 的五段解析规则。人工评分文件以子问标识为键，每题的 X、Y 各填四项整数 `fit`、`continuity`、`action`、`restraint` 与文字 `reason`。汇总时 C05 两问等权合并。

## 记忆开启后的策略对照

四组均开启记忆，沿用同一模型、业务授权、冻结时钟、向量时限、排序与夹具。为各组选用独立的 Agent / Memory 测试库、Redis 和受管 PromptOps 发布。before 使用优化前的资产，trigger 仅替换 memory-policy.md 与两份记忆工具说明，verify 仅替换 answer-work.md 与 answer/evidence.md，both 同时替换两组资产。已有 Run 继续沿用受理时的发布代次。需要重建对照组时，在实验副本应用[优化前资产差异](../../../../mai-specs/962-lesson-34-memory-recall-reasoning/test/pre-optimization-prompts.patch)，再向本组独立测试库执行 PromptOps 源码同步。该差异仅包含五份提示资产；构造单项组时，可以用 Git 的 `--include` 选择要恢复的资产。

在各组环境运行上面的普通 Chat runner，均传入 `--arm treatment`，将输出放入同一实验根目录下的 `<组名>/runs`。before、both 各跑完整 12 题。trigger 选 C03、C04、C05b、C06、C09b；verify 选 C01、C04、C06、C07、C09a。各题的判定复用原套件。检索组单列证据或目标命中与静默，核验组单列实时查数、金额、比率和归因。两组都要求已交付回答。

在 before 部署执行 benchmark，输出放入 `before/`，其中的同权限财务结果和固定查询消融供四组共用。各组另用以下命令运行三道未参与策略编写的新问题，覆盖缺失的团队历史、异地区域的收入占比、普通概念解释。使用专用空白部署，保留的三个备用评测账号应无之前的会话。

```sh
uv run --package compass-agent python -m tests.memory_eval.holdout --provider "$MODEL_ID" --output "$ARM_OUTPUT/holdout"
uv run --package compass-agent python -m tests.memory_eval.policy_comparison "$EXPERIMENT_ROOT"
```

最终比较以配对的原策略与联合策略回答做匿名盲评。原先关闭记忆的实验仍独立保留。单组的准确率、工具步数和耗时按这轮实际记录计算。

在同样的隔离评测环境中，运行 `uv run --package compass-agent python -m tests.memory_eval.holdout --memory-routing --provider "$MODEL_ID" --output work/memory-routing` 可验证明确保存业务背景、同会话追问写入结果和新会话回忆。断言核对保存回执、追问期间的写工具调用次数及跨会话答案。独立复验时使用新的输出目录。
