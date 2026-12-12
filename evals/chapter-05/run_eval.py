#!/usr/bin/env python3
"""Reproducible evaluation runner for Chapter 05 Compass Agent Runtime P0 stability fixes.

Separates:
  - Live E2E cases (E01-E06): real HTTP runs against Compass Web/Agent with strict tool,
    business answer, and terminal state assertions (E05 strictly requires paused).
  - Real behavioral & isolated PostgreSQL fault probes (E07-E08): zero source-string
    inspection; executes real verify_open/capture_rls_scope/RunService/RuntimeStore/
    commands.control against real isolated PostgreSQL tables/roles & RLS policies.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SCRIPT_PATH = Path(__file__).resolve()
DEFAULT_ROOT = SCRIPT_PATH.parents[2]
TERMINAL_STATUSES = {"completed", "failed", "canceled", "cleanup_unconfirmed"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _csrf_token(cookie_value: str) -> str:
    digest = hmac.new(
        cookie_value.encode("utf-8"),
        b"compass-csrf-v1",
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _git_provenance(repo_root: Path) -> dict[str, Any]:
    def _git(*args: str) -> str:
        try:
            return subprocess.check_output(
                ["git", *args], cwd=repo_root, text=True, stderr=subprocess.DEVNULL
            ).strip()
        except Exception:
            return "unknown"

    full_sha = _git("rev-parse", "HEAD")
    short_sha = _git("rev-parse", "--short", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    status_lines = [line for line in _git("status", "--porcelain").splitlines() if line.strip()]
    agent_src_dirty = [line[3:] for line in status_lines if line[3:].startswith("apps/agent/src/")]
    return {
        "gitCommitFull": full_sha,
        "gitCommit": short_sha,
        "gitBranch": branch,
        "gitDirtyAgentSrc": bool(agent_src_dirty),
        "gitDirtyAgentSrcFiles": agent_src_dirty,
        "gitDirtyTotalCount": len(status_lines),
    }


def _dataset_fingerprint(pg_admin_dsn: str) -> dict[str, Any]:
    if not pg_admin_dsn:
        return {"available": False}
    try:
        import psycopg

        with psycopg.connect(pg_admin_dsn, connect_timeout=5) as conn:
            orders = conn.execute("SELECT count(*) FROM retail_course.order_header").fetchone()
            payments = conn.execute("SELECT count(*) FROM retail_course.payment").fetchone()
            geo = conn.execute("SELECT count(*) FROM retail_course.geo_area").fetchone()
            return {
                "available": True,
                "schema": "retail_course",
                "orderHeaderRows": int(orders[0]) if orders else 0,
                "paymentRows": int(payments[0]) if payments else 0,
                "geoAreaRows": int(geo[0]) if geo else 0,
            }
    except Exception as exc:
        return {"available": False, "error": type(exc).__name__}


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


def _extract_run_artifacts(
    msg_data: dict[str, Any], run_id: str
) -> tuple[list[str], str, str | None]:
    """Extract executed tool names, final assistant text, and diagnostic reason from messages."""
    tools: list[str] = []
    answer_text = ""
    diag_reason: str | None = None
    for packet in msg_data.get("packets", []):
        if packet.get("runId") != run_id:
            continue
        event = packet.get("event") or {}
        etype = event.get("type")
        payload = event.get("payload") or {}
        if etype == "message.upsert" and payload.get("role") == "assistant":
            text = (payload.get("content") or {}).get("text") or ""
            if text:
                answer_text = text
        elif etype == "view.upsert":
            kind = payload.get("kind")
            val = payload.get("value") or {}
            if kind == "execution.node" and val.get("kind") == "tool":
                tname = val.get("toolName") or val.get("name") or val.get("title")
                if tname:
                    tools.append(str(tname))
            elif kind == "timeline":
                inner = val.get("event") or {}
                inner_type = inner.get("type") or ""
                inner_payload = inner.get("payload") or {}
                if inner_type.startswith("tool."):
                    tname = inner_payload.get("toolName") or inner_payload.get("name")
                    if tname:
                        tools.append(str(tname))
                elif inner_type == "stream.extension":
                    rc = inner_payload.get("reasonCode")
                    if rc:
                        diag_reason = str(rc)
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq_tools = [t for t in tools if not (t in seen or seen.add(t))]
    return uniq_tools, answer_text, diag_reason


def _validate_business_assertions(
    case_id: str,
    tools: list[str],
    answer_text: str,
) -> dict[str, bool]:
    norm_text = answer_text.replace(",", "")
    if case_id == "E01":
        return {
            "non_empty_answer": len(answer_text.strip()) >= 20,
            "mentions_retail_analysis": any(
                kw in answer_text for kw in ("零售", "销售", "订单", "分析", "指标", "渠道")
            ),
        }
    if case_id == "E02":
        has_db_tool = any("database_query" in t or "查询" in t for t in tools)
        has_order_count = bool(re.search(r"(102606|111055|\d{5,6})", norm_text))
        has_amount = any(kw in answer_text for kw in ("¥", "元", "实付", "金额", "payable"))
        return {
            "called_database_query": has_db_tool,
            "contains_order_count": has_order_count,
            "contains_payable_amount": has_amount,
        }
    if case_id == "E04":
        has_metric_tool = any(
            any(k in t.lower() for k in ("metric", "semantic", "指标", "语义")) for t in tools
        )
        has_metric_content = any(
            kw in answer_text for kw in ("GMV", "实付", "指标", "成交", "口径")
        )
        return {
            "non_empty_answer": len(answer_text.strip()) >= 20,
            "metric_tool_or_definition": has_metric_tool or has_metric_content,
        }
    return {"non_empty_answer": bool(answer_text.strip())}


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
            "liveErrors": {
                "model_failed": 0,
                "source_access_denied_or_restricted": 0,
                "version_conflict_409": 0,
            },
        }
    run_id, session_id, _ = _extract_run_ids(submitted)
    final_run = client.wait_terminal(scope, str(session_id), str(run_id), case["timeoutSec"])
    elapsed = round(time.monotonic() - started, 2)
    run_status = final_run.get("status")
    reason_code = final_run.get("reasonCode")
    msg_status, msg_data = client.get_messages(scope, str(session_id))
    protected = "protected_view" in json.dumps(msg_data, ensure_ascii=False)
    tools, answer_text, diag_reason = _extract_run_artifacts(msg_data, str(run_id))
    biz_checks = _validate_business_assertions(case["id"], tools, answer_text)
    passed = (
        run_status == "completed"
        and msg_status == 200
        and not protected
        and all(biz_checks.values())
    )
    eff_reason = diag_reason or reason_code
    is_source_err = int(
        run_status == "failed"
        and eff_reason
        in {
            "source_access_denied",
            "database_access_denied",
            "restricted_run_result",
            "source_authorization_unavailable",
        }
    )
    is_model_err = int(run_status == "failed" and reason_code == "model_failed")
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
        "diagnosticReason": diag_reason,
        "version": final_run.get("version"),
        "toolsExecuted": tools,
        "answerLength": len(answer_text),
        "businessChecks": biz_checks,
        "protectedViewRedacted": protected,
        "liveErrors": {
            "model_failed": is_model_err,
            "source_access_denied_or_restricted": is_source_err,
            "version_conflict_409": 0,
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
            "liveErrors": {
                "model_failed": 0,
                "source_access_denied_or_restricted": 0,
                "version_conflict_409": 0,
            },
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
    t1_tools, t1_text, t1_diag = _extract_run_artifacts(msg_data, str(run1_id))
    t2_tools, t2_text, t2_diag = (
        _extract_run_artifacts(msg_data, str(run2_id)) if run2_id else ([], "", None)
    )
    biz_checks = {
        "turn1_called_database_query": any("database_query" in t or "查询" in t for t in t1_tools),
        "turn1_contains_payment_methods": any(
            kw in t1_text for kw in ("BANK_CARD", "WECHAT", "银行卡", "微信")
        ),
        "turn2_references_top_method": any(kw in t2_text for kw in ("BANK_CARD", "银行卡")),
        "turn2_skipped_db_requery": not any("database_query" in t for t in t2_tools),
    }
    passed = (
        run1_ok
        and fin2.get("status") == "completed"
        and msg_status == 200
        and not protected
        and all(biz_checks.values())
    )
    turns_info = [(fin1, t1_diag), (fin2, t2_diag)]
    src_errs = sum(
        1
        for fin, diag in turns_info
        if fin.get("status") == "failed"
        and (diag or fin.get("reasonCode"))
        in {
            "source_access_denied",
            "database_access_denied",
            "restricted_run_result",
            "source_authorization_unavailable",
        }
    )
    model_errs = sum(
        1
        for fin, _ in turns_info
        if fin.get("status") == "failed" and fin.get("reasonCode") == "model_failed"
    )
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
            "toolsExecuted": t1_tools,
        },
        "turn2": {
            "runId": run2_id,
            "status": fin2.get("status"),
            "reasonCode": fin2.get("reasonCode"),
            "toolsExecuted": t2_tools,
        },
        "businessChecks": biz_checks,
        "protectedViewRedacted": protected,
        "liveErrors": {
            "model_failed": model_errs,
            "source_access_denied_or_restricted": src_errs,
            "version_conflict_409": 0,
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
            "liveErrors": {
                "model_failed": 0,
                "source_access_denied_or_restricted": 0,
                "version_conflict_409": 0,
            },
        }
    run_id, session_id, init_ver = _extract_run_ids(sub)
    snap = _wait_for_progress_bump(client, scope, str(session_id), str(run_id))
    observed_ver = int(snap.get("version", init_ver))
    pause_st, pause_body = client.control_run(
        scope, str(run_id), "pause", expected_version=init_ver
    )
    dup_st, dup_body = client.control_run(scope, str(run_id), "pause", expected_version=init_ver)
    conflict_count = int(pause_st == 409 and "version_conflict" in str(pause_body)) + int(
        dup_st == 409 and "version_conflict" in str(dup_body)
    )
    converged = client.wait_terminal(
        scope,
        str(session_id),
        str(run_id),
        timeout_sec=30.0,
        stop_statuses={"paused", *TERMINAL_STATUSES},
    )
    # Clean up paused/active run after recording metrics so worker slots remain free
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
    # STRICT: E05 requires converged status == "paused" (never accepts "completed")
    passed = (
        observed_ver > init_ver
        and pause_st in (200, 202)
        and dup_st in (200, 202)
        and conflict_count == 0
        and converged.get("status") == "paused"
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
        "duplicatePauseBody": dup_body,
        "convergedStatus": converged.get("status"),
        "liveErrors": {
            "model_failed": 0,
            "source_access_denied_or_restricted": 0,
            "version_conflict_409": conflict_count,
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
            "liveErrors": {
                "model_failed": 0,
                "source_access_denied_or_restricted": 0,
                "version_conflict_409": 0,
            },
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
    second_ok = cancel2_st in (200, 202) or (
        cancel2_st == 409 and (cancel2_body.get("error") or {}).get("code") == "run_terminal"
    )
    passed = (
        observed_ver > init_ver
        and cancel1_st in (200, 202)
        and second_ok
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
        "liveErrors": {
            "model_failed": 0,
            "source_access_denied_or_restricted": 0,
            "version_conflict_409": conflict_count,
        },
    }


def _explain_actual_rows(conn: Any, query: str) -> int:
    row = conn.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}").fetchone()
    plan_root = row[0][0]["Plan"]

    def _walk(node: dict[str, Any]) -> int:
        # Count rows actually read from base relations (Seq Scan / Index Scan / Bitmap Heap Scan)
        total = 0
        ntype = node.get("Node Type", "")
        if "Scan" in ntype:
            total += int(node.get("Actual Rows", 0)) * int(node.get("Actual Loops", 1))
            total += int(node.get("Rows Removed by Filter", 0)) * int(node.get("Actual Loops", 1))
        for child in node.get("Plans", []):
            total += _walk(child)
        return total

    return _walk(plan_root)


def _run_async_under_test(source_access_mod: Any, coro: Any) -> Any:
    runner = getattr(source_access_mod, "run_async", None)
    if callable(runner):
        return runner(coro)
    return asyncio.run(coro)


def _probe_e07_real_pg(case: dict[str, Any], pg_admin_dsn: str) -> dict[str, Any]:
    """Real isolated-PostgreSQL & runtime behavior probe for P0-1 (zero inspect.getsource)."""
    started = time.monotonic()
    import psycopg
    from compass_agent.context_runtime import source_access
    from compass_agent.data_connections.transport import AuthorizedDatabaseBinding
    from compass_agent.harness.autonomy import AutonomyLimits
    from compass_agent.models.errors import MESSAGES, ModelError
    from compass_agent.runtime.control import OwnerKey, RunRegistry
    from compass_agent.runtime.service import RunService
    from compass_agent.schemas import (
        AnalysisRunInput,
        RunFailed,
        TenantScope,
        ToolCall,
        ToolCallFunction,
        TrustedContext,
    )
    from compass_agent.semantic import service as semantic_service
    from compass_agent.tools.builtin.database_query import DatabaseResult, query_database_live
    from compass_agent.tools.contracts import ResourceUnconfirmed
    from psycopg import sql as pg_sql
    from pydantic import SecretStr

    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}
    benchmark: dict[str, Any] = {}

    # --- A. _verified_read 503 vs 403 runtime classification ---
    orig_sleep = source_access.time.sleep
    source_access.time.sleep = lambda _s: None
    try:
        try:
            source_access._verified_read(
                lambda: (_ for _ in ()).throw(psycopg.InterfaceError("ProactorEventLoop"))
            )
            checks["interface_error_raises_503"] = False
        except ModelError as err:
            checks["interface_error_raises_503"] = (
                err.status == 503 and err.code == "source_authorization_unavailable"
            )
        except Exception:
            checks["interface_error_raises_503"] = False

        try:
            source_access._verified_read(lambda: (_ for _ in ()).throw(ResourceUnconfirmed()))
            checks["resource_unconfirmed_raises_503"] = False
        except ModelError as err:
            checks["resource_unconfirmed_raises_503"] = (
                err.status == 503 and err.code == "source_authorization_unavailable"
            )
        except Exception:
            checks["resource_unconfirmed_raises_503"] = False

        checks["insufficient_privilege_returns_false"] = (
            source_access._verified_read(
                lambda: (_ for _ in ()).throw(
                    psycopg.errors.InsufficientPrivilege("permission denied")
                )
            )
            is False
        )
    finally:
        source_access.time.sleep = orig_sleep

    # --- B. Real RunService._run() source error vs real model error behavior ---
    ctx = TrustedContext(
        actor_user_id=uuid.uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid.uuid4(), workspace_id=uuid.uuid4()),
        purpose="chat",
    )
    cmd_in = AnalysisRunInput.model_validate(
        {
            "requestId": str(uuid.uuid4()),
            "question": "统计总订单数",
            "selection": {"mode": "fixed", "provider_id": str(uuid.uuid4())},
        }
    )

    class _StubRunService(RunService):
        def __init__(self, to_raise: Exception) -> None:
            self._to_raise = to_raise
            self.autonomy_limits = AutonomyLimits()
            self.autonomy_profiles = None

        async def _discover_tools(self, context: Any, control: Any, journal: Any) -> Any:
            del context, control, journal
            raise self._to_raise

    async def _invoke_run_service(err: Exception) -> Any:
        ctrl = RunRegistry().register(OwnerKey.from_context(ctx), lifetime_s=10)
        return await _StubRunService(err)._run(cmd_in, ctx, ctrl, lambda _e: None, verifiers=())

    try:
        res_src = _run_async_under_test(
            source_access,
            _invoke_run_service(
                ModelError("source_access_denied", 403, reason_code="database_access_denied")
            ),
        )
        res_mdl = _run_async_under_test(
            source_access,
            _invoke_run_service(ModelError("model_unavailable_upstream", 502)),
        )
        checks["run_service_source_error_and_reason_code"] = (
            isinstance(res_src, RunFailed)
            and res_src.error_code == "internal_error"
            and getattr(res_src, "_failure_reason", None) == "database_access_denied"
            and "_failure_reason" not in res_src.model_dump(by_alias=True)
            and isinstance(res_mdl, RunFailed)
            and res_mdl.error_code == "model_failed"
            and getattr(res_mdl, "_failure_reason", None) is None
        )
    except Exception as exc:
        checks["run_service_source_error_and_reason_code"] = False
        details["run_service_error"] = f"{type(exc).__name__}: {exc}"

    checks["messages_cover_source_and_control_codes"] = all(
        k in MESSAGES
        for k in (
            "source_access_denied",
            "source_authorization_unavailable",
            "state_conflict",
            "run_terminal",
        )
    )

    # --- C. Real isolated PostgreSQL verification & scan benchmark ---
    if not pg_admin_dsn:
        for key in (
            "pg_non_rls_survives_data_mutation",
            "pg_column_revoke_denied_immediately",
            "pg_rls_all_regions_survives_mutation",
            "pg_rls_region_revocation_denied_immediately",
        ):
            checks[key] = False
        details["pg_error"] = "COMPASS_EVAL_PG_ADMIN_DSN not set"
    else:
        suffix = secrets.token_hex(4)
        schema = f"eval_p0_iso_{suffix}"
        role_all = f"eval_p0_all_{suffix}"
        role_r12 = f"eval_p0_r12_{suffix}"
        role_pw = secrets.token_hex(12)
        parsed = psycopg.conninfo.conninfo_to_dict(pg_admin_dsn)
        host = parsed.get("host", "127.0.0.1")
        port = parsed.get("port", "55432")
        dbname = parsed.get("dbname", "compass_retail")
        dsn_all = f"postgresql://{role_all}:{role_pw}@{host}:{port}/{dbname}"
        dsn_r12 = f"postgresql://{role_r12}:{role_pw}@{host}:{port}/{dbname}"

        def _make_binding(dsn_str: str, role_name: str, conn_id: uuid.UUID) -> Any:
            return AuthorizedDatabaseBinding(
                connection_id=conn_id,
                tenant_id=ctx.scope.tenant_id,
                workspace_id=ctx.scope.workspace_id,
                role=role_name,
                revision=1,
                dsn=SecretStr(dsn_str),
            )

        def _make_fake_store(
            run_id: uuid.UUID,
            session_id: uuid.UUID,
            offer_id: uuid.UUID,
            payload_data: dict[str, Any],
        ) -> Any:
            offer_row = SimpleNamespace(
                kind="open",
                run_id=run_id,
                session_id=session_id,
                owner_id=ctx.actor_user_id,
                private_payload=b"sealed",
            )

            class _Tx:
                def get(self, _cls: Any, key: Any) -> Any:
                    return offer_row if key == offer_id else None

            @contextmanager
            def _tx() -> Any:
                yield _Tx()

            return SimpleNamespace(
                engine=None,
                source_settings=None,
                read_run=lambda rid, _c: SimpleNamespace(id=rid, session_id=session_id),
                transaction=_tx,
                private=SimpleNamespace(open=lambda _r, _k, _raw: payload_data),
            )

        orig_dc = semantic_service.DataConnections
        try:
            with psycopg.connect(pg_admin_dsn, autocommit=True) as admin:
                admin.execute(pg_sql.SQL("CREATE SCHEMA {}").format(pg_sql.Identifier(schema)))
                for rname in (role_all, role_r12):
                    admin.execute(
                        pg_sql.SQL(
                            "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                            "NOCREATEROLE NOINHERIT NOBYPASSRLS"
                        ).format(pg_sql.Identifier(rname), pg_sql.Literal(role_pw))
                    )
                    admin.execute(
                        pg_sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                            pg_sql.Identifier(dbname), pg_sql.Identifier(rname)
                        )
                    )
                    admin.execute(
                        pg_sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                            pg_sql.Identifier(schema), pg_sql.Identifier(rname)
                        )
                    )
                s_id = pg_sql.Identifier(schema)
                # Non-RLS table
                admin.execute(
                    pg_sql.SQL(
                        "CREATE TABLE {}.plain_metrics "
                        "(id int primary key, val int, secret_note text)"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "INSERT INTO {}.plain_metrics VALUES "
                        "(1, 100, 's1'), (2, 200, 's2'), (3, 300, 's3')"
                    ).format(s_id)
                )
                # RLS metadata + dimension + fact tables
                admin.execute(
                    pg_sql.SQL("CREATE TABLE {}.tenant (tenant_id smallint)").format(s_id)
                )
                admin.execute(pg_sql.SQL("INSERT INTO {}.tenant VALUES (101)").format(s_id))
                admin.execute(
                    pg_sql.SQL(
                        "CREATE TABLE {}.geo_area "
                        "(tenant_id smallint, geo_id bigint, geo_level text, region_id bigint)"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "INSERT INTO {}.geo_area VALUES "
                        "(101, 1, 'REGION', 1), (101, 2, 'REGION', 2), (101, 3, 'REGION', 3), "
                        "(101, 101, 'CITY', 1), (101, 102, 'CITY', 2)"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "CREATE TABLE {}.order_header ("
                        "order_id int primary key, tenant_id smallint, "
                        "region_id bigint, amount int)"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "INSERT INTO {}.order_header "
                        "SELECT g, 101, mod(g - 1, 3) + 1, g * 10 FROM generate_series(1, 300) g"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "CREATE TABLE {}.principal "
                        "(db_role text, tenant_id smallint, all_regions boolean)"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "CREATE TABLE {}.principal_region "
                        "(db_role text, tenant_id smallint, region_id bigint)"
                    ).format(s_id)
                )
                admin.execute(
                    pg_sql.SQL(
                        "INSERT INTO {}.principal VALUES (%s, 101, true), (%s, 101, false)"
                    ).format(s_id),
                    (role_all, role_r12),
                )
                admin.execute(
                    pg_sql.SQL(
                        "INSERT INTO {}.principal_region VALUES (%s, 101, 1), (%s, 101, 2)"
                    ).format(s_id),
                    (role_r12, role_r12),
                )
                admin.execute(
                    pg_sql.SQL(
                        "CREATE FUNCTION {}.allowed(t smallint, r bigint) RETURNS boolean "
                        "LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$ "
                        "SELECT EXISTS(SELECT 1 FROM {}.principal p "
                        "WHERE p.db_role = session_user AND p.tenant_id = t AND ("
                        "r IS NULL OR p.all_regions OR EXISTS("
                        "SELECT 1 FROM {}.principal_region pr "
                        "WHERE pr.db_role = p.db_role AND pr.tenant_id = t "
                        "AND pr.region_id = r))) $$"
                    ).format(s_id, s_id, s_id)
                )
                for rname in (role_all, role_r12):
                    r_id = pg_sql.Identifier(rname)
                    admin.execute(
                        pg_sql.SQL(
                            "GRANT EXECUTE ON FUNCTION {}.allowed(smallint, bigint) TO {}"
                        ).format(s_id, r_id)
                    )
                    admin.execute(
                        pg_sql.SQL(
                            "GRANT SELECT (id, val, secret_note) ON {}.plain_metrics TO {}"
                        ).format(s_id, r_id)
                    )
                    for tbl in ("tenant", "geo_area", "order_header"):
                        admin.execute(
                            pg_sql.SQL("GRANT SELECT ON {}.{} TO {}").format(
                                s_id, pg_sql.Identifier(tbl), r_id
                            )
                        )
                # Enable & force RLS on geo_area and order_header
                for tbl in ("geo_area", "order_header"):
                    t_id = pg_sql.Identifier(tbl)
                    admin.execute(
                        pg_sql.SQL("ALTER TABLE {}.{} ENABLE ROW LEVEL SECURITY").format(s_id, t_id)
                    )
                    admin.execute(
                        pg_sql.SQL("ALTER TABLE {}.{} FORCE ROW LEVEL SECURITY").format(s_id, t_id)
                    )
                    admin.execute(
                        pg_sql.SQL(
                            "CREATE POLICY source_scope ON {}.{} FOR SELECT "
                            "USING ({}.allowed(tenant_id, region_id))"
                        ).format(s_id, t_id, s_id)
                    )

                # Helper to run real query_database_live and build offer payload
                async def _exec_initial_query(binding: Any, sql_text: str) -> DatabaseResult:
                    ctrl = RunRegistry().register(OwnerKey.from_context(ctx), lifetime_s=10)
                    call = ToolCall(
                        id="initial",
                        function=ToolCallFunction(
                            name="database_query",
                            arguments=json.dumps({"op": "query", "sql": sql_text}),
                        ),
                    )
                    res = await query_database_live(call, binding, ctrl)
                    assert isinstance(res, DatabaseResult), f"Initial query failed: {res}"
                    return res

                conn_id = uuid.uuid4()
                b_all = _make_binding(dsn_all, role_all, conn_id)
                b_r12 = _make_binding(dsn_r12, role_r12, conn_id)

                # 1) Non-RLS: data mutation resilience + column revoke immediate denial
                plain_sql = f"SELECT id, val, secret_note FROM {schema}.plain_metrics ORDER BY id"
                try:
                    init_plain = _run_async_under_test(
                        source_access, _exec_initial_query(b_all, plain_sql)
                    )
                    run_id, session_id, offer_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
                    plain_payload: dict[str, Any] = {
                        "connection": str(conn_id),
                        "revision": 1,
                        "query": {"op": "query", "sql": plain_sql},
                        "fingerprint": semantic_service.open_digest(init_plain),
                    }
                    if (
                        isinstance(init_plain.source_ref, dict)
                        and "rlsScope" in init_plain.source_ref
                    ):
                        plain_payload["rls_scope"] = init_plain.source_ref["rlsScope"]
                    store_plain = _make_fake_store(run_id, session_id, offer_id, plain_payload)
                    semantic_service.DataConnections = lambda _e, _s: SimpleNamespace(
                        bindings_for_run=lambda _sc: [b_all]
                    )
                    ref_plain = {
                        "kind": "semantic_open",
                        "run": str(run_id),
                        "offer": str(offer_id),
                    }

                    # Mutate underlying data!
                    admin.execute(
                        pg_sql.SQL("INSERT INTO {}.plain_metrics VALUES (4, 400, 's4')").format(
                            s_id
                        )
                    )
                    t0 = time.perf_counter()
                    ok_after_mut = _run_async_under_test(
                        source_access, semantic_service.verify_open(store_plain, ctx, ref_plain)
                    )
                    t_non_rls_ms = round((time.perf_counter() - t0) * 1000, 2)
                    checks["pg_non_rls_survives_data_mutation"] = ok_after_mut is True

                    with psycopg.connect(dsn_all) as rc:
                        non_rls_rows = _explain_actual_rows(
                            rc, f"SELECT 1 FROM ({plain_sql}) AS _compass_auth_check WHERE false"
                        )
                    benchmark["nonRls"] = {
                        "verifyLatencyMs": t_non_rls_ms,
                        "businessRowsScanned": non_rls_rows,
                        "queriesPerVerify": 2,
                    }

                    # Revoke column SELECT on secret_note -> must deny immediately
                    admin.execute(
                        pg_sql.SQL(
                            "REVOKE SELECT (secret_note) ON {}.plain_metrics FROM {}"
                        ).format(s_id, pg_sql.Identifier(role_all))
                    )
                    ok_after_revoke = _run_async_under_test(
                        source_access, semantic_service.verify_open(store_plain, ctx, ref_plain)
                    )
                    checks["pg_column_revoke_denied_immediately"] = ok_after_revoke is False
                except Exception as exc:
                    checks["pg_non_rls_survives_data_mutation"] = False
                    checks["pg_column_revoke_denied_immediately"] = False
                    details["pg_non_rls_error"] = f"{type(exc).__name__}: {exc}"

                # 2) RLS all_regions=true: survives data mutation + 0 fact rows scanned
                rls_sql = (
                    f"SELECT region_id, count(*) AS cnt FROM {schema}.order_header "
                    "GROUP BY region_id"
                )
                try:
                    init_rls_all = _run_async_under_test(
                        source_access, _exec_initial_query(b_all, rls_sql)
                    )
                    run_id, session_id, offer_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
                    rls_all_payload: dict[str, Any] = {
                        "connection": str(conn_id),
                        "revision": 1,
                        "query": {"op": "query", "sql": rls_sql},
                        "fingerprint": semantic_service.open_digest(init_rls_all),
                    }
                    if (
                        isinstance(init_rls_all.source_ref, dict)
                        and "rlsScope" in init_rls_all.source_ref
                    ):
                        rls_all_payload["rls_scope"] = init_rls_all.source_ref["rlsScope"]
                    store_rls_all = _make_fake_store(run_id, session_id, offer_id, rls_all_payload)
                    semantic_service.DataConnections = lambda _e, _s: SimpleNamespace(
                        bindings_for_run=lambda _sc: [b_all]
                    )
                    ref_rls_all = {
                        "kind": "semantic_open",
                        "run": str(run_id),
                        "offer": str(offer_id),
                    }

                    admin.execute(
                        pg_sql.SQL("INSERT INTO {}.order_header VALUES (301, 101, 1, 999)").format(
                            s_id
                        )
                    )
                    t0 = time.perf_counter()
                    ok_rls_all = _run_async_under_test(
                        source_access, semantic_service.verify_open(store_rls_all, ctx, ref_rls_all)
                    )
                    t_rls_all_ms = round((time.perf_counter() - t0) * 1000, 2)
                    checks["pg_rls_all_regions_survives_mutation"] = ok_rls_all is True
                    with psycopg.connect(dsn_all) as rc:
                        fact_rows = _explain_actual_rows(
                            rc, f"SELECT 1 FROM ({rls_sql}) AS _compass_auth_check WHERE false"
                        )
                        tenant_rows = _explain_actual_rows(
                            rc, f"SELECT tenant_id FROM {schema}.tenant"
                        )
                    benchmark["rlsAllRegions"] = {
                        "verifyLatencyMs": t_rls_all_ms,
                        "factRowsScanned": fact_rows,
                        "metadataDimRowsScanned": tenant_rows,
                        "queriesPerVerify": 4,
                    }
                except Exception as exc:
                    checks["pg_rls_all_regions_survives_mutation"] = False
                    details["pg_rls_all_error"] = f"{type(exc).__name__}: {exc}"

                # 3) RLS region-restricted: dim vs fact benchmark + live region revocation
                try:
                    init_r12 = _run_async_under_test(
                        source_access, _exec_initial_query(b_r12, rls_sql)
                    )
                    run_id, session_id, offer_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
                    r12_payload: dict[str, Any] = {
                        "connection": str(conn_id),
                        "revision": 1,
                        "query": {"op": "query", "sql": rls_sql},
                        "fingerprint": semantic_service.open_digest(init_r12),
                    }
                    if isinstance(init_r12.source_ref, dict) and "rlsScope" in init_r12.source_ref:
                        r12_payload["rls_scope"] = init_r12.source_ref["rlsScope"]
                    store_r12 = _make_fake_store(run_id, session_id, offer_id, r12_payload)
                    semantic_service.DataConnections = lambda _e, _s: SimpleNamespace(
                        bindings_for_run=lambda _sc: [b_r12]
                    )
                    ref_r12 = {"kind": "semantic_open", "run": str(run_id), "offer": str(offer_id)}

                    t0 = time.perf_counter()
                    ok_before_revoke = _run_async_under_test(
                        source_access, semantic_service.verify_open(store_r12, ctx, ref_r12)
                    )
                    t_r12_ms = round((time.perf_counter() - t0) * 1000, 2)
                    with psycopg.connect(dsn_r12) as rc:
                        fact_rows_r12 = _explain_actual_rows(
                            rc, f"SELECT 1 FROM ({rls_sql}) AS _compass_auth_check WHERE false"
                        )
                        geo_dim_rows = _explain_actual_rows(
                            rc,
                            f"SELECT DISTINCT region_id FROM {schema}.geo_area "
                            "WHERE geo_level = 'REGION' AND region_id IS NOT NULL "
                            "ORDER BY region_id LIMIT 1025",
                        )
                        baseline_full_fact_rows = _explain_actual_rows(rc, rls_sql)
                    benchmark["rlsRegionRestricted"] = {
                        "verifyLatencyMs": t_r12_ms,
                        "factRowsScanned": fact_rows_r12,
                        "geoAreaDimRowsScanned": geo_dim_rows,
                        "baselineFullSqlFactRowsScanned": baseline_full_fact_rows,
                        "queriesPerVerify": 5,
                    }

                    # Revoke region 1 in PostgreSQL -> verify_open MUST return False immediately!
                    admin.execute(
                        pg_sql.SQL(
                            "DELETE FROM {}.principal_region WHERE db_role = %s AND region_id = 1"
                        ).format(s_id),
                        (role_r12,),
                    )
                    ok_after_region_revoke = _run_async_under_test(
                        source_access, semantic_service.verify_open(store_r12, ctx, ref_r12)
                    )
                    checks["pg_rls_region_revocation_denied_immediately"] = (
                        ok_before_revoke is True and ok_after_region_revoke is False
                    )
                except Exception as exc:
                    checks["pg_rls_region_revocation_denied_immediately"] = False
                    details["pg_rls_r12_error"] = f"{type(exc).__name__}: {exc}"
        finally:
            semantic_service.DataConnections = orig_dc
            try:
                with psycopg.connect(pg_admin_dsn, autocommit=True) as admin:
                    admin.execute(
                        pg_sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                            pg_sql.Identifier(schema)
                        )
                    )
                    for rname in (role_all, role_r12):
                        admin.execute(
                            pg_sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(
                                pg_sql.Identifier(dbname), pg_sql.Identifier(rname)
                            )
                        )
                        admin.execute(
                            pg_sql.SQL("DROP ROLE IF EXISTS {}").format(pg_sql.Identifier(rname))
                        )
            except Exception:
                pass

    passed = all(checks.values())
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": round(time.monotonic() - started, 3),
        "checks": checks,
        "pgBenchmark": benchmark,
        "details": details,
    }


def _probe_e08_behavior(case: dict[str, Any]) -> dict[str, Any]:
    """Real runtime behavior probe for >64 refs, 503 isolation, and control concurrency."""
    started = time.monotonic()

    from compass_agent.context_runtime import source_access
    from compass_agent.models.errors import ModelError
    from compass_agent.runtime import commands
    from compass_agent.runtime import store as store_mod
    from compass_agent.schemas import ControlCommand, TenantScope, TrustedContext
    from compass_agent.semantic import results as semantic_results

    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}
    ctx = TrustedContext(
        actor_user_id=uuid.uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid.uuid4(), workspace_id=uuid.uuid4()),
        purpose="chat",
    )

    # 1. >64 refs fallback produces valid transient (epoch + capturedAt) & metadata compacts
    epoch = uuid.uuid4()
    fake_store = SimpleNamespace(require_epoch=lambda _r, _e: None)
    fake_msg = SimpleNamespace(source_refs=[])
    fake_run = SimpleNamespace(id=uuid.uuid4(), config_snapshot={"contextRuntime": True})
    orig_assistant = source_access.assistant_message
    try:
        source_access.assistant_message = lambda _tx, _rid: fake_msg
        meta_refs = [
            {
                "kind": "metadata",
                "tenant": "t1",
                "workspace": "w1",
                "connection": "c1",
                "revision": 1,
                "role": "ro",
                "columns": {f"retail_course.t{i}": ["id"]},
            }
            for i in range(70)
        ]
        source_access.record_sources_locked(fake_store, None, fake_run, meta_refs, epoch)
        compacted_ok = (
            len(fake_msg.source_refs) == 1 and fake_msg.source_refs[0]["kind"] == "metadata"
        )

        fake_msg.source_refs = []
        docs = [{"kind": "document", "document_id": f"doc-{i}"} for i in range(70)]
        source_access.record_sources_locked(fake_store, None, fake_run, docs, epoch)
        saved = fake_msg.source_refs
        transient_ok = (
            len(saved) == 1
            and saved[0].get("kind") == "transient"
            and saved[0].get("epoch") == str(epoch)
            and bool(saved[0].get("capturedAt"))
            and source_access.allows(None, ctx, saved, epoch=epoch) is True
        )
        checks["over_64_refs_compaction_and_valid_transient"] = compacted_ok and transient_ok
    except Exception as exc:
        checks["over_64_refs_compaction_and_valid_transient"] = False
        details["refs_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        source_access.assistant_message = orig_assistant

    # 2. Real RuntimeStore.history_command() 503 isolation
    run_id, session_id = uuid.uuid4(), uuid.uuid4()
    old_bad = SimpleNamespace(id=uuid.uuid4(), config_snapshot={"contextRuntime": True})
    old_good = SimpleNamespace(id=uuid.uuid4(), config_snapshot={"contextRuntime": True})
    cur_run = SimpleNamespace(
        id=run_id,
        session_id=session_id,
        ordinal=3,
        config_snapshot={
            "contextRuntime": True,
            "context": ctx.model_dump(mode="json"),
            "command": {
                "requestId": str(uuid.uuid4()),
                "question": "新问题",
                "selection": {"mode": "fixed", "provider_id": str(uuid.uuid4())},
            },
        },
    )
    session_obj = SimpleNamespace(id=session_id, context_start_ordinal=1)
    msg_map = {
        old_bad.id: [
            SimpleNamespace(public_content={"text": "旧问题1"}),
            SimpleNamespace(
                public_content={"text": "旧回答1"}, source_refs=[{"kind": "semantic_open"}]
            ),
        ],
        old_good.id: [
            SimpleNamespace(public_content={"text": "旧问题2"}),
            SimpleNamespace(public_content={"text": "旧回答2"}, source_refs=[{"kind": "metadata"}]),
        ],
    }

    class _HistTx:
        def __init__(self) -> None:
            self.call = 0

        def __enter__(self) -> _HistTx:
            return self

        def __exit__(self, *_a: Any) -> bool:
            return False

        def begin(self) -> _HistTx:
            return self

        def get(self, _cls: Any, key: Any) -> Any:
            return cur_run if key == run_id else session_obj

        def scalars(self, _stmt: Any) -> Any:
            self.call += 1
            if self.call == 1:
                return SimpleNamespace(all=lambda: [old_good, old_bad])
            if self.call == 2:
                return SimpleNamespace(all=lambda: msg_map[old_bad.id])
            return SimpleNamespace(all=lambda: msg_map[old_good.id])

    orig_session = store_mod.Session
    orig_allows = source_access.allows
    orig_final_text = source_access.final_text
    orig_asst = source_access.assistant_message
    try:
        store_mod.Session = lambda _engine: _HistTx()
        source_access.allows = lambda _s, _t, refs, **_kw: (
            (_ for _ in ()).throw(ModelError("source_authorization_unavailable", 503))
            if refs and refs[0]["kind"] == "semantic_open"
            else True
        )
        source_access.final_text = lambda _s, _tx, _rid: "最终回答2"
        source_access.assistant_message = lambda _tx, _rid: SimpleNamespace(source_refs=[])
        cmd = store_mod.RuntimeStore.history_command(SimpleNamespace(engine=None), run_id)
        checks["history_command_503_isolation_behavior"] = (
            len(cmd.history) == 1 and cmd.history[0].answer == "最终回答2"
        )
    except Exception as exc:
        checks["history_command_503_isolation_behavior"] = False
        details["history_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        store_mod.Session = orig_session
        source_access.allows = orig_allows
        source_access.final_text = orig_final_text
        source_access.assistant_message = orig_asst

    # 3. visible() propagates 503 while list_results() isolates 503 per item
    orig_res_allows = semantic_results.allows
    try:
        semantic_results.allows = lambda *_a, **_kw: (_ for _ in ()).throw(
            ModelError("source_authorization_unavailable", 503)
        )
        row = SimpleNamespace(
            offer_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            owner_id=ctx.actor_user_id,
            status="active",
            private_payload=b"sealed",
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        vis_propagated = False
        try:
            semantic_results.visible(None, ctx, row, {"refs": [{"kind": "semantic_open"}]})
        except ModelError as err:
            vis_propagated = err.status == 503

        @contextmanager
        def _res_tx() -> Any:
            yield SimpleNamespace(scalars=lambda _q: SimpleNamespace(all=lambda: [row]))

        fstore = SimpleNamespace(
            read_run=lambda _r, _c: SimpleNamespace(
                status="completed", config_snapshot={"contextRuntime": {"registry": True}}
            ),
            transaction=_res_tx,
            private=SimpleNamespace(
                open=lambda _r, _k, _raw: {
                    "refs": [{"kind": "semantic_open"}],
                    "recommendation": {"fields": {"name": "GMV"}},
                }
            ),
        )
        listed = semantic_results.list_results(fstore, ctx, row.run_id)
        checks["list_results_503_isolation_and_visible_propagates"] = vis_propagated and (
            listed == {"items": []}
        )
    except Exception as exc:
        checks["list_results_503_isolation_and_visible_propagates"] = False
        details["list_results_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        semantic_results.allows = orig_res_allows

    # 4. Real commands.control(): cross-epoch pause/cancel, dup requestId, concurrent resume
    class _EmptyScalars:
        def all(self) -> list[Any]:
            return []

        def __iter__(self) -> Any:
            return iter(())

    class _CtrlStore:
        def __init__(self, run_obj: Any) -> None:
            self.session = SimpleNamespace(id=uuid.uuid4())
            self.run = run_obj
            self.scheduler = None
            self.distributed = False
            self.ready = True
            self.commands: dict[Any, Any] = {}
            self.outbox_calls = 0

        @contextmanager
        def transaction(self, *, admission: bool = False) -> Any:
            del admission
            yield self

        def command(self, _tx: Any, _ctx: Any, request_id: Any, _payload: Any) -> Any:
            return self.commands.get(request_id)

        def lock(self, _tx: Any, _run_id: Any, _ctx: Any) -> tuple[Any, Any]:
            return self.session, self.run

        def outbox(self, _tx: Any, _session: Any, run_obj: Any, _events: Any) -> None:
            self.outbox_calls += 1
            run_obj.version += 1

        def record_command(
            self,
            _tx: Any,
            _ctx: Any,
            request_id: Any,
            _kind: Any,
            _payload: Any,
            _sid: Any,
            _rid: Any,
            result: Any,
        ) -> None:
            self.commands[request_id] = SimpleNamespace(response=result)

        def scalar(self, _q: Any) -> Any:
            return None

        def scalars(self, _q: Any) -> Any:
            return _EmptyScalars()

    try:
        run_obj = SimpleNamespace(
            id=uuid.uuid4(),
            version=10,
            status="running",
            control_intent=None,
            recovery_status="ready",
            cleanup_status="none",
            execution_epoch=uuid.uuid4(),
            reason_code=None,
            finished_at=None,
        )
        cstore = _CtrlStore(run_obj)
        # Cross-epoch stale pause + exact requestId replay + new-requestId duplicate intent
        run_obj.execution_epoch = uuid.uuid4()
        p_cmd = ControlCommand(requestId=uuid.uuid4(), expectedVersion=1)
        p1 = commands.control(cstore, run_obj.id, "pause", p_cmd, ctx)
        p_replay = commands.control(cstore, run_obj.id, "pause", p_cmd, ctx)
        p_dup = commands.control(
            cstore,
            run_obj.id,
            "pause",
            ControlCommand(requestId=uuid.uuid4(), expectedVersion=1),
            ctx,
        )
        # Cross-epoch stale cancel + duplicate intent
        run_obj.execution_epoch = uuid.uuid4()
        c1 = commands.control(
            cstore,
            run_obj.id,
            "cancel",
            ControlCommand(requestId=uuid.uuid4(), expectedVersion=1),
            ctx,
        )
        c_dup = commands.control(
            cstore,
            run_obj.id,
            "cancel",
            ControlCommand(requestId=uuid.uuid4(), expectedVersion=1),
            ctx,
        )
        checks["control_cross_epoch_pause_cancel_and_idempotency"] = (
            p1["version"] == 11
            and p_replay == p1
            and p_dup.get("code") == "pause_requested"
            and p_dup["version"] == 11
            and c1["status"] == "cancelling"
            and c_dup.get("code") == "cancel_requested"
            and cstore.outbox_calls == 2
        )

        # Strict guardrails: ahead version, terminal cancel, concurrent resume, non-running pause
        ahead_409 = False
        try:
            commands.control(
                cstore,
                run_obj.id,
                "cancel",
                ControlCommand(requestId=uuid.uuid4(), expectedVersion=99),
                ctx,
            )
        except ModelError as err:
            ahead_409 = err.status == 409 and err.code == "version_conflict"

        run_obj.status = "completed"
        term_409 = False
        try:
            commands.control(
                cstore,
                run_obj.id,
                "cancel",
                ControlCommand(requestId=uuid.uuid4(), expectedVersion=1),
                ctx,
            )
        except ModelError as err:
            term_409 = err.status == 409 and err.code == "run_terminal"

        run_obj.status = "paused"
        run_obj.execution_epoch = None
        cur_v = run_obj.version
        res1 = commands.control(
            cstore,
            run_obj.id,
            "resume",
            ControlCommand(requestId=uuid.uuid4(), expectedVersion=cur_v),
            ctx,
        )
        res_conflict = False
        try:
            commands.control(
                cstore,
                run_obj.id,
                "resume",
                ControlCommand(requestId=uuid.uuid4(), expectedVersion=cur_v),
                ctx,
            )
        except ModelError as err:
            res_conflict = err.status == 409 and err.code == "version_conflict"

        checks["control_strict_guardrails_and_concurrent_resume"] = (
            ahead_409 and term_409 and res1["version"] == cur_v + 1 and res_conflict
        )
    except Exception as exc:
        checks["control_cross_epoch_pause_cancel_and_idempotency"] = False
        checks["control_strict_guardrails_and_concurrent_resume"] = False
        details["control_error"] = f"{type(exc).__name__}: {exc}"

    passed = all(checks.values())
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "latencySec": round(time.monotonic() - started, 3),
        "checks": checks,
        "details": details,
    }


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    e2e = [r for r in results if r["id"] in {"E01", "E02", "E03", "E04", "E05", "E06"}]
    normal = [r for r in e2e if r["category"] == "normal"]
    control = [r for r in e2e if r["category"] == "fault_boundary"]
    probes = [r for r in results if r["id"] in {"E07", "E08"}]

    total_checks = sum(len(r.get("checks") or {}) for r in probes)
    passed_checks = sum(sum(1 for ok in (r.get("checks") or {}).values() if ok) for r in probes)
    latencies = [r["latencySec"] for r in normal if isinstance(r.get("latencySec"), (int, float))]
    e2e_passed = sum(1 for r in e2e if r.get("passed"))
    normal_passed = sum(1 for r in normal if r.get("passed"))
    control_passed = sum(1 for r in control if r.get("passed"))
    probes_passed = sum(1 for r in probes if r.get("passed"))
    total_passed = sum(1 for r in results if r.get("passed"))

    return {
        "totalCases": len(results),
        "passedCases": total_passed,
        "overallPassRate": round(total_passed / len(results) * 100, 1) if results else 0.0,
        "liveE2E": {
            "totalCases": len(e2e),
            "passedCases": e2e_passed,
            "passRate": round(e2e_passed / len(e2e) * 100, 1) if e2e else 0.0,
            "normalSuccessRate": round(normal_passed / len(normal) * 100, 1) if normal else 0.0,
            "controlConvergenceRate": (
                round(control_passed / len(control) * 100, 1) if control else 0.0
            ),
            "avgNormalLatencySec": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            "liveErrorEvents": {
                "model_failed": sum(r.get("liveErrors", {}).get("model_failed", 0) for r in e2e),
                "source_access_denied_or_restricted": sum(
                    r.get("liveErrors", {}).get("source_access_denied_or_restricted", 0)
                    for r in e2e
                ),
                "pause_cancel_409_version_conflict": sum(
                    r.get("liveErrors", {}).get("version_conflict_409", 0) for r in e2e
                ),
            },
        },
        "behaviorProbes": {
            "totalCases": len(probes),
            "passedCases": probes_passed,
            "totalChecks": total_checks,
            "passedChecks": passed_checks,
            "checkPassRate": (
                round(passed_checks / total_checks * 100, 1) if total_checks else 0.0
            ),
        },
    }


def _generate_comparison(
    baseline_path: Path, improved_path: Path, out_path: Path, strict_regression: bool
) -> int:
    base = json.loads(baseline_path.read_text(encoding="utf-8"))
    imp = json.loads(improved_path.read_text(encoding="utf-8"))
    bs, ims = base["summary"], imp["summary"]
    be, ie = bs["liveE2E"], ims["liveE2E"]
    bp, ip = bs["behaviorProbes"], ims["behaviorProbes"]
    b_err, i_err = be["liveErrorEvents"], ie["liveErrorEvents"]
    b_map = {r["id"]: r for r in base["results"]}
    i_map = {r["id"]: r for r in imp["results"]}

    b_prov = base.get("provenance", {})
    i_prov = imp.get("provenance", {})
    lines = [
        "# Compass Agent Runtime P0 稳定性评测对比报告",
        "",
        f"- 生成时间：{datetime.now(UTC).isoformat()}",
        (
            f"- 基线版本：tag=`{base.get('baselineTag')}` · "
            f"commit=`{b_prov.get('gitCommitFull', base.get('gitCommit'))}` · "
            f"agent_src_dirty=`{b_prov.get('gitDirtyAgentSrc')}`"
        ),
        (
            f"- 改进版本：branch=`{i_prov.get('gitBranch')}` · "
            f"commit=`{i_prov.get('gitCommitFull', imp.get('gitCommit'))}` · "
            f"agent_src_dirty=`{i_prov.get('gitDirtyAgentSrc')}`"
        ),
        (
            f"- 评测脚本 SHA256：`{i_prov.get('evalScriptSha256', '')[:16]}` · "
            f"用例集 SHA256：`{i_prov.get('casesSha256', '')[:16]}`"
        ),
        "",
        "## 1. 在线端到端指标对比（E01–E06，纯真实 HTTP / Run 事件）",
        "",
        "| 指标 | 基线（修复前） | 改进后（修复后） | 变化 |",
        "|---|---:|---:|---:|",
        (
            f"| 在线 E2E 通过率（E01–E06） | {be['passedCases']}/{be['totalCases']} "
            f"({be['passRate']}%) | {ie['passedCases']}/{ie['totalCases']} "
            f"({ie['passRate']}%) | {ie['passRate'] - be['passRate']:+.1f}% |"
        ),
        (
            f"| 正常主路径任务成功率（E01–E04） | {be['normalSuccessRate']}% | "
            f"{ie['normalSuccessRate']}% | "
            f"{ie['normalSuccessRate'] - be['normalSuccessRate']:+.1f}% |"
        ),
        (
            f"| 运行中控制收敛率（E05 严格 paused / E06 canceled） | "
            f"{be['controlConvergenceRate']}% | {ie['controlConvergenceRate']}% | "
            f"{ie['controlConvergenceRate'] - be['controlConvergenceRate']:+.1f}% |"
        ),
        (
            f"| 正常路径平均耗时（秒） | {be['avgNormalLatencySec']}s | "
            f"{ie['avgNormalLatencySec']}s | "
            f"{ie['avgNormalLatencySec'] - be['avgNormalLatencySec']:+.2f}s |"
        ),
        (
            f"| 真实 E2E `source_access_denied` / 受限失败次数 | "
            f"{b_err['source_access_denied_or_restricted']} | "
            f"{i_err['source_access_denied_or_restricted']} | "
            f"{i_err['source_access_denied_or_restricted'] - b_err['source_access_denied_or_restricted']:+d} |"  # noqa: E501
        ),
        (
            f"| 真实 E2E `model_failed` 误报次数 | {b_err['model_failed']} | "
            f"{i_err['model_failed']} | {i_err['model_failed'] - b_err['model_failed']:+d} |"
        ),
        (
            f"| 真实 E2E 运行中控制 `409 version_conflict` 次数 | "
            f"{b_err['pause_cancel_409_version_conflict']} | "
            f"{i_err['pause_cancel_409_version_conflict']} | "
            f"{i_err['pause_cancel_409_version_conflict'] - b_err['pause_cancel_409_version_conflict']:+d} |"  # noqa: E501
        ),
        "",
        "## 2. 隔离 PostgreSQL 与行为探针对比（E07–E08，零源码字符串检查）",
        "",
        "| 指标 | 基线（修复前） | 改进后（修复后） | 变化 |",
        "|---|---:|---:|---:|",
        (
            f"| 行为与真实 PG 探针检查项通过率 | {bp['passedChecks']}/{bp['totalChecks']} "
            f"({bp['checkPassRate']}%) | {ip['passedChecks']}/{ip['totalChecks']} "
            f"({ip['checkPassRate']}%) | {ip['checkPassRate'] - bp['checkPassRate']:+.1f}% |"
        ),
        "",
        "## 3. 逐用例详细对比（E01–E08）",
        "",
        "| 用例 | 类别 | 场景 | 基线结果 | 改进后结果 | 耗时（前 -> 后） |",
        "|---|---|---|---|---|---|",
    ]
    for cid in b_map:
        br, ir = b_map[cid], i_map.get(cid, {})
        b_chk = br.get("checks") or {}
        i_chk = ir.get("checks") or {}
        b_reason = (
            br.get("reasonCode")
            or br.get("firstPauseHttp")
            or br.get("firstCancelHttp")
            or f"{sum(1 for v in b_chk.values() if v)}/{len(b_chk)}"
        )
        i_reason = (
            ir.get("reasonCode")
            or ir.get("firstPauseHttp")
            or ir.get("firstCancelHttp")
            or f"{sum(1 for v in i_chk.values() if v)}/{len(i_chk)}"
        )
        b_txt = "✅ PASS" if br.get("passed") else f"❌ FAIL ({b_reason})"
        i_txt = "✅ PASS" if ir.get("passed") else f"❌ FAIL ({i_reason})"
        lat_pair = f"{br.get('latencySec')}s -> {ir.get('latencySec')}s"
        lines.append(
            f"| {cid} | {br.get('category')} | {br.get('name')} | {b_txt} | {i_txt} | {lat_pair} |"
        )

    bench = (i_map.get("E07") or {}).get("pgBenchmark") or {}
    if bench:
        lines.extend(
            [
                "",
                "## 4. 真实 PostgreSQL `verify_open` 扫描行数与耗时实测",
                "",
                "| 角色/场景 | 查询次数 | 事实表扫描行数 | 维表/元数据扫描行数 | 耗时(ms) |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        if "nonRls" in bench:
            nr = bench["nonRls"]
            lines.append(
                f"| 非 RLS 表（`WHERE false`） | {nr['queriesPerVerify']} | "
                f"{nr['businessRowsScanned']} | 0 | {nr['verifyLatencyMs']} |"
            )
        if "rlsAllRegions" in bench:
            ra = bench["rlsAllRegions"]
            lines.append(
                f"| RLS 全区域角色（`all_regions=true`） | {ra['queriesPerVerify']} | "
                f"{ra['factRowsScanned']} | {ra['metadataDimRowsScanned']}（`tenant`） | "
                f"{ra['verifyLatencyMs']} |"
            )
        if "rlsRegionRestricted" in bench:
            rr = bench["rlsRegionRestricted"]
            full_rows = rr["baselineFullSqlFactRowsScanned"]
            lines.append(
                f"| RLS 区域受限角色（`geo_area` 维表优化） | {rr['queriesPerVerify']} | "
                f"{rr['factRowsScanned']}（基线全量 {full_rows}） | "
                f"{rr['geoAreaDimRowsScanned']}（`geo_area`） | {rr['verifyLatencyMs']} |"
            )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote comparison report to {out_path}")

    if strict_regression:
        regressed = [
            cid
            for cid in b_map
            if b_map[cid].get("passed") and not i_map.get(cid, {}).get("passed")
        ]
        if regressed or ims["passedCases"] < ims["totalCases"]:
            print(f"Regression/failure gate triggered: regressed={regressed}", file=sys.stderr)
            return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="improved", help="Run label (baseline or improved)")
    parser.add_argument("--cases", default=str(SCRIPT_PATH.with_name("cases.json")))
    parser.add_argument("--out", default="")
    parser.add_argument(
        "--repo-root",
        default=str(DEFAULT_ROOT),
        help="Target Compass repository root (use a clean git worktree for baseline runs)",
    )
    parser.add_argument(
        "--allow-failures",
        action="store_true",
        help="Exit 0 even when cases fail (for recording failing baseline snapshots)",
    )
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE_JSON", "IMPROVED_JSON"))
    parser.add_argument("--strict-regression", action="store_true")
    args = parser.parse_args()

    if args.compare:
        out_md = Path(args.out) if args.out else SCRIPT_PATH.parent / "results" / "comparison.md"
        return _generate_comparison(
            Path(args.compare[0]), Path(args.compare[1]), out_md, args.strict_regression
        )

    repo_root = Path(args.repo_root).resolve()
    agent_src = repo_root / "apps" / "agent" / "src"
    if str(agent_src) not in sys.path:
        sys.path.insert(0, str(agent_src))

    cases_path = Path(args.cases).resolve()
    spec = json.loads(cases_path.read_text(encoding="utf-8"))
    scope = {
        "tenantId": os.environ.get("COMPASS_EVAL_TENANT_ID", spec["scope"]["tenantId"]),
        "workspaceId": os.environ.get("COMPASS_EVAL_WORKSPACE_ID", spec["scope"]["workspaceId"]),
        "providerId": os.environ.get("COMPASS_EVAL_PROVIDER_ID", spec["scope"]["providerId"]),
    }
    web_base = os.environ.get("COMPASS_EVAL_WEB_URL", "http://127.0.0.1:8100").rstrip("/")
    username = os.environ.get("COMPASS_EVAL_USER", "local.admin")
    password = os.environ.get("COMPASS_EVAL_PASSWORD", "")
    pg_admin_dsn = os.environ.get("COMPASS_EVAL_PG_ADMIN_DSN", "")

    client = CompassWebClient(web_base, username, password)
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
            res = _probe_e07_real_pg(case, pg_admin_dsn)
        elif mode == "probe_p0_boundaries_and_guards":
            res = _probe_e08_behavior(case)
        else:
            raise ValueError(f"Unknown mode: {mode}")
        results.append(res)
        print(
            f"  -> {cid} {'PASS' if res['passed'] else 'FAIL'} ({res['latencySec']}s) "
            f"detail={res.get('finalStatus') or res.get('convergedStatus') or res.get('checks')}",
            flush=True,
        )

    prov = _git_provenance(repo_root)
    prov["evalScriptSha256"] = _sha256_file(SCRIPT_PATH)
    prov["casesSha256"] = _sha256_file(cases_path)
    summary = _summarize(results)
    report = {
        "suite": spec["suite"],
        "label": args.label,
        "baselineTag": spec["baselineTag"],
        "gitCommit": prov["gitCommit"],
        "provenance": prov,
        "runtimeConfig": {
            "webUrl": web_base,
            "scope": scope,
            "evalUser": username,
            "pythonVersion": platform.python_version(),
            "platform": sys.platform,
        },
        "datasetVersion": _dataset_fingerprint(pg_admin_dsn),
        "timestamp": datetime.now(UTC).isoformat(),
        "summary": summary,
        "results": results,
    }
    out_file = Path(args.out) if args.out else SCRIPT_PATH.parent / "results" / f"{args.label}.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n[{args.label}] Summary: {json.dumps(summary, ensure_ascii=False)}")
    print(f"[{args.label}] Provenance: {json.dumps(prov, ensure_ascii=False)}")
    print(f"[{args.label}] Saved to {out_file}")

    if not args.allow_failures and summary["passedCases"] < summary["totalCases"]:
        print(
            f"[{args.label}] Failing exit code 1: "
            f"{summary['passedCases']}/{summary['totalCases']} cases passed.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
