# Compass 跟课工具

《企业级Agent工程架构实战营》

解压后把整个 `compass-practice` 文件夹放到你平时写代码的位置，用 Codex 打开它。新建会话，在输入框键入 `@`，从候选列表选中要用的 Skill，再输入任务。无需运行安装脚本。

已有工程时，先备份练习父目录下的 `.agents`。将新版的四个 Compass Skill 目录和配套 Prompt 作为一组更新，确认 `skills/compass-prepare/references/lessons.json` 与脚本来自同一个包。遇到个人修改先比较差异，保留其他工具、练习工程和准备记录。macOS 在 Finder 中按 `Command + Shift + .` 可显示隐藏目录。

新电脑先用 `@compass-bootstrap` 准备公共环境和数据库。以后打开原练习父目录，沿用已有环境。

## 第一次跟课，先选两件事

1. **代码写在哪里？** 第 11 课首次开工，A 和 B 都从 `v0.0.1` 脚手架开始。想以后接着自己的代码做，选 A，在 `compass-mine` 连续开发。只想单练一课，选 B，在 `compass-l11` 单独练习。
2. **技术方案怎么来？** 想根据产品需求文档（PRD）自己推导方案，选 X。想先读老师的方案，再结合自己的代码调整，选 Y。每一课都能重新选。

从下面选一行，在同一会话分两次发送。先核对工程目录和起点测试结果，通过后再创建个人需求。这一步需要 My AI Infra 的 `my-create-feature`。

| 组合 | 先准备工程 | 再创建个人需求 |
| --- | --- | --- |
| AX 连续跟课，自己设计 | `@compass-prepare 从第 11 课开始连续跟课` | `@compass-from-prd 第 11 课` |
| AY 连续跟课，沿用方案 | `@compass-prepare 从第 11 课开始连续跟课` | `@compass-from-design 第 11 课` |
| BX 单独选练，自己设计 | `@compass-prepare 选练第 11 课` | `@compass-from-prd 第 11 课` |
| BY 单独选练，沿用方案 | `@compass-prepare 选练第 11 课` | `@compass-from-design 第 11 课` |

## 下次继续

- **继续同一课时**，原会话可以直接说「继续下一批」。换会话后，按上次选择说明工程和路线。例如「我选了 BX，请只读检查 compass-l11 里第 11 课的个人需求、代码和测试记录，告诉我下一批先做什么。」已有个人需求时无需重新建档。
- **选 A 接着学下一课时**，保存第 11 课的进度，发送 `@compass-prepare 沿用 compass-mine，继续第 12 课`。准备好后重新选 X 或 Y，把建档指令里的课号改成 12。
- **选 B 换课时**，打开原练习父目录，输入 `@compass-prepare`，说明要保留 `compass-l11` 并提供新课号。核对目标课指定的前置检查点和独立练习目录，再选 X 或 Y。

## 其他入口

| 想做什么 | 入口 |
| --- | --- |
| 在新电脑上安装基础软件、准备应用库和零售数据 | [公共环境](skills/compass-bootstrap/SKILL.md) |
| 连续跟课、选练某课、从 PRD 或技术方案复现 | [四个 Skill 的使用方法](skills/README.md) |
| 不安装 Skill，直接把一条消息发给 AI | [17 份独立 Prompt](prompts/README.md) |

## 开发环境

Compass 脚手架支持 macOS、Linux 和 Windows 上的 WSL2。Windows 用户请在 WSL2 的 Linux 文件系统里打开练习目录并运行开发命令。远程开发时在实际运行代码的主机上安装依赖。更换设备后重新检查工具、凭据和数据库，避免直接搬用另一台机器的虚拟环境。
