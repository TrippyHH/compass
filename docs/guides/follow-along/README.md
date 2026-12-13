# Compass 跟课工具包

《企业级Agent工程架构实战营》从第 11 课开始的开发练习。用浏览器打开本地的 [Compass 跟随开发手册](../../../apps/home/public/follow-along/index.html)，可以查看流程图、切换路线、复制指令。在仓库根目录运行 `node apps/home/scripts/follow-along.mjs` 生成本地下载包和配套文档。也可以从官网「学习指南」打开手册，下载 ZIP 后在解压目录运行 `python3 install.py --root "$HOME/Compass练习"`。

## 选起点

| 目标                                   | 发给 AI 的指令                  | 手动操作                        |
| -------------------------------------- | ------------------------------- | ------------------------------- |
| 从脚手架开始，后面每课接着自己的提交做 | `$compass-prepare 第 11 课`     | [连续跟课手册](连续跟课手册.md) |
| 直接练第 24 课，保留原来的工程         | `$compass-prepare 选练第 24 课` | [按课选练手册](按课选练手册.md) |

只用聊天工具时，打开 [AI 跟课手册（纯 Prompt 版）](AI跟课手册（纯Prompt版）.md)，或从 [17 份独立 Prompt](assets/prompts/README.md) 中选择当前步骤。按课查看环境、迁移和验收要求请回到[逐课指南](../README.md)。

## 安装并使用四个 Skill

在 Compass 仓库根目录执行以下命令。安装器需要 Python 3.10+，会把 Skills 和 Prompts 复制到练习父目录的 `.agents/`。已有练习时将路径改为自己的目录。Windows 开发请在 WSL2 中执行。

```sh
python3 docs/guides/follow-along/assets/install.py --root "$HOME/Compass练习"
```

1. 在 AI 编程工具里打开 `$HOME/Compass练习`，新建会话。第一次准备软件和数据库时运行 `$compass-bootstrap`，已有环境可直接使用上表的指令。
2. 确认当课起点、练习工程和课程资料。连续跟课用 `compass-mine`，单课选练用 `compass-lNN`，老师的 `compass-ref` 留作对照。
3. 想自己设计方案，运行 `$compass-from-prd`。想沿用老师的设计，运行 `$compass-from-design`。这两个入口需要另行安装 My AI Infra 的 `my-create-feature`。

准备工程需要 Git、Git LFS 和 Compass 仓库访问权限。完整依赖与后续操作见 [Skill 使用说明](assets/skills/README.md)。安装预览、冲突处理和自定义目录见[安装说明](assets/README.md)。
