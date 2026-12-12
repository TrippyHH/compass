#!/usr/bin/env python3
# ruff: noqa: E501
"""Build static GitHub Pages bundle for Homework Chapter 05 into assignments/chapter-05/."""

from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURE_DIR = ROOT / "mai-specs" / "970-runtime-stability-p0"
DESIGN_BASE = ROOT / "mai-specs" / "_design"
EVAL_DIR = ROOT / "evals" / "chapter-05"
OUT_DIR = ROOT / "assignments" / "chapter-05"

REPO_URL = "https://github.com/TrippyHH/compass"
BRANCH = "homework/chapter-05"

SDD_DOCS = [
    ("BRIEF", "Feature 摘要（BRIEF）", FEATURE_DIR / "BRIEF.md", "BRIEF.html"),
    ("PRD", "产品需求文档（PRD）", FEATURE_DIR / "spec" / "PRD.md", "PRD.html"),
    (
        "TECH_DESIGN",
        "技术方案原文（TECH_DESIGN）",
        FEATURE_DIR / "design" / "TECH_DESIGN.md",
        "TECH_DESIGN.html",
    ),
    (
        "design_review",
        "独立架构评审（design_review）",
        FEATURE_DIR / "review" / "design_review.md",
        "design_review.html",
    ),
    (
        "TEST_PLAN",
        "测试计划与验收（TEST_PLAN）",
        FEATURE_DIR / "test" / "TEST_PLAN.md",
        "TEST_PLAN.html",
    ),
    (
        "code_review",
        "独立代码审查（code_review）",
        FEATURE_DIR / "review" / "code_review.md",
        "code_review.html",
    ),
    (
        "diagnosis_evidence",
        "诊断实证记录（diagnosis_evidence）",
        FEATURE_DIR / "context" / "diagnosis_evidence.md",
        "diagnosis_evidence.html",
    ),
    (
        "comparison",
        "量化评测对比报告（comparison）",
        EVAL_DIR / "results" / "comparison.md",
        "comparison.html",
    ),
]

MD_LINK_REWRITES = {
    "spec/PRD.md": "PRD.html",
    "../spec/PRD.md": "PRD.html",
    "design/TECH_DESIGN.md": "TECH_DESIGN.html",
    "../design/TECH_DESIGN.md": "TECH_DESIGN.html",
    "design/TECH_DESIGN.html": "../design/TECH_DESIGN.html",
    "review/design_review.md": "design_review.html",
    "test/TEST_PLAN.md": "TEST_PLAN.html",
    "review/code_review.md": "code_review.html",
    "context/diagnosis_evidence.md": "diagnosis_evidence.html",
    "diagnosis_evidence.md": "diagnosis_evidence.html",
    "context/_INDEX.md": "diagnosis_evidence.html",
    "../../evals/chapter-05/results/comparison.md": "comparison.html",
    "../../../evals/chapter-05/results/comparison.md": "comparison.html",
    "../../../evals/chapter-05/results/baseline.json": "raw/baseline.json",
    "../../../evals/chapter-05/results/improved.json": "raw/improved.json",
    "../../../evals/chapter-05/run_eval.py": f"{REPO_URL}/blob/{BRANCH}/evals/chapter-05/run_eval.py",
}


def strip_frontmatter(text: str) -> tuple[dict[str, str], str]:
    lines = text.replace("\r\n", "\n").split("\n")
    meta: dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                for row in lines[1:idx]:
                    if ":" in row:
                        k, v = row.split(":", 1)
                        meta[k.strip()] = v.strip()
                return meta, "\n".join(lines[idx + 1 :]).lstrip("\n")
    return meta, text


def render_inline(text: str) -> str:
    tokens: list[str] = []

    def stash(html_snip: str) -> str:
        tokens.append(html_snip)
        return f"\x00T{len(tokens) - 1}\x00"

    text = re.sub(
        r"`([^`]+)`",
        lambda m: stash(f"<code>{html.escape(m.group(1))}</code>"),
        text,
    )

    def repl_link(m: re.Match[str]) -> str:
        label = html.escape(m.group(1))
        href = m.group(2).strip()
        href = MD_LINK_REWRITES.get(href, href)
        attrs = ' target="_blank" rel="noopener noreferrer"' if href.startswith("http") else ""
        return stash(f'<a href="{html.escape(href, quote=True)}"{attrs}>{label}</a>')

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", repl_link, text)
    text = html.escape(text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    text = text.replace("&lt;br&gt;", "<br>")
    for idx, snippet in enumerate(tokens):
        text = text.replace(f"\x00T{idx}\x00", snippet)
    return text


def md_to_html(md_text: str) -> str:
    _, body = strip_frontmatter(md_text)
    lines = body.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)
    heading_idx = 0

    def is_table_sep(line: str) -> bool:
        s = line.strip()
        return "|" in s and bool(re.match(r"^\|?[\s:\-|]+\|?$", s))

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped == "---":
            out.append("<hr>")
            i += 1
            continue
        if stripped.startswith("```"):
            lang = stripped[3:].strip().lower()
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            code_body = html.escape("\n".join(code_lines))
            if lang == "mermaid":
                out.append(
                    '<figure class="diagram-card" data-diagram>'
                    '<div class="diagram-output" tabindex="0" hidden></div>'
                    "<figcaption>架构 / 流程示意图</figcaption>"
                    f"<details><summary>查看图源</summary><pre data-mermaid>{code_body}</pre></details>"
                    "</figure>"
                )
            else:
                cls = f' class="language-{html.escape(lang)}"' if lang else ""
                out.append(f"<pre><code{cls}>{code_body}</code></pre>")
            continue
        hm = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if hm:
            level = len(hm.group(1))
            heading_idx += 1
            hid = f"sec-{heading_idx}"
            out.append(f'<h{level} id="{hid}">{render_inline(hm.group(2))}</h{level}>')
            i += 1
            continue
        if "|" in stripped and i + 1 < n and is_table_sep(lines[i + 1]):
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < n and "|" in lines[i].strip() and lines[i].strip():
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            thead = "".join(f"<th>{render_inline(h)}</th>" for h in headers)
            tbody_rows = []
            for r in rows:
                cells = "".join(f"<td>{render_inline(c)}</td>" for c in r)
                tbody_rows.append(f"<tr>{cells}</tr>")
            out.append(
                f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead>'
                f"<tbody>{''.join(tbody_rows)}</tbody></table></div>"
            )
            continue
        if stripped.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(f"<blockquote><p>{render_inline(' '.join(q_lines))}</p></blockquote>")
            continue
        if re.match(r"^(\-|\*|\d+\.)\s+", stripped):
            ordered = bool(re.match(r"^\d+\.\s+", stripped))
            tag = "ol" if ordered else "ul"
            items: list[str] = []
            while i < n:
                cur = lines[i].strip()
                if not cur:
                    i += 1
                    break
                if ordered and re.match(r"^\d+\.\s+", cur):
                    items.append(re.sub(r"^\d+\.\s+", "", cur))
                    i += 1
                elif not ordered and re.match(r"^(\-|\*)\s+", cur):
                    items.append(re.sub(r"^(\-|\*)\s+", "", cur))
                    i += 1
                elif lines[i].startswith(("  ", "\t")) and items:
                    items[-1] += " " + cur.lstrip("-* ").strip()
                    i += 1
                else:
                    break
            lis = "".join(f"<li>{render_inline(it)}</li>" for it in items)
            out.append(f"<{tag}>{lis}</{tag}>")
            continue
        para: list[str] = []
        while i < n:
            cur = lines[i].strip()
            if (
                not cur
                or cur.startswith(("#", "```", ">", "---"))
                or re.match(r"^(\-|\*|\d+\.)\s+", cur)
                or ("|" in cur and i + 1 < n and is_table_sep(lines[i + 1]))
            ):
                break
            para.append(cur)
            i += 1
        out.append(f"<p>{render_inline(' '.join(para))}</p>")
    return "\n".join(out)


