# Git 与检查点管理

使用 Skill 时，按[逐课手册](../lessons/README.md)第 1 节准备工程、第 5 节保存个人检查点。以下命令供手动准备时使用。

## 准备参考库

在练习父目录中维护老师的 `compass-ref` 和彼此独立的个人仓库。首次手动准备参考库时执行下面的命令。已有目录先检查来源和修改。

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --branch main --single-branch --no-tags https://github.com/shanggqm/compass.git compass-ref
```

首次准备本课时获取主线，记录规格提交号。恢复已有练习时沿用保存的提交号。

```sh
git -C compass-ref fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
git -C compass-ref rev-parse refs/remotes/origin/main
```

只在参考库查看老师的完成标签。按目录登记的标签从 origin 获取后，用 `git show 标签名:文件路径` 阅读指定文件。个人工程无需设置老师的远端。备份到自己的私有仓库前，先检查工作区、暂存区和远端地址。

已有 Fork 或 worktree 时，先看 `git remote -v` 和 `git worktree list`。共享远端的目录可能把 origin 指向老师或个人 Fork。保留原目录，另建练习父目录使用跟课工具。

## A · 连续跟课

第一次创建前，在练习父目录执行下列命令。已有工程跳过。

```sh
(
  set -e
  git -C compass-ref fetch --no-tags origin refs/tags/v0.0.1:refs/tags/v0.0.1
  mkdir compass-mine
  git -C compass-mine init
  git -C compass-mine fetch --no-tags ../compass-ref refs/tags/v0.0.1:refs/tags/v0.0.1
  GIT_LFS_SKIP_SMUDGE=1 git -C compass-mine switch -c my-practice v0.0.1
)
```

在个人工程中确认 `git status -sb` 和 `git remote -v`。按起点说明准备依赖并跑回归。需要脚本生成准备记录时，在父目录使用`@compass-prepare`复用现有工程。纯 Prompt 方式首次用 01A，换课用 08。

## B · 按课选练

先查[逐课目录](../lessons/README.md)的选练起点。第 24 课用第 23 课完成标签，规格仍取自已固定的 main。换课时同时替换课号和 base。未登记起点或标签不可用时保留原工程，改用连续跟课或选择其他课，避免猜测标签。已有工程跳过创建，直接回到个人分支。

```sh
(
  set -e
  n=24
  base=compass/L23-complete
  dir="compass-l$n"
  git -C compass-ref fetch --no-tags origin "refs/tags/$base:refs/tags/$base"
  mkdir "$dir"
  git -C "$dir" init
  git -C "$dir" fetch --no-tags ../compass-ref "refs/tags/$base:refs/tags/$base"
  GIT_LFS_SKIP_SMUDGE=1 git -C "$dir" switch -c "practice/l$n" "$base"
  git -C "$dir" status -sb
)
```

在个人工程按起点 README 准备依赖，运行已有测试。手动建档时使用参考库固定主线提交中的当课资料，保留已有草稿。若要调用课程建档 Skill，先用准备 Skill 复用该工程并生成准备记录。纯 Prompt 方式用 01B，换课用 09。

## 保存与核对检查点

- **连续跟课**　整课通过验收并在本地提交后，用 `my/L24-done` 这样的个人标签标记完成版本。下一课沿用个人工程。
- **按课选练**　只做本地提交，记下目录、分支和提交号。换课另建练习目录。
- **对照老师的实现**　完成自己的开发和自测后，在参考库查看当课完成标签。对照方法和保存指令见逐课手册第 4、5 节。

在个人工程执行 `git status -sb`、`git log -1 --oneline --decorate` 和 `git tag --points-at HEAD`，确认剩余改动、提交和标签。已有标签保留原位。
