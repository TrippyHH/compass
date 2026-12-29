"""每次运行的技能视图。请求只能使用已经发布并经过权限裁剪的包。"""

from sqlalchemy.orm import Session

from compass_agent.models.errors import ModelError
from compass_agent.promptops.reader import PromptReader
from compass_agent.skills.bundle_sync import SkillBundleSyncer, directory
from compass_agent.skills.package import canonical, parse_packages


def snapshot(tx, generation):
    paths = sorted(
        p for p in PromptReader.published_paths(tx, generation) if p.startswith("skills/")
    )
    return {f.path: f.body for f in PromptReader.load_exact(tx, generation, paths)} if paths else {}


def materialize(generation, digest, files):
    from compass_agent.settings import get_settings

    root = get_settings().compass_skills_bundle_root
    if root and files:
        try:
            SkillBundleSyncer(root).sync(generation, digest, files)
            return "bundle_cache"
        except (OSError, ValueError):
            # 只读部署或 NAS 短暂不可达时仍可由已校验的 PromptReader 提供文本。
            pass
    return "prompt_reader"


def collect_old_bundles(engine, root):
    from sqlalchemy import select

    from compass_agent.runtime.entities import AgentRun

    with Session(engine) as tx:
        # 暂停和等待审批同样需要回放。只读取代次编号，不加载整份运行快照。
        live = tx.scalars(
            select(AgentRun.config_snapshot["contextRuntime"]["generation"].as_integer())
            .where(AgentRun.finished_at.is_(None))
            .distinct()
        )
        pinned = {PromptReader.pin_current(tx), *(g for g in live if g)}
    SkillBundleSyncer(root).prune(pinned)


async def maintain_bundles(engine, root):
    import asyncio
    import logging

    while True:
        try:
            await asyncio.to_thread(collect_old_bundles, engine, root)
        except Exception:
            # 存储不可用时跳过本轮，不影响运行服务的就绪状态。
            logging.getLogger(__name__).warning("skills.bundle_cleanup_skipped")
        await asyncio.sleep(3600)


def publish_snapshot(tx, generation):
    from compass_agent.promptops.errors import PromptError

    files = snapshot(tx, generation.id)
    try:
        parse_packages(files)
    except ValueError as exc:
        raise PromptError("invalid_package", str(exc)) from None
    if files:
        from sqlalchemy import event

        # 事务提交前不对外暴露该代次，回滚后相同编号仍可安全复用。
        number, digest = generation.id, generation.manifest_digest
        event.listen(tx, "after_commit", lambda _: materialize(number, digest, files), once=True)


def eligible(tx, scope, profile, generation, grants):
    from compass_agent.context_runtime.pipeline import sources

    files = snapshot(tx, generation)
    packages = parse_packages(files)
    visible = {}
    excluded = {}
    caps = {k for k, v in grants.items() if v is True}
    if "analysis" in caps and sources(tx, scope):
        caps.add("database_read")
    for key, skill in packages.items():
        if profile not in skill.meta.allowed_scopes:
            excluded[key] = "scope"
        elif not {"analysis", "model", *skill.meta.required_capabilities} <= caps:
            excluded[key] = "permission"
        else:
            visible[key] = skill
    return visible, excluded, files


def open_session(journal, context, grants):
    binding = journal.context_binding
    generation = binding["generation"]
    with Session(journal.store.engine) as tx:
        visible, excluded, files = eligible(
            tx, context.scope, binding["scopeProfile"], generation, grants
        )
    manual = journal.tool_selection.get("skillIds", [])
    if not set(manual) <= visible.keys():
        raise ModelError("forbidden", 403)
    skills = SkillSession(visible, generation, binding["manifestDigest"])
    skills.excluded = excluded
    skills.source = materialize(generation, skills.digest, files) if visible else "prompt_reader"
    if any(pkg.signatures for pkg in visible.values()):
        from compass_agent.dashboards.evolution import view

        with Session(journal.store.engine) as tx:
            skills.learned = view(tx, context)
    skills.manual = manual
    return skills


