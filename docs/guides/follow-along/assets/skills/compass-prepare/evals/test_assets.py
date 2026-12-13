"""Read-only document selection, with a disposable Git history."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from assets import MissingDesign, collect
from workspace import URL, fetch_lfs


class AssetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="compass assets ")
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(self.repo),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgSign=false",
                "-c",
                f"core.hooksPath={os.devnull}",
                *args,
            ],
            text=True,
        ).strip()

    def feature(self, name, *paths):
        folder = self.repo / "mai-specs" / name
        for path in ("BRIEF.md", *paths):
            dest = folder / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(path, encoding="utf-8")
        return folder

    def snapshot(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_separate_layers_and_fixed_revision(self):
        folder = self.feature(
            "993-lesson-11-llm-runtime",
            "spec/PRD.md",
            "spec/visuals/chat sample.png",
            "design/TECH_DESIGN.md",
            "design/TECH_DESIGN.v2.md",
            "design/TECH_DESIGN.v2.html",
            "design/TECH_DESIGN.html",
            "design/TECH_DESIGN.v3.html",
            "design/CODE_DESIGN.md",
            "review/design_review.md",
            "test/TEST_PLAN.md",
            "test/FAILURE_MATRIX.md",
            "IMPLEMENTATION.md",
            "review/sdd_retrospective.html",
            "review/code_review.md",
            "test/TEST_REPORT.md",
            "design/TOOL_DIAGNOSIS_REPORT.md",
            "spec/retail-gold.sql",
            "spec/visuals/.env",
            "spec/materials/api-key.md",
            "spec/materials/sample.py",
            "spec/visuals/.hidden/token.md",
        )
        (folder / "spec/visuals/link.png").symlink_to("../../IMPLEMENTATION.md")
        sha = self.snapshot()
        self.git("tag", "pinned", sha)
        prd = folder / "spec/PRD.md"
        prd.write_text("new draft")
        current = self.snapshot()
        prd.write_text("work in progress")
        feature, files = collect(self.repo, "pinned", 11, "spec")
        self.assertEqual(feature, "mai-specs/993-lesson-11-llm-runtime")
        self.assertEqual(
            set(files),
            {
                "BRIEF.md",
                "spec/PRD.md",
                "spec/visuals/chat sample.png",
                "spec/materials/sample.py",
                "spec/retail-gold.sql",
            },
        )
        self.assertEqual(files["spec/PRD.md"], b"spec/PRD.md")
        self.assertEqual(
            set(collect(self.repo, sha, 11, "design")[1]),
            {
                "design/TECH_DESIGN.v2.md",
                "design/TECH_DESIGN.v2.html",
                "design/CODE_DESIGN.md",
                "design/TECH_DESIGN.md",
                "design/TECH_DESIGN.html",
                "design/TECH_DESIGN.v3.html",
                "design/TOOL_DIAGNOSIS_REPORT.md",
            },
        )
        self.assertEqual(
            set(collect(self.repo, sha, 11, "review")[1]),
            {
                "IMPLEMENTATION.md",
                "review/sdd_retrospective.html",
                "review/code_review.md",
                "test/TEST_REPORT.md",
                "review/design_review.md",
                "test/TEST_PLAN.md",
                "test/FAILURE_MATRIX.md",
            },
        )
        self.assertEqual(self.git("rev-parse", "HEAD"), current)
        self.assertEqual(prd.read_text(), "work in progress")

    def test_l13_extracts_all_criteria_and_stops_at_design(self):
        folder = self.feature("991-lesson-13-retry", "design/TECH_DESIGN.md")
        design = folder / "design/TECH_DESIGN.md"
        text = (
            "## 需求依据与验收\n范围\n"
            + "".join(f"| AC-991-{n:02} | 场景 | 结果 |\n" for n in range(1, 18))
            + "## 1. 方案概述\n设计细节\nAC-991-18：拒绝非法访问\nAC-991-19：断线清理\n"
        )
        design.write_text(text, encoding="utf-8")
        _, files = collect(self.repo, self.snapshot(), 13, "spec")
        self.assertEqual(set(files), {"BRIEF.md", "REQUIREMENTS.md"})
        excerpt = files["REQUIREMENTS.md"].decode()
        self.assertNotIn("设计细节", excerpt)
        self.assertIn("断线清理", excerpt)
        self.assertEqual(
            re.findall(r"AC-991-\d+", excerpt), [f"AC-991-{n:02}" for n in range(1, 20)]
        )
        design.write_text(text.replace("AC-991-06", ""), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "AC-991-06"):
            collect(self.repo, self.snapshot(), 13, "spec")

    def test_l23_prototype_in_design_tree(self):
        self.feature(
            "789-lesson-23-search",
            "spec/PRD.md",
            "spec/materials/book.md",
            "design/CHAT_PROTOTYPE.html",
            "design/TECH_DESIGN.md",
            "design/VECTOR_SEARCH.md",
            "dev/IMPLEMENTATION.md",
            "test/ACCEPTANCE.md",
        )
        sha = self.snapshot()
        self.assertEqual(
            set(collect(self.repo, sha, 23, "spec")[1]),
            {
                "BRIEF.md",
                "spec/PRD.md",
                "spec/materials/book.md",
                "design/CHAT_PROTOTYPE.html",
            },
        )
        self.assertEqual(
            set(collect(self.repo, sha, 23, "design")[1]),
            {"design/TECH_DESIGN.md", "design/VECTOR_SEARCH.md"},
        )
        self.assertEqual(
            set(collect(self.repo, sha, 23, "review")[1]),
            {
                "dev/IMPLEMENTATION.md",
                "test/ACCEPTANCE.md",
            },
        )

    def test_l24_design_keeps_the_full_reader_but_not_later_stages(self):
        expected = {
            "design/TECH_DESIGN.md",
            "design/TECH_DESIGN.html",
            "design/document/guide.md",
            "design/document/edition.json",
            "design/document/compass-context-selection-compression.png",
            "design/TEST_REPORT.md",
            "design/document/build.mjs",
            "design/document/review/guide.md",
        }
        folder = self.feature(
            "972-lesson-24-context-selection-compression",
            *expected,
            "spec/PRD.md",
            "IMPLEMENTATION.md",
            "design/IMPLEMENTATION.md",
            "design/CODE_REVIEW.md",
            "design/document/token.png",
            "review/design_review.md",
            "review/code_review.md",
            "review/sdd_retrospective.html",
        )
        sha = self.snapshot()
        self.assertEqual(set(collect(self.repo, sha, 24, "design")[1]), expected)
        self.assertEqual(
            set(collect(self.repo, sha, 24, "spec")[1]), {"spec/PRD.md", "BRIEF.md"}
        )
        for content in ("", "version https://git-lfs.github.com/spec/v1"):
            (folder / "design/TECH_DESIGN.md").write_text(content)
            with self.assertRaises(MissingDesign):
                collect(self.repo, self.snapshot(), 24, "design")

    def test_lfs_annex_needs_verified_local_content(self):
        folder = self.feature("900-lesson-14-abc", "spec/PRD.md", "context/demo.png")
        payload = b"lesson material"
        oid = hashlib.sha256(payload).hexdigest()
        pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(payload)}\n"
        (folder / "context/demo.png").write_text(pointer)
        sha = self.snapshot()
        cache = self.repo / ".git/lfs/objects" / oid[:2] / oid[2:4] / oid
        for corrupt in (None, b"x" * len(payload)):
            if corrupt:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(corrupt)
            with self.assertRaisesRegex(ValueError, "LFS"):
                collect(self.repo, sha, 14, "spec")

        def fill(repo, revision, scope):
            self.assertEqual(
                (repo, revision, scope),
                (self.repo, sha, "mai-specs/900-lesson-14-abc/context/**"),
            )
            cache.write_bytes(payload)

        with self.assertRaisesRegex(ValueError, sha):
            collect(self.repo, sha, 14, "spec", fetch=lambda *args: None)
        self.assertEqual(
            collect(self.repo, sha, 14, "spec", fetch=fill)[1]["context/demo.png"],
            payload,
        )
        self.assertEqual(
            collect(self.repo, sha, 14, "spec")[1]["context/demo.png"], payload
        )

    def test_lfs_fetch_only_from_course_origin_at_selected_revision(self):
        scope = "mai-specs/900-lesson-14-abc/context/**"
        revision = "1" * 40
        with patch("workspace.git", return_value="other") as run:
            with self.assertRaisesRegex(ValueError, "origin"):
                fetch_lfs(self.repo, revision, scope)
            run.assert_called_once_with(self.repo, "remote", "get-url", "origin")
        with patch("workspace.git", return_value=URL) as run:
            fetch_lfs(self.repo, revision, scope)
            run.assert_called_with(
                self.repo,
                "lfs",
                "fetch",
                f"--include={scope}",
                "--exclude=",
                "origin",
                revision,
            )

    def test_missing_ambiguous_or_unsafe_inputs(self):
        folder = self.feature("993-lesson-11-model", "design/TECH_DESIGN.md")
        (folder / "spec").mkdir()
        (folder / "spec/PRD.md").symlink_to("../BRIEF.md")
        self.feature("800-lesson-24-first", "spec/PRD.md")
        self.feature("801-lesson-24-second", "spec/PRD.md")
        sha = self.snapshot()
        for lesson, part, issue in [
            (10, "spec", "课号"),
            (11, "all", "spec"),
            (11, "review", "review"),
            (11, "spec", "PRD"),
            (11, "design", "TECH_DESIGN.v2"),
            (23, "spec", "0 个"),
            (24, "spec", "2 个"),
        ]:
            with (
                self.subTest(lesson=lesson, part=part),
                self.assertRaisesRegex(ValueError, issue),
            ):
                collect(self.repo, sha, lesson, part)
        with self.assertRaisesRegex(ValueError, "Git"):
            collect(self.repo, "unknown", 11, "spec")


if __name__ == "__main__":
    unittest.main()
