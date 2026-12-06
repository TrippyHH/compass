# OpenSandbox（第 18 课）

本目录提供课堂 OpenSandbox Server 的 Docker runtime 配置。Server 负责通过本机 Docker 创建隔离 Python 容器；Agent 只通过 HTTP SDK 调用，不持有 Docker socket。

## 前置

- Docker Desktop/Engine 已启动，`docker ps` 可用。
- 首次拉取实验镜像：

```bash
docker pull python:3.12
docker pull opensandbox/execd:v1.1.0
```

## 启动

从 Compass 根目录：

```bash
uvx opensandbox-server init-config work/sandbox.toml --example docker --force
# Windows PowerShell 无交互启动
$env:OPENSANDBOX_INSECURE_SERVER = "YES"
uvx opensandbox-server --config work/sandbox.toml
```

健康检查：

```bash
curl http://127.0.0.1:8080/health
```

Agent 根 `.env` 启用：

```dotenv
COMPASS_SANDBOX_ENABLED=true
COMPASS_SANDBOX_DOMAIN=localhost:8080
COMPASS_SANDBOX_IMAGE=python:3.12
```

然后重启 Agent。`python_analysis` 会为每次调用创建独立 Sandbox，执行结束在 `finally` 中 `destroy()`；失败会分类为 `sandbox_unavailable`、`analysis_timeout` 或 `sandbox_cleanup_unconfirmed`。

## 边界

- 这是 Docker runtime，不是 NFS 持久卷；当前 Artifact 仍在 Run 内登记字节。
- Server 未配置 API key，仅用于本地课堂，必须绑定 `127.0.0.1`；共享环境应配置 `server.api_key` 并启用 TLS/网关。
- Agent 若运行在容器内，`localhost:8080` 指向 Agent 容器自身；需改为宿主机可达地址（如 `host.docker.internal`）并按网络策略放行。
- MCP、NFS-Ganesha、审批恢复仍未接入；不要将本目录描述为完整第 18 课 Sandbox/NFS 交付。
