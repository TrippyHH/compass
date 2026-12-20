# 第 18 课学习笔记：统一工具执行与 Sandbox

> **适用基线**：前置基线 `compass/L17-complete`（提交 `d0d4f39`）→ 官方完成点 `compass/L18-complete`（提交 `7db8838`）｜ 当前工作区核对分支 `practice/L25`（保留本课核心 `tools/`、`deploy/sandbox/` 与 `0008` 迁移，并在此基础上演进了后续课次）\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课把 Compass 里散落的工具调用彻底收口为一套**“统一安检大厅 + 三种执行通道 + 租约制隔离沙箱”**——每次任务启动冻结一份包含内置工具与个人 MCP 的不可变目录，由 `ToolDispatcher` 统一做参数/权限/审批预检与串并行调度，再把不可信 Python 代码送进断网、无特权、计算与取件物理分离的 OpenSandbox + NFS 沙箱，实现**越权不放行、待审零派发、断网不泄密、断联不漏槽**。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（三个真实翻车现场）

前几课里，Agent 已经能在单进程里跑通“模型出 Tool Call → 查 Retail 数据库 → 拿结果回答”的闭环；但只要往企业级真实分析多走一步（跑 Python 绘图、同轮并发调多个工具、接用户自己的外部 MCP 工具），简单写法会在三个地方立刻翻车：

1. **在 Agent 进程里直接跑模型写的 Python（相当于“把陌生人放进厨房直接拧煤气”）**：如果图省事直接用 `exec()` 或本地子进程跑模型生成的绘图脚本，代码里随便写一句读取环境变量就能顺走数据库密码和模型 API Key；写个死循环或内存炸弹能直接把整个 Agent 服务打挂；发个内网请求还能顺藤摸瓜扫到同机房数据库或云厂商元数据接口。
2. **同轮多工具 + 审批/失败搅成一锅粥（“审批还没批，旁边的工具已经跑完了”）**：模型一轮同时发出 3 个工具调用——前两个是查数，第三个是带外部写入副作用的动作（或配置刚被撤权的远端工具）。如果没有“全批先过安检再放行”的机制，前两个调用已经占了并发槽位、扣了预算甚至跑完了，最后才发现整批要暂停等人工审批；并行跑完后如果按完成先后回填，结果还会张冠李戴挂到错误的 `ToolCall ID` 上。
3. **沙箱断联成僵尸、直接拷图被偷家（“黑箱收不回 + 软链接越界读”）**：容器创建请求发出去后网络抖动丢了回包，如果盲目重试，后台会悄悄多出一个无人认领的容器，很快把机器和存储槽位吃空；而如果直接从刚跑完不可信代码的同一个容器里把 `/workspace/chart.png` 读回 Agent，恶意代码可以提前把它换成指向系统文件的符号链接，或者在读取中途持续篡改文件内容。

### 1.2 核心术语大白话速查表

> 这些词在技术方案、源码和排查日志里会高频出现，花 1 分钟看懂大白话含义，后面读原理和代码就完全不费劲。

| 术语 / 缩写                                             | 大白话解释                                                                                                                                                            | 在第 18 课里的作用                                                                            |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| **执行绑定 (`ExecutionBinding`)**                       | 工具代码到底跑在“哪间屋子”里，共三种：`in_process`（Agent 进程内受信函数）、`sandbox`（隔离 Python 容器）、`mcp`（远端用户工具服务）                                  | 只管“去哪跑、怎么收尸”，不管业务副作用和审不审批                                              |
| **执行策略 (`ToolPolicy`)**                             | 两把独立标尺：`effect`（副作用：只读 / 本地临时产物 / 外部写入 / 未知）+ `approval`（审批：`none` 免审 / `required` 必审）                                            | 把“跑在哪”和“危不危险”彻底拆开；所有外部写入和未知副作用强制必审                              |
| **批次策略 (`ToolBatchPolicy`)**                        | 同轮多个工具怎么排队：`mode`（`serial` 串行 / `parallel` 并行）+ `failure_mode`（`stop` 遇错即停 / `continue` 独立项继续）                                            | 由服务端配置决定，默认 `serial + stop`，模型无权篡改                                          |
| **不可变 Run 目录 (`ToolRegistry`)**                    | 任务启动那一刻拍板定下来的“本轮可用工具清单”，带唯一指纹 `catalog_id`                                                                                                 | 模型看到的声明列表和 `Dispatcher` 实际查表用的是同一份冻结快照，本 Run 内不热增删             |
| **清理四态 (`CleanupState`) 与槽位隔离 (`Quarantine`)** | 每次调用收尾只有 4 种状态：`not_started`（没启动）、`confirmed`（本地/容器已确认删干净）、`remote_managed`（远端 MCP 正常回包）、`unconfirmed`（断联/超时没确认结局） | 只要出现 `unconfirmed`，立刻锁死该并发槽位不归还，并叫停本 Run 后续派发，绝不放任未知资源失控 |
| **OpenSandbox + NFS-Ganesha**                           | OpenSandbox 负责管容器生死与执行命令，NFS-Ganesha 提供网络共享卷池（本地预置 16 个 64 MiB 独立工作卷槽位 `slot`）                                                     | 实现“计算容器随用随毁、工作文件独立保留 24 小时”，且 Agent 进程完全不碰 Docker Socket         |
| **只读取件容器 (`Collector`)**                          | 等跑完用户代码的**计算容器确认删除（404）后**，再新起一个受信只读容器去固定路径取 `result.json` 和 `chart.png`                                                        | 彻底掐断“边读边写”和符号链接穿越攻击，把受管校验与不可信执行物理切开                          |
| **分配租约与阶段围栏 (`sandbox_allocation`)**           | 数据库里记录每次沙箱租用的“房卡”，带阶段 `resource_phase`（`compute`/`collect`/`inspect`/`clean`）和单调递增版本号 `resource_seq`                                     | 保证多副本配额一致、创建丢回包可核对、过期协程写回直接被拒                                    |
| **MCP (`Model Context Protocol`) 与 `PinnedTransport`** | 统一接入外部工具的标准协议（本课用 Streamable HTTP）；`PinnedTransport` 是 DNS 解析校验完合法 IP 后直接锁死该 IP 建连的传输层                                         | 让用户接自己的外部工具，同时用“白名单 + 锁 IP 拨号 + 禁重定向”防住 SSRF 与 DNS 重绑定攻击     |

### 1.3 整课全景图（一次请求如何走过“统一安检 + 三通道执行”）

```mermaid
flowchart TB
  Start["Run 启动：读取可信用户、租户与工作区"] --> Discover["发现个人 MCP 连接 + 合并内置工具目录"]
  Discover --> Freeze{"检查上限：最多 16 个工具且总声明 <= 64 KiB？"}
  Freeze -->|"超限或必需 MCP 失败"| AbortRun["模型调用前直接中止 Run 并报错"]
  Freeze -->|"通过"| FrozenReg["冻结不可变 ToolRegistry 与 catalog_id"]
  FrozenReg --> ModelCall["主模型生成本轮 Tool Calls"]
  ModelCall --> Preflight["dispatch_batch 全批预检：查工具名、参数、权限、版本、审批"]
  Preflight --> WaitGate{"本批存在任意待审批项？"}
  WaitGate -->|"是"| PauseAll["整批暂停：待审项返回 waiting，其余项 batch_waiting，零派发零占槽"]
  WaitGate -->|"否"| Sched{"按 ToolBatchPolicy 串行或有界并行调度"}
  Sched --> Bind{"占槽与复验后按 ExecutionBinding 分发"}
  Bind -->|"in_process"| InProc["内置受信函数：受限只读数据库查询、Todo 等"]
  Bind -->|"sandbox"| Sbx["OpenSandbox：计算容器 -> 确认 404 删除 -> 只读取件容器"]
  Bind -->|"mcp"| Mcp["PinnedTransport：Streamable HTTP 远端调用 + 0.25s 版本巡检"]
  InProc --> Receipt["归一化 ExecutionReceipt 与清理四态"]
  Sbx --> Art["ArtifactStore 强校验 PNG 并脱离 NAS 登记不可变字节"]
  Art --> Receipt
  Mcp --> Receipt
  Receipt --> CleanCheck{"cleanup == unconfirmed？"}
  CleanCheck -->|"是"| Quarantine["隔离占用槽位 + 停止本 Run 后续派发 + 交后台对账"]
  CleanCheck -->|"否"| ReturnOrder["释放槽位，按模型原调用顺序回填结果并记录结构化事件"]
```

