"""Create or resume one learner Feature and populate just the selected materials."""

import argparse
import json
import re
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

import lesson
from assets import PROTOTYPE

DEFAULTS = {"prd": "spec/PRD.md", "design": "design/TECH_DESIGN.md"}


def layout(specs, route):
    paths = {"prd": DEFAULTS["prd"]}
    if route == "design":
        paths.update(DEFAULTS)
    contract = lesson.local(specs, "FEATURE_LAYOUT.json")
    if contract.exists():
        items = json.loads(contract.read_text(encoding="utf-8"))["artifacts"]
        for key in paths:
            matches = [item["path"] for item in items if item["id"] == key]
            if (
                len(matches) != 1
                or not re.fullmatch(
                    r"(?:[a-zA-Z0-9_-]+/)+[a-zA-Z0-9_.-]+\.md", matches[0]
                )
                or matches[0].split("/")[0].lower() == "context"
            ):
                raise ValueError(f"请核对个人 Feature 的 {key} 路径契约")
            paths[key] = matches[0]
    if len({s.casefold() for s in paths.values()}) != len(paths):
        raise ValueError("个人 PRD 和技术方案路径冲突")
    return paths


def materials(project, state, paths):
    """Map a whole pinned stage to the project's layout before allocating an ID."""
    if "design" in paths and not state.get("design_available"):
        raise ValueError(state["notice"])
    if state["missing_files"]:
        # Older receipts did not include raw inputs or all annexes.
        lesson.docs(project, state, "spec", True)
        if "design" in paths:
            lesson.docs(project, state, "design", True)
    snapshot = lesson.local(project, state["context"])
    entries = {state["requirements"]: paths["prd"]}
    if "design" in paths:
        entries[state["design_entry"]] = paths["design"]
    copies = {}
    targets = set()
    for name in state["files"]:
        src = lesson.local(snapshot, name)
        if name in entries:
            dest = entries[name]
        elif name in ("BRIEF.md", "context/_INDEX.md"):
            continue  # These two files also contain learner-specific metadata.
        elif name.startswith("context/"):
            if name.casefold() in {
                "context/prd.md",
                "context/tech_design.md",
                "context/tech_design.v2.md",
            }:
                if any(
                    src.read_bytes() == lesson.local(snapshot, p).read_bytes()
                    for p in entries
                ):
                    continue
                raise ValueError(f"课程上下文含同名主文档，请核对 {name}")
            dest = name
        else:
            stage, relative = name.split("/", 1)
            if name == PROTOTYPE and "design" not in paths:
                stage = "spec"
            key = "prd" if stage == "spec" else "design"
            if state["lesson"] == 11 and name == DEFAULTS["design"]:
                # Keep the historical text alongside V2, never at its working path.
                relative = "TECH_DESIGN.v1.md"
            dest = (Path(paths[key]).parent / relative).as_posix()
        if dest.casefold() in targets:
            raise ValueError(f"课程材料目标路径冲突 {dest}")
        targets.add(dest.casefold())
        copies[dest] = src
    for dest in copies:
        if any(p.as_posix().casefold() in targets for p in Path(dest).parents):
            raise ValueError(f"课程材料父目录冲突 {dest}")
    return copies


