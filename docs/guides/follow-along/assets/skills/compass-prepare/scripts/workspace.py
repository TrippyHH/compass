"""Compass Git operations. Only the reference checkout can fast-forward."""

import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

URL = "https://github.com/shanggqm/compass.git"
START = "v0.0.1"
SCHEMA = "compass-prepare/1"
PERSONAL = ("compass-mine", "compass-mind")


def git(directory, *args):
    env = dict(
        os.environ,
        GIT_LFS_SKIP_SMUDGE="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
    )
    result = subprocess.run(
        ["git", "-C", str(directory), *args],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"Git 未完成 {args[0]}")
    return result.stdout.strip()


def commit(path, ref="HEAD"):
    return git(path, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")


def branch(path):
    return git(path, "branch", "--show-current")


def repository(path):
    if path.is_symlink() or not (path / ".git").exists():
        raise ValueError(f"目录不是独立的 Git 工作区，请检查 {path}")
    if Path(git(path, "rev-parse", "--show-toplevel")).resolve() != path.resolve():
        raise ValueError(f"工作区根目录不符 {path}")
    if not (path / "mai-specs").is_dir() or not (path / "apps").is_dir():
        raise ValueError(f"缺少 Compass 的 mai-specs 或 apps 目录 {path}")
    return path


def personal_progress(path, lesson, head):
    """Recognize the learner's workflow without claiming a lesson was passed."""
    previous = lesson - 1
    if git(path, "tag", "--merged", "HEAD", "--list", f"my/L{previous}-done"):
        return "personal-tag"
    context = path / "course-context"
    folder = context / f"L{previous}"
    record = folder / "preparation.json"
    if record.is_file() and not any(p.is_symlink() for p in (context, folder, record)):
        data = json.loads(record.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or any(
            data.get(k) != v
            for k, v in {
                "schema": SCHEMA,
                "mode": "continuous",
                "lesson": previous,
                "project": path.name,
            }.items()
        ):
            raise ValueError(f"请核对上一课准备记录 {record}")
        start = data.get("start")
        if not isinstance(start, str) or not re.fullmatch(r"[a-f0-9]{40,64}", start):
            raise ValueError(f"请核对上一课起点 {record}")
        check_base(path, start)
        if head != start or git(
            path, "status", "--porcelain", "--", "apps", "mai-specs"
        ):
            return "previous-lesson"
    if START in git(path, "tag", "--merged", "HEAD", "--list", START).splitlines():
        if head != commit(path, "refs/tags/" + START) or git(
            path, "status", "--porcelain", "--", "apps", "mai-specs"
        ):
            return "personal-work"
    return None


def inspect(root, lesson):
    items = []
    for name in (*PERSONAL, f"compass-l{lesson}"):
        path = root / name
        if not path.exists() and not path.is_symlink():
            continue
        item = {
            "project": name,
            "mode": "continuous" if name in PERSONAL else "selective",
        }
        try:
            repository(path)
            item.update(
                branch=branch(path),
                head=commit(path),
                dirty=bool(git(path, "status", "--porcelain")),
            )
            item["prepared"] = (
                path / f"course-context/L{lesson}/preparation.json"
            ).is_file()
            if item["prepared"]:
                item["reason"] = "current-lesson"
            elif item["mode"] == "selective":
                item["reason"] = "lesson-directory"
            elif lesson == 11:
                item["reason"] = "personal-directory"
            else:
                item["reason"] = personal_progress(path, lesson, item["head"])
        except (OSError, ValueError) as exc:
            item["error"] = str(exc)
        items.append(item)
    active = [item for item in items if item.get("reason")]
    return {
        "lesson": lesson,
        "root": str(root),
        "projects": items,
        "suggested": active[0]["project"] if len(active) == 1 else None,
    }


def target(root, lesson, mode, project):
    if mode == "selective":
        name = f"compass-l{lesson}"
        if project and project != name:
            raise ValueError("选练目录与课号不符")
        return root / name
    if mode != "continuous" or (project and project not in PERSONAL):
        raise ValueError("请指定连续跟课或按课选练，以及正确的个人目录")
    names = [name for name in PERSONAL if (root / name).exists()]
    if not project and len(names) > 1:
        raise ValueError("找到两个个人工程，请确认用哪一份")
    if project and project not in names and names:
        raise ValueError("已有另一名称的个人工程，请先核对")
    return root / (project or (names or PERSONAL)[0])


def check_origin(path):
    origin = git(path, "remote", "get-url", "origin")
    if not re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)shanggqm/compass(?:\.git)?/?",
        origin,
    ):
        raise ValueError(
            "compass-ref 的 origin 与课程仓库不同，请确认来源后使用离线模式"
        )


