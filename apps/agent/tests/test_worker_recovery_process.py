"""PostgreSQL 进程验收：强杀实际 Worker CLI，检查同一个 Run 从下一轮继续。"""

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from compass_agent.models.entities import (
    AnalysisAttempt,
    AnalysisCheckpoint,
    AnalysisJob,
    AnalysisRun,
    Base,
)
from compass_agent.schemas import RunStepStarted, TrustedContext
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

DATABASE = os.environ.get("COMPASS_WORKER_RECOVERY_TEST_DATABASE_URL")


def _wait_for[T](read: Callable[[], T | None], seconds: float, purpose: str) -> T:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        value = read()
        if value is not None:
            return value
        time.sleep(0.15)
    raise AssertionError(f"等待超时：{purpose}")


def _server(port: int, work: Path) -> None:
    """外部模型和 Retail 使用固定夹具，HTTP、执行器、锁和 Worker 都走实际入口。"""
    import uvicorn
    from compass_agent.main import app
    from test_analysis_runtime import Harness, response, tool_call

    harness = Harness([])
    rounds = 0

    async def model_run(_prepared, **_kwargs):
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            return response(
                tool_calls=[
                    tool_call(
                        "channel-query",
                        {
                            "dimension": "channel",
                            "period": {"start": "2025-11-17", "end": "2025-11-24"},
                        },
                    )
                ],
                finish_reason="tool_calls",
                continuation_token="fixture-round-1",
            )
        assert harness.models.inputs[-1].continuation_token == "fixture-round-1"
        if rounds == 2:
            # 父进程看到该标记时，首轮 Checkpoint 已提交且第二轮调用在途。
            (work / "second-round").touch()
            await asyncio.Event().wait()
        return response(text="渠道分析已从保存的进度完成。")

    harness.models.run = model_run  # type: ignore[method-assign]
    app.state.agent_executor = harness.executor
    (work / "context.json").write_text(harness.context.model_dump_json(), encoding="utf-8")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


