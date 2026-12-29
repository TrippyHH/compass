# 第 29 课业务验收报告

[需求简报](../BRIEF.md) · [测试计划](TEST_PLAN.md) · [实施记录](../IMPLEMENTATION.md) · [代码评审](../review/code_review.md)

2026-12-28 至 29 日在个人 `practice/L29` 分支执行，比较起点 `98f4292`。测试使用隔离 PostgreSQL 17 库、真实 OpenSandbox、Chromium 和本地教学账号。生产代码与测试数据分开存放。以下分列系统实跑、受控回放和离线评估的观察结果。

## 业务证据

| 用例 | 对应标准 | 观察与结果 |
| --- | --- | --- |
| TC-01 发布门禁 | AC-01 | 通过。14 份非法草稿预览报错，提交均返回 422，当前代次不变。合规发布 g1、更新 g2、回滚 g3，恢复的 5 份正文与 g1 相同。详见[发布记录](SANDBOX_ACCEPTANCE.md)。 |
| TC-02 物化与恢复 | AC-01 | 通过。4 进程竞争发布，40 次冷物化 P95 为 8.831 ms，400 次已存在快照核验 P95 为 0.439 ms。两代手册在实际 NFS 只读挂载上可读，写入、删除、覆盖均被拒绝。单测覆盖 19 代清理、保留活跃旧代次和缓存损坏时降级。 |
| TC-03 选择与权限 | AC-02 | 通过。目录授权不足返回空，绕过菜单提交技能在首次模型请求前失败。财务域在无检索和指标注册表的用例中仅解锁 `database_query`。手选别名被归一化，输入法、命令键盘操作、最多两枚胶囊和删除重选通过[浏览器复验](UI_ACCEPTANCE.md)。 |
| TC-04 逐层加载 | AC-02 | 通过。快查未加载主干。场景提示轮的前四个模型请求首条消息一致，实际调用依次返回主干、公式树、同轮已读。无提示的自主调用和手选分别登记触发来源。审批暂停后另一 Worker 恢复相同工具顺序和已读状态。另在暂停期通过 PromptOps 发布新版毛利手册，确认新一代正文已变，恢复后的运行仍返回旧代次与同轮已读标记。 |
| TC-05 归因与补证 | AC-03 | 通过。真实零售快照核算 7 月与 8 月净毛利率为 42.51% 和 39.96%。纯率效应约 −0.86 个百分点，结构效应约 −1.69 个百分点。高毛利户外外套权重从 62.9% 降至 26.9%。核对同期证据后不支持全线降价的推断。运行中缺少口径与事件证据时，第一次提前交付触发补证，第二次给出带缺口的结论。剩余一步时不重试。 |
| TC-06 文件交付 | AC-03 | 通过。真实查询、计算、采集、持久化与读取详见下文。采集边界覆盖伪装文件、软硬链接、数量与字节上限。浏览器校验四类预览、下载、同长损坏及撤权反馈。 |
| TC-07 观测与隔离 | AC-04 | 通过。受控的三条真实 Run 产生 3 次曝光、2 次激活、1 次深读和 0 次首次核验通过，触发来自手选和场景各一次。另一组自主加载实际关联 4 份产物。异账号伪造成员筛选与跨工作区查询均为 0，授权管理员筛选为 2。另用固定窗口核对筛选、补证下钻、旧数据和空态。 |
| TC-08 对照实验 | AC-05 | 通过。12 题 × 3 组，16 项评分检查通过。v2 快查误触发 0/2，正例根因字段召回率从 44.98% 升至 100%，单分支轨迹合规 10/10。平均技能载荷从 1,957 降至 811.25 个估算 Token，下降 58.55%。见[评测口径和误差](SKILL_EVAL.md)。 |
| TC-09 数据与交付 | AC-06 | 通过。迁移、恢复、构建及冒烟结果见下文。Web 未引入技能表，插件市场预留入口保持原状。 |

## 真实计算和权限复核

