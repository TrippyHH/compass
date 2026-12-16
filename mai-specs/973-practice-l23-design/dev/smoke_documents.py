"""Exercise the real Web owner and Agent tool dispatcher against an isolated sample library.

Run with uv from the project root after a Web production build. No LLM calls or changes to the configured application databases.
"""

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psycopg
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[3]
if ROOT != Path.cwd() or not __debug__:
    raise SystemExit("Run this smoke test at the repository root without Python -O")
sys.path.insert(0, str(ROOT / "apps/agent"))
from compass_agent.context_runtime.pipeline import pin
from compass_agent.context_runtime.source_access import SourceAccessChecker
from compass_agent.documents.client import DocumentClient
from compass_agent.runtime.entities import AgentRun, AgentSession
from compass_agent.runtime.journal import ExecutionJournal
from compass_agent.runtime.store import RuntimeStore
from compass_agent.schemas import TenantScope, TrustedContext
from tests.test_context_runtime import _make_seeded_engine
from tests.test_document_tools import NAMES, catalog, invoke
from tests.test_tool_dispatcher import call, context


def test_identity():
    url = subprocess.check_output(
        [
            "node",
            "--input-type=module",
            "-e",
            """import {parseEnv} from 'node:util';import {readFileSync} from 'node:fs';process.stdout.write(parseEnv(readFileSync('.env','utf8')).WEB_DATABASE_URL)""",
        ],
        text=True,
    )
    assert urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")
    with psycopg.connect(url) as conn:
        conn.read_only = True
        row = conn.execute("""SELECT m.user_id, m.tenant_id, w.id
            FROM web.tenant_member m
            JOIN web.app_user u ON u.id = m.user_id
            JOIN web.workspace w ON m.tenant_id = w.tenant_id
            JOIN web.tenant t ON t.id = m.tenant_id
            WHERE m.status = 'active' AND u.status = 'active' AND w.status = 'active'
              AND t.status = 'active' AND m.role_key = 'admin'
            ORDER BY m.user_id, w.id LIMIT 1""").fetchone()
        if not row:
            raise SystemExit("A local active tenant administrator and workspace are required")
        return url, *map(str, row)


def make(file, key, ver, issuer, date, day=None, end=None):
    title, *parts = (
        (Path(__file__).resolve().parents[1] / "spec/materials" / (file + ".md"))
        .read_text(encoding="utf8")
        .split("\n## ")
    )
    sections = []
    for i, item in enumerate(parts, 1):
        header, text = item.strip().split("\n", 1)
        sections.append(dict(sectionId=f"s{i}", heading=header, text=text.strip()))
    return dict(
        docId=key,
        version=ver,
        kind=file.split("/")[0],
        title=title.splitlines()[0][2:],
        issuer=issuer,
        publishedAt=date + ":00+08:00",
        effectiveFrom=day or date[:10],
        sections=sections,
        **({"effectiveTo": end} if end else {}),
    )


def sample_documents():
    # Scope vocabulary to the published material, separate from the questions and assertions.
    aliases = {
        "K-17": ["动用比例", "几成", "额度"],
        "E-1009": ["报价", "一档"],
        "E-CAL-2025": ["上班", "周六"],
        "H-0912": ["压着"],
    }
    documents = [
        make(
            "knowledge/restart-policy-v1",
            "K-17",
            "1",
            "渠道运营",
            "2025-01-02T09:00",
            end="2025-10-01",
        ),
        make(
            "knowledge/restart-policy-v2",
            "K-17",
            "2",
            "渠道运营与履约",
            "2025-09-25T17:00",
            "2025-10-01",
        ),
        make("knowledge/recovery-handbook", "K-08", "1", "履约运营", "2025-08-01T09:00"),
        make("knowledge/store-rebate", "K-31", "1", "零售运营", "2025-08-29T16:00"),
        make("history/east-budget-minutes", "H-0912", "1", "华东销售运营", "2025-09-12T18:00"),
        make("external/media-offer", "E-1009", "2", "江海运动媒体", "2025-10-09T08:30"),
        make(
            "external/work-calendar",
            "E-CAL-2025",
            "1",
            "国务院办公厅",
            "2024-11-12T09:00",
            "2025-01-01",
        ),
    ]
    for doc in documents:
        doc["aliases"] = aliases.get(doc["docId"], [])
    return documents