@pytest.mark.skipif(not DATABASE, reason="需要专用 PostgreSQL Worker 接管测试 URL")
def test_worker_kill_and_checkpoint_takeover(tmp_path: Path, record_property) -> None:
    assert DATABASE is not None
    url = make_url(DATABASE)
    assert url.get_backend_name() == "postgresql"
    schema = f"worker_recovery_{uuid4().hex}"
    isolated_url = url.update_query_dict({"options": f"-c search_path={schema}"})
    admin, db = create_engine(url), create_engine(isolated_url)
    children: list[subprocess.Popen] = []
    logs: list[Path] = []
    with socket.socket() as socket_handle:
        socket_handle.bind(("127.0.0.1", 0))
        port = socket_handle.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    token = uuid4().hex
    user_token = uuid4().hex
    env = {
        **os.environ,
        "DATABASE_URL": isolated_url.render_as_string(hide_password=False),
        "COMPASS_AGENT_SERVICE_TOKEN": user_token,
        "COMPASS_WORKER_SERVICE_TOKEN": token,
        "COMPASS_WORKER_API_ENABLED": "true",
        "COMPASS_WORKER_HANDLER": "",
        "COMPASS_WORKER_CONCURRENCY": "1",
        "COMPASS_SANDBOX_ENABLED": "false",
        "AGENT_API_URL": base_url,
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "PYTHONUNBUFFERED": "1",
    }

    def launch(name: str, args: list[str]) -> subprocess.Popen:
        log = tmp_path / f"{name}.log"
        logs.append(log)
        with log.open("wb") as output:
            child = subprocess.Popen(
                [sys.executable, *args],
                env={**env, "COMPASS_WORKER_ID": name},
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        children.append(child)
        return child

    with admin.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        Base.metadata.create_all(db)
        agent = launch("agent", [__file__, str(port), str(tmp_path)])
        with httpx.Client(base_url=base_url, timeout=5) as client:

            def healthy() -> bool | None:
                assert agent.poll() is None
                try:
                    return True if client.get("/healthz").status_code == 200 else None
                except httpx.TransportError:
                    return None

            _wait_for(healthy, 25, "Agent HTTP 就绪")
            context = TrustedContext.model_validate_json((tmp_path / "context.json").read_bytes())
            encoded = base64.urlsafe_b64encode(context.model_dump_json().encode()).decode()
            headers = {
                "Authorization": f"Bearer {user_token}",
                "X-Compass-Context": encoded.rstrip("="),
            }
            body = {
                "request_id": str(uuid4()),
                "question": "比较两段渠道实付",
                "selection": {"mode": "auto"},
            }
            with client.stream("POST", "/v1/analysis/runs", json=body, headers=headers) as ack:
                assert ack.status_code == 200
                run_id = UUID(ack.headers["x-compass-run-id"])
            path = f"/v1/analysis/runs/{run_id}"
            assert client.get(path, headers=headers).json()["status"] == "queued"
            worker = launch("worker-a", ["-m", "compass_worker"])
            _wait_for(
                lambda: True if (tmp_path / "second-round").exists() else None,
                25,
                "Worker A 提交首轮 Checkpoint",
            )
            with Session(db) as session:
                checkpoint = session.scalar(
                    select(AnalysisCheckpoint).where(AnalysisCheckpoint.run_id == run_id)
                )
                job = session.scalar(select(AnalysisJob).where(AnalysisJob.run_id == run_id))
                assert checkpoint is not None and checkpoint.version == 1
                assert job is not None and job.worker_id == "worker-a"
                cursor = checkpoint.event_seq
                old_grant = {
                    "worker_id": job.worker_id,
                    "boot_id": job.boot_id,
                    "lease_token": job.lease_token,
                    "epoch": job.epoch,
                }
                job_id = job.job_id

            killed_at = time.monotonic()
            worker.kill()
            worker.wait(timeout=8)
            assert worker.returncode != 0
            launch("worker-b", ["-m", "compass_worker"])

            def completed() -> dict | None:
                current = client.get(path, headers=headers).json()
                if current["status"] in {"completed", "failed", "canceled"}:
                    return current
                return None

            terminal = _wait_for(completed, 30, "Worker B 等待 Lease 自然到期后接管")
            recovery_seconds = time.monotonic() - killed_at
            assert terminal["status"] == "completed", terminal
            assert terminal["result"]["final_answer"] == "渠道分析已从保存的进度完成。"
            replay = client.get(f"{path}/events", params={"after": cursor}, headers=headers)
            assert replay.status_code == 200
            resumed = [
                json.loads(line.removeprefix("data: "))
                for line in replay.text.splitlines()
                if line.startswith("data: ")
            ]
            assert [packet["seq"] for packet in resumed] == list(
                range(cursor + 1, cursor + len(resumed) + 1)
            )
            assert [packet["event"]["type"] for packet in resumed] == [
                "step.started",
                "budget.updated",
                "finalAnswer.started",
                "run.finished",
            ]
            assert resumed[0]["event"]["index"] == 2
            assert all(packet["run_id"] == str(run_id) for packet in resumed)
            worker_headers = {"Authorization": f"Bearer {token}"}
            stale = client.post(
                f"/v1/internal/worker/jobs/{job_id}/heartbeat",
                json=old_grant,
                headers=worker_headers,
            )
            assert stale.status_code == 409
            stale_advance = client.post(
                f"/v1/internal/worker/jobs/{job_id}/advance",
                json={
                    **old_grant,
                    "expected_checkpoint_version": 1,
                    "event": RunStepStarted(step_id=uuid4(), index=3).model_dump(mode="json"),
                    "checkpoint": {"schema_version": 1},
                },
                headers=worker_headers,
            )
            assert stale_advance.status_code == 409
            with Session(db) as session:
                run = session.get(AnalysisRun, run_id)
                attempts = session.scalars(
                    select(AnalysisAttempt)
                    .where(AnalysisAttempt.run_id == run_id)
                    .order_by(AnalysisAttempt.epoch)
                ).all()
                assert [(row.worker_id, row.status) for row in attempts] == [
                    ("worker-a", "lease_lost"),
                    ("worker-b", "completed"),
                ]
                manage = context.model_copy(update={"purpose": "manage"})
                manage_headers = {
                    **headers,
                    "X-Compass-Context": base64.urlsafe_b64encode(manage.model_dump_json().encode())
                    .decode()
                    .rstrip("="),
                }
                timeline = client.get(f"{path}/timeline", headers=manage_headers)
                assert timeline.status_code == 200
                diagnosis = timeline.json()
                assert [attempt["reason"] for attempt in diagnosis["attempts"]] == [
                    "initial",
                    "lease_takeover",
                ]
                steps = [item for item in diagnosis["events"] if item["type"] == "step.started"]
                assert [item["attempt_id"] for item in steps] == [
                    str(attempt.attempt_id) for attempt in attempts
                ]
                assert len({item["model_call_id"] for item in steps}) == 2
                usage = client.get("/v1/analysis/usage", headers=manage_headers)
                assert usage.status_code == 200, usage.text
                sample = usage.json()
                assert sample["first_claim_count"] == 1
                assert sample["occupied_slot_seconds"] > 0
                assert sample["occupied"] == 0
                assert run is not None
                # A 退出后才启动 B，整个样本只有一个配置槽；用数据库时间统一计算分母。
                assert attempts[-1].ended_at is not None
                window_seconds = (attempts[-1].ended_at - run.created_at).total_seconds()
                utilization = sample["occupied_slot_seconds"] / window_seconds
                assert 0 < utilization <= 1.001
                record_property("window_seconds", round(window_seconds, 3))
                record_property("occupied_slot_seconds", round(sample["occupied_slot_seconds"], 3))
                record_property("slot_utilization", round(utilization, 4))
                record_property("run_id", str(run_id))
                record_property(
                    "queue_seconds",
                    round((attempts[0].started_at - run.created_at).total_seconds(), 3),
                )
                record_property("recovery_seconds", round(recovery_seconds, 3))
    except Exception as exc:
        exc.add_note("\n".join(log.read_text(encoding="utf-8", errors="replace") for log in logs))
        raise
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.kill()
            child.wait(timeout=8)
        db.dispose()
        with admin.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


if __name__ == "__main__":
    _server(int(sys.argv[1]), Path(sys.argv[2]))
