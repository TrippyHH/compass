"""Local-only checks. No software installation, Docker or network access."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import base

SCRIPTS = Path(base.__file__).resolve().parent


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        root = Path(self.resources.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.repo = root / "source"
        self.repo.mkdir()
        self.dest = root / ".compass-base"
        self.resources.enter_context(
            patch.dict(
                os.environ,
                {
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_ALLOW_PROTOCOL": "file",
                },
            )
        )
        base.git(self.repo, "init", "-q")
        for name in (*base.KEYS, base.RETAIL):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(
                base.POINTER + b"\n" if name == base.RETAIL else b"fixture"
            )
        base.git(self.repo, "add", "--all")
        base.git(
            self.repo,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        )
        base.git(self.repo, "tag", base.TAG)
        self.ref = base.git(self.repo, "rev-parse", "HEAD").decode().strip()

    def export(self):
        self.resources.enter_context(patch.object(base, "COMMIT", self.ref))
        self.assertEqual(base.stage(self.dest, self.repo, True), "created")

    def test_export_pinned_only_and_resume_without_reference(self):
        (self.repo / ".env").write_text("private")
        (self.repo / "package.json").write_text("different")
        self.export()
        self.assertFalse((self.dest / ".git").exists())
        self.assertFalse((self.dest / ".env").exists())
        self.assertEqual((self.dest / "package.json").read_text(), "fixture")
        self.assertEqual(base.stage(self.dest, None, True), "reused")
        self.assertEqual((self.repo / "package.json").read_text(), "different")
        (self.dest / "package.json").write_text("edited")
        with self.assertRaises(ValueError):
            base.stage(self.dest, self.repo, True)
        self.assertEqual((self.dest / "package.json").read_text(), "edited")

    def test_unknown_source_or_target_cannot_be_replaced(self):
        with self.assertRaises(ValueError):
            base.stage(self.dest, self.repo, True)
        self.assertFalse(self.dest.exists())
        self.dest.symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises(ValueError):
            base.stage(self.dest, None, True)
        self.assertFalse((self.repo / base.MARK).exists())

    def test_pointer_and_corrupt_archive_never_replace_valid_data(self):
        self.export()
        path = self.dest / base.RETAIL
        bundle = self.repo / base.RETAIL
        with self.assertRaises(ValueError):
            base.data(self.dest, self.repo, None, True)
        with self.assertRaises(ValueError):
            base.data(self.dest, None, bundle, True)
        self.assertTrue(path.read_bytes().startswith(base.POINTER))
        bundle.write_bytes(b"valid content")
        with patch.object(
            base, "ARCHIVE_SHA", hashlib.sha256(bundle.read_bytes()).hexdigest()
        ):
            self.assertEqual(base.data(self.dest, None, bundle, True), "copied")
            self.assertEqual(base.data(self.dest, None, None, True), "reused")
        with self.assertRaises(ValueError):
            base.data(self.dest, None, None, True)
        self.assertEqual(path.read_bytes(), b"valid content")

    def test_digest_reads_beyond_first_chunk(self):
        path = self.repo / base.RETAIL
        data = b"x" * (1024 * 1024) + b"end"
        path.write_bytes(data)
        self.assertEqual(base.digest(path), hashlib.sha256(data).hexdigest())


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve() / ".compass-base"
        self.folder.mkdir()
        source = os.environ.get("COMPASS_TEST_SOURCE")
        if not source or not shutil.which("node"):
            self.skipTest(
                "set COMPASS_TEST_SOURCE to a local Compass v0.0.1 repository and use Node 24"
            )
        template = base.git(source, "show", f"{base.COMMIT}:.env.example")
        (self.folder / ".env.example").write_bytes(template)
        self.env = self.folder / ".env"

    def cli(self, action, ok=True, **variables):
        proc = subprocess.run(
            [
                "node",
                str(SCRIPTS / "environment.mjs"),
                action,
                "--base",
                str(self.folder),
            ],
            check=False,
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"], **variables},
        )
        self.assertEqual(proc.returncode == 0, ok)
        response = proc.stdout + proc.stderr
        self.assertNotIn("private-secret", response)
        self.assertNotIn("://", response)
        return json.loads(response)

    def test_missing_read_only_and_configure_once(self):
        self.cli("check", False)
        self.assertFalse(self.env.exists())
        self.env.write_text("MY_SETTING=private-secret\n")
        self.cli("configure")
        text = self.env.read_text()
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)
        self.assertIn("MY_SETTING=private-secret", text)
        self.assertEqual(self.cli("check")["added"], [])
        self.assertEqual(self.cli("configure")["added"], [])
        self.assertEqual(text, self.env.read_text())

    def test_selected_port_and_existing_target_protection(self):
        self.cli("configure", False, COMPASS_BOOTSTRAP_PORT="65536")
        self.cli("configure", COMPASS_BOOTSTRAP_PORT="55433")
        before = self.env.read_text()
        self.assertEqual(before.count(":55433/"), 4)
        self.cli("check", COMPASS_BOOTSTRAP_PORT="55433")
        self.assertEqual(self.cli("check")["port"], "55433")
        self.cli("check", False, COMPASS_BOOTSTRAP_PORT="55432")
        self.cli("configure", False)
        self.assertEqual(self.env.read_text(), before)

    def test_check_rejects_inconsistent_or_nonlocal_connections(self):
        self.cli("configure", COMPASS_BOOTSTRAP_PORT="55433")
        original = self.env.read_text()
        for invalid in (
            original.replace(":55433/", ":55434/", 1),
            original.replace(":55433/", ":65536/"),
            original.replace("127.0.0.1:55433/", "other.invalid:55433/"),
        ):
            self.assertNotEqual(invalid, original)
            self.env.write_text(invalid)
            self.cli("check", False)
            self.assertEqual(self.env.read_text(), invalid)

    def test_external_database_and_terminal_override(self):
        self.cli(
            "configure", False, DATABASE_URL="postgresql://private-secret@other/db"
        )
        self.assertFalse(self.env.exists())
        existing = "DATABASE_URL=postgresql://private-secret@other/db\n"
        self.env.write_text(existing)
        self.cli("configure", False)
        self.assertEqual(self.env.read_text(), existing)

    def test_symlink_is_preserved(self):
        target = self.folder.parent / "outside"
        target.write_text("private-secret")
        self.env.symlink_to(target)
        self.cli("configure", False)
        self.assertEqual(target.read_text(), "private-secret")


if __name__ == "__main__":
    unittest.main()
