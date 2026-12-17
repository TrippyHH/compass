# Compass 跟课工具包

《企业级Agent工程架构实战营》从第 11 课开始跟随开发。打开 [Compass 跟随开发手册](../../../apps/home/public/follow-along/index.html)，了解跟课方式和 4 个 Skill 的用途。下载 ZIP，解压后用 Codex 打开 `compass-practice`，再从逐课手册复制对应指令。

[查看逐课手册](../lessons/README.md) · [开发环境与常见问题](../README.md) · [纯 Prompt 跟课手册](AI跟课手册（纯Prompt版）.md)

第一次搭建公共环境时运行 `@compass-bootstrap`。准备工程需要 Git、Git LFS 和课程仓库访问权限。个人需求建档还需要 My AI Infra 的 `my-create-feature`。手动操作见 [Git 与检查点管理](../references/git-workflow.md)。

已有工程升级前先备份练习父目录的 `.agents`，比对个人修改后成套更新四个 Compass Skill、课程登记表和 Prompt。保留其他工具和练习记录。

## 从源码使用

在仓库根目录运行 `node apps/home/scripts/follow-along.mjs`，生成本地下载包和配套文档。已有练习父目录时，也可运行 `python3 docs/guides/follow-along/assets/install.py --root "$HOME/compass-practice"` 复制工具和课程登记表。脚本发现同名文件内容不同时会停止，升级时请先比对备份。