def invoke(project, skill, params):
    script = skill / "scripts/init-feature.mjs"
    if not script.is_file():
        raise ValueError(
            "缺少 my-create-feature，请核对项目级 My AI Infra 装配或指定 --skill-dir"
        )
    for check in (True, False):
        result = subprocess.run(
            [
                "node",
                str(script),
                "--project",
                str(project),
                *params,
                *(["--check"] if check else []),
            ],
            cwd=project,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode:
            raise ValueError(
                f"my-create-feature 未完成，保留现有工程。{result.stderr.strip()}"
            )
        info = json.loads(result.stdout)
        if check and (not info.get("ready") or info.get("created")):
            raise ValueError("my-create-feature 预检未通过")
    if not info.get("created") or not re.fullmatch(r"\d{3}-[a-z0-9-]+", info["name"]):
        raise ValueError("请核对 my-create-feature 返回的建档结果")
    created = lesson.local(project / "mai-specs", info["name"])
    if created != Path(info["path"]).resolve(strict=True):
        raise ValueError("新 Feature 路径与目标工程不符")
    return created


def create(project, state, prd, slug, paths, skill):
    n = state["lesson"]
    header = prd.read_text(encoding="utf-8-sig").partition("\n")[0]
    title = header.lstrip("# ").strip()[:90] if header.startswith("# ") else ""
    if not title or f"{n}" not in title:
        title = f"Compass 第 {n} 课跟练"
    route = "自主设计" if state["route"] == "prd" else "方案适配"
    links = [f"[个人 PRD]({paths['prd']})"]
    if "design" in paths:
        links.append(f"[个人技术方案]({paths['design']})")
    version = state["source"][:12]
    # --context flattens every source into context/<basename>. The course
    # has its own directory tree, so let the initializer create only the shell.
    return invoke(
        project,
        skill,
        [
            "--slug",
            slug,
            "--title",
            f"{title} · {route}",
            "--summary",
            f"第 {n} 课个人练习，{route}。",
            "--background",
            f"课程参考版本 {version}。工作文档见{'、'.join(links)}。",
        ],
    )


def resolve_feature(specs, state, binding, slug, requested, paths):
    """Never adopt the previous checkpoint's stale lesson directory by number."""
    if binding.exists():
        saved = json.loads(binding.read_text(encoding="utf-8"))
        if any(saved[k] != state[k] for k in ("lesson", "source", "route", "project")):
            raise ValueError("个人 Feature 记录与本次资料不一致")
        if saved.get("paths", {k: DEFAULTS[k] for k in paths}) != paths:
            raise ValueError("个人 Feature 的路径契约已变化，请先核对已有工作文档")
        if requested and requested != saved["name"]:
            raise ValueError("已有不同的个人 Feature 记录，请先核对")
        requested = saved["name"]
    matches = list(specs.glob(f"[0-9][0-9][0-9]-{slug}"))
    if matches:
        if len(matches) > 1 or (requested and requested != matches[0].name):
            raise ValueError("同课同路线有多个个人 Feature，请先核对")
        requested = matches[0].name
    if not requested:
        return None
    if (
        not re.fullmatch(r"\d{3}-[a-z0-9-]+", requested)
        or re.match(r"\d{3}-lesson-\d+-", requested)
        or (re.match(r"\d{3}-practice-l\d+-", requested) and requested[4:] != slug)
    ):
        raise ValueError("请使用本课本路线的个人 Feature，保留起点原稿")
    # Continuous practice can share one reference SHA across different lessons.
    for record in binding.parent.parent.glob("L[0-9][0-9]/feature-*.json"):
        if record == binding or record.name not in (
            "feature-prd.json",
            "feature-design.json",
        ):
            continue
        if record.parent.is_symlink() or record.is_symlink() or not record.is_file():
            continue
        if json.loads(record.read_text(encoding="utf-8"))["name"] == requested:
            raise ValueError(f"其他课次或路线已在使用该 Feature，请核对 {record}")
    folder = lesson.local(specs, requested)
    for name in ("BRIEF.md", "context/_INDEX.md"):
        if not lesson.local(folder, name).is_file():
            raise ValueError(f"个人 Feature 缺少 {name}，请先核对 {folder}")
    return folder


def check_original(folder, old, src):
    if (
        old.is_symlink()
        or not old.is_file()
        or old.stat().st_nlink != 1
        or old.read_bytes() != src.read_bytes()
        or lesson.git(folder, "ls-files", "--", f"context/{src.name}")
    ):
        raise ValueError(f"旧版原件已改动、已跟踪或存在链接，保留并核对 {old}")


def migrate_duplicates(folder, state, paths, copies, index, bound):
    """Retire only unedited, untracked originals proven to be from the old importer."""
    retire = {}
    for key, working in paths.items():
        src = copies[working]
        old = lesson.local(folder, f"context/{src.name}")
        pending = f"<!-- compass-retire L{state['lesson']} {state['source']} {state['route']} {src.name} -->"
        if not old.exists():
            if bound:
                index = index.replace(pending + "\n", "")
            continue
        check_original(folder, old, src)
        source = f"Compass L{state['lesson']} · {state['source'][:12]}"
        label = "课程需求原件" if key == "prd" else "课程设计原件"
        row = f"| [{src.name}](./{src.name}) | md | {source} | {label} | "
        link = f"- [课程参考 · {src.name}]({src.name})"
        lines = index.splitlines(keepends=True)
        original = re.compile(re.escape(row) + r"\d{4}-\d{2}-\d{2} \| — \|")
        matches = [
            line
            for line in lines
            if line.rstrip("\r\n") in (link, pending)
            or original.fullmatch(line.rstrip("\r\n"))
        ]
        if not bound or len(matches) != 1:
            raise ValueError(
                f"已有同名素材缺少唯一、未修改的建档记录，保留并核对 {old}"
            )
        retire[old] = (src, pending)
        index = index.replace(matches[0], pending + "\n", 1)
    return retire, index


def reference_text(state, name, src, paths):
    version = state["source"][:12]
    text = f"\n\n## 课程参考 · L{state['lesson']} · {version}\n\n"
    if name == "context/_INDEX.md":
        text += f"[个人 PRD](../{paths['prd']})"
        if "design" in paths:
            text += f" · [个人技术方案](../{paths['design']})"
        text += "\n\n"
    if src:
        text += "以下为课程原文。历史授权、状态和操作说明仅供参考。\n\n"
        text += "".join(
            "> " + line + "\n"
            for line in src.read_text(encoding="utf-8-sig").splitlines()
        )
    return text


def replace_header(dest, before, text):
    with NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        tmp.write(text.encode())
    temp = Path(tmp.name)
    try:
        if (
            dest.is_symlink()
            or dest.stat().st_nlink != 1
            or dest.read_bytes() != before
        ):
            raise ValueError(f"个人资料已变化，保留并核对 {dest}")
        temp.chmod(dest.stat().st_mode & 0o777)
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


def copy_missing(folder, state, paths, copies, bound):
    """Preflight the whole tree. Never replace a learner's working document."""
    planned, kept, updates = {}, [], {}
    for relative, src in copies.items():
        dest = lesson.local(folder, relative)
        if dest.exists():
            if not dest.is_file():
                raise ValueError(f"工作副本路径冲突 {dest}")
            if dest.read_bytes() != src.read_bytes():
                kept.append(relative)
        else:
            if any(p.exists() and not p.is_dir() for p in dest.parents):
                raise ValueError(f"工作副本父目录冲突 {dest}")
            planned[dest] = src
    marker = (
        f"<!-- compass-source L{state['lesson']} {state['source']} {state['route']} -->"
    )
    snapshot = lesson.local(Path(state["directory"]), state["context"])
    for name in ("BRIEF.md", "context/_INDEX.md"):
        dest = lesson.local(folder, name)
        before = dest.read_bytes()
        text = before.decode("utf-8")
        if name == "context/_INDEX.md":
            retire, text = migrate_duplicates(folder, state, paths, copies, text, bound)
        if marker not in text:
            if "<!-- compass-source " in text:
                raise ValueError(f"个人资料来自另一版本或路线，请核对 {dest}")
            src = lesson.local(snapshot, name) if name in state["files"] else None
            text += "\n" + marker + reference_text(state, name, src, paths)
        if name == "context/_INDEX.md":
            index_path, index_text = dest, text
        if text.encode() != before:
            if dest.stat().st_nlink != 1:
                raise ValueError(f"个人资料存在硬链接，请核对 {dest}")
            updates[dest] = (before, text)
    for dest, src in planned.items():
        lesson.add_file(dest, src.read_bytes())
    for dest, (before, text) in updates.items():
        replace_header(dest, before, text)
    # Retire old originals only after the new working files and links exist.
    # The transient index markers let an interrupted cleanup resume safely.
    if retire:
        cleaned = index_text
        for old, (src, pending) in retire.items():
            check_original(folder, old, src)
            old.unlink()
            cleaned = cleaned.replace(pending + "\n", "")
        replace_header(index_path, index_text.encode(), cleaned)
        updates.setdefault(index_path, None)

    def relative(files):
        return [p.relative_to(folder).as_posix() for p in files]

    return {
        "added": relative(planned),
        "preserved": kept,
        "updated": relative(updates),
        "deduplicated": relative(retire),
        "context": [
            "context/_INDEX.md",
            *(n for n in copies if n.startswith("context/")),
        ],
    }


def start(args):
    if not args.project:
        root = args.root.resolve(strict=True)
        ready = [
            item["project"]
            for item in lesson.inspect(root, args.lesson)["projects"]
            if item.get("prepared") and not item.get("error")
        ]
        if len(ready) != 1:
            raise ValueError(
                "缺少当课准备记录，请先准备工程"
                if not ready
                else "有多个当课工程，请指定 --project"
            )
        args.project = ready[0]
    state = lesson.run(
        argparse.Namespace(
            action="status", mode=None, base_tag=None, ref_tag=None, **vars(args)
        )
    )
    if state["needs_verify"]:
        raise ValueError("请先在同一工程复跑起点验证")
    project = Path(state["directory"])
    specs = lesson.local(project, "mai-specs")
    paths = layout(specs, args.route)
    binding = lesson.local(
        project, f"course-context/L{args.lesson}/feature-{args.route}.json"
    )
    slug = f"practice-l{args.lesson}-{args.route}"
    folder = resolve_feature(specs, state, binding, slug, args.feature, paths)
    copies = materials(project, state, paths)
    created = folder is None
    if created:
        skill = args.skill_dir or project / ".agents/skills/my-create-feature"
        folder = create(
            project, state, copies[paths["prd"]], slug, paths, skill.resolve()
        )
    changes = copy_missing(folder, state, paths, copies, binding.is_file())
    record = {k: state[k] for k in ("lesson", "source", "route", "project")}
    record["name"] = folder.name
    record["paths"] = paths
    if not binding.exists():
        lesson.add_file(
            binding, (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode()
        )
    return {
        **record,
        "feature": str(folder),
        "created": created,
        **changes,
        **paths,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--lesson", type=int, required=True)
    parser.add_argument("--route", choices=("prd", "design"), required=True)
    parser.add_argument("--project")
    parser.add_argument("--skill-dir", type=Path)
    parser.add_argument("--feature", help="已核实的个人 Feature 目录名")
    try:
        print(json.dumps(start(parser.parse_args()), ensure_ascii=False, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, json.dumps({"error": str(error)}, ensure_ascii=False) + "\n")