def journal_factory(ctx, client, engine, prompts):
    """Persist actual receipts locally. The smoke has no external event publisher or scheduler."""
    store = RuntimeStore(engine, Fernet.generate_key().decode())
    store.ready = store.context_runtime_enabled = True
    store.prompt_reader = prompts.reader
    store.document_client = client
    epoch, session_id = uuid4(), uuid4()
    now = datetime.now(UTC)
    with Session(engine) as tx:
        pinned = pin(tx, prompts.reader)
        tx.add(
            AgentSession(
                id=session_id,
                tenant_id=ctx.trusted.scope.tenant_id,
                workspace_id=ctx.trusted.scope.workspace_id,
                owner_user_id=ctx.trusted.actor_user_id,
                title="Document smoke",
                created_at=now,
                updated_at=now,
            )
        )
        tx.add(
            AgentRun(
                id=ctx.run_id,
                session_id=session_id,
                request_id=uuid4(),
                ordinal=1,
                status="running",
                execution_epoch=epoch,
                created_at=now,
                config_snapshot={
                    "contextRuntime": pinned,
                    "context": ctx.trusted.model_dump(mode="json"),
                    "runFacts": {"acceptedAt": now.isoformat()},
                },
                public_view={"schemaVersion": 1, "run": {"status": "running"}, "objects": {}},
            )
        )
        tx.commit()
    publisher = SimpleNamespace(require_owner=lambda: None, flush=AsyncMock())
    return lambda: ExecutionJournal(store, publisher, ctx.run_id, epoch)


async def scenario(publish, old, origin, token, docs, actor, tenant, workspace, engine, prompts):
    ctx = context(
        *NAMES,
        trusted=TrustedContext(
            actor_user_id=actor,
            scope=TenantScope(kind="tenant", tenant_id=tenant, workspace_id=workspace),
            purpose="chat",
        ),
    )
    owner = SimpleNamespace(
        client=DocumentClient(
            SimpleNamespace(
                compass_web_authz_url=origin + "/api/internal/analysis/authorize",
                compass_agent_service_token=token,
            )
        )
    )
    reopen = journal_factory(ctx, owner.client, engine, prompts)
    journal = reopen()
    d = await catalog(ctx, journal)

    batch = []

    async def submit(tool, **args):
        request = call(tool, args=json.dumps(args, ensure_ascii=False))
        (r,) = await invoke(d, ctx, request)
        batch.append((request, r.payload))
        if r.status != "ok":
            print(tool, r.status, r.reason_code)
        return r

    first = None
    for q, code, version, opts in [
        ("K-17 试投资格", "K-17", "2", {}),
        ("渠道引流预算复投办法", "K-17", "1", {"businessDate": "2025-09-30"}),
        ("复议额度", "K-17", "1", {"historical": True}),
        ("履约异常复盘手册", "K-08", "1", {}),
        ("九月返补通知", "K-31", "1", {}),
        ("跑鞋引流款", "H-0912", "1", {"kind": "history"}),
        ("十月跑步专场", "E-1009", "2", {"kind": "external"}),
        ("调休", "E-CAL-2025", "1", {"kind": "external"}),
    ]:
        r = await submit("search_documents", query=q, **opts)
        assert r.status == "ok", r.reason_code
        item = r.payload["sections"][0]
        print("top1", q, item["docId"], item["version"], item["heading"])
        assert item["docId"] == code and item["version"] == version
        if first is None:
            first = item
    # Six source-specific probe pairs. Check the clause, not just the document ID.
    probes = [
        ("history", "H-0912", "1", "s2", "周会挂账待办", "之前压着的跑鞋钱归谁管"),
        ("knowledge", "K-17", "2", "s1", "小额试投可动用额度", "现在能动几成"),
        ("knowledge", "K-08", "1", "s1", "恢复验收窗起算日", "货到了从哪天算恢复"),
        ("external", "E-1009", "2", "s1", "本期报价及采购档位", "最小一档多少钱"),
        ("external", "E-CAL-2025", "1", "s1", "十月调休工作日", "周六上班吗"),
        ("knowledge", "K-31", "1", "s2", "杭州城西体验店附批", "杭州店门槛是多少"),
    ]
    for kind, code, version, section, *queries in probes:
        for question in queries:
            receipt = await submit("search_documents", query=question, kind=kind)
            assert receipt.status == "ok", question
            ids = [(s["docId"], s["version"], s["sectionId"]) for s in receipt.payload["sections"]]
            assert (code, version, section) in ids, (question, ids)
    print("source probes: 12/12 in top 3")
    for offset in [0, 1]:
        r = await submit("read_document", ref=first["ref"], offset=offset)
        assert (
            r.status == "ok"
            and r.payload["sections"][0]["text"] == docs[1]["sections"][offset]["text"]
        )
        print("read matched", offset)
    restored = reopen()
    replay = await catalog(ctx, restored)
    for request, payload in batch:
        (receipt,) = await invoke(replay, ctx, request)
        assert receipt.payload == payload
    assert restored.accepted_source_refs == journal.accepted_source_refs
    assert first["ref"] in restored.accepted_fact_refs
    print("replayed", len(batch), "receipts in a fresh journal")
    checker = SourceAccessChecker(engine, document_client=owner.client)
    assert await checker.is_authorized(ctx.trusted, journal.accepted_source_refs, purpose="history")
    publish([], old)
    assert not await checker.is_authorized(
        ctx.trusted, journal.accepted_source_refs, purpose="history"
    )
    r = await submit("read_document", ref=first["ref"])
    assert r.status == "rejected" and r.reason_code == "access_denied"
    print("live authorization and revocation OK")


