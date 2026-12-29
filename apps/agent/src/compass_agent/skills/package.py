"""在发布完整候选代次时验证内置技能，不信任草稿声明的路径和能力。"""

import hashlib
import re
from dataclasses import dataclass, field
from importlib.resources import files as resources
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

SLUG = re.compile(r"[a-z][a-z0-9_]{2,39}")
RESERVED = tuple(
    f"{p}_" for p in "builtin compass system market plugin tenant user mcp workflow".split()
)
COMMANDS = {"/goal", "/help", "/clear", "/reset", "/search", "/plugin", "/market"}
FILE = re.compile(r"(?:references|templates)/[a-z0-9_]{1,80}\.md")
Label = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\r\n<>]+$")]


def canonical(value: str) -> str:
    slug = value.removeprefix("builtin:")
    if not SLUG.fullmatch(slug) or slug.startswith(RESERVED):
        raise ValueError("id 命名空间或保留前缀无效")
    return f"builtin:{slug}"


class ArtifactSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Label
    media_type: Literal["text/markdown", "text/csv", "image/png", "application/json"]
    filename: str = Field(pattern=r"^[a-z0-9_-]{1,80}\.(md|csv|png|json)$")


class SkillManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str
    version: str = "1"
    title: Label
    summary: Label
    when_to_use: Label = "按问题需要加载"
    slash_command: str = Field(pattern=r"^/[a-z][a-z0-9-]{1,23}$")
    allowed_scopes: list[Literal["operations", "finance", "platform"]] = Field(min_length=1)
    applicable_tasks: list[Label] = Field(min_length=1)
    auto_hint_scenes: list[Annotated[str, Field(pattern=r"^SC-[0-9]{2}$")]]
    required_capabilities: list[
        Literal["database_read", "semantic_read", "semantic_query", "documents", "python_analysis"]
    ]
    recommended_tools: list[str]
    artifact_specs: list[ArtifactSpec] = Field(max_length=8)
    completion_checks: list[
        Literal[
            "metric_baseline_locked",
            "multidimensional_or_mix_decomposed",
            "cross_source_document_checked",
        ]
    ]


@dataclass(frozen=True)
class Skill:
    meta: SkillManifest
    body: str
    files: dict[str, str]
    signatures: dict[str, str] = field(default_factory=dict)

    def l1(self):
        return f"{self.meta.id} {self.meta.summary}。{self.meta.when_to_use}"


def parse_one(slug, files):
    from compass_agent.tools.catalog import TOOLS

    if not SLUG.fullmatch(slug):
        raise ValueError("技能目录名须为不带命名空间的 slug")
    skill_id = canonical(slug)
    content = files.pop("SKILL.md", "").replace("\r\n", "\n")
    match = re.fullmatch(r"---\n(.*?)\n---\n(.+)", content, re.S)
    if not match:
        raise ValueError("SKILL.md:1 缺少 YAML 头或正文")
    header, body = match.groups()
    try:
        # 禁止别名与重复键，避免同一文档有两种解释或扩展出超大对象。
        if any(
            isinstance(t, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken))
            for t in yaml.scan(header)
        ):
            raise ValueError("YAML 禁止锚点与别名")
        node = yaml.compose(header, Loader=yaml.SafeLoader)
        if not isinstance(node, yaml.MappingNode) or len({k.value for k, _ in node.value}) != len(
            node.value
        ):
            raise ValueError("YAML 根节点或字段重复")
        meta = SkillManifest.model_validate(yaml.safe_load(header))
    except ValidationError as exc:
        raise ValueError(f"SKILL.md 字段 {exc.errors()[0]['loc']} 无效") from None
    except (yaml.YAMLError, RecursionError, TypeError):
        raise ValueError("SKILL.md:1 YAML 格式错误") from None
    if canonical(meta.id) != skill_id:
        raise ValueError("id 与目录不符")
    meta.id = skill_id
    signatures = {}
    if slug == "executive_dashboard_and_report":
        # 以随安装包发布的只读内核为信任根，不能执行编辑器或数据库内的同名替代品。
        root = resources("compass_agent").joinpath("prompts", "skills", slug)
        for name in (
            "skill.yaml",
            "assets/component-catalog.json",
            "assets/templates/default.json",
            "scripts/build_dashboard_bundle.py",
            "scripts/validate_dashboard_and_report.py",
            "SKILL.md",
            "references/dashboard_patterns.md",
        ):
            expected = root.joinpath(*name.split("/")).read_bytes().decode()
            actual = content if name == "SKILL.md" else files.get(name, "")
            if actual.replace("\r\n", "\n") != expected.replace("\r\n", "\n"):
                raise ValueError("只读内核内容或签名不符")
            if not name.endswith(".md"):
                files.pop(name)
            if name.startswith("scripts/"):
                signatures[name.split("/")[1]] = hashlib.sha256(actual.encode()).hexdigest()
    if (
        set(meta.recommended_tools)
        - {s.name for s in TOOLS}
        - ({"run_skill_script"} if signatures else set())
    ):
        raise ValueError("recommended_tools 含未注册工具")
    if len(meta.summary.encode()) > 210 or len(body.encode()) > 6600 or not body.strip():
        raise ValueError("summary 或 SKILL.md 正文不满足 Token 限制")
    if len(files) > 32 or any(
        not FILE.fullmatch(p) or not s.strip() or len(s.encode()) > 6000 for p, s in files.items()
    ):
        raise ValueError("子文件路径或 Token 限制不符合要求")
    types = {
        "md": "text/markdown",
        "json": "application/json",
        "png": "image/png",
        "csv": "text/csv",
    }
    if len(set(a.filename for a in meta.artifact_specs)) != len(meta.artifact_specs) or any(
        types[a.filename.split(".")[-1]] != a.media_type for a in meta.artifact_specs
    ):
        raise ValueError("artifact_specs 文件名重复或格式不匹配")
    graph = {}
    for name, text in {"SKILL.md": content, **files}.items():
        graph[name] = []
        for n, line in enumerate(text.splitlines(), 1):
            if "{{" in line or re.search(r"(?:\.\.[/\\]|[/\\](?:references|templates)/)", line):
                raise ValueError(f"{name}:{n} 越界路径或变量")
            for path in re.findall(r"(?:references|templates)/[a-zA-Z0-9_./\\-]+", line):
                if path not in files:
                    raise ValueError(f"{name}:{n} 找不到 {path[:90]}")
                graph[name].append(path)
    seen = set()

    def visit(name, stack):
        if name in stack:
            raise ValueError(f"{name} 循环引用")
        if name in seen:
            return
        for child in graph[name]:
            visit(child, stack | {name})
        seen.add(name)

    for name in graph:
        visit(name, set())
    return Skill(meta, body.strip(), files, signatures)


def parse_packages(files: dict[str, str]) -> dict[str, Skill]:
    groups = {}
    for key, value in files.items():
        if key.startswith("skills/"):
            slug, _, path = key[7:].partition("/")
            groups.setdefault(slug, {})[path] = value
    packages = {}
    commands = set(COMMANDS)
    for slug, group in sorted(groups.items()):
        try:
            skill = parse_one(slug, group)
            if skill.meta.slash_command in commands:
                raise ValueError("slash_command 重复或系统保留")
            commands.add(skill.meta.slash_command)
            packages[skill.meta.id] = skill
        except ValueError as exc:
            raise ValueError(f"skills/{slug}/ {exc}") from None
    return packages
