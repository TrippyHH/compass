"""Test copying and relocating the kit without an existing workspace or agent host."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]


class PortableInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "练习 甲"
        self.config = self.work / ".agents"

    def invoke(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-B", str(SOURCE / "install.py"), *args],
            cwd=self.root,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)

    def test_move_and_run(self):
        self.invoke("--root", self.work, "--dry-run")
        self.assertFalse(self.work.exists())
        self.invoke("--root", self.work)
        self.invoke("--root", self.work)
        moved = self.root / "学员 新位置"
        self.work.rename(moved)
        config = moved / ".agents"
        self.assertTrue((config / "skills/compass-prepare/references/lessons.json").is_file())
        self.assertEqual(len(list((config / "skills").glob("*/SKILL.md"))), 4)
        self.assertEqual(len(list((config / "prompts").glob("[0-9]*.md"))), 17)
        self.assertFalse(list(config.rglob("evals")))
        self.assertFalse(any(p.is_symlink() for p in config.rglob("*")))
        for doc in config.rglob("*.md"):
            for ref in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if "://" not in ref and not ref.startswith("#"):
                    target = (doc.parent / ref.split("#")[0]).resolve()
                    self.assertTrue(
                        target.is_relative_to(config) and target.exists(), ref
                    )
        tool = config / "skills/compass-prepare/scripts/lesson.py"
        result = subprocess.check_output(
            [sys.executable, "-B", tool, "inspect", "--root", moved, "--lesson", "11"],
            cwd=self.root,
        )
        self.assertEqual(Path(json.loads(result)["root"]), moved)

    def test_conflict_before_writes(self):
        target = self.root / "用户配置"
        existing = target / "prompts/README.md"
        existing.parent.mkdir(parents=True)
        existing.write_text("keep", encoding="utf-8")
        self.invoke("--agents-dir", target, success=False)
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep")
        self.assertFalse((target / "skills").exists())
