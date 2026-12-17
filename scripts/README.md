# 工程脚本

- `stop.mjs` / `restart.mjs` / `local-control.mjs`：`pnpm stop` 通过仓库专属控制 socket 结束应用，再按精确 Compose project 标签停止 Compass / Sandbox 容器；保留容器和数据卷。`pnpm restart [-- --langfuse]` 使用 pnpm 内置 stop → restart → start 生命周期（中间脚本不重复启动），默认关闭观测；stop 阶段额外清理应用端口及同仓库 Scheduler，Docker API 不可用时继续进入启动恢复。`pnpm run restart`／直接执行 restart 脚本自行串起 stop → start。`local-control.mjs` 管理本机控制 socket，`local-control.test.mjs` 验证重复停止、已有实例保护和退出确认。

- `docker-ready.mjs`：启动前检查 Docker API；打开 Desktop 后以有超时的探测轮询引擎就绪，支持取消；启动失败或 120 秒未就绪时强制停止 Desktop 并重试一次，再次失败则明确退出。

- `start.mjs`：`pnpm start` 一键启动本地完整环境；`pnpm start --langfuse` 追加 Langfuse。启动 PostgreSQL / Redis / Sandbox、执行 Web / Agent 迁移，以两个 Agent 副本运行后台 Worker，等待 Web / Agent / Home / Memory 就绪后启动 Scheduler。要求已安装依赖、配置根 `.env` 并初始化数据库和账号；独立 start 遇到端口占用时提示 restart；Home 复用完整的已有分发资源，缺失时才生成。Ctrl+C 终止本次应用进程并保留依赖容器及数据。`start.test.mjs` 与 `tasks.test.mjs` 覆盖参数、Worker 令牌分配及 Turbo 环境透传。

- `observability.mjs`：`pnpm observability <init|up|status|logs|down>` 创建私有配置、启停同项目的六个 Langfuse 服务；固定本机 Docker、独立持久卷和无覆盖初始化。`observability.test.mjs` 验证权限、凭据分配与命令范围；运行参数及存储见 [观测说明](../deploy/observability/README.md)。

- `deploy.mjs`：`pnpm run deploy [app]` 本机 Docker 部署入口，省略 app 部署全部五个应用。固定本地 socket、Compose 文件和项目名；预检端口与已有数据库健康，构建后停止所选应用，显式执行所属迁移，再启动并验证。使用 `work/local-deploy.lock` 互斥，失败保留现场和卷。`deploy:status` / `deploy:logs` 支持 app，`deploy:down` 停止整个项目并保留卷。参数和执行顺序由 `deploy.test.mjs` 验证，详见 [部署说明](../deploy/README.md)。

- `format-hook.test.mjs`：本地 Claude Code 和 Codex 编辑 Hook 的验收。只有本地 Hook 和两个客户端入口齐备时，`pnpm test:tooling` 才执行这组测试。

- `lesson-17-start.py`：旧课堂专用启动器仅返回退出说明，原实现归档至 `examples/showcases/retail/reference/`。普通 Agent 使用统一开发入口；独立教学脚本从 `examples/showcases/retail/runner.py` 显式运行。