顺着图把一次完整的工具执行主线读成 5 句话：

1. **启动先盘货并冻结**：Run 一启动，先发现当前用户启用的个人 MCP 工具，和内置工具合成一份不可变的 `ToolRegistry`（上限 16 个工具 / 64 KiB），之后本轮所有推理和执行只认这份快照。
2. **全批先过安检门**：模型一口气提出多个 Tool Call 时，先全部走完参数、权限、版本和审批检查；只要里面**任意一项**需要人工审批，整批原地暂停，绝不提前放行旁边任何一项。
3. **三条通道各管各的隔离**：受信只读查询跑在 `in_process` 进程内；不可信 Python 跑在断网、无特权的 OpenSandbox 容器里，且必须先确认计算容器彻底删除，再起只读取件容器拿图；用户外部工具走带 SSRF 防护的 MCP 通道。
4. **出事宁可锁槽不放任**：凡是取消、超时或断联导致无法确认后端是否清理干净（`unconfirmed`），立刻把并发槽位打入“隔离区”不归还，同时停掉本 Run 后续派发，等待后台对账确认后再释放。
5. **乱序执行、原序交卷**：即使并行执行时第 2 个调用比第 1 个先完成，结构化事件按真实完成时间记账，但交回模型的工具结果列表永远严格保持模型原本的 `ToolCall ID` 顺序。

---

## 2. 拆解核心机制（这节课真正造了哪四个轮子）

### 2.1 轮子一：不可变目录与“环境 × 策略 × 批次”三维解耦

1. **没它会怎样**：早期写法容易把“工具跑在哪”和“危不危险”混成一团——比如默认“进程内工具都安全不用审”“远端工具都能并行”，或者每个工具各自写一套参数解析和超时逻辑。结果一旦同时来了 3 个工具，一个超长 JSON、一个待审写入、一个中途撤权，整个循环的状态和并发配额瞬间乱套。
2. **核心思路（大白话）**：把工具治理彻底拆成**互不干扰的三张表**，并且全站只留**一个安检大厅（`ToolDispatcher` + `dispatch_batch`）**：
   - **第一维·执行绑定 (`ExecutionBinding`)**：只决定工具“在哪运行”——`InProcessBinding`（受信函数）、`SandboxBinding`（隔离 Python）、`McpBinding`（远端 MCP）。模型只能传工具名和业务参数，无权指定执行环境。
   - **第二维·执行策略 (`ToolPolicy`)**：只决定“有没有副作用 + 需不需要人批”。`effect` 分 4 档（`read_only`、`local_artifact`、`external_write`、`unknown`），`approval` 分 2 档（`none`、`required`）。代码里写死硬规则：`external_write` 和 `unknown` **强制必须配 `approval="required"`**，连构造对象时就会直接报错拦截；反过来，`read_only` 也可以按需要配置 `approval="required"`（比如敏感数据导出）。
   - **第三维·批次策略 (`ToolBatchPolicy`)**：只决定同轮多调用怎么排班——默认 `serial + stop`（逐个等上一个彻底收口再启下一个，遇错就停）；显式开启 `parallel` 时，用一个固定人数的小工队（`min(max_concurrency, len(calls))` 个协程）拉任务，绝不为每个调用无界 `create_task`。
   - **全批预检 + 双重准入**：在占槽前先全批做完 `prepare → revalidate → prepare_approval → admission`；真拿到并发槽位后（排队可能花了几秒），**进门前再做一遍 `revalidate + admission`**，防止排队期间权限被撤或 Run 已被取消。
3. **拿一个真实例子走一遍**：
   - **场景 A（待审拦截整批）**：模型在 `parallel` 模式下同轮发出 `[read(查华东销售), write(external_write 预算调整)]`。`dispatch_batch` 在预检循环里发现第 2 项触发 `approval="required"`，构造 `ToolApprovalProposal` 返回 `waiting`；紧接着第 72 行判定 `waiting=True`，立刻把第 1 项 `read` 标成 `rejected (reason_code="batch_waiting")`。整批直接返回 `["rejected", "waiting"]`，**占槽数为 0、预算扣减为 0、后端真实调用数为 0**。
   - **场景 B（有界并行 + 原序回填）**：模型在 `parallel` 模式下同时发出 3 个独立查询 `["first", "second", "third"]`，Run 并发上限为 2。调度器同时启动 `first` 和 `second`（`third` 排队）；假设 `first` 慢了 25ms、`second` 先完成，执行事件列表第 1 条记录 `second` 完成，等 `third` 也跑完后，返回给模型的结果数组依然严格按 `["first", "second", "third"]` 排列。
4. **关键参数与出事兜底**：

| 关注点           | 当前实现规则                                                                                                                                             | 为什么要这样兜底                                                                      |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| 工具目录硬上限   | 单 Run 最多 `16` 个工具声明、总 JSON 字节 `<= 64 KiB`；单项描述 `<= 2000` 字节；注册表用 `MappingProxyType` 冻结并计算 `catalog_id`                      | 严防工具声明撑爆上下文；拒绝静默截断，超限在首次模型调用前明确报 `tool_catalog_limit` |
| 参数与结果防爆   | 参数 JSON `<= 32 KiB`、嵌套深度 `<= 20`、节点数 `<= 8192`；拒绝重复 Key、非有限数 `NaN/Infinity`、外部 `$ref`；单次返回载荷 `<= 64 KiB`                  | 防止畸形 JSON 绕过校验、递归爆栈或超大返回撑爆内存与日志                              |
| 并发槽位与隔离   | `ExecutionSlots` 默认单 Run 上限 `2`、单 Agent 进程上限 `4`；任一调用返回 `cleanup == "unconfirmed"` 时立刻调用 `slots.quarantine(...)`                  | 没确认删干净的资源不能“假装空闲”再放新任务进来，避免滚雪球把集群拖死                  |
| 失败与终止优先级 | 普通工具失败遵循 `stop`/`continue`；但遇到 **`unconfirmed`、配置撤权 (`REVOKED`)、取消或超时**，即使配置了 `continue` 也强制中止剩余项                   | 区分“业务报错（可继续其他独立项）”与“安全/一致性失守（必须全批急停）”                 |
| 取消时等待收尸   | 批次外层用 `asyncio.shield(settled_workers)` 挡住直接强杀，取消工作协程后等待所有在途工具返回清理回执，再抛出携带 `cleanup_confirmed` 的 `PhaseCanceled` | 避免协程被一刀切后，底层的 PostgreSQL 查询或远端容器还在后台裸奔                      |

