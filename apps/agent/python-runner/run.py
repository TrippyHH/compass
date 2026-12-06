"""Bounded Python analysis worker. Reads input.json, executes code, writes result.json."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import sys
import traceback
from pathlib import Path

MAX_FILES = 3
MAX_BYTES = 2 * 1024 * 1024
MAX_STDOUT = 16 * 1024


def main() -> None:
    input_path = Path(sys.argv[1])
    result_path = Path(sys.argv[2])
    output_dir = Path(sys.argv[3])
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    code = payload.get("code")
    data = payload.get("data") or {}
    if not isinstance(code, str) or not isinstance(data, dict):
        result_path.write_text(
            json.dumps({"status": "error", "error": "invalid_input"}), encoding="utf-8"
        )
        return
    stream = io.StringIO()
    namespace = {"data": data, "result": None, "__name__": "__analysis__"}
    try:
        with contextlib.redirect_stdout(stream):
            exec(compile(code, "analysis.py", "exec"), namespace)
    except Exception:
        result_path.write_text(
            json.dumps(
                {
                    "status": "error",
                    "error": "analysis_failed",
                    "message": traceback.format_exc(limit=3)[-1500:],
                    "stdout": stream.getvalue()[:MAX_STDOUT],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return
    artifacts = []
    for item in sorted(output_dir.iterdir())[:MAX_FILES]:
        if not item.is_file() or item.is_symlink() or item.stat().st_size > MAX_BYTES:
            continue
        if item.suffix.lower() != ".png":
            continue
        content = item.read_bytes()
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            continue
        artifacts.append(
            {
                "name": item.name,
                "media_type": "image/png",
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "content_base64": base64.b64encode(content).decode("ascii"),
            }
        )
    try:
        result_text = json.dumps(namespace.get("result"), ensure_ascii=False)
    except (TypeError, ValueError):
        result_text = json.dumps(str(namespace.get("result"))[:4000], ensure_ascii=False)
    result_path.write_text(
        json.dumps(
            {
                "status": "ok",
                "result": json.loads(result_text) if result_text else None,
                "artifacts": artifacts,
                "stdout": stream.getvalue()[:MAX_STDOUT],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
