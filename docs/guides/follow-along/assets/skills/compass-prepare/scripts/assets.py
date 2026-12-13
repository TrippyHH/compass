"""Collect one learning stage from committed Compass documents, without a checkout."""

import hashlib
import re
import subprocess
from pathlib import Path

# Select by SDD stage, not by file extension. The L23 mock-up is a product
# input even though the source course kept it in design/.
PROTOTYPE = "design/CHAT_PROTOTYPE.html"
_REVIEW = (
    r"(?:(?:dev|implementation)/)?IMPLEMENTATION\.md",
    r"review/(?:code_review\.md|design_review\.md|sdd_retrospective\.html)",
    r"test/(?:[A-Z_]+_(?:REPORT|PLAN)|FAILURE_MATRIX|ACCEPTANCE|EVALUATION|REPLAY|VERIFICATION|ASSET_MODEL_VERIFICATION)\.md",
)
_SENSITIVE = re.compile(
    r"(?:^|[/_. -])(?:credentials?|secrets?|keys?|tokens?|passwords?)(?:$|[/_. -])",
    re.IGNORECASE,
)


class MissingDesign(ValueError):
    """The pinned lesson lacks a readable primary design, but may have a PRD."""


class MissingReview(ValueError):
    """The pinned lesson has no published implementation or review notes."""


class MissingObject(ValueError):
    """A valid LFS pointer lacks its verified file content."""


def _git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError(
            f"读取 Git 资料失败，请检查参考仓库、提交和 mai-specs 目录（{args[0]}）"
        ) from error


def lfs_content(repo, name, pointer):
    """Resolve only bytes matching the pinned pointer. Never fetch during inspection."""
    oid = re.search(rb"(?m)^oid sha256:([0-9a-f]{64})$", pointer)
    size = re.search(rb"(?m)^size ([0-9]+)$", pointer)
    if not oid or not size:
        raise ValueError(f"{name} 的 LFS 指针不完整")
    digest = oid[1].decode()
    storage = (
        repo / _git(repo, "rev-parse", "--git-path", "lfs/objects").decode().strip()
    )
    for candidate in (storage / digest[:2] / digest[2:4] / digest, repo / name):
        if (
            candidate.is_symlink()
            or not candidate.is_file()
            or candidate.stat().st_size != int(size[1])
        ):
            continue
        data = candidate.read_bytes()
        if hashlib.sha256(data).hexdigest() == digest:
            return data
    raise MissingObject(
        f"{name} 只有 LFS 指针或校验未通过，请补齐固定提交的 LFS 对象后重试"
    )


def _lesson13(document: bytes) -> bytes:
    """Extract L13's requirement section plus the two later acceptance additions."""
    text = document.decode("utf-8")
    section = re.search(r"(?ms)^## 需求依据与验收\s*?\n.*?(?=^## |\Z)", text)
    if not section:
        raise ValueError("第 13 课技术方案缺少需求依据与验收章节")
    result = section.group().rstrip()
    for item in re.finditer(r"(?m)^(AC-991-1[89])[：:].+$", text):
        if item[1] not in result:
            result += "\n\n" + item[0]
    missing = {f"AC-991-{n:02}" for n in range(1, 20)} - set(
        re.findall(r"AC-991-\d+", result)
    )
    if missing:
        raise ValueError("第 13 课验收条目缺失 " + ", ".join(sorted(missing)))
    return (result + "\n").encode()


def collect(
    repo: Path, revision: str, lesson: int, part: str, *, fetch=None
) -> tuple[str, dict[str, bytes]]:
    """Return the Feature path and relative regular blobs for spec, design or review."""
    if (
        not isinstance(lesson, int)
        or not 11 <= lesson <= 99
        or part not in ("spec", "design", "review")
    ):
        raise ValueError("请提供从 11 开始的两位课号和 spec、design 或 review")
    if not revision or repo.is_symlink():
        raise ValueError("请提供实际参考仓库路径和固定提交")
    revision = (
        _git(
            repo, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"
        )
        .decode()
        .strip()
    )
    names = (
        _git(repo, "ls-tree", "-dz", "--name-only", f"{revision}:mai-specs")
        .decode()
        .split("\0")
    )
    features = [
        n for n in names if re.fullmatch(rf"\d{{3}}-lesson-{lesson}-[\w -]+", n)
    ]
    if len(features) != 1:
        raise ValueError(
            f"第 {lesson} 课匹配到 {len(features)} 个规格目录，请核对参考提交"
        )
    feature = f"mai-specs/{features[0]}"
    entries = _git(repo, "ls-tree", "-rz", f"{revision}:{feature}")
    blobs = {}
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        metadata, path = entry.decode().split("\t", 1)
        mode, kind, oid = metadata.split()
        if mode not in ("100644", "100755") or kind != "blob":
            continue
        if (
            "\\" in path
            or not path.isprintable()
            or any(p.startswith(".") for p in path.split("/"))
        ):
            continue
        if not _SENSITIVE.search(path):
            blobs[path] = oid

    if part == "spec":
        selected = {
            p
            for p in blobs
            if p == "BRIEF.md"
            or p.startswith(("context/", "spec/"))
            or (lesson == 23 and p == PROTOTYPE)
        }
    elif part == "design":
        selected = {
            p
            for p in blobs
            if p.startswith("design/")
            and not (lesson == 23 and p == PROTOTYPE)
            and p.upper() not in {"DESIGN/IMPLEMENTATION.MD", "DESIGN/CODE_REVIEW.MD"}
        }
    else:
        selected = {p for p in blobs if any(re.fullmatch(rule, p) for rule in _REVIEW)}
    required = set()
    if part == "spec":
        required = {"BRIEF.md", "spec/PRD.md"}
        if lesson == 13:
            required = {"BRIEF.md", "design/TECH_DESIGN.md"}
            selected.add("design/TECH_DESIGN.md")
    elif part == "design":
        required = {"design/TECH_DESIGN.md"}
        if lesson == 11:
            required = {"design/TECH_DESIGN.v2.md"}
    missing = required - blobs.keys()
    if part == "review" and not selected:
        raise MissingReview(f"{feature} 缺少 review")
    unavailable = MissingDesign if part == "design" else ValueError
    if missing or not selected:
        raise unavailable(f"{feature} 缺少 " + (", ".join(sorted(missing)) or part))

    data = {}
    for path in sorted(selected):
        content = _git(repo, "cat-file", "blob", blobs[path])
        if content.startswith(b"version https://git-lfs.github.com/spec/v1"):
            try:
                try:
                    content = lfs_content(repo, f"{feature}/{path}", content)
                except MissingObject:
                    if not fetch:
                        raise
                    stage = path.split("/", 1)[0]
                    scope = f"{feature}/{stage}" + ("/**" if "/" in path else "")
                    fetch(repo, revision, scope)
                    content = lfs_content(repo, f"{feature}/{path}", content)
            except ValueError as exc:
                raise unavailable(f"{exc}（提交 {revision}）") from exc
        if path in required and not content.strip():
            raise unavailable(f"{feature}/{path} 为空")
        if part == "spec" and path == "design/TECH_DESIGN.md":
            data["REQUIREMENTS.md"] = _lesson13(content)
        else:
            data[path] = content
    if not data:
        raise ValueError(f"{feature} 没有可用的 {part} 资料")
    return feature, data