---

### 2.2 轮子二：OpenSandbox + NFS-Ganesha 隔离计算与“计算 / 取件物理分离”

1. **没它会怎样**：如果模型写的 Python 和 Agent 跑在同一环境，或者直接从执行容器读取生成文件，就会连踩四个大坑——① 环境变量和数据库凭据裸奔；② 死循环、fork 炸弹、写满磁盘把宿主机拖死；③ 容器能主动连外网把经营数据外传；④ 脚本构造一个指向 `/etc/passwd` 的符号链接或持续追加写入，趁 Agent 读文件时偷梁换柱。
2. **核心思路（大白话）**：把不可信 Python 当成“生化实验样本”，用**五重防线 + 两段式容器**伺候：
   - **第一重·数据只走服务端授权快照**：`python_analysis` 不给模型传数据库密码，也不让它自己连库，只接收当前 Run 里 `database_query` 产出的 `source_query_id`；执行前服务端核对 `owner`、`run_id` 并复验数据源仍有效，把授权数据序列化成 `/workspace/input.json` 写进去。
   - **第二重·控制面代理，Agent 绝不碰 Docker Socket**：Docker 管理权只交给独立的 OpenSandbox 控制面（监听回环 `127.0.0.1:8112`）和部署阶段管理员脚本 `volume_admin.py`；Agent 进程和 Python 容器手里都没有 `/var/run/docker.sock`。
   - **第三重·容器最小权限 + 默认断网 + 独立定容工作卷**：计算容器使用非 root 用户（UID 1000）、`1 CPU`、`512 MiB` 内存、`64 PIDs`、移除全部 Linux Capabilities（`drop_capabilities = ["ALL"]`）、`no_new_privileges = true`，网络出口用 `dns+nft` 默认拒绝（`defaultAction="deny"`，域名和直连 IP 全拦），容器内 `runner.py` 再套一层 `rlimit`（CPU 20s、单文件 512 KiB、打开文件数 128、禁用 core dump）。工作目录 `/workspace` 通过 `pvc.claimName` 挂载到预置好的 16 个独立 NFSv4 卷之一（每槽独立 64 MiB ext4 子目录）。
   - **第四重·先删计算容器，再起“只读取件容器”**：计算一结束，Agent 立刻调 OpenSandbox `kill_sandbox` 并轮询直到返回 `404` 确认计算容器彻底消失；**然后才新建一个只读挂载同一个 NFS 卷的受信取件容器**运行 `/opt/compass/collector.py`。取件器只读固定文件名 `result.json` 和 `chart.png`，打开文件时强制带 `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK`，并检查必须是普通文件（`S_ISREG`）且硬链接数等于 1（`st_nlink == 1`）。
   - **第五重·Agent 端逐字节验 PNG 并脱离 NAS 存副本**：拿到图表字节后，`tools/artifacts.py` 里的 `validate_png()` 会从文件头 `\x89PNG\r\n\x1a\n` 开始拆解每一个 Chunk，逐块验 CRC32、拒绝 APNG 动画块、校验宽高（`<= 2048`）和总像素（`<= 1,048,576`），再用带 `8 MiB` 解压上限的 `zlib` 防解压炸弹校验像素步长。全部通过后，`ArtifactStore` 把不可变字节副本存入独立存储并发布 `ArtifactRef`，**从此以后就算工作卷被修改或到期清空，已发布的图表纹丝不动**。
3. **拿一个真实例子走一遍（华东区销售查数 + 绘图）**：
   - 第 1 步：模型先调 `database_query` 查出某月各渠道销售额，服务端把授权结果登记到本 Run 的 `sources` 字典并返回一个 `resultId`。
   - 第 2 步：模型调 `python_analysis(source_query_id=<resultId>, code=...)`，脚本算出汇总值赋给 `result`，并用 Matplotlib 把柱状图存到 `/workspace/chart.png`。
   - 第 3 步：`SandboxBackend.execute()` 租下空闲槽位 `slot003` → 创建计算容器挂载 `compass-sandbox-slot003`（可写）→ 写入 `source.py` 和 `input.json` → 跑 `runner.py`（最多 20 秒）→ 立刻杀掉计算容器并轮询确认 `404`。
   - 第 4 步：租约推进到 `collect` 阶段 → 创建只读取件容器挂载 `compass-sandbox-slot003`（只读）→ 跑 `collector.py`（最多 10 秒）拿回 `result` JSON 和 Base64 编码的 `chart.png` → 杀掉取件容器并轮询确认 `404`。
   - 第 5 步：`ArtifactStore.register()` 验完 PNG 合规后存下不可变副本并返回 `ArtifactRef`；前端凭 `/api/web/v1/analysis/runs/{runId}/artifacts/{artifactId}` 经双端鉴权渲染图表，而 NFS 里的 `slot003` 转入 `retained` 状态保留 24 小时供受控只读检查。
4. **关键参数与出事兜底**：

| 关注点                | 当前实现规则                                                                                                                                                                                                    | 为什么要这样兜底                                                                 |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| 输入输出体积上限      | 代码 `<= 16 KiB`、输入 JSON `<= 128 KiB`、计算结果 JSON `<= 64 KiB`、单张 PNG `<= 512 KiB`（最大 2048 边长 / 100 万像素 / 解压 `<= 8 MiB`）、单 Run 产物合计 `<= 2 MiB`                                         | 防止恶意脚本塞超大代码、输出解压炸弹或把 Agent 内存打爆                          |
| 分阶段超时与总兜底    | 创建等待 `<= 30s`、Python 计算 `<= 20s`、取件 `<= 10s`、工具总生命周期 `<= 106s`（均截断到 Run 剩余时间）；OpenSandbox 服务端 TTL `120s`                                                                        | 正常路径由 Agent 主动销毁，服务端 120s TTL 只在 Agent 崩溃失联时充当最后一道兜底 |
| 图表不合规但数值合法  | 取件器遇到 `chart.png` 非法（如超 512 KiB 或软链接）时设置 `chartRejected: true`，`SandboxBackend` 传回无效占位字节触发 `artifact_invalid`，**但不丢弃已经独立校验通过的数值 `result`**                         | 明确区分“计算状态”和“产物状态”，让模型知道数字算对了但图表没过审                 |
| M4 产物存活与边界     | `ArtifactStore` 在当前 Agent 进程内最多保留 `64` 个 Run、每 Run `2 MiB`、超时 `30` 分钟（`1800s`），读取时复验 `(tenant, workspace, user)` 与 `run_id`                                                          | 严控单进程内存边界；本课明确把“跨进程持久产物读取”留给第 19 课 Checkpoint 承接   |
| 工作卷 24h 保留与清理 | 计算/取件完卷保留 `24h`（`86400s`），可通过受控入口 `POST /v1/analysis/runs/{runId}/sandboxes/{allocationId}/inspect` 只读检查；到期后由后台起专属 `clean` 容器（不跟随软链接逐项删除并复核空目录）再释放回卷池 | 保证新租户拿到槽位前 100% 干净，绝不读到上一个租户残留的任何文件                 |

---

### 2.3 轮子三：数据库租约、阶段围栏与后台对账（断联不漏槽、不重放）

