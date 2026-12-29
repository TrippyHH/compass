"""将固定代次以只读快照发布，写入失败不影响已有读者。"""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from uuid import uuid4


def directory(generation, digest):
    if (
        not isinstance(generation, int)
        or generation < 1
        or not re.fullmatch("[a-f0-9]{12,64}", digest)
    ):
        raise ValueError("invalid generation")
    return f"g{generation}_{digest[:12]}"


def write_file(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


class SkillBundleSyncer:
    def __init__(self, root):
        self.root = Path(root) / "builtin"

    def sync(self, generation: int, digest: str, files: dict[str, str]) -> Path:
        target = self.root / directory(generation, digest)
        entries = {
            p.removeprefix("skills/"): v.encode()
            for p, v in files.items()
            if p.startswith("skills/")
        }
        if not entries or any(
            not re.fullmatch(
                r"[a-z][a-z0-9_]{2,39}/(?:(?:SKILL|(?:templates|references)/[a-z0-9_]+)\.md|skill\.yaml|scripts/[a-z0-9_]+\.py|assets/(?:templates/)?[a-z0-9_-]+\.json)",
                p,
            )
            for p in entries
        ):
            raise ValueError("invalid skill files")
        ready = json.dumps(
            dict(
                generation=generation,
                digest=digest,
                files={p: hashlib.sha256(v).hexdigest() for p, v in entries.items()},
            ),
            sort_keys=True,
        ).encode()
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink() or target.is_symlink():
            raise ValueError("invalid cache")
        if not target.exists():
            staging = self.root / f".staging_g{generation}_{uuid4().hex}"
            staging.mkdir()
            try:
                for path, data in entries.items():
                    write_file(staging / path, data)
                write_file(staging / ".ready", ready)
                # 多 Worker 只允许一个发布成功，落败者必须核对胜方写入的清单。
                try:
                    staging.rename(target)
                except OSError:
                    if not target.is_dir():
                        raise
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
        if (target / ".ready").read_bytes() != ready or any(
            (target / p).resolve() != target.resolve() / p or (target / p).read_bytes() != data
            for p, data in entries.items()
        ):
            raise ValueError("skill snapshot mismatch")
        return target

    def prune(self, pinned: set[int]) -> None:
        # 只识别本发布器创建的完整代次。临时目录、其他命名空间和链接均不触碰。
        if not self.root.is_dir() or self.root.is_symlink() or self.root.is_junction():
            return
        snapshots = []
        for path in self.root.iterdir():
            match = re.fullmatch(r"g([1-9][0-9]*)_([0-9a-f]{12})", path.name)
            if not match or path.is_symlink() or path.is_junction() or not path.is_dir():
                continue
            marker = path / ".ready"
            if marker.is_symlink() or not marker.is_file():
                continue
            try:
                meta = json.loads(marker.read_bytes())
                if (
                    not isinstance(meta, dict)
                    or directory(meta.get("generation"), meta.get("digest", "")) != path.name
                ):
                    continue
            except (OSError, ValueError, TypeError):
                continue
            snapshots.append((int(match[1]), path))
        keep = set(sorted({n for n, _ in snapshots}, reverse=True)[:16]) | pinned
        for generation, path in snapshots:
            if generation not in keep:
                # 多副本同时巡检时只有一个能移走目录，避免直接删除正在被重新物化的路径。
                retiring = self.root / f".retiring_{uuid4().hex}"
                try:
                    path.rename(retiring)
                except FileNotFoundError:
                    continue
                shutil.rmtree(retiring)
