# 本地 IDEA 调试指南

在 IDEA（PyCharm 内核）里给 Compass 的 Python 服务打断点调试的完整配置说明。前端仍由 `pnpm dev` 启动，Python 服务由 IDEA 以 Debug 方式启动。

## 适用环境

| 项       | 值                                                                                     |
| -------- | -------------------------------------------------------------------------------------- |
| IDE      | IntelliJ IDEA Ultimate 2026.2 / PyCharm 2026.2（需要 Python 插件）                     |
| 解释器   | 项目根目录 `.venv`（uv 创建，CPython 3.13.x，Windows 布局 `.venv\Scripts\python.exe`） |
| 操作系统 | Windows 10/11（本项目 README 也支持 WSL2，路径改为 `.venv/bin/python`）                |

前置条件：

1. 已执行 `pnpm setup`（生成 `.venv` 与契约）。
2. 根目录已有 `.env`（从 `.env.example` 复制）。
3. 数据库已启动：`pnpm db:up`，并已完成 `pnpm db:migrate` / `pnpm db:seed`。

## 为什么不能只跑 `pnpm dev`

`pnpm dev` 启动的 Python 进程是：

```
uv run --locked --package compass-agent uvicorn compass_agent.main:app --host 127.0.0.1 --port 8000 --reload
```

进程里没有挂任何调试器，IDEA 的断点不会生效（断点显示为灰色未绑定）。另外 `--reload` 会让真正的应用跑在 uvicorn 的子进程里，断点与调试会话都不稳定。

因此本地调试时把启动拆成两半：

| 角色             | 启动方式                  | 端口         |
| ---------------- | ------------------------- | ------------ |
| home（官网）     | `pnpm dev -F home -F web` | 3001         |
| web（Web / BFF） | 同上                      | 3000         |
| agent            | IDEA Debug                | 8000         |
| memory           | IDEA Debug                | 8001         |
| worker           | IDEA Debug                | 无 HTTP 端口 |

> 不要在 IDEA 起 agent 的同时再跑全量 `pnpm dev`，否则 8000 / 8001 端口冲突。

## 步骤一：只启动前端

在项目根目录执行：

```bash
pnpm dev -F home -F web
```

- home：<http://127.0.0.1:3001>
- web：<http://127.0.0.1:3000>
- 根 `.env` 由根任务脚本 `scripts/tasks.mjs` 加载，Web 需要的 `AGENT_API_URL`、`COMPASS_AGENT_SERVICE_TOKEN` 等变量都已就绪。
- Web 启动时会先停止占用目标端口的旧实例，再启动自身。

## 步骤二：把调试引擎切到 pydevd

`Settings → Python → Debugger`，**Mode** 选择 **pydevd**。

![Python Debugger 设置：Mode 选择 pydevd](images/pydevd-mode.png)

原因：2026.2 默认的 **debugpy(DAP)** 后端在“Module 模式 + 参数里带 `app:app`”时启动会直接失败，IDE 日志报：

```
Error running 'agent':
Illegal char <:> at index 18: compass_agent.main:app --host 127.0.0.1 --port 8000
    at com.intellij.python.dap.run.DebugpyConfigUtilsKt.getProgramPath
```

切到 pydevd 后模块模式的 uvicorn 可以正常调试。

> 该选择按项目保存在 `.idea/workspace.xml` 的 `myDebuggerBackend` 属性中。
> 如果不想改全局设置，也可以用文末的“脚本模式”兜底方案。

## 环境变量：用 `--env-file`，不要填 `$PROJECT_DIR$` 宏

IDEA 的 **Paths to ".env" files** 字段**不展开** `$PROJECT_DIR$` 这类宏，填了会在启动时直接失败：

```text
Error running 'worker'
Cannot read file: $PROJECT DIR$/.env
```

因此本项目统一这样处理环境变量：

