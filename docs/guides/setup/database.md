# 数据库初始化

先确认自己在哪一步。已经用 `@compass-bootstrap` 完成公共环境准备的同学，核对返回的实例和数据即可。

## 第一次搭建公共环境

在 `compass-practice` 打开会话。还没准备环境时，按[软件与开发工具](software.md)运行 `@compass-bootstrap`。Skill 使用 `.compass-base/` 下的 `v0.0.1` 快照完成配置、迁移和样本检查。

- **已有 PostgreSQL**　先确认实例、端口、容器和卷的归属。想保留其他项目的环境时，选择独立端口和数据卷。
- **检查结果**　分别查看应用库连接、迁移和样本检查，以及零售库的导入结果。只需浏览教学数据时，检查能否打开 `retail_course` 下的表。
- **上次中断**　回到原父目录再次运行检查，按缺项继续，保留已有实例和数据。

## 开始开发某一课

从[逐课手册](../lessons/README.md)选好起点，用 `@compass-prepare` 创建或复用个人工程。先跑起点测试。需要数据库联调时，再按[逐课联调配置](../references/integration.md)确认这一版用到哪些库。

## 在个人工程里初始化或升级

1. 在个人工程根目录检查 `.env`。缺少时从该版本的 `.env.example` 创建，已有文件只补缺项。按[数据库隔离说明](../references/database-isolation.md)核对连接，密钥留在本机。
2. 按工程 README 安装依赖。支持这些入口时，依次用 `pnpm install --frozen-lockfile`、`pnpm run setup` 和 `pnpm doctor` 检查环境。需要本地 Compose 实例时运行 `pnpm db:up`。
3. 先确认目标库和备份，再按该版本说明运行 `pnpm db:migrate`、`pnpm db:seed`。只执行当前工程已有的迁移。核对版本、连接权限和样本数据。
4. 要让 Agent 查询零售数据时，另按[零售教学数据准备](../references/retail-data.md)配置受限查询库。应用样本和受限零售库分别准备。