[集成用例](../../../apps/agent/tests/test_l29_integration.py) 将实库核算得到的 48 行品类数据写入隔离测试表。使用受行级权限约束的只读连接查询数据，按月将有序明细送入真实 OpenSandbox。沙箱重新计算 Kitagawa 分解、校验账面毛利和分解残差，生成四个文件。Agent 通过独立采集容器取回文件，校验后写入 `agent_artifact`。生产读取接口返回的原始字节和摘要与宿主侧预期一致，来源引用非空。连接版本变更后复用相同标识，四次读取均为 403。

| 文件 | 字节 | 用途 |
| --- | ---: | --- |
| `attribution-report.md` | 153 | 基期、当期和两项贡献 |
| `contribution-breakdown.csv` | 58 | 纯率和结构贡献明细 |
| `snapshot.json` | 311 | 指标、权重、计算明细 |
| `waterfall.png` | 662 | 基线、增量和终值 |

首次用普通查询产生的临时来源试验，离开当前执行周期后受到来源保护。复验改用可持续复核租户及区域权限的零售连接，保留临时查询的既有访问限制。真实技能卷挂载和禁止写入另在[独立 NAS 验收](SANDBOX_ACCEPTANCE.md)中验证。

## 数据库与交付检查

- [原生迁移与 SQL](../../../apps/agent/tests/test_l28_database_integration.py) 及 [ContextOps 集成](../../../apps/agent/tests/test_contextops_integration.py) 共 15 项通过。覆盖原生与 SQL 空库等价、0020 至 0022 多种升级起点、拒绝错误版本、凭据保留、0021 和 0022 独立恢复及再次升级。另对 0022 预置一条历史摘要，两条迁移路径均保留原正文决策、90 个入选 Token 和第 9 代标识，新增触发方式为 `none`，已激活列表为空，技能 Token 为 0。
- `pnpm --dir apps/agent db:sql:check` 一致。专用库 `pnpm db:migrate -F agent` 和 `pnpm db:seed -F agent` 各执行两次。首次空库没有 PromptOps 基线，技能目录返回 503。按既有流程发布初始资产后重新验证，真实登录及技能目录返回 200 和 `private, no-store`，`pnpm smoke` 通过 Web → BFF → Agent → PostgreSQL 链路。
- `pnpm build` 6/6 通过。全仓检查使用从个人 L28 创建的独立工作树，以 `git write-tree` 逐次比较暂存内容，排除本地学习笔记。检查范围包括 `pnpm contracts:check`、格式、依赖边界、应用 lint、类型和测试。

### 检查结果

`pnpm check` 16/16 项任务成功，契约与 Python 源一致，Ruff 核对 613 个文件。工具 59 项、Home 36 项、Web 177 项、Memory 1 项、数据生成 36 项通过。Agent 默认套件 609 项通过，8 项 PostgreSQL 用例默认跳过，10 条第三方类型声明警告。另以 `COMPASS_PROMPTOPS_POSTGRES_TEST=true` 启用并运行上述 8 项，全部通过。工具脚本在仓库缺少可选的本机编辑器 Hook 时自动跳过 13 项，未计入通过数。L29 真实集成单独运行 3 项通过，最终版 Chromium 16 项通过。

## 复现与边界

在准备好项目专用 PostgreSQL 测试连接和 OpenSandbox 测试卷后，从仓库根目录运行以下命令。计算镜像使用本课 [runner](../../../deploy/sandbox/runner.py) 和 [collector](../../../deploy/sandbox/collector.py)，环境变量沿用现有集成测试约定。不得指向业务库。

```sh
uv run --locked --package compass-agent pytest -q apps/agent/tests/test_skill_loading.py apps/agent/tests/skill_eval
uv run --locked --package compass-agent pytest -q apps/agent/tests/test_l29_integration.py
uv run --locked --package compass-agent pytest -q apps/agent/tests/test_l28_database_integration.py apps/agent/tests/test_contextops_integration.py
pnpm check
pnpm build
pnpm smoke
```

模型决策和部分授权在 Agent 用例中由受控回放提供。浏览器使用真实登录和界面，按用例控制对话及观测响应。实库归因、跨源证据核验、沙箱计算和浏览器交互分层验证。未调用付费模型，评估结果不能外推为供应商的开放问答表现。11 月、12 月支付额各比设计样例有 0.10 元差异，实测按原始流水计，两期差额不变。
