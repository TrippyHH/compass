"""Copy the Compass learning kit into a workspace or an agent's configuration directory."""

import argparse
import shutil
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


def install(destination, dry_run=False):
    destination = destination.expanduser().absolute()
    pending = []
    conflicts = []
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise ValueError(f"请选择实际的安装目录 {destination}")
    for group in ("skills", "prompts"):
        folder = SOURCE / group
        target = destination / group
        if target.resolve() == folder:
            continue
        if not folder.is_dir():
            raise ValueError(f"缺少源目录 {folder}")
        if (
            target.is_symlink()
            or (target.exists() and not target.is_dir())
            or any(target.resolve().is_relative_to(SOURCE / name) for name in ("skills", "prompts"))
        ):
            raise ValueError(f"请核对目标位置 {target}")
        for item in sorted(folder.rglob("*")):
            relative = item.relative_to(folder)
            if "evals" in relative.parts or any(
                part.startswith(".") or part == "__pycache__" for part in relative.parts
            ):
                continue
            if item.is_symlink() or item.suffix == ".pyc":
                continue
            path = target / relative
            if path.is_symlink() or path.resolve() != target.resolve() / relative:
                conflicts.append(path)
            elif path.exists():
                if item.is_dir() != path.is_dir() or (
                    item.is_file()
                    and (not path.is_file() or path.read_bytes() != item.read_bytes())
                ):
                    conflicts.append(path)
            elif item.is_file():
                pending.append((item, path))
    registry = SOURCE.parents[1] / "lessons/lessons.json"
    catalog = destination / "skills/compass-prepare/references/lessons.json"
    if not registry.is_file():
        raise ValueError(f"缺少课程登记表 {registry}")
    if catalog.resolve() != registry.resolve():
        if (
            catalog.resolve()
            != destination.resolve() / "skills/compass-prepare/references/lessons.json"
            or catalog.is_symlink()
        ):
            conflicts.append(catalog)
        elif not catalog.exists():
            pending.append((registry, catalog))
        elif not catalog.is_file() or registry.read_bytes() != catalog.read_bytes():
            conflicts.append(catalog)
    if conflicts:
        raise ValueError("发现不同内容或链接，未覆盖文件\n" + "\n".join(map(str, conflicts)))
    if not dry_run:
        for item, path in pending:
            path.parent.mkdir(parents=True, exist_ok=True)
            with item.open("rb") as src, path.open("xb") as dest:
                shutil.copyfileobj(src, dest)
    return len(pending)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    location = parser.add_mutually_exclusive_group()
    location.add_argument(
        "--root", type=Path, default=Path.cwd(), help="练习父目录，默认为当前目录"
    )
    location.add_argument("--agents-dir", type=Path, help="直接指定宿主配置目录")
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    dest = options.agents_dir or options.root / ".agents"
    try:
        count = install(dest, options.dry_run)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(
        "待复制" if options.dry_run else "已复制",
        count,
        "个文件",
        dest.expanduser().resolve(),
    )
