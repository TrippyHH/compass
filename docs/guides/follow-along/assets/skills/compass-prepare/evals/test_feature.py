"""Run in disposable Git workspaces. Optional integration uses a real my-create-feature."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

import test_lesson as fixture

TOOL = fixture.CLI.with_name("feature.py")
INFRA = os.environ.get("COMPASS_TEST_CREATE_FEATURE")


class FeatureTests(unittest.TestCase):
    setUp = fixture.LessonTests.setUp
    git = fixture.LessonTests.git
    commit = fixture.LessonTests.commit
    cli = fixture.LessonTests.cli

    def feature(self, n):
        fixture.LessonTests.feature(self, n)
        source = self.ref / f"mai-specs/900-lesson-{n}-fixture"
        for path in (
            "context/_INDEX.md",
            "context/notes/raw.md",
            "spec/visuals/mock.png",
            "spec/prototype/ui/data.json",
            "spec/data/example.sql",
            "spec/page.html",
            "design/document/intent/edition.json",
            "design/document/reader.css",
            "design/document/tools/render.mjs",
            "design/document/examples/图.jpg",
            "review/design_review.md",
            "test/TEST_PLAN.md",
            "learning-materials/PRD.md",
        ):
            fixture.put(source / path, path)
        if n == 11:
            fixture.put(source / "design/TECH_DESIGN.md", "older design")
        # The real allocator requires unique IDs across all lessons.
        if n == 11:
            old = self.ref / "mai-specs/900-lesson-11-fixture"
            old.rename(old.with_name("901-lesson-11-fixture"))

    def open_feature(self, n, route, *extra, ok=True):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(TOOL),
                "--root",
                str(self.root),
                "--lesson",
                str(n),
                "--route",
                route,
                *extra,
            ],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return json.loads(result.stdout if ok else result.stderr)

    def test_existing_manual_feature_and_conflicts(self):
        self.cli("prepare", 24)
        self.cli("verify", 24)
        folder = self.single / "mai-specs/501-my-lesson-24"
        fixture.put(folder / "BRIEF.md", "personal")
        index = fixture.put(folder / "context/_INDEX.md", "personal index\n")
        draft = fixture.put(folder / "spec/PRD.md", "personal changes")
        context = fixture.put(folder / "context/PRD.md", "other version")
        self.open_feature(24, "prd", "--feature", folder.name, ok=False)
        self.assertEqual(context.read_text(), "other version")
        self.assertEqual(index.read_text(), "personal index\n")
        context.unlink()
        result = self.open_feature(24, "prd", "--feature", folder.name)
        self.assertEqual(result["preserved"], ["spec/PRD.md"])
        self.assertEqual(draft.read_text(), "personal changes")
        self.assertFalse(context.exists())
        self.assertFalse((folder / "design").exists())
        self.assertFalse(self.open_feature(24, "prd")["added"])
        self.assertEqual(index.read_text().count("](../spec/PRD.md)"), 1)
        self.open_feature(24, "design", "--feature", "../other", ok=False)
        self.open_feature(24, "design", "--feature", "900-lesson-24-fixture", ok=False)

    def test_invalid_or_untrusted_destinations_do_not_write(self):
        self.cli("prepare", 24)
        self.assertIn("验证", self.open_feature(24, "prd", ok=False)["error"])
        self.cli("verify", 24)
        self.assertIn(
            "my-create-feature", self.open_feature(24, "prd", ok=False)["error"]
        )
        folder = self.single / "mai-specs/502-manual"
        fixture.put(folder / "BRIEF.md", "personal")
        fixture.put(folder / "context/_INDEX.md", "index")
        (folder / "spec").symlink_to(self.root)
        self.open_feature(24, "prd", "--feature", folder.name, ok=False)
        self.assertFalse((self.root / "PRD.md").exists())
        self.assertFalse((folder / "context/PRD.md").exists())
        self.assertFalse((self.single / "mai-specs/ROADMAP.md").exists())

    @unittest.skipUnless(
        INFRA, "set COMPASS_TEST_CREATE_FEATURE to a my-create-feature Skill"
    )
    def test_two_modes_both_routes_and_reruns_with_real_initializer(self):
        for n, project in [(11, self.mine), (24, self.single)]:
            state = self.cli("prepare", n)
            shutil.copytree(Path(INFRA), project / ".agents/skills/my-create-feature")
            inherited = fixture.put(
                project / state["feature"] / "spec/PRD.md", "inherited"
            )
            code = fixture.put(project / "apps/local.py", "keep me")
            self.cli("verify", n)
            folders = set()
            for route in ("prd", "design"):
                with self.subTest(n=n, route=route):
                    first = self.open_feature(n, route)
                    self.assertTrue(first["created"])
                    folder = Path(first["feature"])
                    folders.add(folder)
                    validation = subprocess.run(
                        [
                            "node",
                            ".agents/skills/my-create-feature/scripts/validate-feature.mjs",
                            "--feature",
                            str(folder),
                            "--artifact",
                            route,
                        ],
                        cwd=project,
                        env=self.env,
                        text=True,
                        capture_output=True,
                        timeout=20,
                    )
                    self.assertEqual(
                        validation.returncode, 0, validation.stdout or validation.stderr
                    )
                    self.assertTrue(json.loads(validation.stdout)["valid"])
                    self.assertEqual(
                        (folder / "spec/PRD.md").read_text(), f"requirements {n}"
                    )
                    self.assertEqual(
                        list(folder.rglob("PRD.md")), [folder / "spec/PRD.md"]
                    )
                    self.assertFalse(list((folder / "context").glob("TECH_DESIGN*.md")))
                    self.assertIn("> brief", (folder / "BRIEF.md").read_text())
                    self.assertIn(
                        "> context/_INDEX.md",
                        (folder / "context/_INDEX.md").read_text(),
                    )
                    for path in (
                        "context/notes/raw.md",
                        "spec/visuals/mock.png",
                        "spec/prototype/ui/data.json",
                        "spec/data/example.sql",
                        "spec/page.html",
                    ):
                        self.assertEqual((folder / path).read_text(), path)
                    self.assertFalse((folder / "test").exists())
                    self.assertFalse((folder / "learning-materials").exists())
                    self.assertIn("spec/PRD.md", (folder / "BRIEF.md").read_text())
                    index = (folder / "context/_INDEX.md").read_text()
                    self.assertIn(state["source"][:12], index)
                    if route == "prd":
                        self.assertFalse((folder / "design").exists())
                        self.assertNotIn("TECH_DESIGN", index)
                    else:
                        self.assertIn("../design/TECH_DESIGN.md", index)
                        for path in (
                            "design/document/intent/edition.json",
                            "design/document/reader.css",
                            "design/document/tools/render.mjs",
                            "design/document/examples/图.jpg",
                        ):
                            self.assertEqual((folder / path).read_text(), path)
                        if n == 11:
                            self.assertEqual(
                                (folder / "design/TECH_DESIGN.v1.md").read_text(),
                                "older design",
                            )
                        self.assertEqual(
                            (folder / "design/TECH_DESIGN.md").read_text(),
                            f"design {n}",
                        )
                        fixture.put(folder / "design/TECH_DESIGN.md", "edited")
                    self.assertFalse((folder / "IMPLEMENTATION.md").exists())
                    self.assertFalse((folder / "review").exists())
                    fixture.put(folder / "spec/PRD.md", "edited")
                    again = self.open_feature(n, route)
                    self.assertFalse(again["created"])
                    self.assertFalse(again["added"])
                    self.assertFalse(again["updated"])
                    for relative in (
                        ["spec/PRD.md", "design/TECH_DESIGN.md"]
                        if route == "design"
                        else ["spec/PRD.md"]
                    ):
                        self.assertEqual((folder / relative).read_text(), "edited")
                    self.assertEqual(
                        self.git(project, "rev-parse", "HEAD"), state["start"]
                    )
                    self.assertEqual(inherited.read_text(), "inherited")
                    self.assertEqual(code.read_text(), "keep me")
                    self.assertEqual(
                        (project / "mai-specs/ROADMAP.md")
                        .read_text()
                        .count(folder.name),
                        1,
                    )
            self.assertEqual(len(folders), 2)
            self.assertFalse(self.open_feature(n, "prd")["added"])

    def manual_feature(self, route="prd", n=24):
        project = self.mine if n == 11 else self.single
        folder = project / f"mai-specs/502-practice-l{n}-{route}"
        fixture.put(folder / "BRIEF.md", "# 502 personal\n")
        fixture.put(folder / "context/_INDEX.md", "input notes\n")
        return folder

    def test_partial_old_snapshot_and_personal_notes(self):
        state = self.cli("prepare", 24)
        self.cli("verify", 24)
        snapshot = self.single / state["context"]
        absent = [
            "context/notes/raw.md",
            "spec/visuals/mock.png",
            "design/document/reader.css",
        ]
        for path in absent:
            (snapshot / path).unlink()
        preview = self.cli("status", 24, "--route", "design")
        self.assertEqual(set(preview["missing_files"]), set(absent))
        self.assertIn("design/document/intent/edition.json", preview["files"])
        self.assertFalse(any((snapshot / path).exists() for path in absent))
        folder = self.manual_feature("design")
        edited = fixture.put(folder / "spec/page.html", "personal")
        fixture.put(self.ref / state["feature"] / "context/notes/raw.md", "newer main")
        self.commit(self.ref, "different-input")
        result = self.open_feature(24, "design")
        self.assertIn("spec/page.html", result["preserved"])
        self.assertEqual(edited.read_text(), "personal")
        for path in absent:
            self.assertEqual((folder / path).read_text(), path)
        self.assertTrue((folder / "BRIEF.md").read_text().startswith("# 502 personal"))
        self.assertTrue(
            (folder / "context/_INDEX.md").read_text().startswith("input notes")
        )
        self.assertFalse(self.open_feature(24, "design")["added"])

    def test_old_bound_duplicate_migrated_only_when_unchanged_and_untracked(self):
        state = self.cli("prepare", 24)
        self.cli("verify", 24)
        folder = self.manual_feature("design")
        binding = {k: state[k] for k in ("source", "project", "lesson")}
        binding.update(name=folder.name, route="design")
        fixture.put(
            self.single / "course-context/L24/feature-design.json", json.dumps(binding)
        )
        old = fixture.put(folder / "context/PRD.md", "requirements 24")
        old_design = fixture.put(folder / "context/TECH_DESIGN.md", "changed")
        personal = fixture.put(folder / "spec/PRD.md", "my changes")
        index = fixture.put(
            folder / "context/_INDEX.md",
            "personal notes\n"
            f"| [PRD.md](./PRD.md) | md | Compass L24 · {state['source'][:12]} | 课程需求原件 | 2026-12-13 | — |\n"
            "- [课程参考 · TECH_DESIGN.md](TECH_DESIGN.md)\n",
        )
        self.open_feature(24, "design", ok=False)
        self.assertTrue(old.exists())
        self.assertEqual(old_design.read_text(), "changed")
        old_design.write_text("design 24")
        original = index.read_text()
        annotated = original.replace(" | — |", " | 我补的备注 |")
        index.write_text(annotated)
        self.open_feature(24, "design", ok=False)
        self.assertEqual(index.read_text(), annotated)
        self.assertTrue(old.exists())
        self.assertTrue(old_design.exists())
        index.write_text(original)
        self.git(self.single, "add", str(old))
        self.open_feature(24, "design", ok=False)
        self.assertTrue(old.exists())
        self.git(self.single, "restore", "--staged", str(old))
        result = self.open_feature(24, "design")
        self.assertEqual(
            set(result["deduplicated"]), {"context/PRD.md", "context/TECH_DESIGN.md"}
        )
        self.assertFalse(old.exists())
        self.assertFalse(old_design.exists())
        self.assertIn("personal notes", index.read_text())
        self.assertNotIn("](./PRD.md)", index.read_text())
        self.assertEqual(personal.read_text(), "my changes")
        self.assertFalse(self.open_feature(24, "design")["updated"])
        # An interrupted migration left one duplicate and two cleanup markers.
        old.write_text("requirements 24")
        cleaned = index.read_text()
        index.write_text(
            cleaned
            + "".join(
                f"<!-- compass-retire L24 {state['source']} design {doc} -->\n"
                for doc in ("PRD.md", "TECH_DESIGN.md")
            )
        )
        self.assertEqual(
            self.open_feature(24, "design")["deduplicated"], ["context/PRD.md"]
        )
        self.assertEqual(index.read_text(), cleaned)
        self.assertEqual(personal.read_text(), "my changes")

    def test_manual_target_bound_to_other_lesson_cannot_be_reused(self):
        state = self.cli("prepare", 24)
        self.cli("verify", 24)
        folder = self.single / "mai-specs/502-manual"
        fixture.put(folder / "BRIEF.md", "personal")
        fixture.put(folder / "context/_INDEX.md", "index")
        fixture.put(
            self.single / "course-context/L23/feature-prd.json",
            json.dumps(
                dict(lesson=23, name=folder.name, route="prd", source=state["source"])
            ),
        )
        result = self.open_feature(24, "prd", "--feature", folder.name, ok=False)
        self.assertIn("L23", result["error"])
        self.assertFalse((folder / "spec").exists())

    def test_special_l13_and_l23_materials_on_both_routes(self):
        self.feature(13)
        self.feature(23)
        source = self.ref / "mai-specs/900-lesson-13-fixture"
        (source / "spec/PRD.md").unlink()
        fixture.put(
            source / "design/TECH_DESIGN.md",
            "## 需求依据与验收\n"
            + "".join(f"AC-991-{i:02}\n" for i in range(1, 20))
            + "## 技术方案\n设计正文\n",
        )
        fixture.put(
            self.ref / "mai-specs/900-lesson-23-fixture/design/CHAT_PROTOTYPE.html",
            "prototype",
        )
        self.commit(self.ref, "later-main")
        self.cli("prepare", 11)
        fixture.put(self.mine / "apps/my_code.py", "progress")
        self.commit(self.mine, "student-progress")
        for n in (13, 23):
            self.cli("prepare", n, "--mode", "continuous")
            self.cli("verify", n, "--mode", "continuous", "--test", fixture.API)
            for route in ("prd", "design"):
                folder = (
                    self.mine
                    / f"mai-specs/{500 + 2*n + int(route=='prd')}-practice-l{n}-{route}"
                )
                fixture.put(folder / "BRIEF.md", "personal")
                fixture.put(folder / "context/_INDEX.md", "index")
                self.open_feature(n, route)
                self.assertEqual(list(folder.rglob("PRD.md")), [folder / "spec/PRD.md"])
                self.assertTrue((folder / "spec/data/example.sql").exists())
                self.assertEqual((folder / "design").exists(), route == "design")
                if n == 13:
                    prd = (folder / "spec/PRD.md").read_text()
                    self.assertIn("AC-991-19", prd)
                    self.assertNotIn("设计正文", prd)
                    self.assertFalse(list(folder.rglob("REQUIREMENTS.md")))
                else:
                    stage = "spec" if route == "prd" else "design"
                    self.assertEqual(
                        list(folder.rglob("CHAT_PROTOTYPE.html")),
                        [folder / stage / "CHAT_PROTOTYPE.html"],
                    )

    def test_custom_layout_preserves_nested_paths_and_detects_collisions(self):
        self.cli("prepare", 24)
        self.cli("verify", 24)
        folder = self.manual_feature("design")
        layout = self.single / "mai-specs/FEATURE_LAYOUT.json"

        def configure(prd):
            fixture.put(
                layout,
                json.dumps(
                    {
                        "artifacts": [
                            {"id": "prd", "path": prd},
                            {"id": "design", "path": "plan/main.md"},
                        ]
                    }
                ),
            )

        configure("plan/main.md")
        self.open_feature(24, "design", ok=False)
        self.assertFalse((folder / "plan").exists())
        configure("product/requirements.md")
        self.open_feature(24, "design")
        self.assertEqual((folder / "plan/main.md").read_text(), "design 24")
        self.assertEqual(
            (folder / "product/requirements.md").read_text(), "requirements 24"
        )
        self.assertTrue((folder / "product/prototype/ui/data.json").is_file())
        self.assertTrue((folder / "plan/document/tools/render.mjs").is_file())
        self.assertIn(
            "../product/requirements.md", (folder / "context/_INDEX.md").read_text()
        )
        configure("other/PRD.md")
        self.assertIn("契约", self.open_feature(24, "design", ok=False)["error"])
        self.assertFalse((folder / "other").exists())

    def test_no_feature_created_when_design_is_missing(self):
        (self.ref / "mai-specs/901-lesson-11-fixture/design/TECH_DESIGN.v2.md").unlink()
        self.commit(self.ref, "without-v2")
        self.cli("prepare", 11)
        self.cli("verify", 11)
        self.assertIn(
            "TECH_DESIGN.v2.md", self.open_feature(11, "design", ok=False)["error"]
        )
        self.assertFalse((self.mine / "mai-specs/ROADMAP.md").exists())
        folder = self.manual_feature("prd", 11)
        self.open_feature(11, "prd")
        self.assertTrue((folder / "spec/visuals/mock.png").is_file())
        self.assertFalse((folder / "design").exists())