def main():
    url, actor, tenant, workspace = test_identity()
    docs = sample_documents()
    token = secrets.token_urlsafe(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    origin = "http://127.0.0.1:" + port
    with tempfile.TemporaryDirectory(prefix="compass-documents-") as folder:
        tmp = Path(folder)
        env = dict(
            {
                k: v
                for k, v in os.environ.items()
                if k.upper() in {"SYSTEMROOT", "PATH", "TEMP", "TMP", "HOME", "USERPROFILE"}
            },
            WEB_DATABASE_URL=url,
            COMPASS_AGENT_SERVICE_TOKEN=token,
            COMPASS_DOCUMENTS_ROOT=str(tmp / "lib"),
            COMPASS_DOCUMENTS_PIN_DIR=str(tmp / "pins"),
            HOSTNAME="127.0.0.1",
            PORT=port,
            NEXT_TELEMETRY_DISABLED="1",
        )

        def publish(grants, previous):
            pack = tmp / "manifest.json"
            pack.write_text(
                json.dumps(
                    dict(
                        tenantId=tenant,
                        workspaceId=workspace,
                        documents=docs,
                        knownAt="2025-10-09T09:00:00+08:00",
                        grants=grants,
                    ),
                    ensure_ascii=False,
                ),
                encoding="utf8",
            )
            out = json.loads(
                subprocess.check_output(
                    ["node", "apps/web/scripts/publish-documents.mjs", str(pack), previous], env=env
                )
            )
            print("published", out["documents"])
            return out["bindingDigest"]

        old = publish([dict(actorId=actor, docIds=sorted({d["docId"] for d in docs}))], "empty")
        # A publisher with a stale expectation cannot remove an existing binding.
        conflict = subprocess.run(
            ["node", "apps/web/scripts/publish-documents.mjs", str(tmp / "manifest.json")],
            env=env,
            capture_output=True,
        )
        assert conflict.returncode and b"Workspace binding changed" in conflict.stderr
        with open(tmp / "web-server.log", "wb") as log:
            proc = subprocess.Popen(
                ["node", str(Path("apps/web/.next/standalone/apps/web/server.js").resolve())],
                env=env,
                stdout=log,
                stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                with httpx.Client(trust_env=False) as http:
                    for i in range(60):
                        assert proc.poll() is None, "failed startup"
                        try:
                            if http.get(origin + "/healthz", timeout=2).is_success:
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(0.2)
                    else:
                        raise RuntimeError("web not ready")
                    assert (
                        http.post(origin + "/api/internal/documents/pin", json={}).status_code
                        == 403
                    )
                engine, prompts = _make_seeded_engine(tmp)
                try:
                    asyncio.run(
                        scenario(
                            publish,
                            old,
                            origin,
                            token,
                            docs,
                            actor,
                            tenant,
                            workspace,
                            engine,
                            prompts,
                        )
                    )
                finally:
                    engine.dispose()
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(5)


if __name__ == "__main__":
    main()
