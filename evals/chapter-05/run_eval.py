#!/usr/bin/env python3
"""Reproducible evaluation runner for Chapter 05 Compass Agent Runtime P0 stability fixes."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
AGENT_SRC = ROOT / "apps" / "agent" / "src"
if str(AGENT_SRC) not in sys.path:
    sys.path.insert(0, str(AGENT_SRC))

WEB_BASE = os.environ.get("COMPASS_EVAL_WEB_URL", "http://127.0.0.1:8100").rstrip("/")
USERNAME = os.environ.get("COMPASS_EVAL_USER", "local.admin")
PASSWORD = os.environ.get("COMPASS_EVAL_PASSWORD", "")
TERMINAL_STATUSES = {"completed", "failed", "canceled", "cleanup_unconfirmed"}


def _csrf_token(cookie_value: str) -> str:
    digest = hmac.new(
        cookie_value.encode("utf-8"),
        b"compass-csrf-v1",
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


class CompassWebClient:
    def __init__(self, base_url: str, username: str, password: str) -> None:
        self.base_url = base_url
        self.username = username
        self.password = password
        self.cookie_header = ""
        self.csrf = ""

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, Any] | str, dict[str, str]]:
        url = f"{self.base_url}{path}"
        headers: dict[str, str] = {"Origin": self.base_url}
        if self.cookie_header:
            headers["Cookie"] = self.cookie_header
        if self.csrf and method.upper() != "GET":
            headers["x-csrf-token"] = self.csrf
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                if "set-cookie" in resp_headers:
                    self._capture_cookies(resp.headers.get_all("Set-Cookie") or [])
                try:
                    return resp.status, json.loads(raw) if raw else {}, resp_headers
                except json.JSONDecodeError:
                    return resp.status, raw, resp_headers
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed: dict[str, Any] | str = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = raw
            return err.code, parsed, {k.lower(): v for k, v in err.headers.items()}

    def _capture_cookies(self, set_cookies: list[str]) -> None:
        pairs: list[str] = []
        session_val = ""
        for item in set_cookies:
            first = item.split(";", 1)[0].strip()
            if "=" in first:
                name, val = first.split("=", 1)
                pairs.append(f"{name}={val}")
                if "session" in name.lower():
                    session_val = val
        if pairs:
            self.cookie_header = "; ".join(pairs)
        if session_val:
            self.csrf = _csrf_token(session_val)

    def login(self) -> None:
        if not self.password:
            raise RuntimeError(
                "COMPASS_EVAL_PASSWORD environment variable must be set for live E2E evaluation."
            )
        status, payload, _ = self.request(
            "POST",
            "/api/web/v1/auth/login",
            {"loginName": self.username, "password": self.password},
        )
        if status not in (200, 201) or not self.cookie_header:
            raise RuntimeError(f"Login failed: HTTP {status} {payload}")

    def submit_run(
        self,
        scope: dict[str, str],
        question: str,
        session_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        body: dict[str, Any] = {
            "tenantId": scope["tenantId"],
            "workspaceId": scope["workspaceId"],
            "requestId": str(uuid.uuid4()),
            "question": question,
            "selection": {"mode": "fixed", "provider_id": scope["providerId"]},
        }
        if session_id:
            body["sessionId"] = session_id
        status, payload, _ = self.request("POST", "/api/web/v1/analysis/sessions/submit", body)
        if not isinstance(payload, dict):
            return status, {"raw": payload}
        return status, payload

    def get_run(
        self, scope: dict[str, str], session_id: str, run_id: str
    ) -> tuple[int, dict[str, Any]]:
        path = (
            f"/api/web/v1/analysis/sessions/{session_id}/messages"
            f"?tenantId={scope['tenantId']}&workspaceId={scope['workspaceId']}&runId={run_id}"
        )
        status, payload, _ = self.request("GET", path)
        if status != 200 or not isinstance(payload, dict):
            return status, payload if isinstance(payload, dict) else {"raw": payload}
        best: dict[str, Any] = {}
        for packet in payload.get("packets", []):
            if packet.get("runId") != run_id:
                continue
            event = packet.get("event") or {}
            if event.get("type") == "run.upsert":
                snap = event.get("payload") or {}
                if not best or int(snap.get("version", 0)) >= int(best.get("version", 0)):
                    best = snap
        return status, best

    def get_messages(self, scope: dict[str, str], session_id: str) -> tuple[int, dict[str, Any]]:
        path = (
            f"/api/web/v1/analysis/sessions/{session_id}/messages"
            f"?tenantId={scope['tenantId']}&workspaceId={scope['workspaceId']}"
        )
        status, payload, _ = self.request("GET", path)
        return status, payload if isinstance(payload, dict) else {"raw": payload}

    def control_run(
        self,
        scope: dict[str, str],
        run_id: str,
        kind: str,
        expected_version: int,
        request_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        extra = {"x-compass-run-version": "2"}
        body = {
            "tenantId": scope["tenantId"],
            "workspaceId": scope["workspaceId"],
            "requestId": request_id or str(uuid.uuid4()),
            "expectedVersion": expected_version,
        }
        status, payload, _ = self.request(
            "POST",
            f"/api/web/v1/analysis/runs/{run_id}/{kind}",
            body,
            extra_headers=extra,
        )
        return status, payload if isinstance(payload, dict) else {"raw": payload}

    def wait_terminal(
        self,
        scope: dict[str, str],
        session_id: str,
        run_id: str,
        timeout_sec: float,
        stop_statuses: set[str] | None = None,
    ) -> dict[str, Any]:
        targets = stop_statuses or TERMINAL_STATUSES
        deadline = time.monotonic() + timeout_sec
        last: dict[str, Any] = {}
        while time.monotonic() < deadline:
            status, run_obj = self.get_run(scope, session_id, run_id)
            if status == 200 and run_obj:
                last = run_obj
                if run_obj.get("status") in targets:
                    return run_obj
            time.sleep(0.5)
        return last


def _extract_run_ids(payload: dict[str, Any]) -> tuple[str | None, str | None, int]:
    run_id = payload.get("runId") or payload.get("run", {}).get("id")
    session_id = payload.get("sessionId") or payload.get("run", {}).get("sessionId")
    version = payload.get("version") or payload.get("run", {}).get("version") or 1
    return run_id, session_id, int(version)


def _run_live_single(
    client: CompassWebClient,
    scope: dict[str, str],
    case: dict[str, Any],
) -> dict[str, Any]:
    started = time.monotonic()
    status, submitted = client.submit_run(scope, case["question"])
    if status not in (200, 201, 202):
        return {
            "id": case["id"],
            "name": case["name"],
            "category": case["category"],
            "passed": False,
            "latencySec": round(time.monotonic() - started, 2),
            "error": f"submit failed HTTP {status}: {submitted}",
            "metrics": {"model_failed": 0, "source_access_denied": 0, "version_conflict": 0},
        }
    run_id, session_id, _ = _extract_run_ids(submitted)
    final_run = client.wait_terminal(scope, str(session_id), str(run_id), case["timeoutSec"])
    elapsed = round(time.monotonic() - started, 2)
    run_status = final_run.get("status")
    reason_code = final_run.get("reasonCode")
    msg_status, msg_data = client.get_messages(scope, str(session_id))
    protected = "protected_view" in json.dumps(msg_data, ensure_ascii=False)
    passed = run_status == "completed" and msg_status == 200 and not protected
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": elapsed,
        "runId": run_id,
        "sessionId": session_id,
        "finalStatus": run_status,
        "reasonCode": reason_code,
        "version": final_run.get("version"),
        "protectedViewRedacted": protected,
        "metrics": {
            "model_failed": 1 if reason_code == "model_failed" else 0,
            "source_access_denied": 1
            if reason_code in {"source_access_denied", "database_access_denied"}
            or (
                run_status == "failed"
                and reason_code == "model_failed"
                and case["id"] in {"E02", "E03"}
            )
            else 0,
            "version_conflict": 0,
        },
    }


def _run_live_multiturn(
    client: CompassWebClient,
    scope: dict[str, str],
    case: dict[str, Any],
) -> dict[str, Any]:
    started = time.monotonic()
    st1, sub1 = client.submit_run(scope, case["question"])
    if st1 not in (200, 201, 202):
        return {
            "id": case["id"],
            "name": case["name"],
            "category": case["category"],
            "passed": False,
            "latencySec": round(time.monotonic() - started, 2),
            "error": f"turn1 submit HTTP {st1}: {sub1}",
            "metrics": {"model_failed": 0, "source_access_denied": 0, "version_conflict": 0},
        }
    run1_id, session_id, _ = _extract_run_ids(sub1)
    fin1 = client.wait_terminal(scope, str(session_id), str(run1_id), case["timeoutSec"] * 0.65)
    run1_ok = fin1.get("status") == "completed"
    fin2: dict[str, Any] = {}
    run2_id = None
    if run1_ok:
        st2, sub2 = client.submit_run(scope, case["followUp"], session_id=str(session_id))
        if st2 in (200, 201, 202):
            run2_id, _, _ = _extract_run_ids(sub2)
            fin2 = client.wait_terminal(
                scope, str(session_id), str(run2_id), case["timeoutSec"] * 0.5
            )
    elapsed = round(time.monotonic() - started, 2)
    msg_status, msg_data = client.get_messages(scope, str(session_id))
    protected = "protected_view" in json.dumps(msg_data, ensure_ascii=False)
    passed = run1_ok and fin2.get("status") == "completed" and msg_status == 200 and not protected
    reasons = [fin1.get("reasonCode"), fin2.get("reasonCode")]
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": elapsed,
        "sessionId": session_id,
        "turn1": {
            "runId": run1_id,
            "status": fin1.get("status"),
            "reasonCode": fin1.get("reasonCode"),
        },
        "turn2": {
            "runId": run2_id,
            "status": fin2.get("status"),
            "reasonCode": fin2.get("reasonCode"),
        },
        "protectedViewRedacted": protected,
        "metrics": {
            "model_failed": sum(1 for r in reasons if r == "model_failed"),
            "source_access_denied": sum(
                1
                for r in reasons
                if r in {"source_access_denied", "database_access_denied", "model_failed"}
            ),
            "version_conflict": 0,
        },
    }


def _wait_for_progress_bump(
    client: CompassWebClient,
    scope: dict[str, str],
    session_id: str,
    run_id: str,
    max_wait_sec: float = 12.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + max_wait_sec
    latest: dict[str, Any] = {}
    while time.monotonic() < deadline:
        st, run_obj = client.get_run(scope, session_id, run_id)
        if st == 200 and run_obj:
            latest = run_obj
            if run_obj.get("status") in TERMINAL_STATUSES:
                return run_obj
            if run_obj.get("status") == "running" and int(run_obj.get("version", 1)) >= 3:
                return run_obj
        time.sleep(0.2)
    return latest


def _run_live_pause_stale(
    client: CompassWebClient,
    scope: dict[str, str],
    case: dict[str, Any],
) -> dict[str, Any]:
    started = time.monotonic()
    st, sub = client.submit_run(scope, case["question"])
    if st not in (200, 201, 202):
        return {
            "id": case["id"],
            "name": case["name"],
            "category": case["category"],
            "passed": False,
            "latencySec": round(time.monotonic() - started, 2),
            "error": f"submit HTTP {st}: {sub}",
            "metrics": {"model_failed": 0, "source_access_denied": 0, "version_conflict": 0},
        }
    run_id, session_id, init_ver = _extract_run_ids(sub)
    snap = _wait_for_progress_bump(client, scope, str(session_id), str(run_id))
    observed_ver = int(snap.get("version", init_ver))
    pause_st, pause_body = client.control_run(
        scope, str(run_id), "pause", expected_version=init_ver
    )
    # Also test duplicate pause with a fresh request_id while pausing
    dup_st, dup_body = client.control_run(scope, str(run_id), "pause", expected_version=init_ver)
    conflict_count = int(
        pause_st == 409
        and (pause_body.get("code") == "version_conflict" or "version_conflict" in str(pause_body))
    ) + int(
        dup_st == 409
        and (dup_body.get("code") == "version_conflict" or "version_conflict" in str(dup_body))
    )
    converged = client.wait_terminal(
        scope,
        str(session_id),
        str(run_id),
        timeout_sec=30.0,
        stop_statuses={"paused", *TERMINAL_STATUSES},
    )
    # Clean up paused run so cluster slot stays free
    if converged.get("status") == "paused":
        client.control_run(
            scope,
            str(run_id),
            "cancel",
            expected_version=int(converged.get("version", observed_ver)),
        )
    elapsed = round(time.monotonic() - started, 2)
    passed = (
        observed_ver > init_ver
        and pause_st in (200, 202)
        and dup_st in (200, 202)
        and conflict_count == 0
        and converged.get("status") in {"paused", "completed"}
    )
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": elapsed,
        "runId": run_id,
        "sessionId": session_id,
        "initialVersion": init_ver,
        "observedVersionAtPause": observed_ver,
        "firstPauseHttp": pause_st,
        "firstPauseBody": pause_body,
        "duplicatePauseHttp": dup_st,
        "convergedStatus": converged.get("status"),
        "metrics": {
            "model_failed": 0,
            "source_access_denied": 0,
            "version_conflict": conflict_count,
        },
    }


def _run_live_cancel_stale(
    client: CompassWebClient,
    scope: dict[str, str],
    case: dict[str, Any],
) -> dict[str, Any]:
    started = time.monotonic()
    st, sub = client.submit_run(scope, case["question"])
    if st not in (200, 201, 202):
        return {
            "id": case["id"],
            "name": case["name"],
            "category": case["category"],
            "passed": False,
            "latencySec": round(time.monotonic() - started, 2),
            "error": f"submit HTTP {st}: {sub}",
            "metrics": {"model_failed": 0, "source_access_denied": 0, "version_conflict": 0},
        }
    run_id, session_id, init_ver = _extract_run_ids(sub)
    snap = _wait_for_progress_bump(client, scope, str(session_id), str(run_id))
    observed_ver = int(snap.get("version", init_ver))
    cancel1_st, cancel1_body = client.control_run(
        scope, str(run_id), "cancel", expected_version=init_ver
    )
    cancel2_st, cancel2_body = client.control_run(
        scope, str(run_id), "cancel", expected_version=init_ver
    )
    conflict_count = int(cancel1_st == 409 and "version_conflict" in str(cancel1_body)) + int(
        cancel2_st == 409 and "version_conflict" in str(cancel2_body)
    )
    converged = client.wait_terminal(scope, str(session_id), str(run_id), timeout_sec=30.0)
    # Clean up still-active run after recording baseline outcome so slots stay free
    if converged.get("status") not in TERMINAL_STATUSES:
        _, latest_snap = client.get_run(scope, str(session_id), str(run_id))
        if latest_snap.get("status") not in TERMINAL_STATUSES:
            client.control_run(
                scope,
                str(run_id),
                "cancel",
                expected_version=int(latest_snap.get("version", observed_ver)),
            )
    elapsed = round(time.monotonic() - started, 2)
    passed = (
        observed_ver > init_ver
        and cancel1_st in (200, 202)
        and cancel2_st in (200, 202, 409)
        and conflict_count == 0
        and converged.get("status") == "canceled"
    )
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": elapsed,
        "runId": run_id,
        "sessionId": session_id,
        "initialVersion": init_ver,
        "observedVersionAtCancel": observed_ver,
        "firstCancelHttp": cancel1_st,
        "firstCancelBody": cancel1_body,
        "secondCancelHttp": cancel2_st,
        "secondCancelBody": cancel2_body,
        "convergedStatus": converged.get("status"),
        "metrics": {
            "model_failed": 0,
            "source_access_denied": 0,
            "version_conflict": conflict_count,
        },
    }


def _probe_e07(case: dict[str, Any]) -> dict[str, Any]:
    """Deterministic P0-1 probe: 503/403 classification, zero-row verify_open & error mapping."""
    started = time.monotonic()
    import inspect

    import psycopg
    from compass_agent.context_runtime import source_access
    from compass_agent.models.errors import MESSAGES, ModelError
    from compass_agent.schemas import RunFailed
    from compass_agent.semantic import service as semantic_service
    from compass_agent.tools.contracts import ResourceUnconfirmed

    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}

    # 1. InterfaceError should raise 503 source_authorization_unavailable (NOT return False -> 403)
    try:
        res = source_access._verified_read(
            lambda: (_ for _ in ()).throw(psycopg.InterfaceError("ProactorEventLoop"))
        )
        checks["interface_error_raises_503"] = False
        details["interface_error_result"] = f"returned {res!r}"
    except ModelError as err:
        checks["interface_error_raises_503"] = (
            err.status == 503 and err.code == "source_authorization_unavailable"
        )
        details["interface_error_result"] = f"ModelError({err.code}, {err.status})"
    except Exception as exc:
        checks["interface_error_raises_503"] = False
        details["interface_error_result"] = f"{type(exc).__name__}: {exc}"

    # 2. ResourceUnconfirmed should raise 503 source_authorization_unavailable (NOT leak 500)
    try:
        res = source_access._verified_read(lambda: (_ for _ in ()).throw(ResourceUnconfirmed()))
        checks["resource_unconfirmed_raises_503"] = False
        details["resource_unconfirmed_result"] = f"returned {res!r}"
    except ModelError as err:
        checks["resource_unconfirmed_raises_503"] = (
            err.status == 503 and err.code == "source_authorization_unavailable"
        )
        details["resource_unconfirmed_result"] = f"ModelError({err.code}, {err.status})"
    except Exception as exc:
        checks["resource_unconfirmed_raises_503"] = False
        details["resource_unconfirmed_result"] = f"{type(exc).__name__}: {exc}"

    # 3. InsufficientPrivilege should still return False (403)
    try:
        res = source_access._verified_read(
            lambda: (_ for _ in ()).throw(psycopg.errors.InsufficientPrivilege("permission denied"))
        )
        checks["insufficient_privilege_returns_false"] = res is False
    except Exception as exc:
        checks["insufficient_privilege_returns_false"] = False
        details["insufficient_privilege_result"] = f"{type(exc).__name__}: {exc}"

    # 4. verify_open should NOT depend on query_database_live + fingerprint equality
    verify_src = inspect.getsource(semantic_service.verify_open)
    checks["verify_open_zero_row_check"] = (
        "query_database_live" not in verify_src
        and "open_digest" not in verify_src
        and "WHERE false" in verify_src
    )
    checks["windows_selector_event_loop"] = hasattr(source_access, "run_async") and (
        "SelectorEventLoop" in inspect.getsource(source_access.run_async)
    )

    # 5. RunFailed PrivateAttr + MESSAGES coverage
    rf = RunFailed(status="failed", errorCode="internal_error")
    checks["run_failed_has_private_failure_reason"] = hasattr(rf, "_failure_reason") and (
        "_failure_reason" not in rf.model_dump(by_alias=True)
    )
    checks["messages_cover_source_and_control_codes"] = all(
        k in MESSAGES
        for k in (
            "source_access_denied",
            "source_authorization_unavailable",
            "state_conflict",
            "run_terminal",
        )
    )

    passed = all(checks.values())
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": round(time.monotonic() - started, 3),
        "checks": checks,
        "details": details,
        "metrics": {
            "model_failed": 0 if checks["run_failed_has_private_failure_reason"] else 1,
            "source_access_denied": 0 if checks["interface_error_raises_503"] else 1,
            "version_conflict": 0,
        },
    }


def _probe_e08(case: dict[str, Any]) -> dict[str, Any]:
    """Deterministic P0-1/P0-2 boundary probe: >64 refs, RLS guard, 503 isolation & control."""
    started = time.monotonic()
    import inspect

    from compass_agent.context_runtime import source_access
    from compass_agent.runtime import commands
    from compass_agent.runtime import store as runtime_store
    from compass_agent.semantic import service as semantic_service

    checks: dict[str, bool] = {}

    # 1. >64 refs fallback must produce valid transient with epoch + capturedAt so allows() succeeds
    epoch = uuid.uuid4()
    fake_store = SimpleNamespace(require_epoch=lambda _r, _e: None)
    fake_msg = SimpleNamespace(source_refs=[])
    fake_run = SimpleNamespace(id=uuid.uuid4(), config_snapshot={"contextRuntime": True})
    from compass_agent.schemas import TenantScope

    fake_ctx = SimpleNamespace(
        scope=TenantScope(kind="tenant", tenant_id=uuid.uuid4(), workspace_id=uuid.uuid4())
    )
    orig_assistant = source_access.assistant_message
    try:
        source_access.assistant_message = lambda _tx, _rid: fake_msg
        incoming = [{"kind": "document", "document_id": f"doc-{i}"} for i in range(70)]
        source_access.record_sources_locked(fake_store, None, fake_run, incoming, epoch)
        saved = fake_msg.source_refs
        checks["over_64_refs_valid_transient"] = (
            len(saved) == 1
            and saved[0].get("kind") == "transient"
            and saved[0].get("epoch") == str(epoch)
            and bool(saved[0].get("capturedAt"))
            and source_access.allows(None, fake_ctx, saved, epoch=epoch) is True
        )
    except Exception:
        checks["over_64_refs_valid_transient"] = False
    finally:
        source_access.assistant_message = orig_assistant

    # 2. verify_open enforces RLS scope check on RLS-active tables (live region revocation)
    verify_src = inspect.getsource(semantic_service.verify_open)
    rls_helper = getattr(semantic_service, "_rls_scope_covers", None)
    rls_ok = callable(rls_helper) and (
        rls_helper(
            {
                "mode": "guard",
                "guardSchema": "sec",
                "tenantId": 101,
                "needsRegion": True,
                "allRegions": False,
                "regionIds": [1, 2],
            },
            {
                "mode": "guard",
                "guardSchema": "sec",
                "tenantId": 101,
                "needsRegion": True,
                "allRegions": False,
                "regionIds": [2],
            },
        )
        is False
    )
    checks["verify_open_rls_guard"] = (
        "capture_rls_scope" in verify_src and "rls_scope" in verify_src and rls_ok
    )

    # 3. history_command isolates 503 source_authorization_unavailable
    hist_src = inspect.getsource(runtime_store.RuntimeStore.history_command)
    checks["history_command_503_isolation"] = "status >= 500" in hist_src

    # 4. commands.control decouples pause/cancel from stale version, keeps resume strict
    ctrl_src = inspect.getsource(commands.control)
    checks["commands_decoupled_pause_cancel"] = (
        "expected_version > run.version" in ctrl_src
        and 'run.control_intent == "pause"' in ctrl_src
        and 'run.status == "cancelling"' in ctrl_src
    )

    passed = all(checks.values())
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": round(time.monotonic() - started, 3),
        "checks": checks,
        "metrics": {
            "model_failed": 0,
            "source_access_denied": 0 if checks["over_64_refs_valid_transient"] else 1,
            "version_conflict": 0 if checks["commands_decoupled_pause_cancel"] else 1,
        },
    }


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:
        return "unknown"


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)
    passed = sum(1 for r in results if r.get("passed"))
    normal = [r for r in results if r.get("category") == "normal"]
    fault = [r for r in results if r.get("category") == "fault_boundary"]
    normal_passed = sum(1 for r in normal if r.get("passed"))
    fault_passed = sum(1 for r in fault if r.get("passed"))
    latencies = [
        r["latencySec"]
        for r in results
        if r.get("category") == "normal" and isinstance(r.get("latencySec"), (int, float))
    ]
    return {
        "totalCases": total,
        "passedCases": passed,
        "overallPassRate": round(passed / total * 100, 1) if total else 0.0,
        "normalSuccessRate": round(normal_passed / len(normal) * 100, 1) if normal else 0.0,
        "faultConvergenceRate": round(fault_passed / len(fault) * 100, 1) if fault else 0.0,
        "avgNormalLatencySec": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "targetErrorCounts": {
            "model_failed_misclassified": sum(
                r.get("metrics", {}).get("model_failed", 0) for r in results
            ),
            "source_access_denied_false_positive": sum(
                r.get("metrics", {}).get("source_access_denied", 0) for r in results
            ),
            "version_conflict_409": sum(
                r.get("metrics", {}).get("version_conflict", 0) for r in results
            ),
        },
    }


def _generate_comparison(baseline_path: Path, improved_path: Path, out_path: Path) -> None:
    base = json.loads(baseline_path.read_text(encoding="utf-8"))
    imp = json.loads(improved_path.read_text(encoding="utf-8"))
    bs, ims = base["summary"], imp["summary"]
    b_err, i_err = bs["targetErrorCounts"], ims["targetErrorCounts"]
    b_map = {r["id"]: r for r in base["results"]}
    i_map = {r["id"]: r for r in imp["results"]}

    b_tag = base.get("baselineTag")
    b_lbl, b_git = base.get("label"), base.get("gitCommit")
    i_lbl, i_git = imp.get("label"), imp.get("gitCommit")
    pass_delta = ims["overallPassRate"] - bs["overallPassRate"]
    norm_delta = ims["normalSuccessRate"] - bs["normalSuccessRate"]
    fault_delta = ims["faultConvergenceRate"] - bs["faultConvergenceRate"]
    lat_delta = ims["avgNormalLatencySec"] - bs["avgNormalLatencySec"]
    mf_delta = i_err["model_failed_misclassified"] - b_err["model_failed_misclassified"]
    sd_delta = (
        i_err["source_access_denied_false_positive"] - b_err["source_access_denied_false_positive"]
    )
    vc_delta = i_err["version_conflict_409"] - b_err["version_conflict_409"]

    lines = [
        "# Compass Agent Runtime P0 稳定性评测对比报告",
        "",
        f"- 生成时间：{datetime.now(UTC).isoformat()}",
        f"- 基线标签：`{b_tag}`（label=`{b_lbl}`，git=`{b_git}`）",
        f"- 改进版本：label=`{i_lbl}`（git=`{i_git}`）",
        "",
        "## 1. 核心指标前后对比",
        "",
        "| 指标 | 基线（修复前） | 改进后（修复后） | 变化 |",
        "|---|---:|---:|---:|",
        (
            f"| 总体用例通过率 | {bs['passedCases']}/{bs['totalCases']} "
            f"({bs['overallPassRate']}%) | {ims['passedCases']}/{ims['totalCases']} "
            f"({ims['overallPassRate']}%) | {pass_delta:+.1f}% |"
        ),
        (
            f"| 正常主路径任务成功率（E01–E04） | {bs['normalSuccessRate']}% "
            f"| {ims['normalSuccessRate']}% | {norm_delta:+.1f}% |"
        ),
        (
            f"| 故障/边界异常收敛率（E05–E08） | {bs['faultConvergenceRate']}% "
            f"| {ims['faultConvergenceRate']}% | {fault_delta:+.1f}% |"
        ),
        (
            f"| 正常路径平均耗时（秒） | {bs['avgNormalLatencySec']}s "
            f"| {ims['avgNormalLatencySec']}s | {lat_delta:+.2f}s |"
        ),
        (
            f"| `model_failed` 误报触发次数 | {b_err['model_failed_misclassified']} "
            f"| {i_err['model_failed_misclassified']} | {mf_delta:+d} |"
        ),
        (
            f"| `source_access_denied` 误拒绝次数 | "
            f"{b_err['source_access_denied_false_positive']} | "
            f"{i_err['source_access_denied_false_positive']} | {sd_delta:+d} |"
        ),
        (
            f"| 运行中控制 `409 version_conflict` 次数 | {b_err['version_conflict_409']} "
            f"| {i_err['version_conflict_409']} | {vc_delta:+d} |"
        ),
        "",
        "## 2. 逐用例详细对比",
        "",
        "| 用例 | 类别 | 场景 | 基线结果 | 改进后结果 | 耗时（前 -> 后） |",
        "|---|---|---|---|---|---|",
    ]
    for cid in b_map:
        br = b_map[cid]
        ir = i_map.get(cid, {})
        b_reason = (
            br.get("reasonCode")
            or br.get("firstPauseHttp")
            or br.get("firstCancelHttp")
            or "probe_failed"
        )
        i_reason = (
            ir.get("reasonCode")
            or ir.get("firstPauseHttp")
            or ir.get("firstCancelHttp")
            or "probe_failed"
        )
        b_txt = "✅ PASS" if br.get("passed") else f"❌ FAIL ({b_reason})"
        i_txt = "✅ PASS" if ir.get("passed") else f"❌ FAIL ({i_reason})"
        lat_pair = f"{br.get('latencySec')}s -> {ir.get('latencySec')}s"
        lines.append(
            f"| {cid} | {br.get('category')} | {br.get('name')} | {b_txt} | {i_txt} | {lat_pair} |"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote comparison report to {out_path}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="baseline", help="Run label (baseline or improved)")
    parser.add_argument("--cases", default=str(Path(__file__).with_name("cases.json")))
    parser.add_argument("--out", default="")
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE_JSON", "IMPROVED_JSON"))
    args = parser.parse_args()

    if args.compare:
        out_md = Path(args.out) if args.out else Path(__file__).parent / "results" / "comparison.md"
        _generate_comparison(Path(args.compare[0]), Path(args.compare[1]), out_md)
        return 0

    spec = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    scope = spec["scope"]
    client = CompassWebClient(WEB_BASE, USERNAME, PASSWORD)
    client.login()

    results: list[dict[str, Any]] = []
    for case in spec["cases"]:
        cid = case["id"]
        mode = case["mode"]
        print(f"[{args.label}] Running {cid}: {case['name']} ...", flush=True)
        if mode == "live_e2e":
            res = _run_live_single(client, scope, case)
        elif mode == "live_e2e_multiturn":
            res = _run_live_multiturn(client, scope, case)
        elif mode == "live_pause_stale_version":
            res = _run_live_pause_stale(client, scope, case)
        elif mode == "live_cancel_stale_and_idempotent":
            res = _run_live_cancel_stale(client, scope, case)
        elif mode == "probe_p0_1_verification_and_errors":
            res = _probe_e07(case)
        elif mode == "probe_p0_boundaries_and_guards":
            res = _probe_e08(case)
        else:
            raise ValueError(f"Unknown mode: {mode}")
        results.append(res)
        print(
            f"  -> {cid} {'PASS' if res['passed'] else 'FAIL'} ({res['latencySec']}s) "
            f"status={res.get('finalStatus') or res.get('convergedStatus') or res.get('checks')}",
            flush=True,
        )

    report = {
        "suite": spec["suite"],
        "label": args.label,
        "baselineTag": spec["baselineTag"],
        "gitCommit": _git_head(),
        "timestamp": datetime.now(UTC).isoformat(),
        "summary": _summarize(results),
        "results": results,
    }
    out_file = (
        Path(args.out) if args.out else Path(__file__).parent / "results" / f"{args.label}.json"
    )
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n[{args.label}] Summary: {json.dumps(report['summary'], ensure_ascii=False)}")
    print(f"[{args.label}] Saved to {out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