- `tasks.mjs`：透传任务和筛选参数至 Turbo；运行时任务加载根 `.env` 并跳过版本探测，构建和检查不加载本地密钥。缓存使用 Node / pnpm 指纹及独立的 Python 指纹；缺少 Python 工具时记录 `unavailable`，由实际 Python 任务报告缺失，home 可独立运行。
- `workspace-filters.mjs`：将 `-F home` 等简单短名解析为完整包名；通过 `pnpm --recursive list --depth -1 --json` 自动发现成员，遵循 workspace 的 glob 与排除规则，无需维护 app 列表。完整包名、目录、复合 Turbo 选择器及 `--` 后的应用参数保持原样；未知短名和重名均明确报错。
- `workspace-filters.test.mjs`：验证各类筛选参数、排除、冲突与新增 app 自动发现；自动遍历真实 app 检查 [应用准入规范](../apps/README.md)，覆盖原始命令 `pnpm dev -F <短名>`。
- `tasks.test.mjs`：用无 Python 的隔离目录验证参数透传、环境加载与工具链指纹，并通过真实 Turbo dry-run 验证 home / Web 任务依赖及 agent / memory 独立构建与检查。运行 `pnpm test:tooling`，根 `pnpm check` 自动包含此检查。
- `export-contracts.py` / `contracts.mjs`：串行生成及检查网络契约。
- `check-workspace.py`：检查 Python / pnpm 内部依赖图与 Python 跨 app 导入。
- `doctor.mjs`：检查 Node、pnpm、uv、Docker Compose 和 Docker daemon。
- `smoke.mjs`：访问实际运行的 Web、BFF、Agent、PostgreSQL 合成数据链路，不缓存；`pnpm smoke --web` 仅验证 Web 存活、就绪和登录门禁；`pnpm smoke --memory` 同时检查独立 Memory 数据库、pgvector 扩展和迁移版本的 readiness。

部署入口使用 `smoke --local --apps <逗号分隔的应用名>`，固定 loopback 地址且不加载根 `.env`；按所选应用检查 home 页面/素材、Web 登录门禁、Agent seed 或 Memory 就绪。Worker 由部署脚本检查容器运行状态。

开发环境为 macOS / Linux；Windows 使用 WSL2。脚本入口以根 package.json 为准。契约生成登记为不缓存的根 `//#contracts` 任务，由 Web 的 build / typecheck 显式依赖；单独执行 `pnpm contracts` 也可更新生成文件。

- `data-seed.mjs`：`pnpm data:seed` 的无缓存运行入口，加载根 `.env` 后调用 `tools/data-seed` 的独立 `compass-data-seed` Python 包。只使用显式 `COMPASS_RETAIL_*` 凭据；业务包生成不需要数据库连接。详见 [操作说明](../docs/data-seeding.md)。

- `prepare-data.mjs`：`pnpm data:prepare` 使用 Node.js 标准库校验 `data/retail/` 的 Git LFS 压缩包，流式解压并校验后生成忽略 Git 的 SQL；重复执行校验现有文件，拒绝覆盖内容不符的文件。只准备数据，不访问数据库。`prepare-data.test.mjs` 覆盖解压、重复执行、LFS 指针、缺失文件、两层校验失败和解压失败清理，由 `pnpm test:tooling` 自动执行。

Agent 的 `pnpm db:seed -F agent` 加载默认 Retail 导入参数和应用加密密钥。导入后的运行时使用 Agent 库内配置；Agent 的 `dev` 接收 Retail 及通用数据连接端点允许列表，Web 启动和 seed 不接收 Retail 导入凭据。

Web 数据库任务通过相同短名发现机制转发，入口在 [apps/web/scripts](../apps/web/README.md)：`db:provision`、`db:migrate`、`db:apply-sql`、`db:manage`、`seed` 及专用 `test:setup` / `test:integration` / `test:e2e` 为非缓存运行任务；`db:sql` / `db:sql:check` 不加载本地凭据。

显式声明 `interactive: true` 的一次性任务要求单个 workspace filter，由根入口直接透传 stdin 给 pnpm 子进程；不经 Turbo 的终端 UI。这使受管密码的隐藏 TTY/管道输入可用，仍加载根环境、复用 workspace 发现并且不缓存。

- `sandbox.mjs`：`pnpm sandbox <init|up|status|logs|down>` 管理课堂 OpenSandbox/NFS；私有密钥写入忽略目录，停止保留数据卷。

- `local-ports.mjs`：restart 清理 8100–8103 和 8105 的监听进程及同仓库启动器、热重载父进程和 Scheduler；先 TERM，5 秒后 KILL，确认端口释放。Docker 发布端口只停止对应容器，保留卷。`local-ports.test.mjs` 用真实监听进程验证热重载、忽略 TERM、重复清理及其他端口不受影响；`restart.test.mjs` 验证实际 pnpm 生命周期和参数透传。
