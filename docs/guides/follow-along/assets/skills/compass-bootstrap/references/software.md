# 本机软件安装与复查

在学员实际使用的终端里检查。只要求检查时不下载、不安装、不启动服务，可能触发自动下载的版本管理器只检查本地缓存。安装模式下直接补齐缺项，逐项复查。已有工具能满足项目约束就复用。优先用现有版本管理器和当前用户目录，不切换系统默认版本，不改其他项目的配置。遇到管理员授权、许可确认或账号登录，先完成其余独立步骤，再指出需要本人处理的动作。

## 选择当前系统的安装方式

用 `uname -sm` 确认系统与架构。Linux 再看 `/etc/os-release` 和内核标识。检查虚拟化、内存与磁盘，课程建议内存 16 GB、可用空间 15 GB 以上，Docker 可用内存约 4 GB 起。记录实际资源对安装的影响。

| 系统 | 缺项补装 |
| --- | --- |
| macOS | 已有 Homebrew 时按需用 `brew install git`、`brew install git-lfs`。Docker Desktop 缺失时使用匹配芯片的官方安装包，启动应用并等待引擎就绪。 |
| Linux | Debian 或 Ubuntu 可用 `sudo apt-get update` 后按缺项执行 `sudo apt-get install -y git git-lfs`。Docker Engine 缺失时按当前发行版的 Docker 官方软件源安装引擎、CLI 和 Compose 插件，已有引擎时只补缺项。具备 systemd 的常规安装可用 `sudo systemctl start docker`，已有 rootless 环境沿用用户服务。其他发行版使用对应包管理器。 |
| Windows | 在 WSL2 的 Linux 发行版和原生目录内安装、检查与运行开发工具。尚无可用引擎时安装 Windows 版 Docker Desktop，启用目标发行版的 WSL Integration，在 WSL 内复查。避免同时启动第二套引擎。图形客户端可装在 Windows 端。 |

## 逐项核对工具链

`BASE` 为练习父目录下的 `.compass-base`。快照就位前可按下列 `v0.0.1` 基准安装，之后用 `BASE` 中的 `.node-version`、`.python-version`、`package.json` 和 README 复核。对每个命令用 `command -v` 查看实际路径。换终端后确认同样能找到相应版本。

| 软件 | 补装与复查 |
| --- | --- |
| Git 与 Git LFS | 检查 `git --version` 和 `git lfs version`。新装 LFS 后，若使用独立 Git 工作区拉取数据，在该仓库内执行 `git lfs install --local`，保留已有自定义 Hook。纯快照目录跳过此命令，避免误改父仓库。 |
| Node.js | 目标 24.12.0，项目接受 24.x。已有 nvm 时按需执行 `nvm install 24.12.0`、`nvm use 24.12.0`。没有管理器时用对应架构的官方发行包安装到用户目录。检查 `node --version` 和 `npm --version`。 |
| pnpm | 目标 11.3.0。优先复用项目声明的包管理器版本。当前 Node 有独立用户安装前缀时可用 `npm install --global pnpm@11.3.0`。若会覆盖已有版本，改用 `npm install --prefix "$HOME/.local/compass-tools" pnpm@11.3.0`，仅在本次运行的 PATH 前置该目录的 `node_modules/.bin`。在 `BASE` 中核验 `pnpm --version`。 |
| uv 与 Python | 课程基准 uv 0.13.0。缺失时使用现有管理器或从 `https://astral.sh/uv/0.13.0/install.sh` 获取官方安装脚本，确认来源后在用户目录安装。检查 `uv --version`。用 `uv python install 3.13.16` 补齐项目解释器，执行 `uv python find 3.13.16` 后用返回的解释器运行 `--version`。依赖安装后再查 `BASE` 内的 `.venv/bin/python --version`。 |
| My AI Infra | 先查 `mai --version`。缺少时在上述独立 Node 环境用 `npm install --global @easyuseai/my-ai-infra` 或相同的用户级 `--prefix` 方式安装，再查实际路径和版本。项目装配交给 `compass-prepare`。 |

## 核实 Docker 实际连接的引擎

先运行 `docker --version` 和 `docker compose version`，核对 Compose v2 命令可用。按以下顺序判断目标，确认本地后再访问引擎。

1. 有 `DOCKER_CONTEXT` 时检查该上下文。否则先看 `DOCKER_HOST`，没有显式地址再用 `docker context show` 找出当前上下文。
2. 对上下文使用 `docker context inspect "$CTX" --format '{{json .Endpoints.docker.Host}}'`，`CTX` 为上一步得到的名称。确认实际端点是本机 Docker 的 `unix:///` 套接字。遇到远程或来源不明的端点，只为当前命令选择已核实的本地上下文，后续命令沿用同一目标。保留用户默认上下文。
3. 用 `docker info --format '{{.ServerVersion}}'` 获取服务端版本。引擎启动中可在两分钟内有限重试。仍失败时区分服务未启动、套接字权限和 WSL 集成问题。避免放宽套接字权限。使用项目容器时无需另装本机 PostgreSQL 服务。

## 图形工具与交接

检查已有的 DBeaver 社区版或学员指定的数据库客户端。缺少图形工具且本机有桌面时，使用对应系统的官方安装包补装并确认可启动。无桌面的远程终端保留命令行验证，单列图形连接待验。AI 编程工具复用学员正在使用的 Codex、Claude Code 或 Cursor，核对账号、工作目录及终端可用性，无需重复安装多个客户端。

按实际情况报告已复用、已补装、仍受阻的项目和版本。把本次需要的 Node 版本、工具路径及 Docker 上下文带入后续终端。项目依赖就位后在 `BASE` 执行 `pnpm run doctor`。它只检查部分工具，上述版本、LFS、解释器、客户端和 My AI Infra 分别记录。
