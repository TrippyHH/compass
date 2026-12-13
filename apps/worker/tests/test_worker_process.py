import os
import signal
import subprocess
import sys
import threading
from queue import Empty, Queue

import pytest


@pytest.mark.skipif(os.name == "nt", reason="POSIX subprocess signal semantics require WSL2")
@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGTERM])
def test_worker_starts_without_services_and_stops_cleanly(stop_signal: int) -> None:
    env = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "COMPASS_WORKER_API_ENABLED": "false",
        "COMPASS_WORKER_HANDLER": "",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "compass_worker"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    assert process.stdout is not None
    output_lines: Queue[str | None] = Queue()

    def read_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            output_lines.put(line)
        output_lines.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        ready = output_lines.get(timeout=10)
        assert (
            ready is not None and "Worker lifecycle ready; no execution handler configured" in ready
        )
        process.send_signal(stop_signal)
        process.wait(timeout=10)
        reader.join(timeout=2)
        remaining = []
        while True:
            try:
                line = output_lines.get_nowait()
            except Empty:
                break
            if line is not None:
                remaining.append(line)
        assert process.returncode == 0, "".join(remaining)
        assert any("Worker stopped" in line for line in remaining)
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()