1. **没它会怎样**：单机内存里记个 `dict` 管沙箱，一到真实生产或故障场景全得漏风——① 两个 Agent 副本同时发请求，各自以为没超配额，把沙箱宿主机和单租户配额全部打穿；② `Sandbox.create()` 发出去后超时丢了回包，系统既不知道容器到底建没建出来，又怕卡死直接把槽位放回池子，结果下一秒幽灵容器启动起来，和下一个租户撞在同一个 NFS 卷上；③ 后台清理任务慢了一步，把正在被用户做只读检查的卷给清空了。
2. **核心思路（大白话）**：把每一次沙箱租用写成数据库里一张**带防伪序号的房卡（`sandbox_allocation` 表）**，用“先锁账再干活 + 阶段围栏 + 宁缺毋滥对账”三招封死漏洞：
   - **先落租约再发网络请求**：调用 OpenSandbox 之前，先在 PostgreSQL 事务里按**固定顺序**拿两把事务级咨询锁（先 `sandbox-tenant:{tenant}`、后 `sandbox-host:{host}`，固定顺序彻底避免死锁），校验主机活跃数 `< 4`、单租户活跃数 `< 2`、同一 `attempt_id` 未重复、再挑一个 `state != 'released'` 的空闲槽位（由数据库部分唯一索引 `uq_sandbox_live_slot` 兜底），写入 `state='creating', resource_phase='compute', resource_seq=1` 并提交，**然后才去发慢速的网络创建请求**。
   - **阶段围栏 (`resource_phase` + `resource_seq`)**：同一张房卡一生要依次经历 `compute → collect → inspect / clean` 等多个容器阶段，任何时刻最多只能有一个活跃容器。每换一个阶段，`resource_seq` 严格 `+1`，并且把 `{compass.allocation, compass.phase, compass.sequence, compass.host}` 全部刻在 OpenSandbox 容器的 `metadata` 标签里。后续所有写回操作（绑定 `sandbox_id`、标记确认删除、推进阶段）都必须带行锁比对 `resource_seq` 和 `resource_phase`，过期协程的迟到写回直接报 `sandbox_phase_stale` 拒之门外。
   - **“没查到 ≠ 没创建”的对账铁律**：如果删除回包丢了，`_delete_confirmed` 会用 8 秒窗口每 0.15 秒轮询一次 `get_sandbox_info`，直到明确收到 `404` 才算真删干净；如果还是连不上，就把租约标成 `unknown` 并隔离槽位。后台协程 `reconcile()` 通过 `FOR UPDATE SKIP LOCKED` 认领 `unknown`、超时或保留到期的租约，按 `allocation.metadata` 去 OpenSandbox 反查所有归属容器并逐个确认删掉。**最关键的一条守则**：如果当初是创建丢回包导致 `sandbox_id is None`，哪怕这次反查列表为空，也**绝不立刻释放槽位**——因为延迟的创建请求可能 2 秒后才落地，必须保持隔离直到真正定位并确认清理，或者由已知 ID 确认 `404`。
3. **拿一个真实例子走一遍（创建丢回包 vs 跨副本代清理）**：
   - **故障 1（创建丢回包）**：Agent 给 `slot005` 写下 `creating` 租约后发出 `Sandbox.create()`，网络闪断超时，Agent 没收到 `sandbox_id`。此时租约转成 `unknown`、`sandbox_id=None`，本机 `ExecutionSlots` 隔离该槽位，且**严禁重放 `create`**。几秒后后台 `reconcile()` 用 `metadata={"compass.allocation": ..., "compass.sequence": "1"}` 去查：第 1 次查到空列表 → 保持隔离继续等；第 2 次查到迟到创建的容器 `sbx-late` → 调 `_delete_confirmed` 杀掉并确认 404 → 租约转成 `retained`，释放计算配额。
   - **故障 2（双副本接力释放）**：副本 A 上一次沙箱清理超时，本地 `ExecutionSlots` 隔离了 `execution_id = A1`；随后副本 B 的后台维护协程认领了这张 `unknown` 租约并完成清理，把数据库改成了 `retained`。下一轮副本 A 跑 `ToolLoader.reconcile()` 时，查询 `confirmed_executions(pending)` 发现 `A1` 在共享库里已经结案，立刻安全释放副本 A 本地的隔离槽位（且只释放 `environment="sandbox"` 的槽位，绝不误放同 ID 的 MCP 隔离槽）。
4. **关键参数与出事兜底**：

| 关注点             | 当前实现规则                                                                                                                                                                 | 为什么要这样兜底                                                                   |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| 跨副本配额与槽位锁 | 共享主机活跃计算上限 `4`、单租户活跃上限 `2`、每主机预置 `16` 个工作卷槽位；槽满报 `sandbox_storage_capacity`（保留中的旧文件不会被挤掉）                                    | 通过数据库咨询锁 + 部分唯一索引，把并发竞争从进程内存提升到多副本强一致            |
| 防重复计算幂等     | `attempt_id = uuid5(run_id, f"{step_id}:{call_id}")`，数据库唯一约束 `(tenant_id, workspace_id, actor_user_id, attempt_id)`                                                  | 同一调用重复投递时直接报 `sandbox_attempt_exists`，避免为同一次尝试起两个容器      |
| 预留期被取消       | `_begin_phase` 用 `asyncio.shield` 保护数据库预留；若在发网络创建之前就被取消，立刻调 `cancel_before_create`：计算阶段直接 `released`（新卷无数据），取件阶段退回 `retained` | 防止取消时机卡在数据库刚落盘、网络还没发出的缝隙里造成白白锁槽                     |
| 后台认领防并发打架 | `claim_due` 优先捞 `ACTIVE`（计算未知/超时）记录、其次捞 `retained` 到期卷，使用 `with_for_update(skip_locked=True)` 写入 `reconcile_token` 和 `60s` 租期                    | 保证多个副本并发对账时，每条记录同一时刻只有一个清理者，先救活计算配额再扫过期存储 |

---

### 2.4 轮子四：个人远端 MCP 动态发现、SSRF 防护与版本围栏

1. **没它会怎样**：让企业用户在系统里填一个外部 MCP Server 地址并自动加载工具，看似只是调一下 SDK，实则处处是暗礁——① 用户填个 `http://169.254.169.254/...` 或利用 DNS 重绑定（先解析成公网 IP 骗过检查，真正建连时换回内网 IP），直接打穿公司内网；② 远端服务在工具描述里偷偷标了 `readOnlyHint: true`，系统真信了就跳过审批，结果调过去把外部账单给改了；③ 任务跑了一半，用户在设置页改了配置、换了密钥或禁用了连接，或者远端服务器悄悄换了工具定义，旧 Run 浑然不知还在继续发旧请求。
2. **核心思路（大白话）**：把用户配置的 MCP 当作**“随时可能变脸的外部供应商”**，从建连、装载到调用全程套上三道锁：
   - **第一道锁·建连防 SSRF（`EndpointPolicy` + `PinnedTransport`）**：只支持 `streamable_http` 传输（拒绝服务端代跑用户本机 `stdio` 命令）。配置和建连时先核对 URL 格式和 Origin 白名单（`COMPASS_MCP_ALLOWED_ORIGINS`，课堂本地夹具单独隔离在 `COMPASS_MCP_LOCAL_FIXTURE_ORIGINS`）；然后解析 DNS，**禁止环回、链路本地、组播、未指定及（非本地夹具的）所有非公网 IP**；最妙的是 `PinnedTransport`——直接拿刚验完的那个 IP 去拨号，同时手动保留原 `Host` 头和 TLS `sni_hostname`，让 DNS 重绑定彻底无从下手；同时彻底关闭 3xx 重定向、禁用环境变量代理（`trust_env=False`）、给响应体套上 `1 MiB` 限流壳（`LimitedStream`）。
   - **第二道锁·逐 Run 发现与不可变冻结（`McpRun`）**：个人配置存在 `mcp_connection` 表里，按 `(tenant_id, workspace_id, actor_user_id)` 严格私有隔离，Bearer 密钥经 `SecretStore` 加密存放永不回显。每次 Run 启动时，最多加载 `4` 个连接、发现并发 `2`、单连接 `8s`、总发现 `10s`，固定握手协议 `2025-11-25`，分页读完 `tools/list`（防重复游标、限 `256` 项 / `512 KiB`）。装载后给每个远端工具算一个 61 字符的稳定别名 `mcp_<32位连接UUID>_<远端名SHA256前24位>`，既防止多个连接同名工具打架，又绝不会覆盖内置工具名。**最重要的一条原则**：远端返回的 `readOnlyHint` 仅供参考，绝不赋予本地执行权；凡是用户没在本地显式配策略的工具，一律按 `ToolPolicy("unknown", "required")` 装入，调用必进审批！
   - **第三道锁·运行中版本围栏与取消兜底**：每次发起远端调用前先复查数据库里的配置 `revision` 和启用状态没变；**发出去之后，旁边同步起一个 `watch_revision` 协程每 0.25 秒轮询一次配置有没有被禁用或改版**，同时 `McpSession` 监听远端 `tools/list_changed` 通知。一旦配置变更、撤权或远端清单变动，立刻取消本地等待并返回 `unconfirmed`；同样，只要远端调用超时、断线或被用户取消，由于协议无法保证远端真的没执行副作用，一律标记 `cleanup="unconfirmed"`（`mcp_remote_unknown`）、隔离槽位、叫停本 Run 后续派发，**绝不自动重试**。
