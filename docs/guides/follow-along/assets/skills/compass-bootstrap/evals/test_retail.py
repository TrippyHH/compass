"""CLI tests using only a local fixture and a mock for every Docker invocation."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import retail


class RetailTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.base = (
            Path(resources.enter_context(tempfile.TemporaryDirectory())) / ".compass-base"
        )
        self.file = self.base / "data/retail/compass-retail.sql"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"fixture SQL")
        resources.enter_context(
            patch.object(retail, "SHA256", hashlib.sha256(b"fixture SQL").hexdigest())
        )
        resources.enter_context(patch.dict(os.environ, {}, clear=True))
        self.docker = resources.enter_context(
            patch.object(subprocess, "run", side_effect=self.fake)
        )
        self.endpoint = "unix:///var/run/docker.sock"
        self.cid = "a" * 64
        self.meta = [
            "compass",
            "postgres",
            "pgvector/pgvector:pg17@sha256:" + "b" * 64,
            "healthy",
            [{"HostIp": "127.0.0.1", "HostPort": "55432"}],
        ]
        self.server = {"local": True, "target": None}
        self.layout = {"target": True, "empty": True, "tables": 0, "required": 0}
        self.counts = dict(retail.EXPECTED)
        self.failed = False
        self.writes = []

    def ready(self):
        self.server["target"] = "existing"
        self.layout.update(empty=False, tables=72, required=5)

    def fake(self, args, **options):
        def response(value="", code=0):
            text = value if isinstance(value, str) else json.dumps(value)
            return subprocess.CompletedProcess(
                args, code, stdout=text.encode(), stderr=b"secret"
            )

        if args[:3] == ["docker", "context", "inspect"]:
            return response(self.endpoint)
        self.assertEqual(args[:3], ["docker", "--host", self.endpoint])
        if args[3] == "ps":
            return response(self.cid)
        if args[3] == "inspect":
            return response(self.meta)
        self.assertEqual(args[3], "exec")
        self.assertIn(self.cid, args)
        self.assertIn("-X", args)
        self.assertIn("ON_ERROR_STOP=1", args)
        db = args[args.index("-d") + 1]
        if "-i" in args:
            self.assertEqual(db, "compass_retail")
            self.assertEqual(options["stdin"].read(), b"fixture SQL")
            self.writes.append("import")
            if self.failed:
                return response("secret", 1)
            self.ready()
            return response()
        sql = args[-1]
        if sql.startswith(
            (
                "CREATE DATABASE compass_retail ",
                "COMMENT ON DATABASE compass_retail IS ",
            )
        ):
            self.assertEqual(db, "compass")
            self.writes.append(sql.split()[0])
            self.server["target"] = (
                "existing" if sql.startswith("CREATE") else "managed"
            )
            return response()
        self.assertIn("PGOPTIONS=-c default_transaction_read_only=on", args)
        self.assertEqual(db, "compass" if sql == retail.SERVER else "compass_retail")
        return response(
            {
                retail.SERVER: self.server,
                retail.LAYOUT: self.layout,
                retail.COUNTS: self.counts,
            }[sql]
        )

    def cli(self, action, status, *, project="compass", port="55432", confirm=True):
        argv = ["retail.py", action, "--base", str(self.base), "--project", project, "--port", port]
        if confirm:
            argv.extend(["--confirm-container", "a" * 64])
        with (
            patch.object(sys, "argv", argv),
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            code = retail.main()
        self.assertNotIn("secret", out.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["status"], status)
        self.assertEqual(code, 0 if status in {"ready", "imported"} else 1)
        self.assertEqual(data["ok"], code == 0)
        return data

    def test_requires_selection_and_blocks_changed_container(self):
        self.cli("import", "protected", confirm=False)
        self.docker.assert_not_called()
        self.cli("check", "missing", confirm=False)
        self.cid = "b" * 64
        self.cli("import", "protected")
        self.assertFalse(self.writes)

    def test_isolated_project_and_port(self):
        self.meta[0] = "compass-live04"
        self.meta[4][0]["HostPort"] = "55433"
        self.cli("import", "protected")
        self.cli("import", "protected", project="compass-live04")
        self.assertFalse(self.writes)
        self.cli("import", "imported", project="compass-live04", port="55433")
        self.cli("check", "ready", project="compass-live04", port="55433")

    def test_check_existing_database_without_snapshot_does_not_create_one(self):
        self.ready()
        self.base = self.base / ".compass-base"
        self.cli("check", "ready")
        self.assertFalse(self.base.exists())
        self.assertEqual(self.writes, [])

    def test_check_missing_then_import_and_reuse_without_sql(self):
        self.cli("check", "missing")
        self.assertEqual(self.writes, [])
        data = self.cli("import", "imported")
        self.assertEqual(data["counts"]["orders_total"], 111055)
        self.file.unlink()
        self.cli("import", "ready")
        self.cli("check", "ready")
        self.assertEqual(self.writes, ["CREATE", "COMMENT", "import"])

    def test_unknown_empty_foreign_and_incomplete_are_preserved(self):
        for target in ["foreign", "existing"]:
            self.server["target"] = target
            self.cli("import", "protected")
        self.ready()
        self.layout["tables"] = 71
        self.cli("import", "incomplete")
        self.layout["tables"] = 72
        self.counts["orders"] = {"101": 111055}
        self.cli("import", "incomplete")
        self.assertEqual(self.writes, [])

    def test_interrupted_load_only_retries_owned_empty_target(self):
        self.failed = True
        self.cli("import", "failed")
        self.cli("check", "empty")
        self.failed = False
        self.cli("import", "imported")
        self.assertEqual(self.writes, ["CREATE", "COMMENT", "import", "import"])

    def test_checksum_and_symlink_block_before_creation(self):
        self.file.write_bytes(b"corrupt")
        self.cli("import", "protected")
        original = self.base.parent / "outside.sql"
        original.write_bytes(b"fixture SQL")
        self.file.unlink()
        self.file.symlink_to(original)
        self.cli("import", "protected")
        self.assertEqual(self.writes, [])

    def test_remote_hosts_are_blocked_before_docker_ps(self):
        with patch.dict(os.environ, {"DOCKER_HOST": "ssh://secret@example.invalid"}):
            self.cli("import", "protected")
        self.docker.assert_not_called()
        self.endpoint = "tcp://secret.example.invalid"
        self.cli("import", "protected")
        self.assertEqual(self.docker.call_count, 1)

    def test_wrong_image_bindings_and_server_are_blocked(self):
        for index, value in enumerate(
            [
                "other",
                "redis",
                "postgres:16",
                "starting",
                [{"HostIp": "0.0.0.0", "HostPort": "55432"}],
            ]
        ):
            with self.subTest(index=index):
                original = self.meta[index]
                self.meta[index] = value
                self.cli("import", "protected")
                self.meta[index] = original
        self.server["local"] = False
        self.cli("import", "protected")
        self.assertEqual(self.writes, [])


if __name__ == "__main__":
    unittest.main()
