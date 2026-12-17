"""Local Compass preparation and lesson handoff. Run with Python 3.10+."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from assets import MissingDesign, MissingReview, collect
from workspace import (
    SCHEMA,
    START,
    branch,
    check_base,
    commit,
    create,
    fetch_lfs,
    git,
    inspect,
    lesson_tag,
    reference,
    repository,
    tag_commit,
    target,
)

DEFAULT_TESTS = {11: "api", 24: "tool_dispatcher", 33: "memory_tools"}


def local(parent, relative):
    """Forbid paths leaving the project, including through links in existing folders."""
    path = parent
    if Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError(f"需要工程内的相对路径 {relative}")
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"请先核对符号链接 {path}")
    return path


def ignore_context(project):
    if git(project, "ls-files", "--", "course-context"):
        raise ValueError("course-context 已受 Git 跟踪，请先核对已有资料")
    exclude = project / git(project, "rev-parse", "--git-path", "info/exclude")
    if exclude.is_symlink():
        raise ValueError("请先核对 Git 的本地忽略文件")
    exclude.parent.mkdir(parents=True, exist_ok=True)
    if (
        not exclude.exists()
        or "/course-context/"
        not in exclude.read_text(encoding="utf-8", errors="replace").splitlines()
    ):
        with exclude.open("a", encoding="utf-8") as out:
            out.write("\n/course-context/\n")


def source_files(repo, record, part, fetch=None):
    feature, blobs = collect(repo, record["source"], record["lesson"], part, fetch=fetch)
    if feature != record["feature"]:
        raise ValueError("参考资料与准备记录的 Feature 不一致")
    return blobs


def add_file(dest, data):
    """Publish a complete new file without overwriting an existing one."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(dir=dest.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        os.link(tmp.name, dest)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def sync_files(project, record, blobs, write, missing=None):
    """Check the complete selection for conflicts before adding any files."""
    folder = local(project, record["context"])
    targets = {name.casefold() for name in blobs}
    if len(targets) != len(blobs) or any(
        p.as_posix().casefold() in targets for name in blobs for p in Path(name).parents
    ):
        raise ValueError(f"学习资料路径大小写或父目录冲突，请核对 {folder}")
    additions = {}
    for name, data in blobs.items():
        path = local(folder, name)
        if not path.exists() and (write or missing is not None):
            if any(p.exists() and not p.is_dir() for p in path.parents):
                raise ValueError(f"学习资料父目录冲突 {path}")
            if write:
                additions[path] = data
            else:
                missing.append(name)
        elif not path.is_file() or path.read_bytes() != data:
            raise ValueError(f"学习资料缺失或已改动，请保留并核对 {path}")
    for path, data in additions.items():
        add_file(path, data)
    return list(blobs)


def docs(project, record, part, write):
    repo = repository(project.parent / "compass-ref")
    return sync_files(project, record, source_files(repo, record, part), write)


def references(project, record, route=None, *, fetch=None):
    """Prepare both stages, or preview a route without changing an old snapshot."""
    repo = repository(project.parent / "compass-ref")
    product = source_files(repo, record, "spec", fetch)
    info = {}
    design = {}
    if route != "prd":
        try:
            design = source_files(repo, record, "design", fetch)
        except MissingDesign as exc:
            info["notice"] = f"{exc}。可以从 PRD 开始，技术方案路线暂不可用。"
        info["design_available"] = bool(design)
    if route:
        n = record["lesson"]
        info["route"] = route
        info["requirements"] = "REQUIREMENTS.md" if n == 13 else "spec/PRD.md"
        if design:
            info["design_entry"] = (
                "design/TECH_DESIGN.v2.md" if n == 11 else "design/TECH_DESIGN.md"
            )
        info["missing_files"] = []
        files = sync_files(project, record, product | design, False, info["missing_files"])
        return files, info
    sync_files(project, record, product | design, True)
    return list(product), info


