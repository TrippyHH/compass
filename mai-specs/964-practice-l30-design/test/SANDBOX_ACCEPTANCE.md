# L30 沙箱验收记录

2026-12-30 03:39 至 03:41（北京时间）在 `practice/L30`、基线 `e846bae` 加本课未提交改动上执行。依据[需求 AC-01、FR-02 至 FR-04、NFR-02](../spec/PRD.md)核验脚本、挂载与耗时。[设计 D-03](../design/TECH_DESIGN.md)对量纲、文数与配方的处理与 PRD 有差异，本次按 PRD 检查硬阻断和回执。

**四组指定缺陷全部被拦截，热沙箱脚本 P95 均低于 3 秒。** 生产后端为每个脚本新建执行和收集容器，两次单独调用各耗时约 11 秒。本次手工构造高层意图、授权句柄和修复后的报告。对话的模型回放、单轮纠错、交付门禁与发布实测见[业务验收](ACCEPTANCE_REPORT.md)。

## 输入与核对方法

- Docker Desktop 29.10.2、PostgreSQL 17、NFSv4、OpenSandbox。复用本机控制面，独立项目 `l30ac964` 用专属数据库、镜像、NAS 和命名卷。执行容器限制为 1 CPU、512 MiB，默认禁止出网。
- 通过[课程零售包](../../../data/retail/README.md)的 SQL 摘要校验后，在空库导入 111,055 单。只读连接按北京时间取租户 101 的 102,606 单，截止 2026-04-01，按下单时间和订单 ID 倒序选最近 100,000 单。按订单分别聚合成功支付、退款订单、确认收入和成本，再按下单日与渠道分组，得到 7 个渠道的 7,233 行。原始明细与数据库凭据留在沙箱外。
- 对照查询直接汇总成功支付。全样本成交额 34,479,067.22 元。看板当前窗口为 2025-12-01 至 12-31，成交额 1,006,595.05 元。前 31 天为 10-31 至 11-30，成交额 1,026,074.30 元，变动约 −1.90%。总卡、分渠道加总、占比、31 个日坐标、逆向指标极性均通过核对。六张卡覆盖五类组件。
- 对脚本包原始字节独立计算 SHA-256，前 12 位分别为构建 `caa7c7bf1c2e`、校验 `452fcd6cff03`、[runner](../../../deploy/sandbox/runner.py) `88248302b60e`。对 `spec`、`report`、`bindings` 排序序列化后独立计算内容哈希，合法草案的回执前缀为 `b3bdad601eb3`。正文改为与对照查询一致的 −1.90% 后，复验获得新回执 `89b6b9a92687`。

## 逐项结果

在真实沙箱内直接调用校验脚本，每次从同一合法草案复制一份注入指定缺陷。以下用例均返回 `valid=false`、空回执、实际值、预期值与修复建议。

| 场景                            | 卡片或配方 | 规则        | 观察与修复方向                                           |
| ------------------------------- | ---------- | ----------- | -------------------------------------------------------- |
| 总卡多计 500 元                 | `sales`    | `IDENTITY`  | 定位到 1,007,095.05 元，要求按快照重算为 1,006,595.05 元 |
| 金额与毛利率共用单轴            | `margin`   | `AXIS`      | 指明改用双轴折柱图                                       |
| 报告称成交额增长 73.25%         | `sales`    | `NARRATIVE` | 返回真实变动率，要求按卡片精确值引用                     |
| 趋势图无数据点                  | `trend`    | `EMPTY`     | 指明调整时间窗或移除空卡                                 |
| 退款率设为越高越好              | `returns`  | `POLARITY`  | 要求 `down_good`                                         |
| 当前配方要求净 ROI，草案缺卡    | `net_roi`  | `RECIPE`    | 要求应用工作区配方                                       |
| 构成图一项占比改为 101%         | `mix`      | `SHARE`     | 要求按总额重算每项占比                                   |
| 同时把总卡涨幅与报告改为 73.25% | `sales`    | `DELTA`     | 按快照复算当期与基期，识别两处同步改错                   |