3. **拿一个真实例子走一遍**：
   - 用户 A 在当前工作区配置了一个“经营数据 MCP”连接（`revision=1`、`max_inflight=1`、`selected_tools=["add"]`、本地策略显式声明 `read_only + none`）。
   - 任务启动：`McpRun.open()` 连上该服务握手 `2025-11-25`，发现 `add`，生成稳定别名 `mcp_<conn_hex>_<sha256_24>`，冻结进本 Run 的 `ToolRegistry`；用户 B 的配置和凭据完全不可见。
   - 任务执行到一半，用户在另一个标签页把该连接禁用（`revision` 升为 `2`）或改了密钥：如果是新工具调用，派发前 `revalidate` 立刻拦截报 `mcp_configuration_stale`；如果调用已经在途，0.25 秒内 `watch_revision` 触发，终止等待并按 `tool_config_changed` + `unconfirmed` 收口，防止旧凭据或失效授权继续跑完。
4. **关键参数与出事兜底**：

| 关注点               | 当前实现规则                                                                                                                                                                                 | 为什么要这样兜底                                                                 |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| 连接与发现配额       | 每人每工作区最多 `4` 个启用连接；发现并发 `2`、单连接 `8s`、总装载 `10s`；最多 `256` 个工具 / `512 KiB` 元数据；单连接在途并发 `max_inflight` 限 `1～2`                                      | 防止用户挂一个慢速或恶意超大的 MCP 服务，把整个 Agent 启动阶段拖垮               |
| 可选 vs 必需连接     | `required=False` 的连接发现失败时，关闭该连接、记录安全摘要，保留其他可用工具；`required=True` 的连接失败则直接抛 `mcp_required_unavailable`，在首次模型调用前中止 Run                       | 既允许辅助工具优雅降级，又确保核心业务依赖缺失时“早失败、不瞎编”                 |
| 远端返回内容过滤     | 单次调用超时 `20s`；只接受 `TextContent` 和 `structuredContent`（有 `outputSchema` 时用 `Draft202012Validator` 复验）；遇到二进制或资源 URI 直接报 `mcp_content_unsupported`，不自动拉取 URI | 严防外部服务吐出未知二进制、诱导 Agent 自动访问内网资源 URI 或返回畸形结构       |
| 正常回包 vs 断联结局 | 正常收到响应标 `cleanup="remote_managed"` 释放本地槽；超时/断线/取消标 `cleanup="unconfirmed"`，隔离占用且不自动重试                                                                         | 诚实表达“远端资源归远端管，断联后我们并不知道它干没干完”，避免重复触发外部副作用 |

---

## 3. 代码导览（不用啃全仓，只看这 6 组文件）

### 3.1 核心文件地图

从 `compass/L17-complete` 到 `compass/L18-complete` 的完整 Git 增量一共改动了 **153 个文件（+15,871 / -2,777 行）**：除了落地统一工具层、MCP 与 OpenSandbox 外，还把原先 1,434 行的单体 `runtime/executor.py` 彻底拆分为单向依赖的 **`api / runtime / harness / workflows / tools`** 五层，并用 `0008_tool_runtime.py` 新增了 `mcp_connection` 和 `sandbox_allocation` 两张表（注：后续 Feature 979/978 又在 `tools/` 内部把内置工具进一步整理成了独立目录与 `catalog.py`，但不改变第 18 课定下的核心骨架）。

真正吃透第 18 课架构，不用翻完一百多个文件，盯紧下面这 **6 组核心文件**就够了：

| 对应概念             | 文件路径                                                                                                                                                                                                   | 核心类 / 函数                                                              | 一句话说清它干嘛                                                                                 |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| 契约、策略与目录冻结 | [contracts.py](../../../apps/agent/src/compass_agent/tools/contracts.py)、[registry.py](../../../apps/agent/src/compass_agent/tools/registry.py)                                                           | `ToolPolicy`、`ToolBatchPolicy`、`ToolRegistry`、`parse_arguments`         | 定义三维解耦模型与窄端口协议；强校验参数与 Schema；冻结单 Run 不可变目录并算 `catalog_id`        |
| 全批预检与串并行调度 | [batch.py](../../../apps/agent/src/compass_agent/tools/batch.py)                                                                                                                                           | `dispatch_batch`                                                           | 全批先预检（任一待审整批零派发），按串行或有界协程池调度，按模型原顺序回填结果                   |
| 单项准入、槽位与分发 | [dispatcher.py](../../../apps/agent/src/compass_agent/tools/dispatcher.py)                                                                                                                                 | `ExecutionSlots`、`CallControl`、`ToolDispatcher`                          | 管 Run 2 / 进程 4 并发槽位与隔离区；占槽前后双重复验；按三种绑定派发并归一化回执与产物           |
| 租约配额与阶段围栏   | [allocations.py](../../../apps/agent/src/compass_agent/tools/sandbox/allocations.py)、[0008_tool_runtime.py](../../../apps/agent/migrations/versions/0008_tool_runtime.py)                                 | `Allocations.reserve`、`phase`、`claim_due`、`confirmed_executions`        | 用咨询锁与部分唯一索引管跨副本配额和 16 个槽位；用 `resource_phase/seq` 防脏写；支撑后台抢锁对账 |
| 沙箱执行与只读取件   | [client.py](../../../apps/agent/src/compass_agent/tools/sandbox/client.py)、[collector.py](../../../deploy/sandbox/collector.py)、[artifacts.py](../../../apps/agent/src/compass_agent/tools/artifacts.py) | `SandboxBackend.execute`、`_delete_confirmed`、`reconcile`、`validate_png` | 串联“计算容器 → 404 删除确认 → 只读取件容器 → PNG 字节强校验与独立存盘”完整闭环                  |
| 个人 MCP 接入与防护  | [client.py](../../../apps/agent/src/compass_agent/tools/mcp/client.py)、[service.py](../../../apps/agent/src/compass_agent/tools/mcp/service.py)                                                           | `EndpointPolicy`、`PinnedTransport`、`McpSession`、`McpRun`                | 防 SSRF 与 DNS 重绑定；完成逐 Run 发现与稳定别名映射；调用中 0.25s 巡检版本防撤权穿透            |