def save(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        json.dump(state, out, ensure_ascii=False, indent=2)
        out.write("\n")
    os.replace(out.name, path)


def read(path, project, n, mode):
    data = json.loads(path.read_text(encoding="utf-8"))
    expected = {
        "schema": SCHEMA,
        "project": project.name,
        "lesson": n,
        "mode": mode,
        "branch": branch(project),
    }
    if not isinstance(data, dict) or any(data.get(k) != v for k, v in expected.items()):
        raise ValueError("准备记录与工程、课号或当前分支不符，保留原记录并核对分支")
    for key in ("source", "main", "start"):
        if not re.fullmatch(r"[0-9a-f]{40,64}", str(data.get(key))):
            raise ValueError("准备记录缺少有效的提交号")
    if data.get("context") != f"course-context/L{n}/{data['source'][:12]}":
        raise ValueError("准备记录中的资料目录不符")
    check_base(project, data["start"])
    if mode == "selective" and data["source"] in git(project, "rev-list", "HEAD").splitlines():
        raise ValueError("当前练习已经包含本课交付代码，请核对练习目录")
    if data["source"] != data["main"]:
        raise ValueError("旧记录使用完成标签。请保留个人工程，在独立父目录准备主线规格后核对差异。")
    return data


def prompt_source(project, n, repo, main):
    """Reuse a verified Prompt snapshot. Never infer the version from today's main."""
    note = local(project, f"course-context/L{n}/准备记录.md")
    if not note.exists():
        return main
    text = note.read_text(encoding="utf-8")

    def field(name):
        values = re.findall(rf"^{name}:[ \t]*(.+)$", text, re.M)
        if len(values) != 1:
            raise ValueError(f"请核对准备记录.md 中唯一的 {name} 行，保留原版本")
        return values[0].strip()

    source, start = field("main"), field("start")
    if field("branch") != branch(project):
        raise ValueError("准备记录.md 与当前分支不符，请核对练习工程")
    if not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) for sha in (source, start)):
        raise ValueError("请核对准备记录.md 的 main 和 start 完整提交号")
    check_base(project, start)
    if git(repo, "merge-base", main, source) != source:
        raise ValueError("准备记录.md 中的资料提交不在参考库主线，请核对原版本")
    if not local(project, f"course-context/L{n}/{source[:12]}").is_dir():
        raise ValueError("准备记录.md 与本课资料快照目录不符，请核对原版本")
    return source


def prepare(project, mode, args):
    n = args.lesson
    if project.exists() or project.is_symlink():
        repository(project)
        check_base(project, None)
    elif mode == "continuous" and n != 11:
        raise ValueError("找不到个人工程，请指定已有进度，从第 11 课开始，或选择按课选练")
    repo, main = reference(project.parent, args.offline)
    if project.exists():
        main = prompt_source(project, n, repo, main)
    label, source, base, base_sha = "main", main, None, None
    if mode == "selective":
        base = lesson_tag(repo, main, n, args.base_tag)
        base_sha = tag_commit(repo, base, args.offline)
        if source == base_sha:
            raise ValueError("练习起点与规格主线提交相同，请复核标签")
    elif not project.exists():
        base = START
        base_sha = tag_commit(repo, base, args.offline)
    feature, _ = collect(repo, source, n, "spec", fetch=None if args.offline else fetch_lfs)
    if not project.exists():
        create(
            repo,
            project,
            base,
            "my-practice" if mode == "continuous" else f"practice/l{n}",
        )
    check_base(project, base_sha)
    head = commit(project)
    if mode == "selective" and source in git(project, "rev-list", "HEAD").splitlines():
        raise ValueError("当前练习已经包含本课交付代码，请核对练习目录")
    if (
        mode == "continuous"
        and n > 11
        and START in git(project, "tag", "--points-at", "HEAD").splitlines()
        and not git(project, "status", "--porcelain")
    ):
        raise ValueError("个人工程仍在初始脚手架，请先补齐前置能力或选择按课选练")
    return {
        "schema": SCHEMA,
        "lesson": n,
        "mode": mode,
        "project": project.name,
        "branch": branch(project),
        "start": head,
        "base_tag": base,
        "base": base_sha,
        "main": main,
        "label": label,
        "source": source,
        "feature": feature,
        "context": f"course-context/L{n}/{source[:12]}",
        "state": "pending",
    }