class SkillSession:
    def __init__(self, packages, generation=1, digest="000000000000", allowed_tools=()):
        self.table_sources = {}
        self.receipt: str | None = None
        self.failures = 0
        self.rejection = ""
        self.learned = {"rules": {}, "files": []}
        self.packages = packages
        self.generation = generation
        self.digest = digest
        self.allowed = set(allowed_tools)
        self.source = "prompt_reader"
        self.active = []
        self.read = {}
        self.unlocked = []
        self.manual = []
        self.hints = []
        self.excluded = {}
        self.block = ""
        self.retried = False
        self.checked = False
        self.outcome = ""
        self.evidence = set()
        self.artifact_count = 0
        self.order = []

    def still_allowed(self, grants, *, database_read=None, keys=None):
        # 只复核冻结时已经可见的集合。中途新增权限也不能扩展本轮工具或技能。
        for key in self.packages if keys is None else keys:
            if key not in self.packages:
                return False
            for cap in self.packages[key].meta.required_capabilities:
                if cap == "database_read":
                    # 回答前由来源授权链校验已读对象，工作步还须检查连接可用性。
                    if database_read is False:
                        return False
                elif grants.get(cap) is not True:
                    return False
        return True

    def freeze(self, scene, task, allowed):
        if not self.block:
            self.allowed = set(allowed)
            self.hints = [
                key
                for key, s in self.packages.items()
                if scene in s.meta.auto_hint_scenes and task in s.meta.applicable_tasks
            ]
            lines = [
                "<available_skills>",
                *(s.l1() for s in self.packages.values()),
                "</available_skills>",
            ]
            if self.hints and not self.manual:
                lines.append("优先使用 load_skill 加载 " + ", ".join(self.hints))
            for key in self.manual:
                lines.append(self.load(key)["body"])
            self.block = "\n".join(lines)

    def mount_path(self, key=None):
        if not key and not self.active:
            return ""
        return (
            "/mnt/skills/builtin/"
            + directory(self.generation, self.digest)
            + "/"
            + (key or self.active[-1]).split(":")[1]
        )

    def load(self, skill_id, path=None):
        def error(code, **extra):
            return dict(
                status="rejected",
                type="ActionableToolError",
                code=code,
                category="fix_arguments",
                **extra,
            )

        try:
            key = canonical(skill_id)
        except ValueError:
            return error(
                "skill_namespace_unsupported" if ":" in skill_id else "skill_not_available"
            )
        if key not in self.packages:
            return error("skill_not_available")
        package = self.packages[key]
        if path is not None and path not in package.files:
            return error("invalid_skill_path", candidates=sorted(package.files)[:16])
        prior = key in self.active
        if not prior and len(self.active) >= 2:
            return error("skill_activation_limit")
        tools = [name for name in package.meta.recommended_tools if name in self.allowed]
        result: dict = dict(
            skillId=key, title=package.meta.title, generation=self.generation, unlockedTools=tools
        )
        if path is not None:
            result.update(
                path=path, refTitle=package.files[path].splitlines()[0].lstrip("# ")[:100]
            )
            if path in self.read.get(key, []):
                return dict(result, status="already_loaded_in_run", nextAction="沿用本轮已读手册")
            result.update(status="loaded", content=package.files[path])
        else:
            result.update(
                status="already_active" if prior else "activated",
                slug=key.split(":")[1],
                body=package.body
                + ("\n工作区渠道配方：" + str(self.learned["rules"]) if package.signatures else ""),
                availableFiles=[
                    dict(
                        path=p,
                        kind=p.split("/")[0],
                        summary=text.splitlines()[0].lstrip("# ")[:100],
                    )
                    for p, text in package.files.items()
                ],
                sandboxMountPath=self.mount_path(key) if self.source == "bundle_cache" else None,
                nextAction="按当前问题选择必要的参考手册",
            )
        self.restore(result)
        return result

    def restore(self, result):
        # 工具调用和跨 Worker 回放使用同一幂等入口。未提交的发现不参与下一轮装配。
        key = result.get("skillId")
        if key not in self.packages:
            return
        if key not in self.active:
            self.active.append(key)
            self.read[key] = []
            for name in result["unlockedTools"]:
                if name in self.allowed and name not in self.unlocked:
                    self.unlocked.append(name)
        if (path := result.get("path")) and path not in self.read[key]:
            self.read[key].append(path)

    def blocked_delivery(self):
        if self.receipt or not any(self.packages[k].signatures for k in self.active):
            return ""
        return "看板未通过校验，无法发布。" + (self.rejection or "未取得本次草稿的有效回执。")

    def check(self, remaining):
        checks = {c for key in self.active for c in self.packages[key].meta.completion_checks}
        observed = self.evidence
        missing = []
        if any(self.packages[k].signatures for k in self.active) and not self.receipt:
            missing.append("看板缺少当前校验回执，只可说明失败项，禁止发布")
        for check, ok, label in (
            (
                "metric_baseline_locked",
                bool({"resolve_semantics", "query_metric"} & observed),
                "指标与基期",
            ),
            (
                "multidimensional_or_mix_decomposed",
                bool({"database_query", "python_analysis"} & observed) and any(self.read.values()),
                "分支手册与贡献拆解",
            ),
            ("cross_source_document_checked", "search_documents" in observed, "文档时空核查"),
        ):
            if check in checks and not ok:
                missing.append(label)
        self.checked = True
        self.outcome = "partial" if missing else "passed"
        if missing and not self.retried and remaining > 1:
            self.retried = True
            self.outcome = "retry"
            return "、".join(missing)
        return ""

    def trace(self) -> dict:
        layers = [
            len(self.block.split("</available_skills>")[0].encode()) + len("</available_skills>")
            if self.block
            else 0,
            sum(len(self.packages[k].body.encode()) for k in self.active),
            sum(
                len(self.packages[k].files[p].encode())
                for k, paths in self.read.items()
                for p in paths
            ),
        ]
        return dict(
            eligible=list(self.packages),
            excluded=self.excluded,
            active=list(self.active),
            generation=self.generation,
            triggerMode="slash_manual"
            if self.manual
            else "scene_hinted"
            if set(self.active) & set(self.hints)
            else "model_auto"
            if self.active
            else "none",
            source=self.source,
            readRefs=[p for paths in self.read.values() for p in paths],
            unlockedTools=list(self.unlocked),
            completionRetried=self.retried,
            completion=self.outcome,
            artifacts=self.artifact_count,
            layerBytes=layers,
            layerTokens=[(n + 2) // 3 for n in layers],
        )
