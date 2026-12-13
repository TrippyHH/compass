# Compass 跟课工具

《企业级Agent工程架构实战营》

解压后把整个 `compass-practice` 文件夹放到你平时写代码的位置，用 Codex 打开它。新建会话，在输入框键入 `@`，接着输入 `compass-prepare`，从候选列表选中这个 Skill，再输入课号和任务。无需运行安装脚本。

已有练习工程时，把包里的 `.agents` 复制到 `compass-mine` 所在的父目录。已有 `.agents` 时，只补齐 `skills/` 和 `prompts/` 下缺少的内容，保留已有配置。macOS 在 Finder 中按 `Command + Shift + .` 可显示隐藏目录。

新电脑先用 `@compass-bootstrap` 准备公共环境和数据库。以后打开原练习父目录，沿用已有环境。

## 第一次跟课

A 接着自己的工程开发，B 单独选练一课。X 从需求自己设计，Y 沿用老师的技术方案。选择一行，在同一会话分两次发送。等工程就绪、核对起点测试后再建档。建档需要 My AI Infra 的 `my-create-feature`。

| 组合 | 先准备工程 | 再创建个人需求 |
| --- | --- | --- |
| AX 连续跟课，自己设计 | `@compass-prepare 从第 11 课开始连续跟课` | `@compass-from-prd 第 11 课` |
| AY 连续跟课，沿用方案 | `@compass-prepare 从第 11 课开始连续跟课` | `@compass-from-design 第 11 课` |
| BX 单独选练，自己设计 | `@compass-prepare 选练第 24 课` | `@compass-from-prd 第 24 课` |
| BY 单独选练，沿用方案 | `@compass-prepare 选练第 24 课` | `@compass-from-design 第 24 课` |

## 下次继续

- **同一课**。原会话直接说「继续下一批」。换会话后说「请检查上次的个人需求、代码和测试记录，告诉我接着做什么」，注明工程目录、课号和 X 或 Y。已有个人需求时无需重新建档。
- **A 接着学下一课**。保存当前进度，发送 `@compass-prepare 沿用 compass-mine，继续第 12 课`。准备好后重新选 X 或 Y，把建档指令里的课号改成 12。
- **B 换一课练习**。发送 `@compass-prepare 保留 compass-l24，选练第 33 课`。确认新工程为 `compass-l33`，再用 X 或 Y 建立第 33 课的个人需求。

## 其他入口

| 想做什么 | 入口 |
| --- | --- |
| 在新电脑上安装基础软件、准备应用库和零售数据 | [公共环境](skills/compass-bootstrap/SKILL.md) |
| 连续跟课、选练某课、从 PRD 或技术方案复现 | [四个 Skill 的使用方法](skills/README.md) |
| 不安装 Skill，直接把一条消息发给 AI | [17 份独立 Prompt](prompts/README.md) |

## 开发环境

Compass 脚手架支持 macOS、Linux 和 Windows 上的 WSL2。Windows 用户请在 WSL2 的 Linux 文件系统里打开练习目录并运行开发命令。远程开发时在实际运行代码的主机上安装依赖。更换设备后重新检查工具、凭据和数据库，避免直接搬用另一台机器的虚拟环境。
