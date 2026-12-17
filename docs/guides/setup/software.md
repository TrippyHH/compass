# 软件与开发工具

第一次跟课，先从[跟随开发手册](../follow-along/README.md)下载工具包。解压后用 Codex 打开独立的 `compass-practice` 目录，确认这一层能看到 `.agents/skills` 和 `.agents/prompts`。已有个人工程的同学可以先做只读检查。

## 新电脑上第一次准备

```text
@compass-bootstrap 准备公共开发环境和零售数据库。
```

Skill 会检查工具、补齐依赖，在 `.compass-base/` 里准备初始脚手架和公共数据库。发现已有数据库时，先确认要复用哪个实例，或选择新建独立实例。此时还用不到个人工程。

## 已有环境，只想检查

```text
@compass-bootstrap 只检查本机环境和数据库，不修改配置。
```

查看返回的工具版本、数据库实例、样本检查结果和未完成项。若已满足本课需要，进入[逐课手册](../lessons/README.md)，用 `@compass-prepare` 准备个人工程。

## 手动检查工具

- macOS 和 Linux 在本机终端操作。Windows 在 WSL2 的 Linux 目录里打开工程并执行命令。
- 确认 Git、Git LFS 和课程仓库访问权限。按起点的版本文件与锁文件安装工具，常用版本为 Node.js 24、pnpm 11.3.0、Python 3.13 和 uv 0.13.0。
- 完整联调还要启动 Docker，确认 Compose 可用。只练单个组件时按本课需要准备依赖。

```sh
git --version
git lfs version
node --version
pnpm --version
python3 --version
uv --version
docker compose version
mai --version
```

工具包包含四个 Compass Skill。建档和后续 SDD 使用 My AI Infra，在个人工程中用 `mai plan` 检查是否已装配 `my-create-feature` 等工具。只用自然语言跟课时，查看[纯 Prompt 跟课手册](../follow-along/AI跟课手册（纯Prompt版）.md)。

[下一步 · 数据库初始化](database.md) · [遇到问题](../references/troubleshooting.md)
