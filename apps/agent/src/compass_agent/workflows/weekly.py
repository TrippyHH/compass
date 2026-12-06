"""Versioned weekly review script used by the Skill tool."""

from __future__ import annotations

from .skills_loader import load_weekly_script

_SCRIPT = load_weekly_script()


def build_weekly_review(baseline: dict, current: dict) -> dict:
    return _SCRIPT.build_weekly_review(baseline, current)


__all__ = ["build_weekly_review"]
