"""Exercise the public CLI in disposable repositories. No network or real uv."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "lesson.py"
API = "apps/agent/tests/test_api.py"
DISPATCH = "apps/agent/tests/test_tool_dispatcher.py"
PREVIOUS = "compass/L23-complete"
TARGET = "compass/L24-complete"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class LessonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="compass lesson ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ref = self.root / "compass-ref"
        self.mine = self.root / "compass-mine"
        self.single = self.root / "compass-l24"
        self.log = self.root / "uv.log"
        self.env = {
            "PATH": str(self.root / "bin") + os.pathsep + os.environ["PATH"],
            "HOME": str(self.root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "file",
            "UV_OFFLINE": "1",
            "UV_LOG": str(self.log),
        }
        put(
            self.root / "bin/uv",
            """#!/bin/sh
echo "$PWD $*" >> "$UV_LOG"
case "$UV_RESULT" in
  failed) echo '1 failed in 0.01s'; exit 1 ;;
  skipped) echo '1 skipped in 0.01s'; exit 0 ;;
  *) echo '1 passed in 0.01s' ;;
esac
""",
        ).chmod(0o755)
        self.ref.mkdir()
        self.git(self.ref, "init", "-q", "-b", "main")
        put(self.ref / API, "def test_api(): pass\n")
        put(self.ref / "mai-specs/README.md", "fixture")
        self.start = self.commit(self.ref, "v0.0.1")
        self.feature(11)
        put(self.ref / DISPATCH, "def test_dispatch(): pass\n")
        self.previous = self.commit(self.ref, PREVIOUS)
        self.feature(24)
        put(self.ref / "docs/guides/lessons/lesson-24.md", f"{PREVIOUS}\n{TARGET}")
        put(self.ref / "apps/answer.py", "# teacher solution")
        self.source = self.commit(self.ref, TARGET)

    def feature(self, lesson):
        folder = self.ref / f"mai-specs/900-lesson-{lesson}-fixture"
        put(folder / "BRIEF.md", "brief")
        put(folder / "spec/PRD.md", f"requirements {lesson}")
        design = "TECH_DESIGN.v2.md" if lesson == 11 else "TECH_DESIGN.md"
        put(folder / "design" / design, f"design {lesson}")
        put(folder / "IMPLEMENTATION.md", f"review {lesson}")

    def git(self, repo, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                *args,
            ],
            env=self.env,
            text=True,
        ).strip()

    def commit(self, repo, tag):
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", tag)
        self.git(repo, "tag", tag)
        return self.git(repo, "rev-parse", "HEAD")

    def cli(self, action, lesson, *extra, ok=True, result="passed"):
        args = [
            sys.executable,
            "-B",
            str(CLI),
            action,
            "--root",
            str(self.root),
            "--lesson",
            str(lesson),
        ]
        if action != "inspect" and "--auto" not in extra:
            args.extend(["--mode", "continuous" if lesson == 11 else "selective"])
        if action == "prepare":
            args.append("--offline")
        proc = subprocess.run(
            [*args, *(arg for arg in extra if arg != "--auto")],
            check=False,
            cwd=self.root,
            env=dict(self.env, UV_RESULT=result),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode == 0, ok, (args, proc.stdout, proc.stderr))
        self.assertNotIn("Traceback", proc.stderr)
        data = json.loads(proc.stdout or proc.stderr)
        if not ok:
            self.assertTrue(data["error"])
        return data

    def context(self, lesson):
        project = self.mine if lesson == 11 else self.single
        return project / f"course-context/L{lesson}"

    def state(self, lesson):
        return json.loads((self.context(lesson) / "preparation.json").read_text())["state"]

    def test_continuous_prepares_both_references_without_a_personal_feature(self):
        self.assertIsNone(self.cli("inspect", 11)["suggested"])
        state = self.cli("prepare", 11, "--auto")
        self.assertEqual(state["mode"], "continuous")
        self.assertTrue(state["design_available"])
        self.assertNotIn("design/TECH_DESIGN.v2.md", state["files"])
        self.assertFalse((self.mine / state["feature"]).exists())
        self.assertEqual(self.git(self.mine, "rev-parse", "HEAD"), self.start)
        self.assertFalse(self.git(self.mine, "remote"))
        self.assertFalse((self.mine / DISPATCH).exists())
        self.assertEqual(self.cli("inspect", 11)["suggested"], "compass-mine")
        self.assertEqual(self.state(11), "pending")
        context = self.context(11) / self.source[:12]
        self.assertEqual((context / "spec/PRD.md").read_text(), "requirements 11")
        for stage in ("design", "review"):
            self.cli(stage, 11, ok=False)
        self.assertEqual((context / "design/TECH_DESIGN.v2.md").read_text(), "design 11")
        self.assertFalse((context / "IMPLEMENTATION.md").exists())
        self.assertFalse(self.log.exists())
        self.cli("verify", 11)
        self.assertEqual(self.state(11), "ready")
        self.assertIn(API, self.log.read_text())
        status = self.cli("status", 11)
        self.assertEqual(status["layer"], "spec")
        self.assertIn("spec/PRD.md", status["files"])
        self.cli("design", 11)
        self.assertEqual((context / "design/TECH_DESIGN.v2.md").read_text(), "design 11")
        self.assertFalse((context / "IMPLEMENTATION.md").exists())
        self.cli("review", 11)
        self.assertEqual((context / "IMPLEMENTATION.md").read_text(), "review 11")

    def test_prompt_handoff_pins_source_and_rechecks_baseline(self):
        self.cli("prepare", 24)
        record = self.context(24) / "preparation.json"
        record.unlink()
        note = put(
            self.context(24) / "准备记录.md",
            f"main: {self.source}\nbranch: practice/l24\nstart: {self.previous}\n",
        )
        put(self.ref / "note.txt", "new main")
        self.commit(self.ref, "later")
        self.assertEqual(self.cli("prepare", 24)["source"], self.source)
        self.assertEqual(self.state(24), "pending")
        self.cli("design", 24, ok=False)
        self.cli("verify", 24)
        self.assertTrue(note.exists())
        self.assertEqual(self.state(24), "ready")

    def test_prompt_handoff_keeps_ambiguous_or_wrong_branch_notes(self):
        self.cli("prepare", 11)
        record = self.context(11) / "preparation.json"
        record.unlink()
        for body in ["旧版说明", f"main: {self.source}\nbranch: other\nstart: {self.start}"]:
            note = put(self.context(11) / "准备记录.md", body)
            self.cli("prepare", 11, ok=False)
            self.assertEqual(note.read_text(), body)
            self.assertFalse(record.exists())

    def test_catalog_controls_independent_starts(self):
        sys.path.insert(0, str(CLI.parent))
        from workspace import lesson_tag

        for n, tag in [
            (11, "v0.0.1"),
            (12, "compass/L11-complete"),
            (15, "compass/L14-complete-r2"),
            (19, "compass/L18-complete"),
            (21, "compass/L20-complete-r2"),
            (23, "compass/L22-complete"),
            (25, TARGET),
            (24, PREVIOUS),
            (33, "lesson-32-checkpoint-20261209-r2"),
            (36, "lesson-35-checkpoint-20261213"),
        ]:
            self.assertEqual(lesson_tag(self.ref, "main", n), tag)
        for n in (10, 999):
            with self.assertRaises(ValueError):
                lesson_tag(self.ref, "main", n)
        self.cli("prepare", 24, "--ref-tag", TARGET, ok=False)
        self.cli("prepare", 24, "--base-tag", TARGET, ok=False)
        self.assertFalse(self.single.exists())

    def test_l24_pins_main_without_completion_tag(self):
        self.git(self.ref, "tag", "-d", TARGET)
        put(self.ref / "mai-specs/900-lesson-24-fixture/spec/PRD.md", "main spec")
        main = self.commit(self.ref, "fixed-main")
        first = self.cli("prepare", 24)
        self.assertEqual(first["source"], main)
        self.assertEqual(first["start"], self.previous)
        self.assertFalse((self.single / "apps/answer.py").exists())
        put(self.ref / "mai-specs/900-lesson-24-fixture/spec/PRD.md", "later")
        self.commit(self.ref, "moved-main")
        self.assertEqual(self.cli("prepare", 24)["source"], main)

    def test_selective_keeps_personal_progress_and_reuses_lesson_branch(self):
        self.cli("prepare", 11)
        notes = put(self.mine / "work.md", "in progress")
        put(self.ref / "mai-specs/900-lesson-24-fixture/spec/PRD.md", "newer draft")
        self.commit(self.ref, "newer-main")
        first = self.cli("prepare", 24)
        self.assertEqual(first["code_action"], "checkpoint")
        self.assertEqual(first["branch"], "practice/l24")
        self.assertFalse(self.git(self.single, "remote"))
        self.assertEqual(first["label"], "main")
        self.assertEqual(first["source"], self.git(self.ref, "rev-parse", "main"))
        self.assertEqual(first["base_tag"], PREVIOUS)
        self.assertEqual(self.git(self.single, "rev-parse", "HEAD"), self.previous)
        self.assertFalse((self.single / "apps/answer.py").exists())
        self.assertEqual(self.git(self.mine, "rev-parse", "HEAD"), self.start)
        self.assertEqual(notes.read_text(), "in progress")
        self.assertEqual(self.state(24), "pending")
        self.cli("verify", 24)
        self.assertEqual(self.state(24), "ready")
        self.assertIn(DISPATCH, self.log.read_text())
        self.assertIn(str(self.single), self.log.read_text())
        put(self.single / "apps/own.py", "# learner")
        own = self.commit(self.single, "my-work")
        draft = put(self.single / "draft.md", "local changes")
        reopened = self.cli("prepare", 24)
        self.assertTrue(reopened["needs_verify"])
        self.cli("review", 24, ok=False)
        self.assertEqual(self.git(self.single, "rev-parse", "HEAD"), own)
        self.assertEqual(draft.read_text(), "local changes")
        self.cli("verify", 24)
        self.assertFalse(self.cli("status", 24)["needs_verify"])
        self.assertEqual(self.git(self.ref, "status", "--porcelain"), "")

    def test_mind_alias_uses_personal_test_and_keeps_original_reference(self):
        project = self.root / "compass-mind"
        self.cli("prepare", 11, "--project", project.name)
        self.assertEqual(self.cli("inspect", 11)["suggested"], project.name)
        put(self.ref / "mai-specs/900-lesson-11-fixture/spec/PRD.md", "newer draft")
        self.commit(self.ref, "newer-main")
        self.assertEqual(self.cli("prepare", 11)["source"], self.source)
        self.assertFalse(self.mine.exists())
        custom = "tests/test_my_api.py"
        put(project / custom, "def test_local(): pass\n")
        self.cli("verify", 11, "--test", custom)
        self.assertIn(custom, self.log.read_text())
        self.assertEqual(self.cli("status", 11)["state"], "ready")

    def test_next_lesson_only_imports_references_and_stays_on_personal_head(self):
        self.cli("prepare", 11)
        self.feature(12)
        self.commit(self.ref, "more-requirements")
        self.assertIsNone(self.cli("inspect", 12)["suggested"])
        put(self.mine / "apps/learner.py", "# my own L11")
        own = self.commit(self.mine, "my/L11-done")
        self.assertEqual(self.cli("inspect", 12)["suggested"], self.mine.name)
        state = self.cli("prepare", 12, "--mode", "continuous")
        self.assertEqual(state["start"], own)
        self.assertIsNone(state["base_tag"])
        self.assertFalse((self.mine / "apps/answer.py").exists())
        self.assertTrue((self.mine / state["context"] / "spec/PRD.md").exists())
        self.assertTrue((self.mine / state["context"] / "design/TECH_DESIGN.md").is_file())
        self.assertFalse((self.mine / state["feature"]).exists())
        self.assertEqual(self.git(self.mine, "status", "--porcelain"), "")
        self.assertFalse(self.git(self.mine, "remote"))

    def test_untagged_work_survives_automatic_continuation(self):
        self.assertEqual(self.cli("prepare", 11)["code_action"], "scaffold")
        self.feature(12)
        self.commit(self.ref, "next")
        self.git(self.mine, "switch", "-qc", "my-feature")
        put(self.mine / API, "staged")
        self.git(self.mine, "add", API)
        put(self.mine / API, "unstaged")
        notes = put(self.mine / "mai-specs/README.md", "personal")
        draft = put(self.mine / "apps/draft.py", "draft")

        def snapshot():
            return [
                self.git(self.mine, *args)
                for args in [
                    ("branch", "--show-current"),
                    ("rev-parse", "HEAD"),
                    ("diff", "--cached"),
                    ("diff",),
                    ("status", "--porcelain"),
                    ("tag",),
                    ("remote", "-v"),
                ]
            ]

        before = snapshot()
        self.assertEqual(self.cli("inspect", 12)["suggested"], self.mine.name)
        for _ in range(2):
            state = self.cli("prepare", 12, "--auto")
            self.assertEqual(state["code_action"], "reuse")
            self.assertEqual(snapshot(), before)
            self.assertEqual(notes.read_text(), "personal")
            self.assertEqual(draft.read_text(), "draft")
            prd = self.mine / state["context"] / "spec/PRD.md"
            self.assertFalse(prd.is_symlink())
            self.assertEqual(prd.read_text(), "requirements 12")
        self.assertFalse((self.root / "compass-l12").exists())

    def test_progress_without_receipt_and_ambiguous_paths(self):
        self.cli("prepare", 11)
        put(self.mine / "apps/local.py", "own")
        self.commit(self.mine, "personal-progress")
        self.assertEqual(self.cli("inspect", 24)["suggested"], self.mine.name)
        self.cli("prepare", 24)
        self.assertIsNone(self.cli("inspect", 24)["suggested"])
        self.cli("prepare", 24, "--auto", ok=False)

    def test_both_routes_pin_the_correct_project_for_the_same_lesson(self):
        self.cli("prepare", 11)
        put(self.mine / "apps/own.py", "my implementation")
        personal = self.commit(self.mine, "personal")
        put(
            self.ref / "mai-specs/900-lesson-24-fixture/spec/PRD.md",
            "main requirements",
        )
        main = self.commit(self.ref, "main-update")
        self.cli("prepare", 24, "--mode", "continuous")
        self.cli("prepare", 24)
        self.cli("status", 24, "--auto", "--route", "prd", ok=False)
        for project, start, source, test, expected in [
            (self.mine, personal, main, API, "main requirements"),
            (self.single, self.previous, main, DISPATCH, "main requirements"),
        ]:
            args = ("--auto", "--project", project.name)
            self.cli("verify", 24, *args, "--test", test)
            self.assertEqual(self.cli("verify", 24, *args)["baseline"]["test"], test)
            for route in ("prd", "design", "prd"):
                state = self.cli("status", 24, *args, "--route", route)
                self.assertEqual((state["start"], state["source"]), (start, source))
                self.assertEqual(state["directory"], str(project))
                folder = project / state["context"]
                self.assertEqual((folder / state["requirements"]).read_text(), expected)
                self.assertFalse((folder / "IMPLEMENTATION.md").exists())
                if route == "prd":
                    self.assertEqual(state["files"], ["BRIEF.md", "spec/PRD.md"])
                    self.assertNotIn("design_entry", state)
                else:
                    self.assertTrue((folder / state["design_entry"]).is_file())
                    result = self.cli("design", 24, *args)
                    self.assertIn(state["design_entry"], result["files"])
                    self.assertTrue((folder / state["design_entry"]).is_file())
            self.assertEqual(self.git(project, "rev-parse", "HEAD"), start)
            self.assertFalse(self.git(project, "status", "--porcelain"))
        self.git(self.mine, "switch", "-qc", "other")
        self.cli(
            "status",
            24,
            "--auto",
            "--project",
            self.mine.name,
            "--route",
            "prd",
            ok=False,
        )

    def test_rerun_backfills_design_at_pinned_version_and_preserves_progress(self):
        state = self.cli("prepare", 24, "--auto")
        self.assertEqual(state["mode"], "selective")
        context = self.single / state["context"]
        design = context / "design/TECH_DESIGN.md"
        self.assertEqual(design.read_text(), "design 24")
        self.assertFalse((self.single / state["feature"]).exists())
        self.assertFalse((context / "IMPLEMENTATION.md").exists())
        self.cli("verify", 24)
        # Previous versions prepared the PRD only. Keep that receipt and add notes.
        design.unlink()
        notes = put(self.single / "mai-specs/001-practice/design/TECH_DESIGN.md", "own")
        put(self.ref / state["feature"] / "design/TECH_DESIGN.md", "newer main")
        self.commit(self.ref, "different-design")
        reopened = self.cli("prepare", 24, "--auto")
        self.assertEqual(reopened["source"], state["source"])
        self.assertTrue(reopened["design_available"])
        self.assertEqual(reopened["state"], "ready")
        self.assertEqual(design.read_text(), "design 24")
        self.assertEqual(notes.read_text(), "own")
        self.assertFalse((context / "IMPLEMENTATION.md").exists())

    def test_missing_design_allows_independent_prd_without_disclosing_a_draft(self):
        (self.ref / "mai-specs/900-lesson-11-fixture/design/TECH_DESIGN.v2.md").unlink()
        self.commit(self.ref, "no-design")
        state = self.cli("prepare", 11, "--auto")
        self.assertFalse(state["design_available"])
        self.assertIn("PRD", state["notice"])
        self.cli("verify", 11)
        prd = self.cli("status", 11, "--route", "prd")
        self.assertEqual(prd["files"], ["BRIEF.md", "spec/PRD.md"])
        self.assertNotIn("design_entry", prd)
        missing = self.cli("status", 11, "--route", "design")
        self.assertFalse(missing["design_available"])
        self.assertNotIn("design_entry", missing)
        self.cli("design", 11, ok=False)

    def test_conflicting_design_preserves_local_files_and_defers_other_writes(self):
        state = self.cli("prepare", 24)
        folder = self.single / state["context"]
        prd = folder / "spec/PRD.md"
        prd.unlink()
        design = put(folder / "design/TECH_DESIGN.md", "my draft")
        self.cli("prepare", 24, ok=False)
        self.assertFalse(prd.exists())
        self.assertEqual(design.read_text(), "my draft")

    def test_missing_review_keeps_pinned_source(self):
        (self.ref / "mai-specs/900-lesson-11-fixture/IMPLEMENTATION.md").unlink()
        source = self.commit(self.ref, "without-review")
        self.cli("prepare", 11)
        self.cli("verify", 11)
        result = self.cli("review", 11)
        self.assertEqual(result["files"], [])
        self.assertEqual(result["source"], source)
        self.assertIn("notice", result)

    def test_web_check_counts_tests_and_not_vitest_files(self):
        self.cli("prepare", 11)
        name = "apps/web/tests/local.test.tsx"
        put(self.mine / name, "fixture")
        put(
            self.root / "bin/pnpm",
            """#!/bin/sh
