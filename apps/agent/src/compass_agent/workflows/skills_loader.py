"""Load the packaged weekly review script without adding it to the public package API."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "weekly-retail-review"
    / "scripts"
    / "build_weekly_review.py"
)


def load_weekly_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("compass_weekly_review", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("weekly review script is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