**只读与签名。** 对七份 L0 文件逐个追加字符后重新注册，七次均拒绝。真实沙箱 UID 1000 从 `/proc/mounts` 观察到工作区为 NFSv4 可写、`/mnt/skills` 为 NFSv4 只读。尝试追加写入七份文件（含两个脚本）均得到 `EROFS=30`，逐份复核哈希未变。runner 还分别拒绝了错误签名、独立测试副本中与签名不符的脚本内容、包含上级路径的脚本名。

**大小边界。** 额外在同一 Docker 镜像、同一只读 NFS 技能卷、独立 tmpfs 工作区中测试 runner。输入恰为 2,097,152 字节和输出恰为 1,048,576 字节时均成功，各超出 1 字节时退出码均为 1，未产生结果文件。

**授权与采集。** 以真实聚合行构造本轮 `AuthorizedInput`，经 [resolve_inputs](../../../apps/agent/src/compass_agent/tools/builtin/run_skill_script/__init__.py) 和 [SandboxBackend.execute_skill](../../../apps/agent/src/compass_agent/tools/sandbox/client.py) 调用，两个结果均通过独立 [collector](../../../deploy/sandbox/collector.py) 取回。校验命令带 `--builder-sha256`，在同代只读脚本中重新构建。取回的 `bundle` 与构建结果一致，`DashboardSpec` 解析和回执核对均通过。另逐一拒绝未激活 Skill、未登记脚本、超大输入、其他 Run、其他所有者、临时来源、授权复核失效、已截断结果。句柄由探针创建，未验证在线查询工具生成与持久化的全过程。

## 热沙箱计时

同一已就绪的 OpenSandbox 会话内交替执行两脚本，每次使用独立 Python 进程，计入首次调用。校验与生产后端一样带 `--builder-sha256`，包含同代重建和返回完整草案。P95 取每组升序第 19 个观测。命令往返覆盖 SDK 发起执行至进程退出，含传输列还包括输入写入及结果读回。

| 脚本                               | 样本 |   输入 / 输出字节 | 命令往返 P95 |   含传输 P95 |
| ---------------------------------- | ---: | ----------------: | -----------: | -----------: |
| `build_dashboard_bundle.py`        |   20 | 779,884 / 870,949 | 1,154.462 ms | 1,197.913 ms |
| `validate_dashboard_and_report.py` |   20 | 779,884 / 871,111 | 1,174.108 ms | 1,216.903 ms |

本次性能会话冷启动耗时 4,198.618 ms。另计生产后端单次调用，包含执行容器创建、销毁及独立采集，构建为 10,995.101 ms，校验为 10,709.656 ms。两个工作槽位均在专用测试库的 1 秒保留期后清理释放。表中 3 秒指标仅覆盖热沙箱脚本执行，尚无包含冷启动和采集的后端 P95 达标证据。

## 本机复查

在 Compass 根目录使用现有 Python 3.13 虚拟环境、Docker 镜像和已运行的本机 OpenSandbox 控制面。下列隔离探针与原始 JSON 位于本机 `work/l30/sandbox/`，随工作区保留，未纳入 Git。以下命令本轮均退出 0。

```powershell
.venv/Scripts/python.exe -X utf8 -u work/l30/sandbox/setup.py --retail
.venv/Scripts/python.exe -X utf8 -B -u work/l30/sandbox/environment.py work/l30/sandbox/lab.py
.venv/Scripts/python.exe -X utf8 -B -u work/l30/sandbox/aggregate.py
docker build --network none -f work/l30/sandbox/Dockerfile -t l30ac964-python:test deploy/sandbox
.venv/Scripts/python.exe -X utf8 -B -u work/l30/sandbox/accept.py -n 20
.venv/Scripts/python.exe -X utf8 -B -u work/l30/sandbox/environment.py work/l30/sandbox/backend_probe.py
.venv/Scripts/python.exe -X utf8 -B -u work/l30/sandbox/limits.py
```

挂载预检首次错误地从设备名读取 NFS 地址，改为检查实际挂载选项中的 `addr` 后重跑通过。早期 runner 结果保留在 `accept-1798535436.json` 和 `accept-1798535476.json`。新增同代重建后，重新构建隔离镜像并复验。当前结果见 `accept-1798573140.json`（逐例差异、回执、挂载与 40 次计时）、`backend-1798573221.json`（授权、采集与释放）、`limits-1798573140.json`（字节边界）。凭据只由本机进程读取。