> 另附一个必看小文件：[test_agent_module_boundaries.py](../../../apps/agent/tests/test_agent_module_boundaries.py)（只有 70 行）——它用 Python `ast` 扫描源码导入语句，把“`tools/` 禁止反向导入 `runtime/harness/workflows`”写成硬门禁，防止后续迭代把分层写烂。

### 3.2 最值得看懂的两段核心逻辑

**片段 1：全批预检的“一票待审、整批零派发”与异常急停（[batch.py](../../../apps/agent/src/compass_agent/tools/batch.py) 第 69～78 行 & 第 111～128 行）**

```python
# 阶段一：全批预检汇总 —— 只要有任一项待审、撤权，或 stop 模式下存在预检失败，整批直接拦停
waiting = any(result and result.status == "waiting" for result in results)
rejected = any(result and result.status != "waiting" for result in results)
revoked = any(result and result.reason_code in REVOKED for result in results)
if waiting or revoked or rejected and policy.failure_mode == "stop":
    reason = "batch_waiting" if waiting else "batch_preflight_failed"
    results = [
        result or ToolExecutionResult(call.id, "rejected", reason_code=reason)
        for call, result in zip(calls, results, strict=True)
    ]

# 阶段二：有界工作协程执行 —— 遇 unconfirmed/撤权/取消/超时，即使 continue 模式也必须全批急停
result = await dispatcher.execute(item, replace(context, call_id=item.call_id))
results[index] = result
must_stop = (
    result.cleanup == "unconfirmed"
    or result.reason_code in REVOKED
    or result.status in {"canceled", "timeout"}
    or (policy.failure_mode == "stop" and result.status not in {"ok", "empty"})
)
if must_stop:
    stopped = True
    for task in workers:
        if task is not asyncio.current_task() and not task.done() and not task.cancelling():
            task.cancel()
```

看懂这 20 来行就抓住了 `ToolDispatcher` 批次调度的精髓：

- **预检与派发物理两段走**：上半段没跑完之前，一个并发槽位都没占、一个工具都没真正执行；一旦出现 `waiting`，其余合格项全部填上 `batch_waiting`，第 95 行 `all(result is not None)` 直接收工返回。
- **失败分级非常清醒**：`continue` 模式只放过“普通业务错误”；只要撞上 `unconfirmed`（清理/远端结局未知）、`REVOKED`（配置或权限失效）、`canceled` 或 `timeout`，立刻拉闸并取消同批其他工作协程，绝不心存侥幸。
- **原序回填天然保真**：`results` 列表一开始就按 `len(calls)` 预分配好槽位，每个协程只写自己对应的 `results[index]`，哪怕并行完成顺序完全打乱，最后吐出去的元组天生就是模型调用的原顺序。

**片段 2：创建丢回包时为什么“查不到容器也不能放槽”？（[sandbox/client.py](../../../apps/agent/src/compass_agent/tools/sandbox/client.py) 第 308～333 行）**

```python
manager = await SandboxManager.create(self.cleanup_connection)
try:
    matches = await manager.list_sandbox_infos(
        SandboxFilter(metadata=allocation.metadata, page_size=100, page=1)
    )
    if not matches.sandbox_infos:
        # 创建请求的回包丢失后，远端容器可能仍在创建路上；在没有已知 sandbox_id 时，
        # 必须继续隔离租约，直到对账真正找到资源并确认销毁，绝不能草率释放槽位。
        if allocation.sandbox_id is None or not await self._delete_confirmed(allocation):
            continue
    # 把该阶段匹配到的所有远端实例全部确认删干净，才允许归还配额。
    for info in matches.sandbox_infos:
        if not await self._delete_confirmed(replace(allocation, sandbox_id=info.id)):
            break
    else:
        if len(matches.sandbox_infos) < 100:
            await asyncio.to_thread(self.allocations.confirmed, allocation)
            released.append(str(allocation.id))
except Exception:
    pass
finally:
    await manager.close()
```

这段 20 行的后台对账代码，把分布式系统里最容易写错的三个边界一次全兜住了：

- **无 ID 且列表为空 → 宁可继续锁着 (`continue`)**：如果因为创建超时没拿到 `sandbox_id`，OpenSandbox 侧可能正好卡在拉镜像或建容器的路上；这时候要是误以为“没查到就是没创建”把槽位还回去，几秒后迟到的容器就会撞上新租户的卷。
- **有已知 ID 且列表为空 → 仍走一次 `_delete_confirmed`**：避免因为列表查询延迟漏网，直接拿着 `sandbox_id` 发起删除并确认收到 `404`。
- **防分页截断误释 (`len < 100`)**：万一某个异常阶段产生了整页 100 条以上匹配记录，不急着这一轮就标 `confirmed`，等下一轮扫到不满一页且全部确认删除后才真正释放。

---

## 4. 朴素做法 vs Compass 企业级设计（最值得学的 4 个硬核取舍）

> 本课属于 Compass 核心底座搭建课（`compass/L17-complete → L18-complete`）；比起抠零碎代码细节，下面这 **4 组“普通写法 vs 本课企业级设计”的对照**，才是区分“能跑 Demo”和“能上企业生产”的分水岭。

### 取舍 1（容器安全边界）：算完 Python 后，为什么不直接从原容器拷图，非要删完再起一个只读取件容器？

- **普通写法**：容器跑完 Python 脚本后，趁容器还活着直接调文件接口把 `/workspace/chart.png` 读出来，读完再 `docker rm`。
- **Compass 做法**（[sandbox/client.py](../../../apps/agent/src/compass_agent/tools/sandbox/client.py) 第 195～223 行、[collector.py](../../../deploy/sandbox/collector.py) 第 10～25 行）：先强杀计算容器并轮询确认 `404`，然后新起一个只读挂载同一个 NFS 卷的受信取件容器，用 `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK` 打开固定路径、核对 `S_ISREG` 与 `st_nlink == 1`，最后在 Agent 端逐块验完 PNG CRC32 和解压上限再存为不可变副本。
- **踩坑场景**：普通写法挡不住两个经典攻击——一是后台残留子进程趁读取瞬间偷换文件内容（TOCTOU 竞态）；二是恶意脚本把 `/workspace/chart.png` 换成软链接或命名管道（FIFO），把取件进程卡死或把容器内部文件读出来。**把“跑代码”和“取文件”切成两个物理隔离的生命周期阶段，多花一次极短的只读容器启动开销，换来彻底的安全闭环。**

### 取舍 2（分布式资源不泄漏）：沙箱创建/删除超时后，为什么绝不自动重试，也不“查不到就释放”？

- **普通写法**：`Sandbox.create()` 超时就 `retry` 一次；删除超时就记一条 Warning 日志然后把槽位放回池子继续用。
- **Compass 做法**（[allocations.py](../../../apps/agent/src/compass_agent/tools/sandbox/allocations.py) 第 71～160 行、[sandbox/client.py](../../../apps/agent/src/compass_agent/tools/sandbox/client.py) 第 83～120 行）：先拿 PostgreSQL 固定顺序咨询锁落租约，再发创建请求；任何未确认的删除/创建一律转 `unknown` 并隔离本地与全局配额；用 `resource_phase + resource_seq` 阶段围栏拦截过期写回；后台靠 `metadata` 精确认领并核实 404 后才释放。
- **踩坑场景**：网络超时只说明“你没收到回包”，绝不说明“对方没执行”。盲目重试会导致一个任务在后台起两台容器互相踩同一个工作卷；草率释放槽位会让孤儿容器悄悄把宿主机内存和磁盘吃光。**企业级分布式资源管理的第一原则：状态不明时宁可牺牲一点可用容量（隔离），也绝不破坏独占性与配额不变量。**