echo ' Test Files  1 passed (1)'
echo '      Tests  6 passed | 1 skipped (7)'
""",
        ).chmod(0o755)
        result = self.cli("verify", 11, "--test", name)["baseline"]
        self.assertEqual(result["command"][-1], "./tests/local.test.tsx")
        self.assertEqual((result["passed"], result["skipped"]), (6, 1))

    def test_web_todo_only_does_not_count_the_file_as_a_test(self):
        self.cli("prepare", 11)
        name = "apps/web/tests/local.test.tsx"
        put(self.mine / name, "fixture")
        put(
            self.root / "bin/pnpm",
            """#!/bin/sh
echo ' Test Files  1 passed (1)'
echo '      Tests  2 todo (2)'
""",
        ).chmod(0o755)
        self.cli("verify", 11, "--test", name, ok=False)
        self.assertEqual(self.state(11), "pending")

    def test_failed_verification_retries_the_selected_test(self):
        self.cli("prepare", 11)
        name = "my-tests/test_custom.py"
        self.cli("verify", 11, "--test", name, ok=False)
        self.cli("verify", 11, ok=False)
        self.assertFalse(self.log.exists())
        put(self.mine / name, "def test_custom(): pass")
        self.cli("verify", 11, result="failed", ok=False)
        self.assertEqual(self.cli("verify", 11)["baseline"]["test"], name)
        self.cli("verify", 11, result="skipped", ok=False)
        self.assertNotIn("baseline", self.cli("status", 11))
        self.assertEqual(self.cli("verify", 11)["baseline"]["test"], name)
        put(self.mine / name, "def test_custom(): assert False")
        self.assertTrue(self.cli("status", 11)["needs_verify"])

    def test_verification_tracks_code_edits_but_ignores_feature_documents(self):
        self.cli("prepare", 11)
        self.cli("verify", 11)
        receipt = self.context(11) / "preparation.json"
        legacy = json.loads(receipt.read_text())
        legacy["baseline"].pop("worktree")
        put(receipt, json.dumps(legacy))
        put(self.mine / "mai-specs/502-practice/spec/PRD.md", "my notes")
        put(self.mine / "course-context/L11/feature-prd.json", "{}")
        put(self.mine / "README.md", "notes")
        self.assertFalse(self.cli("status", 11)["needs_verify"])
        put(self.mine / API, "def test_api(): assert False")
        self.assertTrue(self.cli("status", 11, "--route", "prd")["needs_verify"])
        self.cli("review", 11, ok=False)
        self.git(self.mine, "add", API)
        self.assertTrue(self.cli("status", 11)["needs_verify"])
        self.cli("verify", 11)
        self.assertFalse(self.cli("status", 11)["needs_verify"])
        put(self.mine / API, "def test_api(): assert 1")
        self.assertTrue(self.cli("status", 11)["needs_verify"])
        self.cli("verify", 11)
        put(self.mine / "packages/new module.py", "one")
        self.assertTrue(self.cli("status", 11)["needs_verify"])
        self.cli("verify", 11)
        self.assertFalse(self.cli("status", 11)["needs_verify"])
        put(self.mine / "packages/new module.py", "two")
        self.assertTrue(self.cli("status", 11)["needs_verify"])
        self.cli("verify", 11)
        put(self.mine / "uv.lock", "changed")
        self.assertTrue(self.cli("status", 11)["needs_verify"])
        self.assertEqual(self.git(self.mine, "diff", "--cached", "--name-only"), API)

    def test_existing_selective_checkout_rejects_delivery_in_history(self):
        self.cli("prepare", 24)
        self.cli("verify", 24)
        receipt = self.context(24) / "preparation.json"
        original = receipt.read_bytes()
        self.git(self.single, "fetch", "--no-tags", str(self.ref), "main")
        self.assertFalse(self.cli("status", 24)["needs_verify"])
        self.git(self.single, "merge", "--ff-only", "FETCH_HEAD")
        put(self.single / "apps/draft.py", "personal addition")
        latest = self.commit(self.single, "after-delivery")
        for action in ("status", "prepare", "verify"):
            with self.subTest(action=action):
                result = self.cli(action, 24, ok=False)
                self.assertIn("交付代码", result["error"])
        self.assertEqual(receipt.read_bytes(), original)
        self.assertEqual(self.git(self.single, "rev-parse", "HEAD"), latest)

    def test_unregistered_base_never_uses_an_available_tag(self):
        put(self.ref / "docs/guides/lessons/lessons.json", '[{"number":24,"baseTag":null}]')
        self.commit(self.ref, "missing-base")
        self.cli("prepare", 24, ok=False)
        self.assertFalse((self.root / "compass-l24").exists())

    def test_missing_checkpoint_does_not_create_an_exercise(self):
        self.cli("prepare", 23, ok=False)
        self.assertFalse((self.root / "compass-l23").exists())
        self.assertFalse(self.mine.exists())

    def test_failed_and_all_skipped_rechecks_revoke_readiness(self):
        self.cli("prepare", 24)
        for result in ("failed", "skipped"):
            with self.subTest(result=result):
                self.cli("verify", 24)
                self.assertEqual(self.state(24), "ready")
                self.cli("verify", 24, result=result, ok=False)
                self.assertEqual(self.state(24), "pending")
                self.cli("design", 24, ok=False)

    def test_local_documents_are_never_overwritten(self):
        self.cli("prepare", 24)
        self.cli("verify", 24)
        context = self.context(24) / self.source[:12]
        for action, name in [
            ("design", "design/TECH_DESIGN.md"),
            ("review", "IMPLEMENTATION.md"),
            ("prepare", "spec/PRD.md"),
        ]:
            with self.subTest(action=action):
                path = put(context / name, "my notes")
                self.cli(action, 24, ok=False)
                self.assertEqual(path.read_text(), "my notes")
                path.unlink()

    def test_wrong_target_and_external_test_are_rejected(self):
        self.cli("prepare", 24, "--project", "compass-mine", ok=False)
        self.assertFalse(self.single.exists())
        self.assertFalse(self.mine.exists())
        self.cli("prepare", 11)
        put(self.root / "test_outside.py", "def test_outside(): pass\n")
        self.cli("verify", 11, "--test", "../test_outside.py", ok=False)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.state(11), "pending")

    def test_context_symlink_cannot_redirect_writes(self):
        self.cli("prepare", 11)
        self.cli("verify", 11)
        outside = self.root / "elsewhere"
        outside.mkdir()
        design = self.context(11) / self.source[:12] / "design"
        design.rename(design.with_name("saved-design"))
        design.symlink_to(outside)
        self.cli("prepare", 11, ok=False)
        self.cli("design", 11, ok=False)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