| 服务           | 环境变量来源                                                                                                                                   |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| agent / memory | Script parameters 末尾加 `--env-file ../../.env`（相对 Working directory），uvicorn 启动时会打印 `INFO: Loading environment from '../../.env'` |
| worker         | 脚手架不读取环境变量，`.env` 字段留空即可                                                                                                      |

如果确实想用这个字段，请填**绝对路径**（如 `E:\...\compass\.env`），不要写宏。

缺少 `COMPASS_AGENT_SERVICE_TOKEN` 时，agent 的模型接口会返回 503「模型服务未配置服务身份。」。

## 步骤三：agent（端口 8000）

`Run → Edit Configurations → + → Python`，按下表填写：

| 字段                  | 值                                                                          |
| --------------------- | --------------------------------------------------------------------------- |
| Name                  | `agent`                                                                     |
| Module                | `compass-agent`                                                             |
| Python interpreter    | 项目 `.venv`（3.13.x）                                                      |
| 运行方式              | `module`，模块名 `uvicorn`                                                  |
| Script parameters     | `compass_agent.main:app --host 127.0.0.1 --port 8000 --env-file ../../.env` |
| Working directory     | `$PROJECT_DIR$/apps/agent`                                                  |
| Environment variables | `PYTHONUNBUFFERED=1`                                                        |
| Paths to ".env" files | 留空                                                                        |

![agent 运行配置](images/agent-config.png)

注意：

- **Paths to ".env" files 保持留空**（截图里就是空的）。这个字段不展开 `$PROJECT_DIR$` 宏，填了会报 `Cannot read file: $PROJECT DIR$/.env`；环境变量改由 Script parameters 里的 `--env-file ../../.env` 注入，详见上一节。
- **Working directory 不要写 `...\apps\agent`**。IDE 会把它当相对路径解析成 `C:\WINDOWS\system32\...\apps\agent`，启动时抛 `NoSuchFileException`。用 `$PROJECT_DIR$` 宏或点右侧文件夹图标选目录。
- **不要加 `--reload`**。热重载会重启子进程，断点与调试会话都会断；调试期间用 IDEA 的 Rerun 重新启动即可。
- 截图是在补 `--env-file` 之前截的，**以表格里的参数为准**。

## 步骤四：memory（端口 8001）

配置方式与 agent 一致，仅换模块、参数和工作目录：

| 字段                  | 值                                                                           |
| --------------------- | ---------------------------------------------------------------------------- |
| Name                  | `memory`                                                                     |
| Module                | `compass-memory`                                                             |
| 运行方式              | `module`，模块名 `uvicorn`                                                   |
| Script parameters     | `compass_memory.main:app --host 127.0.0.1 --port 8001 --env-file ../../.env` |
| Working directory     | `$PROJECT_DIR$/apps/memory`                                                  |
| Environment variables | `PYTHONUNBUFFERED=1`                                                         |
| Paths to ".env" files | 留空                                                                         |

![memory 运行配置](images/memory-config.png)

## 步骤五：worker（无 HTTP 端口）

| 字段                  | 值                                |
| --------------------- | --------------------------------- |
| Name                  | `worker`                          |
| Module                | `compass-worker`                  |
| 运行方式              | `module`，模块名 `compass_worker` |
| Script parameters     | 留空                              |
| Working directory     | `$PROJECT_DIR$/apps/worker`       |
| Environment variables | `PYTHONUNBUFFERED=1`              |
| Paths to ".env" files | 留空（worker 不读取环境变量）     |

![worker 运行配置](images/worker-config.png)

> `Script parameters` 必须留空。曾出现过填入一个破折号 `—` 的情况，它会被当作参数传给 Python 进程。

## 步骤六：启动与验证

启动顺序：先 `pnpm dev -F home -F web`，再在 IDEA 里依次 Debug 启动 `agent`、`memory`、`worker`。

agent 启动成功的控制台输出类似：