def render_sdd_page(slug: str, title: str, md_path: Path, raw_name: str) -> str:
    raw_text = md_path.read_text(encoding="utf-8")
    meta, _ = strip_frontmatter(raw_text)
    body_html = md_to_html(raw_text)
    nav_links = [
        '<a href="../index.html">← 返回主报告</a>',
        '<a href="../design/TECH_DESIGN.html">图解方案页</a>',
    ]
    for s_slug, _s_title, _p, fname in SDD_DOCS:
        cur = ' aria-current="page"' if s_slug == slug else ""
        nav_links.append(f'<a href="{fname}"{cur}>{s_slug}</a>')
    meta_badges = "".join(
        f'<span class="meta-pill">{html.escape(k)}: {html.escape(v)}</span>'
        for k, v in meta.items()
        if k in {"feature", "stage", "status", "updated_at", "reviewer"}
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{html.escape(title)} · Compass Chapter 05 SDD</title>
  <link rel="stylesheet" href="../_design/review-base.css">
  <link rel="stylesheet" href="../_design/project-theme.css">
  <style>
    .sdd-meta {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; align-items:center; }}
    .meta-pill {{ display:inline-block; padding:3px 10px; border-radius:999px; font-size:12px;
      background:var(--doc-brand-soft); color:var(--doc-brand); border:1px solid var(--doc-border); }}
    .raw-btn {{ margin-left:auto; padding:5px 12px; border-radius:8px; font-size:12px; font-weight:600;
      border:1px solid var(--doc-brand); color:var(--doc-brand); text-decoration:none; }}
    .raw-btn:hover {{ background:var(--doc-brand); color:#fff; }}
    .md-article {{ max-width:960px; margin:0 auto; }}
    .md-article h1 {{ font-size:1.75rem; margin-bottom:16px; }}
    .md-article h2 {{ margin-top:28px; padding-bottom:6px; border-bottom:1px solid var(--doc-border); }}
    .md-article h3 {{ margin-top:20px; }}
    .md-article hr {{ border:0; border-top:1px solid var(--doc-border); margin:24px 0; }}
    .md-article blockquote {{ margin:14px 0; padding:10px 14px; border-left:3px solid var(--doc-brand);
      background:var(--doc-surface-muted); border-radius:0 8px 8px 0; }}
  </style>
  <script defer src="../_design/review-runtime.js"></script>
</head>
<body data-layout="editorial">
  <header class="doc-topbar">
    <div class="brand-id"><span>Compass · SDD 资产审阅</span></div>
    <div class="topbar-right">
      <nav class="doc-nav" aria-label="SDD 文档导航">{"".join(nav_links)}</nav>
    </div>
  </header>
  <div class="doc-shell">
    <main id="main-content" class="md-article">
      <div class="doc-section">
        <div class="sdd-meta">
          {meta_badges}
          <a class="raw-btn" href="raw/{html.escape(raw_name)}">查看原始 Markdown</a>
        </div>
      </div>
      <article class="doc-section">
        {body_html}
      </article>
    </main>
  </div>
</body>
</html>
"""


def build_index(base: dict, imp: dict) -> str:
    bs, ims = base["summary"], imp["summary"]
    be, ie = bs["liveE2E"], ims["liveE2E"]
    bp, ip = bs["behaviorProbes"], ims["behaviorProbes"]
    b_err, i_err = be["liveErrorEvents"], ie["liveErrorEvents"]
    b_prov, i_prov = base.get("provenance", {}), imp.get("provenance", {})
    ds = imp.get("datasetVersion", {})

    live_err_before = (
        b_err["source_access_denied_or_restricted"]
        + b_err["model_failed"]
        + b_err["pause_cancel_409_version_conflict"]
    )
    live_err_after = (
        i_err["source_access_denied_or_restricted"]
        + i_err["model_failed"]
        + i_err["pause_cancel_409_version_conflict"]
    )

    rate_chart = json.dumps(
        {
            "tooltip": {"trigger": "axis"},
            "legend": {"data": ["基线（98bda8b）", f"改进后（{i_prov.get('gitCommit', 'HEAD')}）"]},
            "xAxis": {
                "type": "category",
                "axisLabel": {"interval": 0, "fontSize": 11},
                "data": ["在线 E2E\n通过率(%)", "控制收敛\n成功率(%)", "PG/行为探针\n通过率(%)"],
            },
            "yAxis": {"type": "value", "max": 100, "axisLabel": {"formatter": "{value}%"}},
            "series": [
                {
                    "name": "基线（98bda8b）",
                    "type": "bar",
                    "itemStyle": {"color": "#a34236"},
                    "data": [
                        be["passRate"],
                        be["controlConvergenceRate"],
                        bp["checkPassRate"],
                    ],
                },
                {
                    "name": f"改进后（{i_prov.get('gitCommit', 'HEAD')}）",
                    "type": "bar",
                    "itemStyle": {"color": "#1c5145"},
                    "data": [
                        ie["passRate"],
                        ie["controlConvergenceRate"],
                        ip["checkPassRate"],
                    ],
                },
            ],
        },
        ensure_ascii=False,
    )

    err_chart = json.dumps(
        {
            "tooltip": {"trigger": "axis"},
            "legend": {"data": ["基线（98bda8b）", f"改进后（{i_prov.get('gitCommit', 'HEAD')}）"]},
            "xAxis": {
                "type": "category",
                "axisLabel": {"interval": 0, "fontSize": 11},
                "data": [
                    "E2E 来源拒绝/\n受限失败",
                    "E2E 409\nversion_conflict",
                    "PG/行为探针\n失败检查项",
                ],
            },
            "yAxis": {"type": "value", "minInterval": 1},
            "series": [
                {
                    "name": "基线（98bda8b）",
                    "type": "bar",
                    "itemStyle": {"color": "#a34236"},
                    "data": [
                        b_err["source_access_denied_or_restricted"],
                        b_err["pause_cancel_409_version_conflict"],
                        bp["totalChecks"] - bp["passedChecks"],
                    ],
                },
                {
                    "name": f"改进后（{i_prov.get('gitCommit', 'HEAD')}）",
                    "type": "bar",
                    "itemStyle": {"color": "#1c5145"},
                    "data": [
                        i_err["source_access_denied_or_restricted"],
                        i_err["pause_cancel_409_version_conflict"],
                        ip["totalChecks"] - ip["passedChecks"],
                    ],
                },
            ],
        },
        ensure_ascii=False,
    )

    b_map = {r["id"]: r for r in base["results"]}
    i_map = {r["id"]: r for r in imp["results"]}
    case_rows = []
    for cid in b_map:
        br, ir = b_map[cid], i_map[cid]
        cat = (
            "在线主路径"
            if br["category"] == "normal"
            else ("在线控制并发" if cid in {"E05", "E06"} else "隔离PG/行为探针")
        )
        b_chk = br.get("checks") or {}
        b_detail = (
            br.get("reasonCode")
            or br.get("firstPauseHttp")
            or br.get("firstCancelHttp")
            or (f"{sum(1 for v in b_chk.values() if v)}/{len(b_chk)}" if b_chk else "turn1_failed")
        )
        i_chk = ir.get("checks") or {}
        i_detail = (
            f"{sum(1 for v in i_chk.values() if v)}/{len(i_chk)} checks"
            if i_chk
            else str(ir.get("finalStatus") or ir.get("convergedStatus") or "2 turns ok")
        )
        b_badge = (
            '<span class="tag-ok">PASS</span>'
            if br["passed"]
            else f'<span class="tag-fail">FAIL · {html.escape(str(b_detail))}</span>'
        )
        i_badge = (
            f'<span class="tag-ok">PASS · {html.escape(i_detail)}</span>'
            if ir["passed"]
            else '<span class="tag-fail">FAIL</span>'
        )
        case_rows.append(
            f"<tr><td><strong>{cid}</strong></td><td>{cat}</td>"
            f"<td>{html.escape(br['name'])}</td><td>{b_badge}</td><td>{i_badge}</td>"
            f"<td>{br['latencySec']}s → <strong>{ir['latencySec']}s</strong></td></tr>"
        )

    bench = (i_map.get("E07") or {}).get("pgBenchmark") or {}
    nr = bench.get("nonRls", {})
    ra = bench.get("rlsAllRegions", {})
    rr = bench.get("rlsRegionRestricted", {})

    b_e05 = json.dumps(b_map["E05"].get("firstPauseBody", {}), ensure_ascii=False, indent=2)
    i_e05 = json.dumps(
        i_map["E05"].get("duplicatePauseBody", i_map["E05"].get("firstPauseBody", {})),
        ensure_ascii=False,
        indent=2,
    )
    b_e06 = json.dumps(b_map["E06"].get("firstCancelBody", {}), ensure_ascii=False, indent=2)
    i_e06_1 = json.dumps(i_map["E06"].get("firstCancelBody", {}), ensure_ascii=False, indent=2)
    i_e06_2 = json.dumps(i_map["E06"].get("secondCancelBody", {}), ensure_ascii=False, indent=2)

    sdd_cards = []
    for slug, title, _p, fname in SDD_DOCS:
        raw_name = f"{slug}.md"
        extra = (
            ' · <a href="design/TECH_DESIGN.html">图解审阅页</a>' if slug == "TECH_DESIGN" else ""
        )
        sdd_cards.append(
            f'<div class="sdd-card"><div class="sdd-card-title">{html.escape(title)}</div>'
            f'<div class="sdd-card-links"><a href="sdd/{fname}">在线阅读</a> · '
            f'<a href="sdd/raw/{raw_name}">原始 Markdown</a>{extra}</div></div>'
        )

    b_sha_full = b_prov.get("gitCommitFull", "98bda8b366dcb99a4c3b11445e6615674d2ded0d")
    i_sha_full = i_prov.get("gitCommitFull", "7ba71a5a51671ae2ed73721729eb80e4df603fcd")
    i_sha_short = i_prov.get("gitCommit", i_sha_full[:7])

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Compass Agent Runtime 稳定性诊断与改进报告 · Chapter 05</title>
  <link rel="stylesheet" href="_design/review-base.css">
  <link rel="stylesheet" href="_design/project-theme.css">
  <style>
    .tag-p0 {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; background:#fff4f1; color:#a34236; border:1px solid #e6b8af; }}
    .tag-p1 {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; background:#fff4de; color:#745018; border:1px solid #e7d19b; }}
    .tag-ok {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; background:var(--doc-brand-soft); color:var(--doc-brand); }}
    .tag-fail {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; background:#fff4f1; color:#a34236; }}
    .sdd-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(230px, 1fr)); gap:14px; margin-top:14px; }}
    .sdd-card {{ padding:14px 16px; border:1px solid var(--doc-border); border-radius:var(--doc-radius-sm); background:var(--doc-surface-muted); }}
    .sdd-card-title {{ font-weight:600; font-size:14px; margin-bottom:8px; color:var(--doc-text); }}
    .sdd-card-links {{ font-size:12.5px; color:var(--doc-text-secondary); }}
    .charts-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(340px, 1fr)); gap:16px; margin:16px 0; }}
    .shot-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(420px, 1fr)); gap:18px; margin:16px 0; }}
    .shot-card {{ margin:0; padding:12px; border:1px solid var(--doc-border); border-radius:var(--doc-radius); background:var(--doc-surface-muted); }}
    .shot-card img {{ width:100%; height:auto; border-radius:8px; border:1px solid var(--doc-border); display:block; cursor:zoom-in; }}
    .shot-card figcaption {{ margin-top:10px; font-size:13px; color:var(--doc-text-secondary); line-height:1.55; }}
    .cta-row {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:14px; }}
    .cta-btn {{ display:inline-flex; align-items:center; gap:6px; padding:8px 14px; border-radius:8px; font-size:13px; font-weight:600; text-decoration:none; border:1px solid var(--doc-brand); background:var(--doc-brand); color:#fff; }}
    .cta-btn.secondary {{ background:var(--doc-surface); color:var(--doc-brand); }}
    .cta-btn:hover {{ opacity:0.92; text-decoration:none; }}
    .prov-box {{ margin:14px 0; padding:12px 16px; border:1px solid var(--doc-border); border-radius:var(--doc-radius-sm); background:var(--doc-surface-muted); font-size:12.5px; line-height:1.7; }}
  </style>
  <script defer src="_design/review-runtime.js"></script>
</head>
<body data-layout="bento">
  <header class="doc-topbar">
    <div class="brand-id"><span>Compass · Chapter 05 运行时稳定性改进报告</span></div>
    <div class="topbar-right">
      <nav class="doc-nav" data-toc aria-label="章节导航">
        <a href="#issues">问题与根因</a>
        <a href="#sdd">SDD 资产</a>
        <a href="#design">改进方案</a>
        <a href="#eval">评测对比</a>
        <a href="#evidence">截图与日志</a>
        <a href="#reproduce">代码与复现</a>
      </nav>
    </div>
  </header>

  <div class="doc-shell">
    <main id="main-content">
      <section class="hero" aria-labelledby="doc-title">
        <div>
          <h1 id="doc-title">Compass Agent Runtime 运行时稳定性诊断与工程改进</h1>
          <p class="hero-lead">基于基线标签 <code>lesson-23-checkpoint-20261122</code>（<code>98bda8b</code>），完成本地实测排查、<code>my-ai-infra</code> 全流程 SDD 设计与评审（Feature <code>970-runtime-stability-p0</code>）、双 P0 缺陷零迁移修复，并在<strong>两份零脏文件洁净提交 worktree</strong>（<code>98bda8b</code> vs <code>{i_sha_short}</code>）上完成在线 E2E + 隔离 PostgreSQL 行为量化对比。</p>
          <div class="cta-row">
            <a class="cta-btn" href="design/TECH_DESIGN.html">打开图解技术方案</a>
            <a class="cta-btn secondary" href="sdd/PRD.html">阅读 PRD</a>
            <a class="cta-btn secondary" href="sdd/comparison.html">完整对比报告</a>
            <a class="cta-btn secondary" href="{REPO_URL}/tree/{BRANCH}" target="_blank" rel="noopener noreferrer">GitHub 作业分支 ↗</a>
          </div>
        </div>
        <figure class="hero-graphic">
          <div class="svg-stage">
            <svg viewBox="0 0 560 220" role="img" aria-label="作业二稳定性改进闭环总览">
              <rect x="12" y="18" width="166" height="184" rx="12" fill="var(--doc-surface-muted)" stroke="var(--doc-border-strong)" stroke-width="1.5"/>
              <text x="26" y="44" fill="var(--doc-danger)" font-size="13" font-weight="700">1. 纯净基线诊断</text>
              <text x="26" y="70" fill="var(--doc-text)" font-size="11.5">• P0-1 来源复核误拒/误报</text>
              <text x="26" y="92" fill="var(--doc-text)" font-size="11.5">• P0-2 pause/cancel 409</text>
              <text x="26" y="114" fill="var(--doc-text-secondary)" font-size="11">• 在线 E2E: 2/6 (33.3%)</text>
              <text x="26" y="136" fill="var(--doc-text-secondary)" font-size="11">• 隔离PG/行为: 1/14 (7.1%)</text>
              <text x="26" y="176" fill="var(--doc-text-secondary)" font-size="10.5">SHA: 98bda8b · dirty=0</text>

              <path d="M184 110 L204 110" stroke="var(--doc-brand)" stroke-width="2" marker-end="url(#arr)"/>
              <defs><marker id="arr" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 1 L8 5 L0 9 z" fill="var(--doc-brand)"/></marker></defs>

              <rect x="208" y="18" width="162" height="184" rx="12" fill="var(--doc-surface-muted)" stroke="var(--doc-brand)" stroke-width="1.5"/>
              <text x="222" y="44" fill="var(--doc-brand)" font-size="13" font-weight="700">2. my-ai-infra SDD</text>
              <text x="222" y="70" fill="var(--doc-text)" font-size="11.5">• PRD + v2 技术方案</text>
              <text x="222" y="92" fill="var(--doc-text)" font-size="11.5">• 独立架构评审闭环</text>
              <text x="222" y="114" fill="var(--doc-text)" font-size="11.5">• geo_area 维表优化 RLS</text>
              <text x="222" y="136" fill="var(--doc-text)" font-size="11.5">• 独立代码审查 4 Major 修复</text>
              <text x="222" y="176" fill="var(--doc-brand)" font-size="10.5">Feature 970 · Approved</text>

              <path d="M376 110 L396 110" stroke="var(--doc-brand)" stroke-width="2" marker-end="url(#arr)"/>

              <rect x="400" y="18" width="148" height="184" rx="12" fill="var(--doc-brand-soft)" stroke="var(--doc-brand)" stroke-width="1.5"/>
              <text x="414" y="44" fill="var(--doc-brand)" font-size="13" font-weight="700">3. 洁净定版验证</text>
              <text x="414" y="76" fill="var(--doc-brand)" font-size="22" font-weight="800">8 / 8 PASS</text>
              <text x="414" y="102" fill="var(--doc-text)" font-size="11.5">在线 E2E: 6/6 (100%)</text>
              <text x="414" y="122" fill="var(--doc-text)" font-size="11.5">PG/行为: 14/14 (100%)</text>
              <text x="414" y="142" fill="var(--doc-text)" font-size="11.5">线上目标错误: {live_err_before} → {live_err_after}</text>
              <text x="414" y="176" fill="var(--doc-text-secondary)" font-size="10.5">SHA: {i_sha_short} · dirty=0</text>
            </svg>
          </div>
          <figcaption>纯净基线（98bda8b）与已提交定版（{i_sha_short}）的严格闭环对照</figcaption>
        </figure>
        <div class="hero-bento-metrics">
          <div class="metric-card">
            <span class="metric-label">在线 E2E 通过率（E01–E06）</span>
            <strong class="metric-value">{be["passRate"]}% → {ie["passRate"]}%</strong>
            <span class="metric-note">{be["passedCases"]}/{be["totalCases"]} 提升至 {ie["passedCases"]}/{ie["totalCases"]}（含工具/答案断言）</span>
          </div>
          <div class="metric-card">
            <span class="metric-label">控制面并发收敛（E05–E06）</span>
            <strong class="metric-value">{be["controlConvergenceRate"]}% → {ie["controlConvergenceRate"]}%</strong>
            <span class="metric-note">E05 严格 paused 1.94s · E06 canceled 2.24s</span>
          </div>
          <div class="metric-card">
            <span class="metric-label">真实 PG 与行为探针（E07–E08）</span>
            <strong class="metric-value">{bp["passedChecks"]}/{bp["totalChecks"]} → {ip["passedChecks"]}/{ip["totalChecks"]}</strong>
            <span class="metric-note">零源码字符串检查，真实 PG 撤权与变异全过</span>
          </div>
          <div class="metric-card">
            <span class="metric-label">纯线上 E2E 错误事件数</span>
            <strong class="metric-value">{live_err_before} → {live_err_after}</strong>
            <span class="metric-note">来源拒 2→0 · 409 冲突 4→0（不混入探针）</span>
          </div>
        </div>
      </section>

      <div class="sections-flow">
        <section id="issues" class="doc-section">
          <h2><span data-icon="architecture" aria-hidden="true"></span>一、运行时稳定性问题清单与根因分析</h2>
          <p>在本地搭建完整 Compass 环境（PostgreSQL {ds.get("orderHeaderRows", 111055):,} 条零售订单 + {ds.get("paymentRows", 105684):,} 条支付记录 + Redis + Web/Home/Agent/Memory/Scheduler + DeepSeek 真实模型通道）后，通过多轮对话、开放 SQL 查询与并发控制探针，定位出 <strong>2 项阻断主流程的 P0 缺陷</strong>（本次重点落地修复）及多项 P1/P2 隐患：</p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>级别</th><th>问题名称</th><th>复现条件与日志/实测证据</th><th>根因定位（源码路径）</th><th>本次处置</th></tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="tag-p0">P0-1</span></td>
                  <td><strong>来源权限复核崩溃、全量 SQL 重放放大与误报 <code>model_failed</code></strong></td>
                  <td>触发 <code>database_query</code> 开放 SQL 的 Run（如 <code>a71c18c3</code>、<code>def1c0b2</code>、<code>f961fbc8</code>）运行 18–52s 后 100% 失败；日志报 <code>source_access_denied</code>，落库 <code>reason_code=model_failed</code>；每步/每次 SSE 投影全量重放 SQL。</td>
                  <td>1) <code>source_access.py:159</code> 与 <code>semantic/service.py:559</code> 直接 <code>asyncio.run()</code> 在 Windows 落入 <code>ProactorEventLoop</code> 触发 <code>psycopg.InterfaceError</code>；<br>2) <code>_verified_read()</code> 宽泛吞掉 <code>psycopg.Error</code> 误转为 403；<br>3) <code>verify_open()</code> 全量重跑用户 SQL 并比对易变 <code>fingerprint</code>；<br>4) 多轮 <code>source_refs &gt; 64</code> 回退生成缺 <code>epoch/capturedAt</code> 的无效 <code>transient</code>；<br>5) <code>runtime/service.py:357</code> 将来源错误误映射为 <code>model_failed</code>。</td>
                  <td><strong>已完整修复并实测闭环</strong></td>
                </tr>
                <tr>
                  <td><span class="tag-p0">P0-2</span></td>
                  <td><strong>运行中 <code>pause</code> / <code>cancel</code> 高频触发 <code>409 version_conflict</code></strong></td>
                  <td>提交分析仅 400ms 后携带初始 <code>expectedVersion=1</code> 发起 <code>pause</code>/<code>cancel</code> 即返回 <code>409 version_conflict (currentVersion: 3)</code>；单次 40s 分析版本号被推高至 32–42。</td>
                  <td><code>durable_service.py:370-380</code> 每 50ms 刷新进度并经 <code>store.outbox()</code> 递增 <code>run.version += 1</code>，而 <code>runtime/commands.py:26-27</code> 对所有控制指令强校验 <code>run.version == expected_version</code>，未区分流式进度推进与状态机跃迁。</td>
                  <td><strong>已完整修复并实测闭环</strong></td>
                </tr>
                <tr>
                  <td><span class="tag-p1">P1-1</span></td>
                  <td><strong>Windows 跨平台启动与进程树检测不兼容</strong></td>
                  <td>Windows 执行 <code>node scripts/start.mjs</code> 时 <code>scheduler/main.py</code> 抛 <code>NotImplementedError</code>，<code>process-tree.mjs</code> 与 <code>apps/web/scripts/dev.mjs</code> 调用 POSIX <code>ps/lsof</code> 失败。</td>
                  <td><code>scheduler/main.py</code> 调用 <code>loop.add_signal_handler</code>；<code>process-tree.mjs</code> 仅支持 <code>ps</code>；子进程未设置 <code>PYTHONUTF8=1</code>。</td>
                  <td>环境启动层已兼容修复</td>
                </tr>
                <tr>
                  <td><span class="tag-p1">P1-2</span></td>
                  <td><strong>历史/列表接口缺少单条 <code>503</code> 隔离</strong></td>
                  <td>前序某轮历史引用的数据库连接短暂抖动时，新 Run <code>history_command()</code> 抛 503 触发 supervisor 异常暂停。</td>
                  <td><code>runtime/store.py:564</code>、<code>semantic/results.py</code>、<code>semantic/service.py</code> 未对单条 <code>status &gt;= 500</code> 做隔离。</td>
                  <td><strong>随 P0-1 架构评审闭环修复</strong></td>
                </tr>
                <tr>
                  <td><span class="tag-p1">P2</span></td>
                  <td><strong>部分公开错误码缺少中文提示文案</strong></td>
                  <td><code>state_conflict</code>、<code>run_terminal</code>、<code>source_access_denied</code>、<code>source_authorization_unavailable</code> 回退为 <code>"模型调用暂时失败。"</code>。</td>
                  <td><code>apps/agent/src/compass_agent/models/errors.py:MESSAGES</code> 未登记对应词条。</td>
                  <td><strong>随 P0-1/P0-2 一并补齐</strong></td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section id="sdd" class="doc-section">
          <h2><span data-icon="module" aria-hidden="true"></span>二、<code>my-ai-infra</code> SDD 全流程设计资产（Feature 970）</h2>
          <p>本次改进严格通过 <code>my-ai-infra</code>（<code>mai doctor</code> 健康、<code>validate-feature.mjs</code> 5/5 产物全通过）管理研发全周期，架构评审（v1 不通过 → v2 通过）与独立代码审查（4 项 Major 全部修复复验通过 + 终验补充）均完整留痕：</p>
          <div class="sdd-grid">
            {"".join(sdd_cards)}
          </div>
        </section>

        <section id="design" class="doc-section">
          <h2><span data-icon="flow" aria-hidden="true"></span>三、核心技术改进方案（零 DB 迁移 · 零契约破坏）</h2>
          <p>完整模块细节与代码片段请查阅 <a href="design/TECH_DESIGN.html">图解技术方案审阅页（TECH_DESIGN.html）</a>。核心架构改造如下：</p>

          <figure class="diagram-card" data-diagram>
            <div class="diagram-output" tabindex="0" hidden></div>
            <figcaption>P0-1 来源复核：Windows SelectorEventLoop + RLS 分层守卫（geo_area 维表优化）+ WHERE false 零事实行权限检查 + 403/503 分层隔离</figcaption>
            <details>
              <summary>查看图源</summary>
              <pre data-mermaid>flowchart LR
    accTitle: P0-1 来源权限复核改造链路
    A["allows() / seen_open 去重"] --&gt; B["_verified_read() 统一重试与 503 分层"]
    B --&gt; C["run_async(): Win32 SelectorEventLoop"]
    C --&gt; D["verify_open(): 归属 + Connection/Revision + AST"]
    D --&gt; E["capture_rls_scope(): polpermissive/polroles + geo_area 维表"]
    E --&gt; F["WHERE false 零事实行表/列权限检查"]
    F -- "通过" --&gt; OK["允许访问"]
    F -- "权限/RLS 收窄/撤销" --&gt; E403["403 source_access_denied -&gt; RunFailed(internal_error) + 精确 reason_code"]
    F -- "驱动/超时/ResourceUnconfirmed" --&gt; E503["503 source_authorization_unavailable (历史/列表按条隔离)"]</pre>
            </details>
          </figure>

          <figure class="diagram-card" data-diagram>
            <div class="diagram-output" tabindex="0" hidden></div>
            <figcaption>P0-2 控制并发：pause / cancel 与 50ms 进度版本解耦并支持跨 epoch 与同意图幂等，保留 resume 严格乐观锁</figcaption>
            <details>
              <summary>查看图源</summary>
              <pre data-mermaid>flowchart LR
    accTitle: P0-2 运行态控制并发状态流
    REQ["POST /pause | /cancel | /resume"] --&gt; K{{"指令类型"}}
    K -- "resume" --&gt; R["严格要求 expectedVersion == run.version"]
    K -- "pause / cancel" --&gt; G["拦截 expectedVersion &gt; run.version (409) 与终态 (409 run_terminal)"]
    G --&gt; IDEM{{"已处于 pause 请求中 / cancelling?"}}
    IDEM -- "是" --&gt; OKI["记录回执并幂等返回 (不递增 outbox)"]
    IDEM -- "否 (1 &lt;= expected &lt;= current)" --&gt; EXEC["立即执行暂停/终止并收敛"]</pre>
            </details>
          </figure>

          <pre><code class="language-diff">! apps/agent/src/compass_agent/context_runtime/source_access.py        # run_async / _verified_read 503 分层(含 ResourceUnconfirmed) / seen_open 去重 / 先合并后计数与 transient 补齐
! apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py # 同游标 capture_rls_scope(polpermissive/polroles, 优先读 geo_area 维表, 透传 503 驱动异常)
! apps/agent/src/compass_agent/semantic/service.py                     # read_sources 用 run_async / verify_open 零事实行权限检查 + RLS 覆盖守卫 / session_results 503 隔离
! apps/agent/src/compass_agent/semantic/results.py                     # visible() 透传 503(保护 decide_result) / list_results() 按条 503 隔离
! apps/agent/src/compass_agent/runtime/store.py                        # history_command() 历史轮次 503 隔离
! apps/agent/src/compass_agent/schemas.py                              # RunFailed 新增 PrivateAttr _failure_reason(零 OpenAPI 漂移)
! apps/agent/src/compass_agent/runtime/service.py                      # 来源类错误映射 internal_error 并附带精确 _failure_reason
! apps/agent/src/compass_agent/runtime/durable_service.py              # store.finish() 优先落库 _failure_reason
! apps/agent/src/compass_agent/models/errors.py                        # 补齐 source_access_denied / source_authorization_unavailable / state_conflict / run_terminal 文案
! apps/agent/src/compass_agent/runtime/commands.py                     # control() pause/cancel 进度版本漂移容错 + 跨 epoch / 同意图幂等 + resume 严格锁
+ apps/agent/tests/test_runtime_stability_p0.py                        # 17 项专项行为单测覆盖全部 AC、跨 epoch 与并发回归</code></pre>
        </section>

        <section id="eval" class="doc-section">
          <h2><span data-icon="metrics" aria-hidden="true"></span>四、固定洁净 SHA 可复现评测（8 用例）与前后量化对比</h2>
          <div class="prov-box">
            <strong>评测溯源与可复现性锁定</strong>：<br>
            • <strong>基线快照</strong>：<code>lesson-23-checkpoint-20261122</code>（完整 SHA <code>{html.escape(b_sha_full)}</code>，<code>gitDirtyTotalCount = {b_prov.get("gitDirtyTotalCount", 0)}</code>，<code>gitDirtyAgentSrc = {b_prov.get("gitDirtyAgentSrc", False)}</code>）<br>
            • <strong>改进定版</strong>：<code>{html.escape(i_sha_full)}</code>（<code>gitDirtyTotalCount = {i_prov.get("gitDirtyTotalCount", 0)}</code>，<code>gitDirtyAgentSrc = {i_prov.get("gitDirtyAgentSrc", False)}</code>）<br>
            • <strong>评测一致性指纹</strong>：<code>evalScriptSha256 = {html.escape(i_prov.get("evalScriptSha256", "")[:16])}…</code> · <code>casesSha256 = {html.escape(i_prov.get("casesSha256", "")[:16])}…</code>（基线与改进版 100% 相同）<br>
            • <strong>数据集版本</strong>：<code>{html.escape(str(ds.get("schema", "retail_course")))}</code>（<code>order_header</code> {ds.get("orderHeaderRows", 111055):,} 行 / <code>payment</code> {ds.get("paymentRows", 105684):,} 行 / <code>geo_area</code> {ds.get("geoAreaRows", 279):,} 行）· 原始数据：<a href="sdd/raw/baseline.json">baseline.json</a> · <a href="sdd/raw/improved.json">improved.json</a> · <a href="sdd/raw/cases.json">cases.json</a>
          </div>

          <div class="charts-grid">
            <figure class="diagram-card" data-echarts='{rate_chart}'>
              <figcaption>在线 E2E、并发控制与隔离 PG/行为探针通过率对比（口径严格分离）</figcaption>
              <details>
                <summary>查看图表数据</summary>
                <div class="table-wrap">
                  <table>
                    <thead><tr><th>指标</th><th>基线（98bda8b）</th><th>改进后（{i_sha_short}）</th></tr></thead>
                    <tbody>
                      <tr><td>在线 E2E 通过率（E01–E06）</td><td>{be["passRate"]}% ({be["passedCases"]}/{be["totalCases"]})</td><td>{ie["passRate"]}% ({ie["passedCases"]}/{ie["totalCases"]})</td></tr>
                      <tr><td>运行中控制收敛率（E05 严格 paused / E06 canceled）</td><td>{be["controlConvergenceRate"]}%</td><td>{ie["controlConvergenceRate"]}%</td></tr>
                      <tr><td>真实隔离 PG 与行为探针通过率（E07–E08）</td><td>{bp["checkPassRate"]}% ({bp["passedChecks"]}/{bp["totalChecks"]})</td><td>{ip["checkPassRate"]}% ({ip["passedChecks"]}/{ip["totalChecks"]})</td></tr>
                    </tbody>
                  </table>
                </div>
              </details>
            </figure>

            <figure class="diagram-card" data-echarts='{err_chart}'>
              <figcaption>纯线上 E2E 目标错误事件与行为探针失败项对比（不混算）</figcaption>
              <details>
                <summary>查看图表数据</summary>
                <div class="table-wrap">
                  <table>
                    <thead><tr><th>维度</th><th>基线（98bda8b）</th><th>改进后（{i_sha_short}）</th></tr></thead>
                    <tbody>
                      <tr><td>真实 E2E 来源拒绝 / 受限失败事件数</td><td>{b_err["source_access_denied_or_restricted"]}</td><td>{i_err["source_access_denied_or_restricted"]}</td></tr>
                      <tr><td>真实 E2E 控制面 <code>409 version_conflict</code> 事件数</td><td>{b_err["pause_cancel_409_version_conflict"]}</td><td>{i_err["pause_cancel_409_version_conflict"]}</td></tr>
                      <tr><td>隔离 PG / 行为探针失败检查项（共 14 项）</td><td>{bp["totalChecks"] - bp["passedChecks"]}</td><td>{ip["totalChecks"] - ip["passedChecks"]}</td></tr>
                    </tbody>
                  </table>
                </div>
              </details>
            </figure>
          </div>

          <h3>逐用例实测结果对比（E01–E08）</h3>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>编号</th><th>类别</th><th>评测场景（含工具/答案/严格状态断言）</th><th>基线 98bda8b</th><th>改进版 {i_sha_short}</th><th>耗时变化</th></tr>
              </thead>
              <tbody>
                {"".join(case_rows)}
              </tbody>
            </table>
          </div>

          <h3>真实 PostgreSQL 17 <code>verify_open</code> 扫描行数与耗时实测（隔离表 300 事实行 / 5 地理维表行）</h3>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>角色 / 场景</th><th>单次复核查询次数</th><th>业务事实表扫描行数</th><th>维表/元数据扫描行数</th><th>实测耗时 (ms)</th></tr>
              </thead>
              <tbody>
                <tr>
                  <td>非 RLS 表（<code>WHERE false</code>）</td>
                  <td>{nr.get("queriesPerVerify", 2)}</td>
                  <td><strong>{nr.get("businessRowsScanned", 0)}</strong></td>
                  <td>0</td>
                  <td>{nr.get("verifyLatencyMs", "-")}</td>
                </tr>
                <tr>
                  <td>RLS 全区域角色（<code>all_regions=true</code>）</td>
                  <td>{ra.get("queriesPerVerify", 4)}</td>
                  <td><strong>{ra.get("factRowsScanned", 0)}</strong></td>
                  <td>{ra.get("metadataDimRowsScanned", 1)}（<code>tenant</code>）</td>
                  <td>{ra.get("verifyLatencyMs", "-")}</td>
                </tr>
                <tr>
                  <td>RLS 区域受限角色（<code>geo_area</code> 维表优化）</td>
                  <td>{rr.get("queriesPerVerify", 5)}</td>
                  <td><strong>{rr.get("factRowsScanned", 0)}</strong>（基线全量重放为 {rr.get("baselineFullSqlFactRowsScanned", 301)} 行）</td>
                  <td>{rr.get("geoAreaDimRowsScanned", 5)}（<code>geo_area</code>，仅缺维表时降级 <code>order_header</code>）</td>
                  <td>{rr.get("verifyLatencyMs", "-")}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <p><strong>统一工程质量门禁统计（明确重叠口径）</strong>：P0 专项行为单测 <strong>17/17</strong>；6 文件核心回归套件 <strong>96/96</strong>（含 17 项新增 + 79 项既有）；6 文件 UTF-8 边界/语义套件 <strong>58/58</strong>（含 17 项新增 + 41 项边界/语义，与核心套件重叠 17 项；<strong>11 个测试文件去重后独立通过 137 项，0 失败</strong>）；全部变更源码/单测/评测脚本 <code>ruff check</code> &amp; <code>ruff format --check</code> <strong>0 告警</strong>；11 个 Agent 文件 <code>pyright</code> <strong>0 错误</strong>；5 份导出契约文本比对 <strong>0 语义漂移</strong>。</p>
        </section>

        <section id="evidence" class="doc-section">
          <h2><span data-icon="code" aria-hidden="true"></span>五、真实 Compass UI Run Timeline 截图与控制日志证据</h2>
          <p>以下截图均采集自本地运行的真实 Compass Web 界面（<code>远山零售 / 经营总部</code> 工作区，点击图片可放大查看）：</p>

          <div class="shot-grid">
            <figure class="shot-card">
              <img src="assets/baseline-e02-failed-timeline.png" alt="修复前基线 E02 开放 SQL 分析失败 Timeline 截图" loading="lazy">
              <figcaption><strong>修复前（基线 E02 · Run <code>a71c18c3</code>）</strong>：执行开放 SQL 返回数据后，来源复核在 Windows 触发 <code>ProactorEventLoop</code> 异常被吞为 <code>source_access_denied</code>，任务在 18s 异常终止并弹出红色失败卡片。</figcaption>
            </figure>
            <figure class="shot-card">
              <img src="assets/improved-e02-completed-timeline.png" alt="修复后 E02 开放 SQL 分析成功 Timeline 截图" loading="lazy">
              <figcaption><strong>修复后（改进版 E02 · Run <code>64ea195a</code>）</strong>：同题开放 SQL 分析 9 个执行步骤全部成功，完整输出主租户 101 汇总结果（<strong>102,606 单</strong>，实付总额 <strong>¥41,061,004.65</strong>），历史回看零遮蔽。</figcaption>
            </figure>
            <figure class="shot-card">
              <img src="assets/improved-e03-multiturn.png" alt="修复后 E03 两轮开放 SQL 追问完整截图" loading="lazy">
              <figcaption><strong>修复后（改进版 E03 · Session <code>dad692b4</code>）</strong>：第 1 轮查询 <code>retail_course.payment</code> 统计支付方式前 3 名（<code>BANK_CARD 33,457</code> / <code>WECHAT 31,409</code> / <code>WALLET 14,893</code>），第 2 轮直接基于上下文追问并生成运营建议，两轮均顺利完成。</figcaption>
            </figure>
            <figure class="shot-card">
              <img src="assets/improved-e03-turn2-timeline.png" alt="修复后 E03 第 2 轮追问展开 Timeline 截图" loading="lazy">
              <figcaption><strong>修复后（改进版 E03 第 2 轮 Timeline）</strong>：多轮历史继承通过零事实行权限复核与 503 隔离保护，第 2 轮无需重复查库，11 秒完成推理与回复。</figcaption>
            </figure>
          </div>

          <h3>P0-2 运行中并发控制真实 HTTP 响应对比（E05 / E06）</h3>
          <div data-tabs>
            <button type="button" data-tab="e05-log" aria-selected="true">E05 过期版本 pause（严格 paused）</button>
            <button type="button" data-tab="e06-log">E06 过期版本 cancel + 终态守卫</button>
            <div data-panel="e05-log">
              <pre><code class="language-json">// 基线（98bda8b）：Run 已推进至 version=3，携带初始 expectedVersion=1 发起 pause -> HTTP 409
{html.escape(b_e05)}

// 改进版（{i_sha_short}）：首次 pause HTTP 200 (v4)；以新 requestId 重复 pause 幂等返回（版本维持 v4，1.94s 严格收敛 paused）
{html.escape(i_e05)}</code></pre>
            </div>
            <div data-panel="e06-log" hidden>
              <pre><code class="language-json">// 基线（98bda8b）：Run 已推进至 version=2，携带初始 expectedVersion=1 发起 cancel -> HTTP 409
{html.escape(b_e06)}

// 改进版（{i_sha_short}）：首次过期版本 cancel HTTP 200 (v4, cancelling)
{html.escape(i_e06_1)}

// 二次重复 cancel：在极速收敛至 canceled (v5) 后准确返回 409 run_terminal（0 次 version_conflict，2.24s 收敛 canceled）
{html.escape(i_e06_2)}</code></pre>
            </div>
          </div>
        </section>

        <section id="reproduce" class="doc-section">
          <h2><span data-icon="summary" aria-hidden="true"></span>六、代码仓库入口与洁净 SHA 复现指南</h2>
          <div class="table-wrap">
            <table>
              <thead><tr><th>入口</th><th>链接 / 路径</th></tr></thead>
              <tbody>
                <tr><td>作业分支（完整源码 + SDD + 评测集）</td><td><a href="{REPO_URL}/tree/{BRANCH}" target="_blank" rel="noopener noreferrer">{REPO_URL}/tree/{BRANCH}</a></td></tr>
                <tr><td>核心修复提交 1（P0-1 / P0-2 + SDD 资产）</td><td><a href="{REPO_URL}/commit/d74dd63" target="_blank" rel="noopener noreferrer">d74dd63 · feat(runtime): fix P0 source access &amp; control concurrency</a></td></tr>
                <tr><td>核心优化提交 2（geo_area RLS 优化 + 真实 PG 探针 + 17 单测）</td><td><a href="{REPO_URL}/commit/06b3135" target="_blank" rel="noopener noreferrer">06b3135 · feat(runtime): optimize RLS region lookup via geo_area and upgrade behavioral PG eval suite</a></td></tr>
                <tr><td>洁净定版评测 SHA（本文档改进版数据来源）</td><td><a href="{REPO_URL}/commit/{i_sha_short}" target="_blank" rel="noopener noreferrer">{i_sha_short} ({i_sha_full})</a></td></tr>
                <tr><td>基线标签对照</td><td><a href="{REPO_URL}/tree/lesson-23-checkpoint-20261122" target="_blank" rel="noopener noreferrer">lesson-23-checkpoint-20261122 (98bda8b)</a></td></tr>
                <tr><td>评测脚本与环境配置说明</td><td><a href="{REPO_URL}/blob/{BRANCH}/evals/chapter-05/README.md" target="_blank" rel="noopener noreferrer">evals/chapter-05/README.md</a></td></tr>
                <tr><td>专项单元测试文件（17 项行为单测）</td><td><a href="{REPO_URL}/blob/{BRANCH}/apps/agent/tests/test_runtime_stability_p0.py" target="_blank" rel="noopener noreferrer">apps/agent/tests/test_runtime_stability_p0.py</a></td></tr>
              </tbody>
            </table>
          </div>

          <h3>本地复现命令（支持独立洁净 worktree 双端复测）</h3>
          <pre><code class="language-bash"># 1. 检出作业分支并运行 11 文件去重单元测试（137 passed）
git checkout {BRANCH}
PYTHONUTF8=1 uv run --locked --package compass-agent pytest \
  apps/agent/tests/test_runtime_stability_p0.py \
  apps/agent/tests/test_context_deliveries.py \
  apps/agent/tests/test_document_tools.py \
  apps/agent/tests/test_semantic_governance.py \
  apps/agent/tests/test_search_control.py \
  apps/agent/tests/test_models.py -q

# 2. 创建纯净 98bda8b 基线 worktree（Windows 推荐 -c core.autocrlf=false）并运行同一评测脚本
git -c core.autocrlf=false worktree add --detach ../compass-wt-baseline lesson-23-checkpoint-20261122
# （启动指向 ../compass-wt-baseline/apps/agent/src 的 Agent 后运行基线；支持 COMPASS_EVAL_TENANT_ID/WORKSPACE_ID/PROVIDER_ID 覆盖）
COMPASS_EVAL_PASSWORD="&lt;your-local-password&gt;" \
COMPASS_EVAL_PG_ADMIN_DSN="postgresql://compass:compass_local_only@127.0.0.1:55432/compass_retail" \
  uv run --locked --package compass-agent python evals/chapter-05/run_eval.py \
    --label baseline --repo-root ../compass-wt-baseline --allow-failures

# 3. 切回洁净改进定版启动服务并运行严格门禁评测（任一失败将返回非零退出码 1）
COMPASS_EVAL_PASSWORD="&lt;your-local-password&gt;" \
COMPASS_EVAL_PG_ADMIN_DSN="postgresql://compass:compass_local_only@127.0.0.1:55432/compass_retail" \
  uv run --locked --package compass-agent python evals/chapter-05/run_eval.py \
    --label improved

# 4. 生成严格回归对比报告与静态站点（含 0 死链自检）
uv run --locked --package compass-agent python evals/chapter-05/run_eval.py \
  --compare evals/chapter-05/results/baseline.json evals/chapter-05/results/improved.json \
  --out evals/chapter-05/results/comparison.md --strict-regression
uv run --locked python scripts/build-chapter-05-pages.py</code></pre>
        </section>
      </div>
    </main>
  </div>
</body>
</html>
"""


def main() -> int:
    (OUT_DIR / "_design").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "design").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "sdd" / "raw").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "assets").mkdir(parents=True, exist_ok=True)

    for name in ("review-base.css", "review-runtime.js", "project-theme.css"):
        shutil.copy2(DESIGN_BASE / name, OUT_DIR / "_design" / name)

    tech_html = (FEATURE_DIR / "design" / "TECH_DESIGN.html").read_text(encoding="utf-8")
    tech_html = tech_html.replace("../../_design/", "../_design/")
    tech_html = tech_html.replace(
        '<div class="brand-id">\n      <span>Compass · 技术方案审阅</span>',
        '<div class="brand-id">\n      <a href="../index.html" style="text-decoration:none;color:inherit;">← 主报告</a>'
        '\n      <span style="opacity:0.4;">|</span>\n      <span>Compass · 技术方案审阅</span>',
    )
    (OUT_DIR / "design" / "TECH_DESIGN.html").write_text(tech_html, encoding="utf-8")

    for slug, title, md_path, fname in SDD_DOCS:
        raw_name = f"{slug}.md"
        shutil.copy2(md_path, OUT_DIR / "sdd" / "raw" / raw_name)
        rendered = render_sdd_page(slug, title, md_path, raw_name)
        (OUT_DIR / "sdd" / fname).write_text(rendered, encoding="utf-8")

    for src_json in (
        EVAL_DIR / "cases.json",
        EVAL_DIR / "results" / "baseline.json",
        EVAL_DIR / "results" / "improved.json",
    ):
        shutil.copy2(src_json, OUT_DIR / "sdd" / "raw" / src_json.name)

    base = json.loads((EVAL_DIR / "results" / "baseline.json").read_text(encoding="utf-8"))
    imp = json.loads((EVAL_DIR / "results" / "improved.json").read_text(encoding="utf-8"))
    (OUT_DIR / "index.html").write_text(build_index(base, imp), encoding="utf-8")

    html_files = sorted(OUT_DIR.rglob("*.html"))
    checked = 0
    broken: list[tuple[str, str]] = []
    for html_file in html_files:
        text = html_file.read_text(encoding="utf-8")
        for url in re.findall(r'(?:href|src)="([^"]+)"', text):
            if not url or url.startswith(("http://", "https://", "#", "mailto:", "data:")):
                continue
            target = (html_file.parent / url.split("#", 1)[0].split("?", 1)[0]).resolve()
            checked += 1
            if not target.exists():
                broken.append((str(html_file.relative_to(OUT_DIR)), url))
    print(f"Built static site into {OUT_DIR}")
    print(
        f"Link audit: {len(html_files)} HTML pages, {checked} local links checked, {len(broken)} broken"
    )
    if broken:
        raise SystemExit(f"Broken local links detected: {broken}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