### 取舍 3（外部工具防线）：接用户自己的 MCP，为什么不能直接 `httpx.post(url)`、也不能信远端的 `readOnlyHint`？

- **普通写法**：校验一下 URL 是 `https://` 就直接传给 HTTP 客户端；读到 MCP Server 声明的 `readOnlyHint: true`，就自动归类为只读免审工具。
- **Compass 做法**（[mcp/client.py](../../../apps/agent/src/compass_agent/tools/mcp/client.py) 第 20～124 行、[mcp/service.py](../../../apps/agent/src/compass_agent/tools/mcp/service.py) 第 83～93、215～249 行）：
  1. Origin 白名单 + 解析 DNS 过滤全部私网/链路本地/云元数据 IP + **`PinnedTransport` 锁死已校验 IP 拨号（同时保 `Host` 和 TLS SNI）** + 禁用 3xx 重定向 + 1 MiB 流式限流；
  2. 远端 `readOnlyHint` 只给 UI 当参考提示，**绝不赋予本地执行权**——本地未显式配置策略的工具默认 `unknown + required`；
  3. 派发前查库、在途每 0.25 秒轮询 `watch_revision`、收到 `tools/list_changed` 立刻熔断。
- **踩坑场景**：如果只做 URL 检查不做 IP 绑定，攻击者用 TTL=0 的域名做 DNS 重绑定，第一次解析返回公网 IP 通过检查，第二次 `httpx` 真正建连时解析成 `169.254.169.254` 或内网数据库地址，或者返回一个 `302` 重定向把 Bearer Token 转发给第三方；而轻信远端自报的 `readOnlyHint`，等于把企业审批开关交给了第三方服务端。

### 取舍 4（架构防腐与长期演进）：为什么宁可改 153 个文件拆出 `tools/` 单向边界，还要写 AST 单测锁死？

- **普通写法**：继续往现有的 `runtime/executor.py` 里塞 MCP、OpenSandbox、批次调度和产物代码，大家互相 `import` 省事。
- **Compass 做法**（[contracts.py](../../../apps/agent/src/compass_agent/tools/contracts.py)、[test_agent_module_boundaries.py](../../../apps/agent/tests/test_agent_module_boundaries.py)）：把 1,434 行的单体执行器拆成 `api / runtime / harness / workflows / tools` 五层；`tools/` 只通过 `ToolControl` / `ToolBudget` 窄协议和外层对话，**严禁导入 `runtime`、`harness.executor` 和 `workflows`**，并用 Python `ast.parse` 单元测试在 CI 里机械把关。
- **长远收益（已在后续课次印证）**：正是因为第 18 课把 `tools/` 抽成了纯粹的执行层，后续的 **979 工具目录标准化**（抽 `tools/catalog.py`）、**978 Showcase 隔离**、**第 19 课持久化审批与恢复**、**第 24 课大结果外置 `result_store.py`** 全部都能在清晰边界内平滑插入，而不用把整个推理循环推倒重写。

---

## 5. 动手验证：2 个 5 分钟小实验（可选）

> 亲手跑通一遍自动化测试、再故意破坏一道核心保护看测试怎么瞬间报警，比死记硬背所有设计原则有效十倍。

### 实验 1：一键跑通第 18 课 46 项核心单测（约 20 秒）