```text
"E:\...\compass\.venv\Scripts\python.exe" -X pycache_prefix=... "D:/Develop/PyCharm 2026.2.2/plugins/python-ce/helpers/pydev/pydevd.py" \
  --module --multiprocess --qt-support=auto --client 127.0.0.1 --port 53839 \
  --file uvicorn compass_agent.main:app --host 127.0.0.1 --port 8000 --env-file ../../.env
Connected to pydev debugger (build 262.10315.174)
INFO:     Loading environment from '../../.env'
INFO:     Started server process [19112]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
```

命令行验证（PowerShell）：

```powershell
# agent 存活检查（注意是 /healthz，不是 /health）
Invoke-WebRequest http://127.0.0.1:8000/healthz -UseBasicParsing | Select-Object -Expand Content
# {"status":"ok","service":"compass-agent"}

# agent 依赖数据库与迁移
Invoke-WebRequest http://127.0.0.1:8000/readyz -UseBasicParsing | Select-Object -Expand Content

# memory 存活检查
Invoke-WebRequest http://127.0.0.1:8001/healthz -UseBasicParsing | Select-Object -Expand Content
# {"status":"ok","service":"compass-memory","stage":"scaffold"}

# 端口是否在监听
netstat -ano -p TCP | Select-String ':8000|:8001'
```

断点验证：在 [apps/agent/src/compass_agent/main.py](../../apps/agent/src/compass_agent/main.py) 的 `health()`（`/healthz`）或某个业务接口里打断点，然后执行上面的 `/healthz` 请求，IDEA 应停在断点处。

## 常见问题

| 现象                                                                   | 原因与处理                                                                                                                           |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| 控制台只停在 `debugpy listening on 127.0.0.1:xxxxx`，没有 uvicorn 日志 | 调试后端启动失败或未完成 attach。检查是否切到 pydevd；查看 `Help → Show Log in Explorer` 里的 `idea.log` 是否有 `Illegal char <:>`。 |
| 前端模型页 503「模型服务暂时不可用，请稍后重试。」                     | BFF 连不上 agent（agent 未启动或端口不对）。先确认 `netstat` 里 8000 在监听。                                                        |
| 前端模型页 503「模型服务未配置服务身份。」                             | agent 没加载根 `.env`，缺 `COMPASS_AGENT_SERVICE_TOKEN`。在 Script parameters 加 `--env-file ../../.env`。                           |
| 启动报 `NoSuchFileException: C:\WINDOWS\system32\...\apps\agent`       | Working directory 写成了 `...\apps\agent`，改成 `$PROJECT_DIR$/apps/agent`。                                                         |
| 启动报 `Cannot read file: $PROJECT DIR$/.env`                          | **Paths to ".env" files** 不展开 `$PROJECT_DIR$` 宏。留空，改用 uvicorn 的 `--env-file ../../.env`；或填绝对路径。                   |
| 端口 8000 / 8001 被占用                                                | 全量 `pnpm dev` 已启动同名服务，或上次调试进程未退出。停掉旧进程后重启。                                                             |
| 断点灰色、不停                                                         | 确认调试引擎是 pydevd；确认进程是由 IDEA Debug 启动（而不是 `pnpm dev` 起的）。                                                      |

## 兜底方案：脚本模式启动（不改全局调试引擎）

如果坚持使用 debugpy 后端，可以把运行方式从 `module` 改为 `script`，用一个小入口文件启动，避开 `getProgramPath` 对冒号参数的解析：

```python
# apps/agent/dev_server.py（仅本地调试用，勿提交）
import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "compass_agent.main:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
        env_file="../../.env",
    )
```

memory 同理，把模块换成 `compass_memory.main:app`、端口换成 8001。

## 可选：把配置共享给团队

在 Edit Configuration 勾选 **Store as project file**，配置会写到 `.idea/runConfigurations/` 下，可以随仓库共享（`.idea/` 当前被 `.gitignore` 忽略，需要时单独放开）。