def verification_inputs(project, test):
    """Fingerprint only modified regression inputs, without staging learner files."""
    scope = (
        "apps",
        "packages",
        "contracts",
        "tests",
        "scripts",
        "tools",
        "pyproject.toml",
        "uv.lock",
        "package.json",
        "pnpm-lock.yaml",
        "pnpm-workspace.yaml",
        "turbo.json",
        "pytest.ini",
        "conftest.py",
        f":(literal){test}",
    )
    changed = git(project, "diff", "--name-only", "-z", "--no-renames", "HEAD", "--", *scope)
    added = git(project, "ls-files", "--others", "--exclude-standard", "-z", "--", *scope)
    names = set((changed + added).split("\0")) - {""}
    # The selected test may be a personal, ignored file outside the standard tree.
    if not git(project, "ls-files", "--", f":(literal){test}"):
        names.add(test)
    if not names:
        return None  # Clean worktrees remain compatible with older receipts.
    digest = hashlib.sha256()
    for name in sorted(names):
        path = local(project, name)
        digest.update(name.encode("utf-8") + b"\0")
        if not path.is_file():
            digest.update(b"missing\0")
            continue
        content = hashlib.sha256()
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                content.update(chunk)
        digest.update(b"file\0" + content.digest())
    return digest.hexdigest()


def stale_baseline(project, data):
    baseline = data.get("baseline") or {}
    return (
        data.get("state") != "ready"
        or baseline.get("head") != commit(project)
        or not baseline.get("test")
        or not local(project, baseline["test"]).is_file()
        or baseline.get("worktree") != verification_inputs(project, baseline["test"])
    )


def verify(project, path, data, args):
    data["state"] = "pending"
    previous = data.pop("baseline", {})
    # Keep the selected test on failure, never the previous success.
    if previous.get("test"):
        data["pending_test"] = previous["test"]
    save(path, data)
    name = args.test or data.get("pending_test")
    if not name and args.lesson in DEFAULT_TESTS:
        name = f"apps/agent/tests/test_{DEFAULT_TESTS[args.lesson]}.py"
    if not isinstance(name, str) or not name or name.startswith("-"):
        raise ValueError("请用 --test 指定练习仓库内已有的相关测试文件")
    test_file = local(project, name)
    if name.endswith(".py"):
        command = ["uv", "run", "--locked", "pytest", "-q", name]
    elif name.startswith("apps/web/") and name.endswith(
        (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")
    ):
        command = [
            "pnpm",
            "--dir",
            "apps/web",
            "exec",
            "vitest",
            "run",
            "./" + name.removeprefix("apps/web/"),
        ]
    else:
        raise ValueError("请选择 pytest 或 apps/web 的 Vitest 单元测试")
    if data.get("pending_test") != name:
        data["pending_test"] = name
        save(path, data)
    if not test_file.is_file():
        raise ValueError(f"测试文件缺失，请检查 {name}，或用 --test 指定现有测试")
    head = commit(project)
    worktree = verification_inputs(project, name)
    result = subprocess.run(
        command,
        check=False,
        cwd=project,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, NO_COLOR="1"),
    )
    # Vitest prints separate totals for test files and individual tests.
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    summary_pattern = (
        r"^\s*(?:=+\s*)?\d+ (?:failed|passed|skipped|"
        r"deselected|xfailed|xpassed|errors?|warnings?)\b"
        if name.endswith(".py")
        else r"^\s*Tests\s+"
    )
    summary = next(
        (line for line in reversed(output.splitlines()) if re.match(summary_pattern, line)),
        "",
    )
    passed = re.search(r"\b([1-9]\d*) passed\b", summary)
    if result.returncode or not passed:
        raise ValueError(
            f"起点测试未通过或没有通过的用例，请在练习目录检查 {name}，退出码 {result.returncode}"
        )
    skipped = re.search(r"\b(\d+) skipped\b", summary)
    if head != commit(project) or worktree != verification_inputs(project, name):
        raise ValueError("起点测试期间代码或依赖发生变化，请核对后复跑同一条测试")
    data.pop("pending_test", None)
    data.update(
        state="ready",
        baseline={
            "command": command,
            "test": name,
            "head": head,
            "worktree": worktree,
            "passed": int(passed[1]),
            "skipped": int(skipped[1]) if skipped else 0,
        },
    )
    save(path, data)