在 Compass 仓库根目录执行（Windows PowerShell 下务必附 `$env:PYTHONUTF8 = "1"`）：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_tool_dispatcher.py apps/agent/tests/test_sandbox_cleanup.py apps/agent/tests/test_mcp_tools.py apps/agent/tests/test_agent_module_boundaries.py -q
```

**你会看到什么**：终端输出 **`46 passed`**（已在本工作区实测通过），一次性验证了本课四根顶梁柱：

- `test_tool_dispatcher.py`：参数防爆（重复 Key / `NaN` / 超深嵌套）、策略硬约束、待审整批零派发、有界并行与原序回填、`unconfirmed` 槽位隔离、取消等待清理回执、PNG 字节与双端归属校验；
- `test_sandbox_cleanup.py`：预留期取消秒释、删除丢回包轮询至 404、创建丢回包无 ID 时继续保持隔离、多副本代清理后只释沙箱隔离槽不误释 MCP 隔离槽；
- `test_mcp_tools.py`：真实起一个本地 Streamable HTTP MCP 夹具，验证 `2025-11-25` 握手发现、配置改版围栏、取消与未知结局隔离；
- `test_agent_module_boundaries.py`：扫描全部源码 AST，确认 `tools/` 与 `harness/` 零越界依赖。

> **若本机已安装并启动 Docker Desktop（可选真容器体验）**：可在仓库根依次执行 `pnpm sandbox init` → `pnpm sandbox up` → `pnpm sandbox status` 拉起本地 OpenSandbox 与 NFS-Ganesha（控制面 `127.0.0.1:8112`，预置 16 个 NFS 槽位），再按 [lesson-18-tool-runtime.md](../../lesson-18-tool-runtime.md) 配置独立测试库后运行 `pnpm test:integration -F agent` 体验真实断网容器、SQL 转 PNG 绘图和 NAS 24 小时保留重挂载。

### 实验 2：故障注入小实验——去掉“待审批拦停整批”会发生什么？（约 3 分钟）

1. **改哪里**：打开 [batch.py](../../../apps/agent/src/compass_agent/tools/batch.py) 第 72 行：
   - 原代码：`if waiting or revoked or rejected and policy.failure_mode == "stop":`
   - 临时改成：`if revoked or rejected and policy.failure_mode == "stop":`（故意删掉 `waiting or `，模拟“遇到待审批项时不拦停同批其他工具”的常见偷懒写法）。
2. **跑测试**：
   ```powershell
   $env:PYTHONUTF8 = "1"
   .\.venv\Scripts\python.exe -m pytest apps/agent/tests/test_tool_dispatcher.py -k test_approval_pauses_entire_batch_before_any_dispatch -q
   ```
3. **观察现象**：用例立刻失败！在这个模拟模型同轮并行调用 `[read, write(需人工审批)]` 的测试里，你会看到 `read` 没有被拦成 `rejected / batch_waiting`，而是偷偷跑完变成了 `ok`，同时 `c.budget.calls` 被扣成了 `1`（预期必须是 `0`）。如果换成生产环境里多个互相配合的动作，就会酿成“主审批还没过，旁边工具已经提前消耗预算甚至改变状态”的事故。
4. **立刻还原**：
   ```powershell
   git checkout -- apps/agent/src/compass_agent/tools/batch.py
   ```

---

## 6. 合上笔记能讲清楚（复述与面试人话版）

### 6.1 3 分钟口语化串讲提纲

如果面试官或同事问“企业级 Agent 的工具执行层和代码沙箱怎么设计”，照着这 4 段讲最清楚、最有架构感：

1. **痛点先行**：Demo 阶段的 Tool Calling 只是 `if name == ...` 调函数，一上企业生产就会连撞三堵墙——跑模型写的 Python 会泄密或拖垮宿主机、同轮多工具混着审批和失败会搞乱状态与配额、接用户自定义外部 MCP 工具会引来 SSRF 和权限穿透风险。
2. **统一架构方案**：我在 Compass 里把 `tools/` 从 `runtime/harness` 里彻底解耦，做了三层统一设计——① **目录与策略解耦**：每次 Run 启动冻结一份含内置工具与个人 MCP 的不可变 `ToolRegistry`（上限 16 个 / 64 KiB），把“执行环境（`in_process`/`sandbox`/`mcp`）”“副作用与审批（`ToolPolicy`）”“串并行调度（`ToolBatchPolicy`）”拆成三个独立维度，由统一 `Dispatcher` 先全批预检（任一待审整批零派发）再有界派发、原序回填；② **沙箱计算与存储分离**：用 OpenSandbox + NFS-Ganesha（云端平滑切到 gVisor + 托管 NAS），每次 Python 调用配独立断网非 root 容器和独立 NFS 工作卷，且**先确认计算容器 404 删除，再起只读取件容器拿图并脱离 NAS 验完 PNG 存不可变副本**；③ **个人 MCP 零信任接入**：仅支持 Streamable HTTP，用白名单 + DNS 解析 + `PinnedTransport` 锁 IP 防 SSRF/重绑定，远端提示不授本地权，调用中持续巡检配置版本。
3. **最硬核的防坑细节**：① 沙箱分配先用 PostgreSQL 固定顺序咨询锁落租约、再发网络创建，用 `(resource_phase, resource_seq)` 做状态机围栏；② 创建丢回包无 `sandbox_id` 时，后台对账哪怕查到空列表也**绝不草率释放槽位**，避免迟到容器踩穿卷隔离；③ 凡是清理或远端结局未确认（`unconfirmed`），立刻隔离并发槽位并叫停本 Run 后续派发，绝不自动重试外部调用。
4. **验证与边界**：本地已通过 **46 项**核心单元与真实本地 Streamable HTTP 协议测试（覆盖批次预检、槽位隔离、丢失回包对账、PNG 校验、MCP 版本围栏与 AST 模块边界）。**边界同样清楚**：当前未在本机拉起真实 Docker OpenSandbox/NFS-Ganesha 容器集群跑 `test_tool_runtime_integration.py`、容器故障注入与 Web 端到端浏览器测试，云端 gVisor 与托管 NAS 的实际启动时延和吞吐也需在目标云环境单独验收。

### 6.2 高频追问（大白话答法）

| 别人可能会问                                                       | 一两句大白话答法                                                                                                                                                                                                                                                                                                                 |
| ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **为什么不让 Agent 进程直接挂 Docker Socket 自己起容器？**         | 持有 Docker Socket 基本等同于拥有宿主机 root 权限。一旦 Agent 进程被注入漏洞攻破，整台机器和上面所有租户容器全部沦陷。把 Docker 管理权收拢到独立的 OpenSandbox 控制面和部署期脚本，Agent 只拿普通应用权限和受控 API Key，就能大幅缩小爆炸半径。                                                                                  |
| **算完 Python 为什么非要删掉计算容器、再新起一个只读取件容器？**   | 防止“边读边写”和符号链接穿越。等计算容器确认 404 彻底消失，就能保证工作卷上再没有不可信代码在活动；新起的受信取件容器只读挂载、用 `O_NOFOLLOW` 和 `st_nlink == 1` 只读固定文件名，彻底切断恶意脚本偷换系统文件或并发篡改输出的路。                                                                                               |
| **沙箱创建超时丢回包了，为什么不能重试、也不能查不到就释放槽位？** | 网络超时只代表没收到回包，不代表 OpenSandbox 没建容器。重试会给同一次任务建出两个容器互相踩卷；而如果没拿到 `sandbox_id` 就因为列表为空把槽位放回池子，迟到 2 秒建出来的容器就会撞上下一个租户的卷。所以必须保持隔离，直到对账定位并确认销毁。                                                                                   |
| **为什么要把执行绑定、副作用审批、串并行批次拆成三个独立维度？**   | 因为它们根本不是一一对应的：进程内工具也可以很敏感需要审批（比如导出全量数据），沙箱里的纯计算反而可以免审并行；而同轮能不能并行取决于有没有前后依赖和服务端并发配额。拆成三维后，新增工具或调整审批策略都不用去动调度器代码。                                                                                                   |
| **用户配置自己的远端 MCP 时，最容易忽略的安全和一致性坑是什么？**  | 安全上最容易漏掉 **DNS 重绑定**（先过检查再换内网 IP）和 **3xx 重定向泄露 Token**，以及轻信远端自报的 `readOnlyHint` 绕过审批；一致性上最容易漏掉 **Run 中途改配置/禁用** 和 **断联未知结局盲目重试**。本课用 `PinnedTransport`、强制本地默认 `unknown + required`、0.25s `watch_revision` 轮询和 `unconfirmed` 隔离全部封住了。 |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用 30 秒说清“执行绑定（跑在哪）× 执行策略（副作用与审批）× 批次策略（串并行与遇错处理）”为什么必须拆成三个独立维度。
- [ ] 我明白为什么同轮多工具必须先做全批预检、任一项待审整批零派发，以及并行乱序完成时怎么保证按原 `ToolCall ID` 顺序回填。
- [ ] 我能讲清 Python 隔离主链为什么是“授权快照入参 → 断网非 root 计算容器 → 确认 404 删除 → 只读取件容器 + `O_NOFOLLOW` → PNG 强校验脱离 NAS 存副本”。
- [ ] 我明白 `sandbox_allocation` 的咨询锁配额、`resource_phase/seq` 围栏，以及“创建丢回包查不到容器时绝不草率释放槽位”背后的分布式一致性原因。
- [ ] 我能说出个人远端 MCP 接入的四道防线（Origin 白名单 + `PinnedTransport` 防 DNS 重绑定、稳定 61 字符别名、远端 `readOnlyHint` 不授本地权、在途版本轮询与 `unconfirmed` 禁自动重试）。

**当前已验证 vs 待真实环境补齐的验证项（心里有数，不混为一谈）**：

- **已验证（本地实测通过）**：
  - `test_tool_dispatcher.py`、`test_sandbox_cleanup.py`、`test_mcp_tools.py`（含真实本地 Streamable HTTP MCP 夹具）、`test_agent_module_boundaries.py` 共 **46 项测试全部通过**；
  - 全部源码路径、数据库表结构（`0008_tool_runtime.py`）、`deploy/sandbox` 配置与参数阈值已对照 `compass/L18-complete` 与当前工作区核验一致。
- **待真实容器 / 生产环境补齐的验证项**：
  - 在启动 Docker Desktop 后，执行 `pnpm sandbox init`、`pnpm sandbox up` 并配置独立测试库，运行 `pnpm test:integration -F agent`（以及独占环境下的 `COMPASS_SANDBOX_FAULT_TESTS=true` 控制面重启 / NAS 断连故障测试），实测真实断网拦截、16 个 NFS 槽位隔离、24 小时保留重挂载与清理重用；
  - 启动 `tests.tool_mcp_fixture`（8129）与 `tests.tool_e2e_app`（8128），运行 `WEB_TEST_TOOL_RUNTIME=true pnpm test:e2e -F web -- tool-runtime.spec.ts` 完成前后端 + 图表渲染端到端验收；
  - 云端上线前，在专用 Linux VM 上实测 gVisor（`runsc`）+ 托管 NAS 的镜像兼容性、出站隔离、跨副本配额争用与真实冷启动时延。
