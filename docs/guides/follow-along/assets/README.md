# Compass 跟课工具

《企业级Agent工程架构实战营》

解压后把整个 `compass-practice` 文件夹放到你平时写代码的位置，用 Codex 打开它。新建会话，在输入框键入 `@`，接着输入 `compass-prepare`，从候选列表选中这个 Skill，再输入课号和任务。无需运行安装脚本。

已有练习工程时，把包里的 `.agents` 复制到 `compass-mine` 所在的父目录。已有 `.agents` 时，只补齐 `skills/` 和 `prompts/` 下缺少的内容，保留已有配置。macOS 在 Finder 中按 `Command + Shift + .` 可显示隐藏目录。

新电脑先发送 `@compass-bootstrap` 准备环境。环境就绪后，发送 `@compass-prepare 第 11 课` 开始连续跟课。

| 想做什么 | 入口 |
| --- | --- |
| 在新电脑上安装基础软件、准备应用库和零售数据 | [公共环境](skills/compass-bootstrap/SKILL.md) |
| 连续跟课、选练某课、从 PRD 或技术方案复现 | [四个 Skill 的使用方法](skills/README.md) |
| 不安装 Skill，直接把一条消息发给 AI | [17 份独立 Prompt](prompts/README.md) |

## 开发环境

Compass 脚手架支持 macOS、Linux 和 Windows 上的 WSL2。Windows 用户请在 WSL2 的 Linux 文件系统里打开练习目录并运行开发命令。远程开发时在实际运行代码的主机上安装依赖。更换设备后重新检查工具、凭据和数据库，避免直接搬用另一台机器的虚拟环境。