def run(args):
    root, n = args.root.resolve(strict=True), args.lesson
    if not root.is_dir() or not 11 <= n <= 99:
        raise ValueError("请指定工作父目录及从 11 开始的两位课号")
    for parent in (root, *root.parents):
        if (parent / "mai-specs").is_dir() and (parent / "apps").is_dir():
            raise ValueError(f"请用练习父目录作为 --root，当前位于工程中 {parent}")
    if args.route and args.action != "status":
        raise ValueError("--route 仅用于 status 接手已准备的工程")
    if args.action == "inspect":
        return inspect(root, n)
    project_name = args.project
    mode = args.mode
    if not mode and not project_name:
        state = inspect(root, n)
        project_name = state["suggested"]
        if not project_name and args.action == "prepare" and not state["projects"]:
            mode = "continuous" if n == 11 else "selective"
        elif not project_name:
            raise ValueError("请先选择连续跟课或按课选练")
    if not mode:
        mode = "selective" if project_name == f"compass-l{n}" else "continuous"
    project = target(root, n, mode, project_name)
    if project.is_symlink():
        raise ValueError("请使用实际工程目录")
    path = local(project, f"course-context/L{n}/preparation.json")
    if args.ref_tag:
        raise ValueError("规格统一取首次准备时的 main 提交，请省略 --ref-tag")
    if args.base_tag and (mode != "selective" or path.exists() or args.action != "prepare"):
        raise ValueError("手选标签只适用于首次按课选练，已准备的课程沿用原资料版本")
    existing = project.exists()
    if args.action == "prepare" and not path.exists():
        data = prepare(project, mode, args)
    else:
        repository(project)
        if not path.is_file():
            raise ValueError("缺少本课准备记录，请先运行 compass-prepare")
        data = read(path, project, n, mode)
    handoff = {}
    if args.action == "prepare":
        ignore_context(project)
        files, handoff = references(project, data, fetch=None if args.offline else fetch_lfs)
        if not path.exists():
            save(path, data)
    elif args.route:
        files, handoff = references(project, data, args.route)
    elif args.action == "verify":
        # Receipts predating directory-wide selection may lack new attachments.
        files = docs(project, data, "spec", True)
    else:
        files = docs(project, data, "spec", False)
    if args.action == "verify":
        verify(project, path, data, args)
    stale = stale_baseline(project, data)
    if args.action in ("design", "review"):
        if data["state"] != "ready" or stale:
            raise ValueError("起点测试尚未通过或提交已变化，请先运行 verify")
        try:
            files = docs(project, data, args.action, True)
        except MissingReview:
            files = []
            handoff["notice"] = "固定版本缺少复盘资料，仅用该 source 的代码和测试对照"
    return {
        **data,
        **handoff,
        "directory": str(project),
        "code_action": "reuse"
        if existing
        else ("scaffold" if mode == "continuous" else "checkpoint"),
        "head": commit(project),
        "needs_verify": data["state"] != "ready" or stale,
        "layer": "design"
        if handoff.get("design_entry")
        else (args.action if args.action in ("design", "review") else "spec"),
        "files": files,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("inspect", "prepare", "verify", "status", "design", "review")
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--lesson", type=int, required=True)
    parser.add_argument("--mode", choices=("continuous", "selective"))
    parser.add_argument("--project")
    parser.add_argument("--route", choices=("prd", "design"))
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--base-tag")
    parser.add_argument("--ref-tag")
    parser.add_argument("--test")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, json.dumps({"error": str(exc)}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