def fetch_lfs(repo, revision, scope):
    """Only online preparation requests objects. No checkout or branch change."""
    check_origin(repo)
    try:
        git(
            repo, "lfs", "fetch", f"--include={scope}", "--exclude=", "origin", revision
        )
    except ValueError as exc:
        raise ValueError(
            f"无法补齐 {scope}，请检查 Git LFS、网络和课程仓库权限"
        ) from exc


def reference(root, offline):
    path = root / "compass-ref"
    if not path.exists() and not path.is_symlink():
        if offline:
            raise ValueError("离线准备需要已有 compass-ref")
        git(
            root,
            "clone",
            "--single-branch",
            "--branch",
            "main",
            "--no-tags",
            URL,
            path.name,
        )
    repository(path)
    if offline:
        return path, commit(path, "refs/heads/main")
    check_origin(path)
    git(
        path, "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main"
    )
    source = commit(path, "refs/remotes/origin/main")
    if (
        branch(path) == "main"
        and not git(path, "status", "--porcelain")
        and git(path, "merge-base", "HEAD", source) == commit(path)
    ):
        git(path, "merge", "--ff-only", source)
    return path, source


def tag_commit(repo, tag, offline):
    ref = "refs/tags/" + tag
    if not offline:
        git(repo, "fetch", "--no-tags", "origin", f"{ref}:{ref}")
    return commit(repo, ref)


def lesson_tag(repo, main, number, requested=None):
    if number == 10:
        candidates = [START]
    elif number == 14:
        candidates = ["compass/L14-complete"]
    else:
        # Destination versions can appear in the next lesson's guide only.
        candidates = []
        for page in (
            f"lessons/lesson-{number + 1}.md",
            f"lessons/lesson-{number}.md",
            "README.md",
        ):
            try:
                text = git(repo, "show", f"{main}:docs/guides/{page}")
            except ValueError:
                continue
            pattern = rf"lesson-{number}-checkpoint-\d{{8}}(?:-r\d+)?(?![\w-])"
            found = set(re.findall(pattern, text))
            # Guides name the preferred tag first, followed by superseded versions.
            preferred = {
                match[0]
                for line in text.splitlines()
                if "替代早期" in line and (match := re.search(pattern, line))
            }
            if len(preferred) == 1:
                found = preferred
            if found:
                candidates = sorted(found)
                break
    if requested:
        if requested not in candidates and not re.fullmatch(
            rf"lesson-{number}-checkpoint-\d{{8}}(?:-r\d+)?", requested
        ):
            raise ValueError(f"标签与第 {number} 课不匹配")
        return requested
    if len(candidates) != 1:
        raise ValueError(
            f"第 {number} 课未找到唯一公开标签，核对逐课手册和前置能力。候选 {candidates}"
        )
    return candidates[0]


def create(repo, project, tag, new_branch):
    """Fetch only the starting tag. No upstream for the learner, no partial checkout on failure."""
    with TemporaryDirectory(dir=project.parent, prefix=".compass-prepare-") as tmp:
        checkout = Path(tmp) / project.name
        checkout.mkdir()
        git(checkout, "init", "-q")
        ref = "refs/tags/" + tag
        git(checkout, "fetch", "--no-tags", str(repo), f"{ref}:{ref}")
        git(checkout, "switch", "-c", new_branch, ref + "^{commit}")
        repository(checkout)
        if project.exists() or project.is_symlink():
            raise ValueError(f"目标目录已存在 {project}")
        checkout.rename(project)


def check_base(project, base_sha):
    if not branch(project):
        raise ValueError("练习目录当前没有开发分支，先确认原来的工作分支")
    if base_sha and git(project, "merge-base", "HEAD", base_sha) != base_sha:
        raise ValueError("当前提交没有继承目标起点，请确认练习目录，保留现有修改")
