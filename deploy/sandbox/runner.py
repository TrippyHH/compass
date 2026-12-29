"""Fixed entrypoint for untrusted Python; isolation is provided by the container runtime."""

import argparse
import hashlib
import json
import os
import re
import resource
import sys
from pathlib import Path

os.umask(0o077)
skill_mode = len(sys.argv) > 1
max_file = 1024 * 1024 if skill_mode else 512 * 1024
resource.setrlimit(resource.RLIMIT_FSIZE, (max_file, max_file))
resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
if skill_mode:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for key in ("skill", "generation", "script", "sha256"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--builder-sha256")
    args = parser.parse_args()
    if not (
        re.fullmatch(r"[a-z][a-z0-9_]{2,39}", args.skill)
        and re.fullmatch(r"g[1-9][0-9]*_[a-f0-9]{12}", args.generation)
        and re.fullmatch(r"[a-z][a-z0-9_]{1,63}\.py", args.script)
    ):
        raise ValueError("invalid skill path")
    root = Path("/mnt/skills/builtin") / args.generation
    key = f"{args.skill}/scripts/{args.script}"
    target = root / key
    marker_data = json.loads((root / ".ready").read_bytes())
    # 只编译已核验的同一份字节，避免再次打开路径产生竞态。
    if target.resolve() != target or marker_data["files"].get(key) != args.sha256:
        raise ValueError("untrusted script")
    source = target.read_bytes()
    if hashlib.sha256(source).hexdigest() != args.sha256:
        raise ValueError("script digest mismatch")
else:
    source = Path("/workspace/source.py").read_text()
    if len(source.encode()) > 16 * 1024:
        raise ValueError("source limit")
raw = Path("/workspace/input.json").read_bytes()
if len(raw) > (2 * 1024 * 1024 if skill_mode else 128 * 1024):
    raise ValueError("input limit")
namespace = {"__name__": "__main__", "data": json.loads(raw), "result": None}
artifacts = Path("/workspace/artifacts")
artifacts.mkdir(exist_ok=True)
marker = Path("/workspace/skill.txt")
namespace.update(
    artifacts_dir=str(artifacts),
    skill_dir=marker.read_text() if marker.exists() else "",
    chart_path="/workspace/chart.png",
)
with open("/workspace/stdout.log", "w") as log:
    sys.stdout = sys.stderr = log
    if skill_mode and args.builder_sha256:
        # 校验请求在同一只读版本内重建草稿，模型不能替换数据集或直接提交回执。
        builder = target.with_name("build_dashboard_bundle.py")
        raw_builder = builder.read_bytes()
        if (
            builder.resolve() != builder
            or marker_data["files"].get(builder.relative_to(root).as_posix()) != args.builder_sha256
            or hashlib.sha256(raw_builder).hexdigest() != args.builder_sha256
        ):
            raise ValueError("untrusted builder")
        scope = {"__name__": "builder"}
        exec(compile(raw_builder, str(builder), "exec"), scope)
        request = namespace["data"]
        namespace["data"] = {**scope["main"](request), "learned": request["learned"]}
    exec(compile(source, "/workspace/source.py", "exec"), namespace)
    if skill_mode:
        namespace["result"] = namespace["main"](namespace["data"])
        if args.builder_sha256:
            namespace["result"]["bundle"] = namespace["data"]
    payload = json.dumps(namespace["result"], ensure_ascii=False, allow_nan=False).encode()
    if len(payload) > (1024 * 1024 if skill_mode else 64 * 1024):
        raise ValueError("result limit")
    Path("/workspace/result.json").write_bytes(payload)
