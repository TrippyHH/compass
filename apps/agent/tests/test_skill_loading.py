"""技能发布、权限交集、回放和存储的本地回归，不要求模型或外部服务。"""

from pathlib import Path

import pytest
from compass_agent.skills.bundle_sync import SkillBundleSyncer
from compass_agent.skills.package import canonical, parse_packages
from compass_agent.skills.runtime import SkillSession, materialize
from compass_agent.tools.artifacts import validate_file
from compass_agent.tools.contracts import ToolRejected

NAME = "anomaly_attribution"
KEY = "builtin:" + NAME
ROOT = "skills/" + NAME + "/"
MAIN = ROOT + "SKILL.md"
REF = "references/gross_margin_mix_tree.md"


@pytest.fixture
def files():
    root = Path(__file__).parents[1] / "src/compass_agent/prompts"
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in (root / ROOT).rglob("*.md")
    }


@pytest.mark.parametrize("name", ["market:abc", "system_x", "builtin:a", "Bad_name", "../abc"])
def test_namespace(name):
    with pytest.raises(ValueError):
        canonical(name)


def test_package_and_reference_limits(files):
    assert parse_packages({}) == {}
    assert canonical(NAME) == canonical(KEY)
    head = files[MAIN].rsplit("---", 1)[0]
    for bad in [
        head.replace("/attribution", "/goal") + "---\n说明",
        head.replace("id: anomaly_attribution", "id: other") + "---\n说明",
        head.replace("summary:", "summary: 重复\nsummary:") + "---\n说明",
        head + "---\n../references/other.md",
        head + "---\nreferences/not_present.md",
        head + "---\n" + "文" * 2201,
    ]:
        with pytest.raises(ValueError):
            parse_packages({**files, MAIN: bad})
    with pytest.raises(ValueError):
        parse_packages({k.replace(NAME, KEY): v for k, v in files.items()})
    with pytest.raises(ValueError):
        parse_packages({**files, ROOT + REF: REF})
    with pytest.raises(ValueError):
        parse_packages({**files, ROOT + REF: "文" * 2001})
    valid = {**files, MAIN: head + "---\n" + "文" * 2200, ROOT + REF: "文" * 2000}
    assert len(parse_packages(valid)[KEY].body) == 2200


def test_frozen_tools_and_one_retry(files):
    catalog = parse_packages(files)
    session = SkillSession(catalog)
    session.freeze("SC-03", "business_qa", {"database_query"})
    before = session.block
    assert "优先使用" in before and "锁定基线" not in before
    assert session.load(NAME, "../SKILL.md")["code"] == "invalid_skill_path"
    assert session.load("market:abc")["code"] == "skill_namespace_unsupported"
    assert not session.active
    loaded = session.load(KEY)
    assert loaded["unlockedTools"] == ["database_query"]
    branch = session.load(NAME, REF)
    session.freeze("SC-01", "business_qa", {"python_analysis"})
    assert session.block == before
    assert session.load(KEY, REF)["status"] == "already_loaded_in_run"
    assert session.check(4) and not session.check(3)
    assert session.trace()["completion"] == "partial"
    replay = SkillSession(catalog, allowed_tools={"database_query"})
    for result in [loaded, branch, branch]:
        replay.restore(result)
    assert replay.trace()["layerBytes"][1:] == session.trace()["layerBytes"][1:]
    assert not replay.check(1) and not replay.retried
    replay.evidence.update({"query_metric", "database_query", "search_documents"})
    assert not replay.check(3) and replay.outcome == "passed"


def test_maintain_and_fallback(tmp_path, files, monkeypatch):
    from compass_agent.settings import get_settings

    syncer = SkillBundleSyncer(tmp_path)
    dig = "a" * 64
    paths = [syncer.sync(n, dig, files) for n in range(1, 20)]
    # 模拟等待审批中的老代次和别的命名空间。只有未被引用的旧代次能回收。
    other = tmp_path / "market"
    other.mkdir()
    staging = syncer.root / ".staging_g1_in_progress"
    staging.mkdir()
    syncer.prune({1})
    assert paths[0].exists() and not paths[1].exists() and not paths[2].exists()
    assert all(p.exists() for p in paths[3:]) and other.exists() and staging.exists()
    monkeypatch.setattr(get_settings(), "compass_skills_bundle_root", str(tmp_path))
    (paths[-1] / ".ready").write_bytes(b"broken")
    assert materialize(19, dig, files) == "prompt_reader"
    assert (paths[-1] / ".ready").read_bytes() == b"broken"


@pytest.mark.parametrize(
    "name,body",
    [
        ("../escape.md", b"body"),
        ("fake.png", b"abc"),
        ("fake.json", b"{"),
        ("bad.csv", b"a,b\n1"),
        ("null.md", b"x\0"),
        ("big.md", b"x" * (256 * 1024 + 1)),
    ],
    ids=["path", "png", "json", "csv", "null", "limit"],
)
def test_bad_files(name, body):
    assert validate_file("ok.md", b"x" * (256 * 1024)) == "text/markdown"
    with pytest.raises(ToolRejected):
        validate_file(name, body)


def test_finance_ceiling_and_permission_changes(files):
    from compass_agent.context_runtime.profiles import resolve_profile

    catalog = parse_packages(files)
    session = SkillSession(catalog)
    profile = resolve_profile(
        "finance",
        "business_qa",
        "SC-03",
        "query",
        available=tuple(catalog[KEY].meta.recommended_tools),
        plugins=True,
    )
    session.freeze("SC-03", "business_qa", profile.tools)
    assert session.load(NAME)["unlockedTools"] == ["database_query"]
    grants = dict(semantic_read=True, semantic_query=True)
    assert session.still_allowed(grants, database_read=True)
    assert not session.still_allowed(grants, database_read=False)
    assert not session.still_allowed({"semantic_read": True}, keys=[KEY])
    assert not session.still_allowed(grants, keys=["builtin:other"])
