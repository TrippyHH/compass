# Compass 跟课工具包

《企业级Agent工程架构实战营》从第 11 课开始的开发练习。用浏览器打开本地的 [Compass 跟随开发手册](../../../apps/home/public/follow-along/index.html)，可以查看流程图、切换路线、复制指令。在仓库根目录运行 `node apps/home/scripts/follow-along.mjs` 生成本地下载包和配套文档。也可以从官网「跟随开发」下载 ZIP，解压后在 Codex 直接打开 `compass-practice`。

## 选起点

| 目标                                   | 发给 AI 的指令                  | 手动操作                        |
| -------------------------------------- | ------------------------------- | ------------------------------- |
| 从脚手架开始，后面每课接着自己的提交做 | `$compass-prepare 第 11 课`     | [连续跟课手册](连续跟课手册.md) |
| 直接练第 24 课，保留原来的工程         | `$compass-prepare 选练第 24 课` | [按课选练手册](按课选练手册.md) |

只用聊天工具时，打开 [AI 跟课手册（纯 Prompt 版）](AI跟课手册（纯Prompt版）.md)，或从 [17 份独立 Prompt](assets/prompts/README.md) 中选择当前步骤。按课查看环境、迁移和验收要求请回到[逐课指南](../README.md)。

## 使用四个 Skill

下载包已包含 `.agents/skills/` 和 `.agents/prompts/`。已有练习目录时，把 `.agents` 复制到与 `compass-mine` 同一层。如果已有 `.agents`，只合并缺少的文件，保留原配置。直接从本仓库取用时，把 `assets/skills` 和 `assets/prompts` 复制到练习目录的 `.agents/` 下。

1. 在 AI 编程工具里打开 `$HOME/compass-practice`，新建会话。第一次准备软件和数据库时运行 `$compass-bootstrap`，已有环境可直接使用上表的指令。
2. 确认当课起点、练习工程和课程资料。连续跟课用 `compass-mine`，单课选练用 `compass-lNN`，老师的 `compass-ref` 留作对照。
3. 想自己设计方案，运行 `$compass-from-prd`。想沿用老师的设计，运行 `$compass-from-design`。这两个入口需要另行安装 My AI Infra 的 `my-create-feature`。

准备工程需要 Git、Git LFS 和 Compass 仓库访问权限。完整依赖与后续操作见 [Skill 使用说明](assets/skills/README.md)。也可在仓库根目录运行可选的复制脚本 `python3 docs/guides/follow-along/assets/install.py --root "$HOME/compass-practice"`。
