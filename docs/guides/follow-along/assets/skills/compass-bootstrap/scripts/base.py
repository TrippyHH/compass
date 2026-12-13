"""Prepare a pinned Compass snapshot without creating a learner checkout."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

URL = "https://github.com/shanggqm/compass.git"
TAG = "v0.0.1"
COMMIT = "b02da01c88d68dd622b50d544756bb13fc227360"
RETAIL = Path("data/retail/compass-retail.sql.gz")
ARCHIVE_SHA = "8bf842e6d745318268cb82b90b81da7ff09a32acda7729ebbbf79d4c27695e19"
POINTER = b"version https://git-lfs.github.com/spec/v1"
MARK = ".compass-source"
KEYS = (
    ".env.example",
    "package.json",
    "deploy/compose/compose.yaml",
    "scripts/prepare-data.mjs",
)


def git(repo, *args, out=subprocess.PIPE):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=out,
        stderr=subprocess.PIPE,
        env=dict(
            os.environ,
            GIT_LFS_SKIP_SMUDGE="1",
            GIT_TERMINAL_PROMPT="0",
            GIT_NO_REPLACE_OBJECTS="1",
        ),
    )
    if result.returncode:
        raise ValueError(f"Git {args[0]} 未完成，请核对课程仓库访问、标签和 Git LFS")
    return result.stdout


def stream_digest(stream):
    """Hash large snapshots and SQL files in bounded memory on Python 3.10+."""
    sha = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        sha.update(chunk)
    return sha.hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return stream_digest(stream)


def ordinary(base, name):
    path = base / name
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"缺少普通文件或路径含软链接 {name}")
    return path


def validate(base):
    if base.is_symlink() or not base.is_dir():
        raise ValueError("未找到独立的 .compass-base 基础快照")
    marker = json.loads(ordinary(base, MARK).read_text())
    if marker != metadata(base):
        raise ValueError("基础快照版本或关键文件有变，请保留原目录并核对")


def metadata(base):
    return {
        "tag": TAG,
        "commit": COMMIT,
        "files": {k: digest(ordinary(base, k)) for k in KEYS},
    }


def checkout(work, *, lfs):
    repo = work / "download"
    git(
        work,
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--branch",
        TAG,
        URL,
        repo.name,
    )
    if git(repo, "rev-parse", "HEAD").decode().strip() != COMMIT:
        raise ValueError("下载标签与指定脚手架提交不一致")
    if lfs:
        # Only the disposable fetch changes. Never install hooks in the learner's repository.
        git(repo, "lfs", "pull", f"--include={RETAIL.as_posix()}", "--exclude=")
    return repo


def stage(base, source, offline):
    if base.is_symlink() or base.exists():
        validate(base)
        return "reused"
    if source is None and offline:
        raise ValueError("离线初始化请用 --source 指定含 v0.0.1 的本地 Compass 仓库")
    with tempfile.TemporaryDirectory(
        dir=base.parent, prefix=".compass-bootstrap-"
    ) as folder:
        work = Path(folder)
        repo = source or checkout(work, lfs=False)
        if (
            git(repo, "rev-parse", "--verify", f"refs/tags/{TAG}^{{commit}}")
            .decode()
            .strip()
            != COMMIT
        ):
            raise ValueError("请核对 v0.0.1 的脚手架提交")
        with tempfile.TemporaryFile(dir=work) as stream:
            git(repo, "archive", "--format=tar", COMMIT, out=stream)
            stream.seek(0)
            dest = work / "base"
            dest.mkdir(mode=0o700)
            with tarfile.open(fileobj=stream, mode="r:") as archive:
                archive.extractall(dest, filter="data")
        (dest / MARK).write_text(json.dumps(metadata(dest)) + "\n")
        if base.exists() or base.is_symlink():
            raise ValueError("目标已存在，保留现有目录")
        dest.rename(base)
    return "created"


def data(base, source, bundle, offline):
    validate(base)
    target = ordinary(base, RETAIL)
    with target.open("rb") as stream:
        pointer = stream.readline(128).strip() == POINTER
    if not pointer:
        if digest(target) != ARCHIVE_SHA:
            raise ValueError("已有零售压缩包摘要不符，原文件已保留")
        return "reused"
    with tempfile.TemporaryDirectory(
        dir=base.parent, prefix=".compass-bootstrap-"
    ) as folder:
        work = Path(folder)
        candidate = bundle or (source / RETAIL if source else None)
        if bundle is None and (
            not candidate or not candidate.is_file() or candidate.stat().st_size < 1024
        ):
            if offline:
                raise ValueError("本地只有 LFS 指针或缺少压缩包，请指定 --bundle")
            candidate = checkout(work, lfs=True) / RETAIL
        if candidate.is_symlink() or not candidate.is_file():
            raise ValueError("请选择真实的零售压缩包文件")
        copy = work / "retail.gz"
        shutil.copyfile(candidate, copy)
        if digest(copy) != ARCHIVE_SHA:
            raise ValueError("压缩包 SHA-256 不符，未替换原文件")
        copy.replace(target)
    return "downloaded" if candidate.is_relative_to(work) else "copied"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "data", "check"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--offline", action="store_true")
    options = parser.parse_args()
    try:
        root = options.root.resolve(strict=True)
        if (
            not root.is_dir()
            or root.name == ".compass-base"
            or any(
                (p / "mai-specs").is_dir() and (p / "apps").is_dir()
                for p in (root, *root.parents)
            )
        ):
            raise ValueError("请选择练习父目录，避免嵌套到已有工程")
        base = root / ".compass-base"
        if options.action == "stage":
            result = stage(base, options.source, options.offline)
        elif options.action == "data":
            result = data(base, options.source, options.bundle, options.offline)
        else:
            validate(base)
            result = "verified"
        print(
            json.dumps(
                {"base": str(base), "tag": TAG, "commit": COMMIT, "snapshot": result},
                ensure_ascii=False,
            )
        )
    except (ValueError, OSError, tarfile.TarError) as error:
        parser.exit(1, f"基础快照操作失败，{error}\n")


if __name__ == "__main__":
    main()
