# 复现独立的四层对照

本轮用隔离环境的私有脚本提交对话、核对服务回执并采集执行轨迹。这里提取了可复用的分组、单次提交和查询探针逻辑，供下一批使用。凭据、数据库供应、人工判分和私有调用轨迹留在评测环境。工具只依赖已有服务接口，不添加生产路由。

## 先固定输入

1. 先通过代码审查、单元和端到端验收，再分配一个新的批次 UUID 和空目录。把优化前后两份代码、各自的 PromptOps 代次、当前 Retail 分录摘要、授权范围、题库、评分规则与并发设置一同冻结。保留本地改动的源码快照，仅记录提交号会漏掉这些差异。
2. 每个版本各准备 A、B、C、D 四套隔离的 Agent 进程、测试库、Redis 命名空间和结果目录。绑定同一已获授权的 Retail 只读连接。每组只启用一个生成模型 `gpt-6.1-sol`，核对 Provider 及各条路由。使用已认证的同一平台管理员，在每次调用前核对租户和工作区。
3. 用独立 Memory 测试库预置约定、对照记录与干扰项。通过对应工作区的授权接口回读，核对内容、范围、当前版本、前版关系和有效期。跨空间对照记录放在另一个工作区。将当前空间可见的条目 ID 映射到题库键，不向模型展示键名。D 所需版本关系和受控变体在本地单独准备，不写回主记忆库。
4. 全组设 `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED=false`。A 另设 `COMPASS_MEMORY_ENABLED=false` 并监测访问次数，其他三组开启记忆。旧版 O 的 `COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS` 为 250，新版 N 为 1500。预检每组的模型、会话及运行记录，应无评测历史。

| 组别 | 能看见的材料                   | 需要核对的行为                                      |
| ---- | ------------------------------ | --------------------------------------------------- |
| A    | 本轮问题与获准的业务数据       | 记忆声明、注入、读取次数均为零                      |
| B    | 正常预加载                     | 与同版 C 对照注入材料，移除搜索和详情声明及操作提示 |
| C    | 正常预加载与真实在线读取       | 检查首个工作步声明、实际调用、候选和交付            |
| D    | 题目所需的已核验约定或受控变体 | 只注入 `oracle` 指定记录，金额仍从当期账本取得      |

## 在隔离宿主中使用

从仓库根目录运行。以下变量名只用于评测入口。把本目录以及目标版本的 Agent 源码加入该进程的 `PYTHONPATH`，先在协调进程构造一次计划，之后所有进程共享同一目录和批次号。

```python
import json
import os
from pathlib import Path
from uuid import UUID
from paired import Batch

bank = json.loads(Path(os.environ["EVAL_BANK"]).read_text(encoding="utf-8"))
plan = Batch(
    Path(os.environ["EVAL_PRIVATE_DIR"]),
    UUID(os.environ["EVAL_BATCH_ID"]),
    bank,
    provider_id=os.environ["EVAL_PROVIDER_ID"],
    scope={"tenantId": os.environ["EVAL_TENANT"], "workspaceId": os.environ["EVAL_WORKSPACE"]},
)
```

题库的 `cases` 和 `controls` 按题号索引，至少提供 `question`、`oracle`。前者用于全组，后者只进 D。`seeds` 以记录键索引，跨域项标记 `control_scope`。`probes` 存正例查询 `query`、必要项 `required` 和留出标记 `heldout`。从报告提取新计划时只保留这些输入，剔除原始成绩、派生统计和探针回执。每个问题只提交原问题正文。

每套宿主在启动前调用 `isolated`，退出后恢复原有函数。该测试夹具修改所在进程的工具选择、近期提问与服务访问行为，进程内只允许一个组，禁止用于共享运行节点。本次私有脚本关闭自动提炼和近期问题。整理后的夹具还拦截显式写、遗忘、D 越界注入与材料被预算截断等异常。

```python
from isolation import isolated

# serve 由宿主提供，整个服务生命周期都在 with 块中。
# D 的 request_for_run 只在该组的 Agent 测试库按 run_id 读取已受理的 request_id。
def host(group, serve, fixtures, owner, request_for_run):
    with isolated(plan, group, fixtures=fixtures, owner=owner, request_for_run=request_for_run):
        serve()
```

`fixtures` 的键与 `oracle` 一致，值为按 Memory 预加载格式准备的可见记录。当前版和前版要分别注明状态，保留必要关系。记录中不得包含当期账本实绩或验收答案。核查实际入模材料，特别是被路由提前直答、没有进入正常预加载的请求。

## 每题每组一次

使用已带会话和 CSRF 的 Web 客户端。客户端禁用提交重试。下例由协调器提供按组路由的 `clients` 和并发控制。固定顺序种子，各批内交错新旧版本。每次受理均建立新会话。

```python
for arms in ("BC", "AD"):
    for group, key in plan.order(arms):
        receipt = plan.submit(clients[group], group, key)
        # 用 receipt 中的 runId 与 sessionId 等待结果并保存分组回执。
```

- 请求 ID 由批次 UUID、组别、题号确定。发请求前以独占创建方式落盘，收到 202 后记录 Run 与 Session。多进程须共享支持独占创建的目录。
- 遇到 `FileExistsError`、超时或受理状态不明，先按该组 `requestId` 查询已受理记录。找到时只补回执。未确认的执行保留缺失标记，不删占位文件、不补提。所有预定任务都保留在分母中。
- 分别核对物理模型请求、工具调用、预加载、授权、终态和计费。隐藏组别后核算答案，再按实际读取判断过程。交由 [统计程序](../statistics960.py) 校验完整矩阵。问题变体与真实主任务分开计数。
- 本轮分批执行期间调整过提交速率，任务内执行时长、排队与总等待分别统计。解释耗时时要考虑本机负载和各组排队差异。

## 单独记录检索

固定查询使用独立 Memory 样本库，避免扩容改变主对话的记忆集合。在每个版本本地的 C 进程，用同一管理员的可信身份构造 `MemoryServiceClient`。查询向量与记忆向量须使用相同的 1024 维索引。每个样本规模只使用当时可见的当前记录构造 `visible`，以 ID 字符串为键、题库键为值。

```python
async def collect(client, version, size, query, visible, frozen_vector):
    for mode in ("lexical", "online", "cached"):
        row = await plan.probe(
            client, version=version, size=size, probe=query, mode=mode, visible=visible,
            vector=frozen_vector if mode == "cached" else None,
        )
        yield row
```

词法组不传向量。在线组走该版真实等待窗口和备用读取路径。预计算组只测已准备好向量后的读取。采集器保留候选顺序、通道、分数、实际向量参与和耗时。异常记录带 `error`，未采到的 `used` 留空。

本轮 10 条记忆的原查询出现回执解析错误。原组保留缺失，另外用该规模未执行过的 5 条留出查询单列 `batch="extra"`。100、1,000 条各用同一组 17 条查询。计算 [检索面板](../probe_metrics.py) 前，按 [离线重排](../../../../apps/agent/tests/memory_eval/rank_replay.py) 的 `coverage` 用冻结标签与查询补齐每个候选的覆盖度。缺失必要候选、进入候选但落在前五之外要分别统计。

## 纯单元验证

```sh
.venv/bin/python -B -m unittest discover -s mai-specs/960-memory-search-application/test/replay -p test_replay.py -v
```

该命令使用临时目录、模拟 Web 回执和模拟 Memory 客户端，覆盖并发防重、超时、隔离、受控注入、真实字典形状的解析和未知候选处理。它不会连接任何服务。
